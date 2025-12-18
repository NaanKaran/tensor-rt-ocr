"""
Image Worker - Extracts bounding boxes and crops tiles from images
"""
import os
import sys
import json
import time
import logging
import signal
import cv2
import numpy as np
from datetime import datetime
from tqdm import tqdm
from azure.storage.blob import BlobServiceClient
from azure.storage.queue import QueueServiceClient

# Add parent directory to path for shared modules
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from shared import config
from shared.azure_utils import ensure_blob_container, ensure_queue

# Configure logging
logging.basicConfig(
    level=config.LOG_LEVEL,
    format=config.LOG_FORMAT,
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)


class ImageProcessor:
    """Image processing logic for bounding box extraction"""

    def __init__(self, bbox_width_min, bbox_width_max, bbox_height_min):
        self.bbox_width_min = bbox_width_min
        self.bbox_width_max = bbox_width_max
        self.bbox_height_min = bbox_height_min

    def extract_grid_structure(self, image: np.ndarray):
        """Extract grid structure and bounding boxes from image using morphological operations"""
        # Adaptive thresholding (optimized block size)
        img_bin = cv2.adaptiveThreshold(
            image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
        )
        # Invert the image
        img_bin = 255 - img_bin

        # Defining a kernel length (optimized)
        kernel_length = np.array(image).shape[1] // 100

        # Vertical and horizontal kernels for line detection
        verticle_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, kernel_length))
        hori_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_length, 1))
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))

        # Morphological operations to detect lines (reduced iterations for speed)
        img_temp1 = cv2.erode(img_bin, verticle_kernel, iterations=2)
        verticle_lines_img = cv2.dilate(img_temp1, verticle_kernel, iterations=2)

        img_temp2 = cv2.erode(img_bin, hori_kernel, iterations=2)
        horizontal_lines_img = cv2.dilate(img_temp2, hori_kernel, iterations=2)

        # Combine vertical and horizontal lines
        img_final_bin = cv2.addWeighted(verticle_lines_img, 0.5, horizontal_lines_img, 0.5, 0.0)
        img_final_bin = cv2.erode(~img_final_bin, kernel, iterations=2)
        _, img_final_bin = cv2.threshold(
            img_final_bin, 128, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU
        )

        # Find contours - use RETR_LIST to get all boxes at the same level
        contours, _ = cv2.findContours(
            img_final_bin, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
        )

        # Get bounding boxes for all contours
        all_bboxes = [cv2.boundingRect(c) for c in contours]

        # Filter by size - keep only voter entry boxes (full width boxes, not sub-boxes)
        # Voter entry boxes should be wider (includes both text and photo sections)
        filtered_bboxes = []
        for box in all_bboxes:
            x, y, w, h = box
            # Full voter entry boxes are around 750-900px wide and have minimum height
            # This captures the complete voter entry (text + photo) but excludes sub-boxes
            if 750 <= w <= 1100 and h >= self.bbox_height_min:
                filtered_bboxes.append(box)

        # Sort by position (top to bottom, left to right)
        filtered_bboxes = sorted(filtered_bboxes, key=lambda b: (b[1] // 10, b[0]))

        # Remove duplicates by checking overlap
        final_bboxes = []
        for box in filtered_bboxes:
            x, y, w, h = box
            # Check if this box overlaps significantly with any existing box
            is_duplicate = False
            for existing in final_bboxes:
                ex, ey, ew, eh = existing
                # Calculate overlap
                overlap_x = max(0, min(x + w, ex + ew) - max(x, ex))
                overlap_y = max(0, min(y + h, ey + eh) - max(y, ey))
                overlap_area = overlap_x * overlap_y
                this_area = w * h
                # If more than 50% overlap, it's a duplicate
                if overlap_area > 0.5 * this_area:
                    is_duplicate = True
                    break
            if not is_duplicate:
                final_bboxes.append(box)

        return final_bboxes, img_final_bin

    def crop_header(self, image: np.ndarray, height: int, width: int):
        """Crop header region from image"""
        h, w = image.shape[:2]
        if h < height or w < width:
            return None
        return image[0:height, 0:width]

    def crop_image_region(self, image: np.ndarray, bbox):
        """Crop a region from image based on bounding box"""
        x, y, w, h = bbox
        return image[y:y+h, x:x+w]


class ImageWorker:
    """Worker that processes images: extracts bounding boxes and crops tiles"""

    def __init__(self, connection_string: str, worker_id: str = None):
        self.connection_string = connection_string
        self.worker_id = worker_id or os.getenv("HOSTNAME", "image-worker")
        self.running = True

        # Initialize Azure clients
        self.blob_service_client = BlobServiceClient.from_connection_string(connection_string)
        self.queue_service_client = QueueServiceClient.from_connection_string(connection_string)

        # Ensure containers and queues exist
        ensure_blob_container(self.blob_service_client, config.BLOB_CONTAINER_TEMP)

        self.image_queue_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_IMAGE)
        self.ocr_queue_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_OCR)
        self.dlq_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_IMAGE_DLQ)

        # Initialize image processor
        self.image_processor = ImageProcessor(
            bbox_width_min=config.BBOX_WIDTH_MIN,
            bbox_width_max=config.BBOX_WIDTH_MAX,
            bbox_height_min=config.BBOX_HEIGHT_MIN
        )

        # Processing statistics
        self.stats = {
            'processed': 0,
            'failed': 0,
            'dlq': 0
        }

        # Setup signal handlers
        signal.signal(signal.SIGTERM, self.handle_shutdown)
        signal.signal(signal.SIGINT, self.handle_shutdown)

        logger.info(f"Image Worker {self.worker_id} initialized")

    def handle_shutdown(self, signum, frame):
        """Handle graceful shutdown"""
        logger.info(f"Worker {self.worker_id} received shutdown signal")
        self.running = False

    def download_image(self, blob_path: str) -> np.ndarray:
        """Download image from blob storage"""
        container_client = self.blob_service_client.get_container_client(config.BLOB_CONTAINER_TEMP)
        blob_client = container_client.get_blob_client(blob_path)

        blob_data = blob_client.download_blob().readall()
        nparr = np.frombuffer(blob_data, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_GRAYSCALE)
        return image

    def upload_tile(self, tile_data: bytes, blob_path: str):
        """Upload tile to blob storage"""
        container_client = self.blob_service_client.get_container_client(config.BLOB_CONTAINER_TEMP)
        blob_client = container_client.get_blob_client(blob_path)
        blob_client.upload_blob(
            tile_data,
            overwrite=True,
            metadata={
                "uploaded_by": self.worker_id,
                "uploaded_at": datetime.now().isoformat()
            }
        )

    def send_to_dlq(self, message_content: str, error_reason: str, retry_count: int):
        """Send failed message to Dead Letter Queue"""
        try:
            dlq_message = {
                "original_message": json.loads(message_content) if isinstance(message_content, str) else message_content,
                "error_reason": error_reason,
                "retry_count": retry_count,
                "failed_at": datetime.now().isoformat(),
                "worker_id": self.worker_id
            }
            self.dlq_client.send_message(
                json.dumps(dlq_message, ensure_ascii=False),
                time_to_live=config.QUEUE_MESSAGE_TTL
            )
            self.stats['dlq'] += 1
            logger.warning(f"Message sent to DLQ: {error_reason}")
        except Exception as e:
            logger.error(f"Failed to send message to DLQ: {e}", exc_info=True)

    def process_message(self, message):
        """Process a single image processing job"""
        retry_count = 0
        error_reason = None

        try:
            # Parse message
            content = message.content
            if isinstance(content, bytes):
                content = content.decode('utf-8')
            message_data = json.loads(content)

            # Get retry count from message (if exists)
            retry_count = message_data.get("retry_count", 0)

            ac_no = message_data["ac_no"]
            booth_no = message_data["booth_no"]
            page_no = message_data["page_no"]
            image_path = message_data["image_path"]
            total_pages = message_data["total_pages"]

            logger.info(f"Processing: Booth {booth_no}, Page {page_no} (Attempt {retry_count + 1}/{config.MAX_RETRY_ATTEMPTS})")
            start_time = time.time()

            # Download image
            download_start = time.time()
            image = self.download_image(image_path)
            if image is None:
                error_reason = f"Failed to download image: {image_path}"
                logger.error(error_reason)
                return False, error_reason
            logger.debug(f"Download time: {time.time() - download_start:.2f}s")

            # Extract grid structure and bounding boxes
            bbox_start = time.time()
            bboxes, _ = self.image_processor.extract_grid_structure(image)
            logger.debug(f"Bbox extraction time: {time.time() - bbox_start:.2f}s")

            if not bboxes:
                error_reason = f"No bounding boxes found for page {page_no}"
                logger.warning(error_reason)
                return False, error_reason

            logger.info(f"Found {len(bboxes)} voter entries (expected ~30)")

            # Extract and upload header
            header_image = self.image_processor.crop_header(
                image,
                height=config.HEADER_CROP_HEIGHT,
                width=config.HEADER_CROP_WIDTH
            )

            header_path = None
            if header_image is not None:
                is_success, buffer = cv2.imencode('.jpg', header_image)
                if is_success:
                    header_path = f"ac_{ac_no}/booth_{booth_no}/page_{page_no}/header.jpg"
                    self.upload_tile(buffer.tobytes(), header_path)

            # Crop and upload voter tiles (optimized with JPEG quality control)
            crop_start = time.time()
            tile_paths = []
            encode_params = [cv2.IMWRITE_JPEG_QUALITY, 92]  # Slightly lower quality for faster encoding

            # Use tqdm for progress tracking
            with tqdm(total=len(bboxes), desc=f"Booth {booth_no} Page {page_no}",
                     unit="tile", disable=(config.LOG_LEVEL == 'DEBUG')) as pbar:
                for idx, bbox in enumerate(bboxes):
                    cropped = self.image_processor.crop_image_region(image, bbox)
                    if cropped is not None:
                        is_success, buffer = cv2.imencode('.jpg', cropped, encode_params)
                        if is_success:
                            tile_path = f"ac_{ac_no}/booth_{booth_no}/page_{page_no}/tile_{idx:03d}.jpg"
                            self.upload_tile(buffer.tobytes(), tile_path)
                            tile_paths.append(tile_path)
                    pbar.update(1)

            logger.debug(f"Crop and upload time: {time.time() - crop_start:.2f}s")
            logger.info(f"Uploaded {len(tile_paths)} tiles (expected ~30)")

            # Enqueue OCR job
            ocr_job_data = {
                "ac_no": ac_no,
                "booth_no": booth_no,
                "page_no": page_no,
                "tiles_prefix": f"ac_{ac_no}/booth_{booth_no}/page_{page_no}/",
                "tile_count": len(tile_paths),
                "header_image_path": header_path,
                "total_pages": total_pages
            }

            message_content = json.dumps(ocr_job_data, ensure_ascii=False)
            self.ocr_queue_client.send_message(
                message_content,
                time_to_live=config.QUEUE_MESSAGE_TTL
            )

            elapsed_time = time.time() - start_time
            logger.info(f"Completed page {page_no} in {elapsed_time:.2f}s")
            self.stats['processed'] += 1
            return True, None

        except Exception as e:
            error_reason = f"Error processing message: {str(e)}"
            logger.error(error_reason, exc_info=True)
            self.stats['failed'] += 1
            return False, error_reason

    def run(self):
        """Main worker loop"""
        logger.info(f"Image Worker {self.worker_id} starting...")

        while self.running:
            try:
                messages = self.image_queue_client.receive_messages(
                    messages_per_page=1,
                    visibility_timeout=config.QUEUE_VISIBILITY_TIMEOUT
                )

                message_received = False
                for message in messages:
                    message_received = True
                    success, error_reason = self.process_message(message)

                    if success:
                        self.image_queue_client.delete_message(message)
                        logger.info("Message processed successfully")
                    else:
                        # Get retry count from message
                        content = message.content
                        if isinstance(content, bytes):
                            content = content.decode('utf-8')
                        message_data = json.loads(content)
                        retry_count = message_data.get("retry_count", 0)

                        # Check if max retries exceeded
                        if retry_count >= config.MAX_RETRY_ATTEMPTS - 1:
                            # Send to DLQ and delete from main queue
                            self.send_to_dlq(content, error_reason or "Max retries exceeded", retry_count)
                            self.image_queue_client.delete_message(message)
                            logger.error("Max retries exceeded, sent to DLQ")
                        else:
                            # Increment retry count and requeue
                            message_data["retry_count"] = retry_count + 1
                            self.image_queue_client.send_message(
                                json.dumps(message_data, ensure_ascii=False),
                                visibility_timeout=config.QUEUE_VISIBILITY_TIMEOUT,
                                time_to_live=config.QUEUE_MESSAGE_TTL
                            )
                            self.image_queue_client.delete_message(message)
                            logger.warning(f"Message requeued (retry {retry_count + 1}/{config.MAX_RETRY_ATTEMPTS})")

                if not message_received:
                    logger.debug("Queue empty, waiting...")
                    time.sleep(5)

            except KeyboardInterrupt:
                logger.info("Keyboard interrupt received")
                break
            except Exception as e:
                logger.error(f"Error in worker loop: {e}", exc_info=True)
                time.sleep(5)

        # Log statistics
        logger.info(f"Image Worker {self.worker_id} shutting down")
        logger.info(f"Statistics - Processed: {self.stats['processed']}, "
                   f"Failed: {self.stats['failed']}, DLQ: {self.stats['dlq']}")


def main():
    """Main entry point"""
    worker = ImageWorker(connection_string=config.CONNECTION_STRING)
    worker.run()


if __name__ == "__main__":
    main()

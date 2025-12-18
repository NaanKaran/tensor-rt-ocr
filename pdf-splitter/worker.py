"""
PDF Splitter Worker - Converts PDFs to images and enqueues to Image Processing queue
"""
import os
import sys
import json
import time
import logging
import signal
import shutil
from datetime import datetime
from tqdm import tqdm
from azure.storage.blob import BlobServiceClient
from azure.storage.queue import QueueServiceClient
from pdf2image import convert_from_path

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


class PDFSplitterWorker:
    """Worker that converts PDFs to images and enqueues to Image Processing queue"""

    def __init__(self, connection_string: str, worker_id: str = None):
        self.connection_string = connection_string
        self.worker_id = worker_id or os.getenv("HOSTNAME", "pdf-splitter")
        self.running = True

        # Initialize Azure clients
        self.blob_service_client = BlobServiceClient.from_connection_string(connection_string)
        self.queue_service_client = QueueServiceClient.from_connection_string(connection_string)

        # Ensure containers and queues exist
        ensure_blob_container(self.blob_service_client, config.BLOB_CONTAINER_INPUT)
        ensure_blob_container(self.blob_service_client, config.BLOB_CONTAINER_TEMP)

        self.pdf_queue_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_PDF)
        self.image_queue_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_IMAGE)
        self.dlq_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_PDF_DLQ)

        # Processing statistics
        self.stats = {
            'processed': 0,
            'failed': 0,
            'dlq': 0
        }

        # Setup signal handlers
        signal.signal(signal.SIGTERM, self.handle_shutdown)
        signal.signal(signal.SIGINT, self.handle_shutdown)

        logger.info(f"PDF Splitter Worker {self.worker_id} initialized")

    def handle_shutdown(self, signum, frame):
        """Handle graceful shutdown"""
        logger.info(f"Worker {self.worker_id} received shutdown signal")
        self.running = False

    def download_blob(self, container_name: str, blob_path: str) -> bytes:
        """Download blob from Azure Storage"""
        container_client = self.blob_service_client.get_container_client(container_name)
        blob_client = container_client.get_blob_client(blob_path)
        logger.info(f"Downloading PDF: {blob_path}")
        return blob_client.download_blob().readall()

    def upload_image(self, image_data: bytes, blob_path: str):
        """Upload image to temporary blob storage"""
        container_client = self.blob_service_client.get_container_client(config.BLOB_CONTAINER_TEMP)
        blob_client = container_client.get_blob_client(blob_path)
        blob_client.upload_blob(
            image_data,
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

    def convert_pdf_to_images(self, pdf_path: str, output_folder: str) -> list:
        """Convert PDF to JPEG images"""
        logger.info(f"Converting PDF to images: {pdf_path}")
        os.makedirs(output_folder, exist_ok=True)

        jpeg_pages = convert_from_path(
            pdf_path,
            dpi=config.PDF_DPI,
            fmt="jpeg",
            thread_count=config.IMAGE_THREAD_COUNT,
            poppler_path=config.POPPLER_PATH,
            paths_only=True,
            output_folder=output_folder,
            output_file="page",
            jpegopt={"quality": config.JPEG_QUALITY},
        )

        logger.info(f"Converted {len(jpeg_pages)} pages")
        return jpeg_pages

    def process_message(self, message):
        """Process a single message from PDF queue"""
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
            blob_path = message_data["blob_path"]
            container = message_data.get("container", config.BLOB_CONTAINER_INPUT)

            logger.info(f"Processing: AC {ac_no}, Booth {booth_no} (Attempt {retry_count + 1}/{config.MAX_RETRY_ATTEMPTS})")
            start_time = time.time()

            # Download PDF
            pdf_bytes = self.download_blob(container, blob_path)

            # Save to temporary file
            temp_pdf_path = f"temp_{booth_no}.pdf"
            with open(temp_pdf_path, "wb") as f:
                f.write(pdf_bytes)

            # Create temporary folder for images
            temp_images_folder = f"temp_images_{booth_no}"
            if os.path.exists(temp_images_folder):
                shutil.rmtree(temp_images_folder)

            try:
                # Convert PDF to images
                jpeg_pages = self.convert_pdf_to_images(temp_pdf_path, temp_images_folder)
                total_pages = len(jpeg_pages)

                if total_pages < 3:
                    error_reason = f"Booth {booth_no} has less than 3 pages, skipping"
                    logger.warning(error_reason)
                    return True, error_reason

                # Skip first 2 and last 1 pages
                pages_to_process = jpeg_pages[2:total_pages - 1]
                logger.info(f"Processing {len(pages_to_process)} pages")

                # Process each page and enqueue image processing jobs with progress bar
                # Note: idx starts at 0, but we're already skipping first 2 pages
                # So the actual page number is idx + 2 (since we skipped pages 0 and 1)
                with tqdm(total=len(pages_to_process), desc=f"Booth {booth_no}",
                         unit="page", disable=(config.LOG_LEVEL == 'DEBUG')) as pbar:
                    for idx, image_path in enumerate(pages_to_process):
                        # Read image
                        with open(image_path, 'rb') as f:
                            image_data = f.read()

                        # Upload to blob storage
                        blob_path = f"ac_{ac_no}/booth_{booth_no}/page_{idx}.jpg"
                        self.upload_image(image_data, blob_path)

                        # Enqueue image processing job
                        # page_no = idx here (0-based index of pages_to_process)
                        # Later in csv-aggregator, we add +3 to match old_extractor1.py
                        page_data = {
                            "ac_no": ac_no,
                            "booth_no": booth_no,
                            "page_no": idx,
                            "image_path": blob_path,
                            "total_pages": len(pages_to_process)
                        }

                        message_content = json.dumps(page_data, ensure_ascii=False)
                        self.image_queue_client.send_message(
                            message_content,
                            time_to_live=config.QUEUE_MESSAGE_TTL
                        )
                        pbar.update(1)

                elapsed_time = time.time() - start_time
                logger.info(f"Completed booth {booth_no} in {elapsed_time:.2f}s")
                self.stats['processed'] += 1
                return True, None

            finally:
                # Cleanup
                if os.path.exists(temp_images_folder):
                    shutil.rmtree(temp_images_folder)
                if os.path.exists(temp_pdf_path):
                    os.remove(temp_pdf_path)

        except Exception as e:
            error_reason = f"Error processing message: {str(e)}"
            logger.error(error_reason, exc_info=True)
            self.stats['failed'] += 1
            return False, error_reason

    def run(self):
        """Main worker loop"""
        logger.info(f"PDF Splitter Worker {self.worker_id} starting...")

        while self.running:
            try:
                messages = self.pdf_queue_client.receive_messages(
                    messages_per_page=1,
                    visibility_timeout=config.QUEUE_VISIBILITY_TIMEOUT
                )

                message_received = False
                for message in messages:
                    message_received = True
                    success, error_reason = self.process_message(message)

                    if success:
                        self.pdf_queue_client.delete_message(message)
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
                            self.pdf_queue_client.delete_message(message)
                            logger.error("Max retries exceeded, sent to DLQ")
                        else:
                            # Increment retry count and requeue
                            message_data["retry_count"] = retry_count + 1
                            self.pdf_queue_client.send_message(
                                json.dumps(message_data, ensure_ascii=False),
                                visibility_timeout=config.QUEUE_VISIBILITY_TIMEOUT,
                                time_to_live=config.QUEUE_MESSAGE_TTL
                            )
                            self.pdf_queue_client.delete_message(message)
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
        logger.info(f"PDF Splitter Worker {self.worker_id} shutting down")
        logger.info(f"Statistics - Processed: {self.stats['processed']}, "
                   f"Failed: {self.stats['failed']}, DLQ: {self.stats['dlq']}")


def main():
    """Main entry point"""
    worker = PDFSplitterWorker(connection_string=config.CONNECTION_STRING)
    worker.run()


if __name__ == "__main__":
    main()

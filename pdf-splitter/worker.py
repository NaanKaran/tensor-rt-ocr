"""
PDF Splitter Worker - Converts PDFs to images and enqueues to Image Processing queue
Optimized for high throughput with batch processing and connection pooling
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
from concurrent.futures import ThreadPoolExecutor, as_completed
from pdf2image import convert_from_path

# Add parent directory to path for shared modules
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from shared import config
from shared.azure_utils import ensure_blob_container, ensure_queue, AzureConnectionPool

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

        # Initialize Azure clients using connection pool
        conn_pool = AzureConnectionPool()
        conn_pool.initialize(connection_string)
        self.blob_service_client = conn_pool.get_blob_service_client()
        self.queue_service_client = conn_pool.get_queue_service_client()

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

    def _upload_page(self, ac_no: str, booth_no: str, idx: int, image_path: str) -> str:
        """Upload a single page image and return blob path"""
        with open(image_path, 'rb') as f:
            image_data = f.read()

        blob_path = f"ac_{ac_no}/booth_{booth_no}/page_{idx}.jpg"
        self.upload_image(image_data, blob_path)
        return blob_path

    def _bulk_enqueue_messages(self, messages: list):
        """Enqueue messages in bulk (Azure Queue supports individual sends, but we batch the operations)"""
        if not messages:
            return

        # Azure Storage Queue doesn't support true bulk send, but we can parallelize sends
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [
                executor.submit(
                    self.image_queue_client.send_message,
                    msg,
                    time_to_live=config.QUEUE_MESSAGE_TTL
                )
                for msg in messages
            ]

            # Wait for all sends to complete
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    logger.error(f"Failed to enqueue message: {e}")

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

                # Process pages in parallel and collect messages for bulk enqueue
                messages_to_enqueue = []

                with tqdm(total=len(pages_to_process), desc=f"Booth {booth_no}",
                         unit="page", disable=(config.LOG_LEVEL == 'DEBUG')) as pbar:

                    # Parallel upload of images
                    with ThreadPoolExecutor(max_workers=4) as executor:
                        future_to_idx = {}

                        for idx, image_path in enumerate(pages_to_process):
                            # Submit upload task
                            future = executor.submit(self._upload_page, ac_no, booth_no, idx, image_path)
                            future_to_idx[future] = idx

                        # Collect results and prepare messages
                        for future in as_completed(future_to_idx):
                            idx = future_to_idx[future]
                            try:
                                blob_path = future.result()

                                # Prepare message for bulk enqueue
                                page_data = {
                                    "ac_no": ac_no,
                                    "booth_no": booth_no,
                                    "page_no": idx,
                                    "image_path": blob_path,
                                    "total_pages": len(pages_to_process)
                                }
                                messages_to_enqueue.append(json.dumps(page_data, ensure_ascii=False))
                                pbar.update(1)
                            except Exception as e:
                                logger.error(f"Failed to upload page {idx}: {e}")
                                pbar.update(1)

                # Bulk enqueue all messages at once
                self._bulk_enqueue_messages(messages_to_enqueue)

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
        """Main worker loop with batch message retrieval"""
        logger.info(f"PDF Splitter Worker {self.worker_id} starting...")

        while self.running:
            try:
                # Batch retrieve messages (up to 32 at once)
                messages = self.pdf_queue_client.receive_messages(
                    messages_per_page=config.QUEUE_MAX_MESSAGES,
                    visibility_timeout=config.QUEUE_VISIBILITY_TIMEOUT
                )

                messages_list = list(messages)

                if not messages_list:
                    logger.debug("Queue empty, waiting...")
                    time.sleep(2)
                    continue

                logger.info(f"Processing batch of {len(messages_list)} messages")

                # Process messages sequentially (PDFs are large, parallel might OOM)
                for message in messages_list:
                    if not self.running:
                        break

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

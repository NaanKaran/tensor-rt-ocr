"""
Azure Queue Producer - Scans blob storage and enqueues PDF processing jobs
Optimized for high throughput with bulk operations and parallel processing
"""
import os
import sys
import json
import logging
from typing import List, Dict
from tqdm import tqdm
from concurrent.futures import ThreadPoolExecutor, as_completed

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


class QueueProducer:
    """Produces messages to Azure Queue for PDF processing"""

    def __init__(self, connection_string: str):
        self.connection_string = connection_string

        # Initialize Azure clients using connection pool
        conn_pool = AzureConnectionPool()
        conn_pool.initialize(connection_string)
        self.blob_service_client = conn_pool.get_blob_service_client()
        self.queue_service_client = conn_pool.get_queue_service_client()

        # Ensure input container exists
        ensure_blob_container(self.blob_service_client, config.BLOB_CONTAINER_INPUT)

        # Get or create queue
        self.queue_client = ensure_queue(self.queue_service_client, config.QUEUE_NAME_PDF)

        logger.info("Queue Producer initialized")

    def scan_blob_container(self, container_name: str, ac_range: tuple = None) -> List[Dict]:
        """
        Scan blob container for PDF files
        Returns list of blob metadata
        """
        container_client = self.blob_service_client.get_container_client(container_name)
        pdf_blobs = []

        try:
            # Determine AC range
            if ac_range:
                ac_start, ac_end = ac_range
            else:
                ac_start, ac_end = 1, 2

            # Scan with progress bar
            with tqdm(total=(ac_end - ac_start + 1), desc="Scanning ACs", unit="AC") as pbar:
                for ac_no in range(ac_start, ac_end + 1):
                    prefix = f"ac_{ac_no}/"

                    blob_list = container_client.list_blobs(name_starts_with=prefix)

                    for blob in blob_list:
                        if blob.name.endswith(".pdf"):
                            booth_no = blob.name.split("/")[-1].replace(".pdf", "")

                            pdf_blobs.append({
                                "ac_no": ac_no,
                                "booth_no": booth_no,
                                "blob_path": blob.name,
                                "blob_size": blob.size,
                                "container": container_name
                            })

                    pbar.set_postfix({"PDFs": len(pdf_blobs)})
                    pbar.update(1)

            logger.info(f"Found {len(pdf_blobs)} PDF files")
            return pdf_blobs

        except Exception as e:
            logger.error(f"Error scanning blob container: {e}")
            return []

    def check_if_processed(self, ac_no: int, booth_no: str) -> bool:
        """
        Check if CSV already exists in output container
        Returns True if already processed
        """
        try:
            output_container = self.blob_service_client.get_container_client(
                config.BLOB_CONTAINER_OUTPUT
            )

            csv_path = f"ac_{ac_no}/booth_{booth_no}/voters.csv"
            blob_client = output_container.get_blob_client(csv_path)

            # Check if blob exists
            return blob_client.exists()

        except Exception as e:
            logger.debug(f"Booth {booth_no} not processed yet: {e}")
            return False

    def _send_single_message(self, blob_info: Dict) -> tuple:
        """Send a single message to queue (helper for parallel execution)"""
        ac_no = blob_info["ac_no"]
        booth_no = blob_info["booth_no"]

        # Create message
        message = {
            "ac_no": str(ac_no),
            "booth_no": booth_no,
            "blob_path": blob_info["blob_path"],
            "container": blob_info["container"],
            "blob_size": blob_info["blob_size"]
        }

        try:
            message_content = json.dumps(message, ensure_ascii=False)
            self.queue_client.send_message(
                message_content,
                time_to_live=config.QUEUE_MESSAGE_TTL
            )
            return ("enqueued", booth_no)
        except Exception as e:
            logger.error(f"Error enqueuing message for booth {booth_no}: {e}")
            return ("error", booth_no)

    def enqueue_jobs(self, pdf_blobs: List[Dict], skip_processed: bool = True):
        """
        Enqueue PDF processing jobs to Azure Queue with BULK PARALLEL operations
        """
        enqueued_count = 0
        skipped_count = 0
        error_count = 0

        # Filter out already processed (parallel check)
        to_enqueue = []

        logger.info(f"Checking {len(pdf_blobs)} PDFs for already processed...")
        with tqdm(total=len(pdf_blobs), desc="Filtering jobs", unit="job") as pbar:
            if skip_processed:
                # Parallel check for processed files
                with ThreadPoolExecutor(max_workers=16) as executor:
                    future_to_blob = {
                        executor.submit(self.check_if_processed, blob["ac_no"], blob["booth_no"]): blob
                        for blob in pdf_blobs
                    }

                    for future in as_completed(future_to_blob):
                        blob = future_to_blob[future]
                        try:
                            is_processed = future.result()
                            if not is_processed:
                                to_enqueue.append(blob)
                            else:
                                skipped_count += 1
                            pbar.update(1)
                        except Exception as e:
                            logger.error(f"Error checking if processed: {e}")
                            to_enqueue.append(blob)  # Enqueue on error
                            pbar.update(1)
            else:
                to_enqueue = pdf_blobs
                pbar.update(len(pdf_blobs))

        logger.info(f"Filtered: {len(to_enqueue)} to enqueue, {skipped_count} already processed")

        # Bulk parallel enqueue
        if to_enqueue:
            logger.info(f"Enqueuing {len(to_enqueue)} jobs in parallel...")
            with tqdm(total=len(to_enqueue), desc="Enqueuing jobs", unit="job") as pbar:
                with ThreadPoolExecutor(max_workers=32) as executor:
                    futures = [
                        executor.submit(self._send_single_message, blob)
                        for blob in to_enqueue
                    ]

                    for future in as_completed(futures):
                        try:
                            status, _ = future.result()
                            if status == "enqueued":
                                enqueued_count += 1
                            else:
                                error_count += 1
                            pbar.set_postfix({"Enqueued": enqueued_count, "Errors": error_count})
                            pbar.update(1)
                        except Exception as e:
                            logger.error(f"Error in bulk enqueue: {e}")
                            error_count += 1
                            pbar.update(1)

        logger.info(f"Enqueued {enqueued_count} jobs, skipped {skipped_count} already processed, {error_count} errors")

    def get_queue_length(self) -> int:
        """Get approximate number of messages in queue"""
        try:
            properties = self.queue_client.get_queue_properties()
            return properties.approximate_message_count
        except Exception as e:
            logger.error(f"Error getting queue length: {e}")
            return 0

    def clear_queue(self):
        """Clear all messages from queue (use with caution!)"""
        try:
            self.queue_client.clear_messages()
            logger.info("Queue cleared")
        except Exception as e:
            logger.error(f"Error clearing queue: {e}")


def main():
    """Main entry point for queue producer"""
    import argparse

    parser = argparse.ArgumentParser(description="Enqueue PDF processing jobs")
    parser.add_argument(
        "--ac-start",
        type=int,
        default=1,
        help="Starting AC number (default: 1)"
    )
    parser.add_argument(
        "--ac-end",
        type=int,
        default=234,
        help="Ending AC number (default: 2)"
    )
    parser.add_argument(
        "--skip-processed",
        action="store_true",
        default=True,
        help="Skip already processed files (default: True)"
    )
    parser.add_argument(
        "--no-skip-processed",
        action="store_false",
        dest="skip_processed",
        help="Process all files even if already processed"
    )
    parser.add_argument(
        "--clear-queue",
        action="store_true",
        help="Clear queue before enqueuing (use with caution!)"
    )

    args = parser.parse_args()

    # Initialize producer
    producer = QueueProducer(config.CONNECTION_STRING)

    # Clear queue if requested
    if args.clear_queue:
        logger.warning("Clearing queue...")
        producer.clear_queue()

    # Scan blob container
    logger.info(f"Scanning AC {args.ac_start} to {args.ac_end}")
    pdf_blobs = producer.scan_blob_container(
        config.BLOB_CONTAINER_INPUT,
        ac_range=(args.ac_start, args.ac_end)
    )

    if not pdf_blobs:
        logger.warning("No PDF files found")
        return

    # Enqueue jobs
    producer.enqueue_jobs(pdf_blobs, skip_processed=args.skip_processed)

    # Show queue status
    queue_length = producer.get_queue_length()
    logger.info(f"Queue length: {queue_length} messages")

    logger.info("Queue producer completed successfully")


if __name__ == "__main__":
    main()

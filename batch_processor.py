"""
Batch Processor for Large-Scale OCR Processing (60-70 Million Records)
Supports checkpointing, parallel batches, and progress tracking
"""
import os
import sys
import json
import argparse
import logging
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
from shared import config
from shared.azure_utils import AzureConnectionPool

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class BatchProcessor:
    """Process large datasets in manageable batches with checkpointing"""

    def __init__(self, batch_size=1000, checkpoint_dir="checkpoints"):
        self.batch_size = batch_size
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(exist_ok=True)

        # Initialize Azure
        self.pool = AzureConnectionPool()
        self.pool.initialize(config.CONNECTION_STRING)

    def create_batch_plan(self, ac_start, ac_end, batches_count):
        """Create batch processing plan"""
        total_acs = ac_end - ac_start + 1
        batch_size = total_acs // batches_count

        batches = []
        for i in range(batches_count):
            batch_start = ac_start + (i * batch_size)
            batch_end = batch_start + batch_size - 1 if i < batches_count - 1 else ac_end

            batches.append({
                "batch_id": i + 1,
                "ac_start": batch_start,
                "ac_end": batch_end,
                "status": "pending",
                "started_at": None,
                "completed_at": None,
                "records_processed": 0,
                "records_failed": 0
            })

        return batches

    def save_checkpoint(self, batches, checkpoint_name="progress.json"):
        """Save processing progress"""
        checkpoint_file = self.checkpoint_dir / checkpoint_name

        checkpoint = {
            "created_at": datetime.now().isoformat(),
            "total_batches": len(batches),
            "completed_batches": sum(1 for b in batches if b["status"] == "completed"),
            "batches": batches
        }

        with open(checkpoint_file, 'w') as f:
            json.dump(checkpoint, f, indent=2)

        logger.info(f"Checkpoint saved: {checkpoint_file}")
        return checkpoint_file

    def load_checkpoint(self, checkpoint_name="progress.json"):
        """Load previous processing progress"""
        checkpoint_file = self.checkpoint_dir / checkpoint_name

        if not checkpoint_file.exists():
            return None

        with open(checkpoint_file, 'r') as f:
            checkpoint = json.load(f)

        logger.info(f"Checkpoint loaded: {checkpoint['completed_batches']}/{checkpoint['total_batches']} batches completed")
        return checkpoint["batches"]

    def get_queue_depth(self, queue_name):
        """Get current queue depth"""
        try:
            queue = self.pool.get_queue_service_client().get_queue_client(queue_name)
            props = queue.get_queue_properties()
            return props.approximate_message_count
        except Exception as e:
            logger.error(f"Error getting queue depth: {e}")
            return 0

    def wait_for_queue_drain(self, queue_name, threshold=1000, check_interval=60):
        """Wait for queue to drain below threshold"""
        import time

        while True:
            depth = self.get_queue_depth(queue_name)
            logger.info(f"Queue depth: {depth} messages")

            if depth < threshold:
                logger.info(f"Queue drained below threshold ({threshold})")
                break

            logger.info(f"Waiting for queue to drain... (checking every {check_interval}s)")
            time.sleep(check_interval)

    def process_batch(self, batch):
        """Process a single batch"""
        import subprocess

        logger.info(f"Starting batch {batch['batch_id']}: AC {batch['ac_start']}-{batch['ac_end']}")

        batch["status"] = "processing"
        batch["started_at"] = datetime.now().isoformat()

        # Run queue producer for this batch
        cmd = [
            "python", "queue-producer/producer.py",
            "--ac-start", str(batch["ac_start"]),
            "--ac-end", str(batch["ac_end"])
        ]

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            logger.info(f"Batch {batch['batch_id']} enqueued successfully")

            batch["status"] = "completed"
            batch["completed_at"] = datetime.now().isoformat()
            return True

        except subprocess.CalledProcessError as e:
            logger.error(f"Batch {batch['batch_id']} failed: {e.stderr}")
            batch["status"] = "failed"
            batch["error"] = str(e)
            return False

    def run_sequential(self, batches, checkpoint_name="progress.json", drain_threshold=5000):
        """Run batches sequentially with queue draining"""
        completed = 0

        for batch in batches:
            if batch["status"] == "completed":
                logger.info(f"Skipping batch {batch['batch_id']} (already completed)")
                completed += 1
                continue

            # Process batch
            success = self.process_batch(batch)

            if success:
                completed += 1
                logger.info(f"Progress: {completed}/{len(batches)} batches completed")

            # Save checkpoint after each batch
            self.save_checkpoint(batches, checkpoint_name)

            # Wait for queue to drain before next batch
            if completed < len(batches):  # Don't wait after last batch
                logger.info(f"Waiting for workers to process batch {batch['batch_id']}...")
                self.wait_for_queue_drain(config.QUEUE_NAME_PDF, threshold=drain_threshold)

        logger.info(f"All batches completed: {completed}/{len(batches)}")
        return completed == len(batches)


def main():
    parser = argparse.ArgumentParser(description="Batch processor for large-scale OCR")
    parser.add_argument("--ac-start", type=int, required=True, help="Starting AC number")
    parser.add_argument("--ac-end", type=int, required=True, help="Ending AC number")
    parser.add_argument("--batches", type=int, default=10, help="Number of batches to split into")
    parser.add_argument("--checkpoint", type=str, default="progress.json", help="Checkpoint file name")
    parser.add_argument("--resume", action="store_true", help="Resume from checkpoint")
    parser.add_argument("--drain-threshold", type=int, default=5000, help="Queue drain threshold")

    args = parser.parse_args()

    processor = BatchProcessor()

    # Load or create batch plan
    if args.resume:
        batches = processor.load_checkpoint(args.checkpoint)
        if batches is None:
            logger.error("No checkpoint found to resume from")
            return
    else:
        logger.info(f"Creating batch plan: AC {args.ac_start}-{args.ac_end} in {args.batches} batches")
        batches = processor.create_batch_plan(args.ac_start, args.ac_end, args.batches)
        processor.save_checkpoint(batches, args.checkpoint)

    # Run batches
    logger.info(f"Starting batch processing: {len(batches)} batches")
    success = processor.run_sequential(batches, args.checkpoint, args.drain_threshold)

    if success:
        logger.info("✓ All batches completed successfully!")
    else:
        logger.error("✗ Some batches failed. Check checkpoint for details.")


if __name__ == "__main__":
    main()

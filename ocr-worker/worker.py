"""
OCR Worker for Voter ID Cards - Printed Text Recognition
Uses PaddleOCR (English + Tamil) for high-accuracy voter tile OCR

Refactored with clean class-based architecture for better maintainability.
"""

import os
import sys

# Add parent directory to path to import shared module
parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

import json
import time
import cv2
import numpy as np
from datetime import datetime
from typing import List, Dict, Tuple, Optional
from dataclasses import dataclass

from azure.storage.queue import QueueServiceClient, QueueMessage
from azure.storage.blob import BlobServiceClient


# ================== GPU MEMORY CONFIGURATION (A100 OPTIMIZED) ==================
def configure_gpu_memory():
    """Configure GPU memory limits optimized for A100 80GB."""
    import os
    
    # Get memory fraction from environment (default 10% = 8GB per worker on A100)
    memory_fraction = os.environ.get('CUDA_MEMORY_FRACTION', '0.10')
    
    # PaddlePaddle GPU memory configuration
    os.environ['FLAGS_fraction_of_gpu_memory_to_use'] = memory_fraction
    os.environ['FLAGS_allocator_strategy'] = 'auto_growth'
    os.environ['FLAGS_eager_delete_tensor_gb'] = '0.0'
    
    # A100 specific optimizations
    os.environ['FLAGS_cudnn_deterministic'] = 'false'  # Faster non-deterministic
    os.environ['FLAGS_conv_workspace_size_limit'] = '4096'  # 4GB workspace
    
    # Calculate expected memory
    try:
        import subprocess
        result = subprocess.run(
            ['nvidia-smi', '--query-gpu=memory.total', '--format=csv,noheader,nounits'],
            capture_output=True, text=True
        )
        if result.returncode == 0:
            total_mb = int(result.stdout.strip())
            allocated_mb = int(total_mb * float(memory_fraction))
            print(f"🚀 GPU Memory configured: {float(memory_fraction)*100:.0f}% = ~{allocated_mb/1024:.1f}GB per worker")
    except:
        print(f"GPU Memory configured: {float(memory_fraction)*100:.1f}% per worker")

# Configure GPU BEFORE any paddle imports
configure_gpu_memory()

# Now import PaddleOCR (after GPU config)
from paddleocr import PaddleOCR
from tqdm import tqdm
from shared import config
from shared import helpers


# ================== ENVIRONMENT SETUP ==================
def setup_environment() -> None:
    """Configure environment variables for optimal GPU/CPU performance."""
    os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        os.environ["PATH"] = (
            os.path.join(conda_prefix, "Library", "bin")
            + ";"
            + os.environ.get("PATH", "")
        )

    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("MKL_NUM_THREADS", "4")


setup_environment()


# ================== DATA MODELS ==================
@dataclass
class JobData:
    """Represents a single OCR job from the queue."""
    ac_no: str
    booth_no: str
    page_no: int
    tiles_prefix: str
    tile_count: int

    @classmethod
    def from_message(cls, msg: QueueMessage) -> 'JobData':
        """Parse job data from queue message."""
        data = json.loads(msg.content)
        return cls(
            ac_no=data['ac_no'],
            booth_no=data['booth_no'],
            page_no=data['page_no'],
            tiles_prefix=data['tiles_prefix'],
            tile_count=data['tile_count']
        )


@dataclass
class OCRLine:
    """Represents a single detected text line from OCR."""
    text: str
    confidence: float
    bbox: List[List[int]]


@dataclass
class TileResult:
    """Represents OCR results for a single tile."""
    tile_path: str
    text: str
    lines: List[Dict]
    line_count: int
    processing_time: float
    error: Optional[str] = None
    retry_count: int = 0


@dataclass
class PerformanceMetrics:
    """Performance metrics for OCR job."""
    load_time: float
    ocr_time: float
    save_time: float
    total_time: float
    tiles_count: int

    @property
    def avg_time_per_tile(self) -> float:
        """Calculate average processing time per tile."""
        return self.ocr_time / self.tiles_count if self.tiles_count > 0 else 0.0


# ================== GPU VERIFICATION ==================
class GPUVerifier:
    """Handles GPU availability detection and verification."""

    @staticmethod
    def verify_gpu_availability() -> bool:
        """
        Verify if GPU is available and properly configured.

        Returns:
            bool: True if GPU is available and should be used, False otherwise.
        """
        try:
            import paddle
            print(f"PaddlePaddle version: {paddle.__version__}")

            if not paddle.is_compiled_with_cuda():
                print("⚠ PaddlePaddle not compiled with CUDA, using CPU")
                return False

            print("✓ PaddlePaddle compiled with CUDA")
            gpu_count = paddle.device.cuda.device_count()
            print(f"✓ Available GPUs: {gpu_count}")

            if gpu_count == 0:
                print("⚠ No GPU detected, falling back to CPU")
                return False

            GPUVerifier._display_gpu_info(gpu_count)
            return True

        except Exception as e:
            print(f"⚠ GPU verification failed: {e}")
            print("  Falling back to CPU")
            return False

    @staticmethod
    def _display_gpu_info(gpu_count: int) -> None:
        """Display detailed information about available GPUs."""
        import paddle
        for i in range(gpu_count):
            gpu_name = paddle.device.cuda.get_device_name(i)
            gpu_capability = paddle.device.cuda.get_device_capability(i)
            print(f"  GPU {i}: {gpu_name} (Compute Capability: {gpu_capability})")


# ================== OCR ENGINE ==================
class OCREngine:
    """Manages PaddleOCR model initialization and inference - A100 Optimized."""

    def __init__(self, use_gpu: bool = True):
        self.use_gpu = use_gpu
        self.ocr = self._initialize_model()

    def _initialize_model(self) -> PaddleOCR:
        """Initialize PaddleOCR model with A100-optimized parameters."""
        print(f"\nLoading PaddleOCR model on {'GPU' if self.use_gpu else 'CPU'}...")

        # Get batch sizes from environment (allows tuning without rebuild)
        rec_batch_num = int(os.environ.get('OCR_REC_BATCH_NUM', '32'))
        det_batch_num = int(os.environ.get('OCR_DET_BATCH_NUM', '16'))

        ocr = PaddleOCR(
            lang="en",
            use_gpu=self.use_gpu,
            use_angle_cls=False,
            # Detection settings
            det_db_box_thresh=0.3,
            det_limit_side_len=1920,
            det_db_unclip_ratio=1.6,
            # Batch processing (A100 optimized)
            rec_batch_num=rec_batch_num,
            det_batch_num=det_batch_num,
            # Performance
            use_tensorrt=False,
            enable_mkldnn=False,
            show_log=False,
        )

        print(f"✓ PaddleOCR loaded on {'GPU' if self.use_gpu else 'CPU'}")
        print(f"✓ Batch sizes: rec={rec_batch_num}, det_limit={1920}")

        return ocr

    # ADD THIS METHOD - IT WAS MISSING!
    def process_image(self, image: np.ndarray) -> Tuple[str, List[Dict], float]:
        """
        Perform OCR on a single image.

        Args:
            image: OpenCV image (BGR format).

        Returns:
            Tuple of (full_text, detected_lines, processing_time).
        """
        start_time = time.time()

        result = self.ocr.ocr(image, cls=False)

        detected_lines = []
        full_text_lines = []

        if result and result[0]:
            for line in result[0]:
                bbox, (text, confidence) = line

                detected_lines.append({
                    "text": text,
                    "confidence": float(confidence),
                    "bbox": [[int(x), int(y)] for x, y in bbox],
                })

                full_text_lines.append(text)

        processing_time = time.time() - start_time
        full_text = " ".join(full_text_lines)

        return full_text, detected_lines, processing_time
    

# ================== AZURE STORAGE HANDLER ==================
class AzureStorageHandler:
    """Handles all Azure Storage operations (Blob and Queue)."""

    def __init__(self):
        """Initialize Azure Storage clients."""
        self.queue_service = QueueServiceClient.from_connection_string(
            config.CONNECTION_STRING
        )
        self.blob_service = BlobServiceClient.from_connection_string(
            config.CONNECTION_STRING
        )

        self.input_queue = self.queue_service.get_queue_client(config.QUEUE_NAME_OCR)
        self.output_queue = self.queue_service.get_queue_client(config.QUEUE_NAME_RESULTS)

        self.input_container = self.blob_service.get_container_client(
            config.BLOB_CONTAINER_TEMP
        )
        self.output_container = self.blob_service.get_container_client(
            config.BLOB_CONTAINER_OUTPUT
        )

    def receive_messages(self, max_messages: int = 1) -> List[QueueMessage]:
        """
        Receive messages from input queue.

        Args:
            max_messages: Maximum number of messages to receive.

        Returns:
            List of queue messages.
        """
        messages = self.input_queue.receive_messages(
            messages_per_page=max_messages,
            visibility_timeout=config.QUEUE_VISIBILITY_TIMEOUT,
        )
        return list(messages)

    def delete_message(self, msg: QueueMessage) -> None:
        """Delete processed message from queue."""
        self.input_queue.delete_message(msg)

    def load_tile_image(self, tile_path: str) -> Optional[np.ndarray]:
        """
        Load a single tile image from blob storage.

        Args:
            tile_path: Blob path to the tile image.

        Returns:
            OpenCV image (BGR) or None if loading fails.
        """
        try:
            blob = self.input_container.get_blob_client(tile_path)
            raw = blob.download_blob().readall()

            img = cv2.imdecode(
                np.frombuffer(raw, np.uint8),
                cv2.IMREAD_COLOR,
            )

            if img is None:
                print(f"⚠ Failed to decode {tile_path}")

            return img

        except Exception as e:
            print(f"✗ Error loading {tile_path}: {e}")
            return None

    def save_blob(self, blob_path: str, data: Dict) -> None:
        """
        Save a single JSON blob to storage.

        Args:
            blob_path: Blob path for the JSON file.
            data: Data dictionary to save as JSON.
        """
        self.output_container.upload_blob(
            blob_path,
            json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"),
            overwrite=True,
        )

    def save_results(
        self,
        result_path: str,
        result_data: Dict,
        completion_message: Dict
    ) -> None:
        """
        Save OCR results to blob storage and send completion message.

        Args:
            result_path: Blob path for the result JSON.
            result_data: Complete OCR result data.
            completion_message: Message to send to output queue.
        """
        self.save_blob(result_path, result_data)
        self.output_queue.send_message(json.dumps(completion_message))


# ================== TILE LOADER ==================
class TileLoader:
    """Handles loading tile images from blob storage."""

    def __init__(self, storage_handler: AzureStorageHandler):
        """
        Initialize tile loader.

        Args:
            storage_handler: Azure storage handler instance.
        """
        self.storage = storage_handler

    def load_tiles(
        self,
        tiles_prefix: str,
        tile_count: int
    ) -> Tuple[List[np.ndarray], List[str], float]:
        """
        Load all tiles for a job from blob storage.

        Args:
            tiles_prefix: Blob prefix for tiles (e.g., 'ac_1/booth_1/page_0/').
            tile_count: Number of tiles to load.

        Returns:
            Tuple of (images_list, tile_paths_list, load_time).
        """
        start_time = time.time()
        images = []
        tile_paths = []

        print(f"→ Loading {tile_count} tiles from blob storage...")

        with tqdm(total=tile_count, desc="Loading tiles", unit="tile") as pbar:
            for tile_idx in range(tile_count):
                tile_path = f"{tiles_prefix}tile_{tile_idx:03d}.jpg"

                img = self.storage.load_tile_image(tile_path)

                if img is not None:
                    images.append(img)
                    tile_paths.append(tile_path)

                pbar.update(1)

        load_time = time.time() - start_time

        if images:
            avg_load_time = load_time / len(images)
            print(f"✓ Loaded {len(images)} tiles in {load_time:.2f}s ({avg_load_time:.3f}s per tile)")

        return images, tile_paths, load_time


# ================== OCR PROCESSOR ==================
class OCRProcessor:
    """Processes tiles through OCR engine."""

    def __init__(self, ocr_engine: OCREngine):
        """
        Initialize OCR processor.

        Args:
            ocr_engine: Initialized OCR engine instance.
        """
        self.engine = ocr_engine

    def process_tiles(
        self,
        images: List[np.ndarray],
        tile_paths: List[str],
        max_retries: int = None
    ) -> Tuple[List[TileResult], float, int]:
        """
        Process multiple tiles through OCR with retry logic for incomplete data.

        Args:
            images: List of OpenCV images.
            tile_paths: List of corresponding tile paths.
            max_retries: Maximum retry attempts for tiles with missing fields.
                        Defaults to config.OCR_RETRY_MAX_ATTEMPTS.

        Returns:
            Tuple of (tile_results, total_ocr_time, retry_count).
        """
        if max_retries is None:
            max_retries = config.OCR_RETRY_MAX_ATTEMPTS

        start_time = time.time()
        results = []
        total_retries = 0

        print(f"→ Processing {len(images)} tiles with PaddleOCR...")

        with tqdm(total=len(images), desc="OCR Processing", unit="tile") as pbar:
            for img, tile_path in zip(images, tile_paths):
                result, retries = self._process_single_tile_with_retry(
                    img, tile_path, max_retries
                )
                results.append(result)
                total_retries += retries

                retry_info = f", retries: {retries}" if retries > 0 else ""
                pbar.set_postfix({
                    "last_tile": f"{result.processing_time:.2f}s{retry_info}"
                })
                pbar.update(1)

        ocr_time = time.time() - start_time
        avg_time = ocr_time / len(images) if images else 0.0

        retry_msg = f" ({total_retries} retries)" if total_retries > 0 else ""
        print(f"✓ OCR completed in {ocr_time:.2f}s ({avg_time:.3f}s per tile){retry_msg}")

        return results, ocr_time, total_retries

    def _process_single_tile_with_retry(
        self,
        image: np.ndarray,
        tile_path: str,
        max_retries: int
    ) -> Tuple[TileResult, int]:
        """
        Process a single tile with retry logic for incomplete extracted data.

        Args:
            image: OpenCV image.
            tile_path: Tile blob path.
            max_retries: Maximum retry attempts.

        Returns:
            Tuple of (TileResult, number_of_retries).
        """
        retry_count = 0

        for attempt in range(max_retries + 1):
            result = self._process_single_tile(image, tile_path)

            # If OCR failed with error, don't retry
            if result.error:
                return result, retry_count

            # Extract voter data to check completeness
            tile_dict = {
                "tile_path": result.tile_path,
                "lines": result.lines
            }
            voter = CleanedJsonBuilder.extract_voter_from_tile(tile_dict)

            # Check if all required fields are present
            is_valid = CleanedJsonBuilder.validate_voter_data(voter)

            if is_valid:
                # Success - all fields extracted
                result.retry_count = retry_count
                return result, retry_count
            else:
                # Missing fields - retry if attempts remain
                if attempt < max_retries:
                    retry_count += 1
                    missing = CleanedJsonBuilder.get_missing_fields(voter)
                    print(f"  ⚠ {tile_path}: Missing {missing}, retry {retry_count}/{max_retries}")
                else:
                    # Max retries reached
                    missing = CleanedJsonBuilder.get_missing_fields(voter)
                    print(f"  ✗ {tile_path}: Failed after {max_retries} retries, missing: {missing}")
                    result.retry_count = retry_count
                    return result, retry_count

        result.retry_count = retry_count
        return result, retry_count

    def _process_single_tile(
        self,
        image: np.ndarray,
        tile_path: str
    ) -> TileResult:
        """
        Process a single tile through OCR.

        Args:
            image: OpenCV image.
            tile_path: Tile blob path.

        Returns:
            TileResult object.
        """
        try:
            full_text, detected_lines, processing_time = self.engine.process_image(image)

            return TileResult(
                tile_path=tile_path,
                text=full_text,
                lines=detected_lines,
                line_count=len(detected_lines),
                processing_time=round(processing_time, 3),
            )

        except Exception as e:
            print(f"✗ OCR failed on {tile_path}: {e}")
            return TileResult(
                tile_path=tile_path,
                text="",
                lines=[],
                line_count=0,
                processing_time=0.0,
                error=str(e),
            )


# ================== RESULT BUILDER ==================
class ResultBuilder:
    """Builds final result structure for output."""

    @staticmethod
    def build_result(
        job_data: JobData,
        tile_results: List[TileResult],
        metrics: PerformanceMetrics
    ) -> Dict:
        """
        Build complete result structure.

        Args:
            job_data: Original job data.
            tile_results: OCR results for all tiles.
            metrics: Performance metrics.

        Returns:
            Complete result dictionary.
        """
        return {
            "ac_no": job_data.ac_no,
            "booth_no": job_data.booth_no,
            "page_no": job_data.page_no,
            "tiles_prefix": job_data.tiles_prefix,
            "total_tiles": len(tile_results),
            "ocr_engine": "PaddleOCR",
            "language": "en+ta",
            "ocr_results": [
                {
                    "tile_path": r.tile_path,
                    "text": r.text,
                    "lines": r.lines,
                    "line_count": r.line_count,
                    "processing_time": r.processing_time,
                    **({"error": r.error} if r.error else {})
                }
                for r in tile_results
            ],
            "processed_at": datetime.utcnow().isoformat(),
            "performance": {
                "load_time": round(metrics.load_time, 3),
                "ocr_time": round(metrics.ocr_time, 3),
                "total_time": round(metrics.total_time, 3),
                "tiles_count": metrics.tiles_count,
                "avg_time_per_tile": round(metrics.avg_time_per_tile, 3),
            }
        }

    @staticmethod
    def build_completion_message(
        job_data: JobData,
        tile_count: int,
        result_path: str,
        processing_time: float
    ) -> Dict:
        """
        Build queue completion message.

        Args:
            job_data: Original job data.
            tile_count: Number of tiles processed.
            result_path: Blob path to result JSON.
            processing_time: Total processing time.

        Returns:
            Completion message dictionary.
        """
        return {
            "ac_no": job_data.ac_no,
            "booth_no": job_data.booth_no,
            "page_no": job_data.page_no,
            "status": "done",
            "tiles_processed": tile_count,
            "result_path": result_path,
            "processing_time": round(processing_time, 3),
        }

    @staticmethod
    def get_result_path(job_data: JobData) -> str:
        """
        Generate blob path for result JSON.

        Args:
            job_data: Job data.

        Returns:
            Result blob path.
        """
        return (
            f"results/ac_{job_data.ac_no}/"
            f"booth_{job_data.booth_no}/"
            f"raw/"
            f"page_{job_data.page_no}.json"
        )
    @staticmethod
    def get_final_result_path(job_data: JobData) -> str:
        """
        Generate blob path for cleaned/final result JSON.

        Args:
            job_data: Job data.

        Returns:
            Final result blob path.
        """
        return (
            f"results/ac_{job_data.ac_no}/"
            f"booth_{job_data.booth_no}/"
            f"page_{job_data.page_no}.json"
        )


# ================== CLEANED JSON BUILDER ==================
class CleanedJsonBuilder:
    """
    Extracts structured voter data from OCR results.
    Uses helper functions to parse voter information from text.
    """

    @staticmethod
    def extract_voter_from_tile(tile_result: Dict) -> Dict:
        """
        Extract structured voter data from a single tile's OCR results.

        Args:
            tile_result: OCR result dictionary containing lines.

        Returns:
            Dictionary with extracted voter fields.
        """
        lines = tile_result.get("lines", [])

        serial_no = helpers.extract_serial(lines)
        epic_id = helpers.extract_epic(lines)
        name = helpers.extract_name(lines)
        relation = helpers.extract_relation(lines)
        age = helpers.extract_age(lines)
        gender = helpers.extract_gender(lines)

        return {
            "serial_no": serial_no,
            "epic_id": epic_id,
            "name": name,
            "relation_type": relation["type"],
            "relation_name": relation["name"],
            "age": age,
            "gender": gender,
            "tile_path": tile_result["tile_path"]
        }

    @staticmethod
    def validate_voter_data(voter: Dict, required_fields: List[str] = None) -> bool:
        """
        Validate that all required fields in voter data are not None.

        Args:
            voter: Voter data dictionary.
            required_fields: List of field names that must not be None.
                           Defaults to config.OCR_RETRY_REQUIRED_FIELDS.

        Returns:
            True if all required fields are present and not None, False otherwise.
        """
        if required_fields is None:
            required_fields = config.OCR_RETRY_REQUIRED_FIELDS

        for field in required_fields:
            if voter.get(field) is None:
                return False

        return True

    @staticmethod
    def get_missing_fields(voter: Dict, required_fields: List[str] = None) -> List[str]:
        """
        Get list of missing (None) fields in voter data.

        Args:
            voter: Voter data dictionary.
            required_fields: List of field names to check.

        Returns:
            List of field names that are None.
        """
        if required_fields is None:
            required_fields = config.OCR_RETRY_REQUIRED_FIELDS

        missing = []
        for field in required_fields:
            if voter.get(field) is None:
                missing.append(field)

        return missing

    @staticmethod
    def process_page(ocr_data: Dict) -> List[Dict]:
        """
        Process all tiles in a page to extract voter data.

        Args:
            ocr_data: Complete OCR result data with ocr_results list.

        Returns:
            List of voter dictionaries.
        """
        voters = []

        for tile in ocr_data.get("ocr_results", []):
            voter = CleanedJsonBuilder.extract_voter_from_tile(tile)
            voters.append(voter)

        return voters

    @staticmethod
    def build_cleaned_result(
        job_data: JobData,
        ocr_data: Dict
    ) -> Dict:
        """
        Build final cleaned result structure with extracted voter data.

        Args:
            job_data: Original job data.
            ocr_data: Raw OCR results.

        Returns:
            Cleaned result dictionary with structured voter data.
        """
        voters = CleanedJsonBuilder.process_page(ocr_data)

        return {
            "ac_no": job_data.ac_no,
            "booth_no": job_data.booth_no,
            "page_no": job_data.page_no,
            "total_voters": len(voters),
            "voters": voters,
            "processed_at": datetime.utcnow().isoformat(),
        }


# ================== MAIN OCR WORKER ==================
class OCRWorker:
    """Main OCR worker orchestrating the entire processing pipeline."""

    def __init__(self):
        """Initialize OCR worker with all required components."""
        print("Starting OCR Worker (PaddleOCR GPU | English)")

        self.storage = AzureStorageHandler()

        use_gpu = GPUVerifier.verify_gpu_availability()
        self.ocr_engine = OCREngine(use_gpu=use_gpu)

        self.tile_loader = TileLoader(self.storage)
        self.ocr_processor = OCRProcessor(self.ocr_engine)

    def process_job(self, msg: QueueMessage) -> bool:
        """
        Process a single OCR job.

        Args:
            msg: Queue message containing job data.

        Returns:
            True if processing succeeded, False otherwise.
        """
        job_start_time = time.time()

        try:
            job_data = JobData.from_message(msg)
        except Exception as e:
            print(f"✗ Invalid message JSON: {e}")
            return False

        self._print_job_header(job_data, msg)

        images, tile_paths, load_time = self.tile_loader.load_tiles(
            job_data.tiles_prefix,
            job_data.tile_count
        )

        if not images:
            print("✗ No valid tiles found, skipping message")
            return False

        tile_results, ocr_time, retry_count = self.ocr_processor.process_tiles(
            images, tile_paths
        )

        save_start_time = time.time()
        total_time = time.time() - job_start_time

        metrics = PerformanceMetrics(
            load_time=load_time,
            ocr_time=ocr_time,
            save_time=0.0,
            total_time=total_time,
            tiles_count=len(tile_results)
        )

        voter_count = self._save_and_report_results(job_data, tile_results, metrics)

        save_time = time.time() - save_start_time
        metrics.save_time = save_time

        self._print_job_summary(metrics, voter_count, retry_count)

        return True

    def _print_job_header(self, job_data: JobData, msg: QueueMessage) -> None:
        """Print job processing header."""
        print(f"\n{'='*60}")
        print(f"Raw message content: {msg.content}")
        print(f"Message ID: {msg.id}")
        print(f"{'='*60}")
        print(
            f"Processing: AC {job_data.ac_no}, "
            f"Booth {job_data.booth_no}, "
            f"Page {job_data.page_no}"
        )
        print(f"Tiles: {job_data.tile_count} from {job_data.tiles_prefix}")

    def _save_and_report_results(
        self,
        job_data: JobData,
        tile_results: List[TileResult],
        metrics: PerformanceMetrics
    ) -> int:
        """
        Save both raw OCR and cleaned results to blob storage.

        Returns:
            Number of voters extracted.
        """
        print(f"→ Saving results to blob storage...")

        # Build and save raw OCR results
        raw_result = ResultBuilder.build_result(job_data, tile_results, metrics)
        raw_result_path = ResultBuilder.get_result_path(job_data)

        # Build and save cleaned voter data
        cleaned_result = CleanedJsonBuilder.build_cleaned_result(job_data, raw_result)
        final_result_path = ResultBuilder.get_final_result_path(job_data)

        # Save both results
        self.storage.save_blob(raw_result_path, raw_result)
        print(f"  ✓ Raw OCR saved to: {raw_result_path}")

        self.storage.save_blob(final_result_path, cleaned_result)
        print(f"  ✓ Cleaned data saved to: {final_result_path}")

        # Send completion message
        completion_message = ResultBuilder.build_completion_message(
            job_data,
            len(tile_results),
            final_result_path,
            metrics.total_time
        )
        self.storage.output_queue.send_message(json.dumps(completion_message))

        print(f"✓ Results saved successfully")

        return cleaned_result["total_voters"]

    def _print_job_summary(
        self,
        metrics: PerformanceMetrics,
        voter_count: int = 0,
        retry_count: int = 0
    ) -> None:
        """Print job completion summary."""
        print(f"\n{'='*60}")
        print(f"JOB SUMMARY:")
        print(f"  Total tiles processed: {metrics.tiles_count}")
        if voter_count > 0:
            print(f"  Voters extracted: {voter_count}")
        if retry_count > 0:
            print(f"  OCR retries: {retry_count}")
        print(f"  Load time: {metrics.load_time:.2f}s")
        print(f"  OCR time: {metrics.ocr_time:.2f}s")
        print(f"  Save time: {metrics.save_time:.2f}s")
        print(f"  Total time: {metrics.total_time:.2f}s")
        print(f"  Avg per tile: {metrics.avg_time_per_tile:.3f}s")
        print(f"{'='*60}")

    def run(self) -> None:
        """Main worker loop - continuously processes jobs from queue."""
        print("\n" + "="*60)
        print("OCR Worker Ready - Waiting for jobs...")
        print("="*60 + "\n")

        while True:
            messages = self.storage.receive_messages(max_messages=1)

            if not messages:
                time.sleep(2)
                continue

            for msg in messages:
                success = self.process_job(msg)

                if success:
                    self.storage.delete_message(msg)


# ================== ENTRY POINT ==================
if __name__ == "__main__":
    worker = OCRWorker()
    worker.run()

"""
Shared configuration for all PDF processing services
"""
import os
from pathlib import Path

# Azure Storage Configuration
# ---------- Azure ----------
CONNECTION_STRING = os.getenv("AZURE_CONNECTION_STRING")

# Validate required configuration
if not CONNECTION_STRING:
    raise ValueError(
        "AZURE_CONNECTION_STRING is required!\n"
        "Set it via environment variable or create a .env file.\n"
        "Example: AZURE_CONNECTION_STRING=DefaultEndpointsProtocol=https;AccountName=...;AccountKey=..."
    )
# Azure Blob Containers
BLOB_CONTAINER_INPUT = os.getenv("BLOB_CONTAINER_INPUT","2025-english-voter-data")
BLOB_CONTAINER_OUTPUT = os.getenv("BLOB_CONTAINER_OUTPUT","voter-output-2025-kk")
BLOB_CONTAINER_TEMP = os.getenv("BLOB_CONTAINER_TEMP","voter-images-2025-kk")

if not BLOB_CONTAINER_INPUT or not BLOB_CONTAINER_OUTPUT or not BLOB_CONTAINER_TEMP:
    raise ValueError(
        "BLOB_CONTAINER_INPUT, BLOB_CONTAINER_OUTPUT, and BLOB_CONTAINER_TEMP are required!\n"
        "Set them via environment variables or create a .env file.\n"
        "Example: BLOB_CONTAINER_INPUT=pdfs\n"
    )

# Azure Queue Names
QUEUE_NAME_PDF = os.getenv("QUEUE_NAME_PDF","pdf-split-queue")
QUEUE_NAME_IMAGE = os.getenv("QUEUE_NAME_IMAGE","image-processing-queue")
QUEUE_NAME_OCR = os.getenv("QUEUE_NAME_OCR","ocr-queue")
QUEUE_NAME_RESULTS = os.getenv("QUEUE_NAME_RESULTS","csv-aggregation-queue")

# Dead Letter Queue Names
QUEUE_NAME_PDF_DLQ = os.getenv("QUEUE_NAME_PDF_DLQ","pdf-split-queue-dlq")
QUEUE_NAME_IMAGE_DLQ = os.getenv("QUEUE_NAME_IMAGE_DLQ","image-processing-queue-dlq")
QUEUE_NAME_OCR_DLQ = os.getenv("QUEUE_NAME_OCR_DLQ","ocr-queue-dlq")

if not QUEUE_NAME_PDF or not QUEUE_NAME_IMAGE or not QUEUE_NAME_OCR or not QUEUE_NAME_RESULTS:
    raise ValueError(
        "QUEUE_NAME_PDF, QUEUE_NAME_IMAGE, QUEUE_NAME_OCR, and QUEUE_NAME_RESULTS are required!\n"
        "Set them via environment variables or create a .env file.\n"
        "Example: QUEUE_NAME_PDF=pdf-split-queue\n"
    )

# Processing Configuration
PDF_DPI = int(os.getenv("PDF_DPI", "300"))
JPEG_QUALITY = int(os.getenv("JPEG_QUALITY", "95"))
IMAGE_THREAD_COUNT = int(os.getenv("IMAGE_THREAD_COUNT", "4"))

# OCR Configuration
OCR_LANGUAGES = ["english"]
OCR_DETECT = True

# Bounding Box Filters
BBOX_WIDTH_MIN = 730
BBOX_WIDTH_MAX = 790
BBOX_HEIGHT_MIN = 270

# Header Cropping
HEADER_CROP_HEIGHT = 120
HEADER_CROP_WIDTH = 2600

# Queue Configuration
QUEUE_VISIBILITY_TIMEOUT = 60  # 1 minute (optimized for high throughput)
QUEUE_MESSAGE_TTL = 604800  # 7 days
QUEUE_MAX_MESSAGES = 32  # Batch message retrieval (max allowed by Azure)
MAX_RETRY_ATTEMPTS = int(os.getenv("MAX_RETRY_ATTEMPTS", "3"))  # Max retries before DLQ

# Logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

# Poppler Path (for pdf2image)
import platform
if platform.system() == "Windows":
    POPPLER_PATH = os.getenv("POPPLER_PATH", None)
else:
    POPPLER_PATH = None  # Use system poppler-utils


# Load .env file if it exists
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        load_dotenv(env_path)
        print(f"✓ Loaded environment from {env_path}")
except ImportError:
    # python-dotenv not installed, skip
    pass



# ---------- OCR ----------
OCR_LANG = "en"      # English + Tamil
USE_GPU = True

BATCH_SIZE = int(os.getenv("BATCH_SIZE", "16"))

# OCR Retry Configuration
OCR_RETRY_MAX_ATTEMPTS = int(os.getenv("OCR_RETRY_MAX_ATTEMPTS", "3"))
OCR_RETRY_REQUIRED_FIELDS = ["serial_no", "epic_id", "name", "relation_type", "relation_name", "age", "gender"]
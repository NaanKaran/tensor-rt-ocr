import os
from pathlib import Path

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

# ---------- Azure ----------
AZURE_CONNECTION_STRING = os.getenv("AZURE_CONNECTION_STRING")

# Validate required configuration
if not AZURE_CONNECTION_STRING:
    raise ValueError(
        "AZURE_CONNECTION_STRING is required!\n"
        "Set it via environment variable or create a .env file.\n"
        "Example: AZURE_CONNECTION_STRING=DefaultEndpointsProtocol=https;AccountName=...;AccountKey=..."
    )

QUEUE_INPUT = os.getenv("QUEUE_INPUT", "ocr-input")
QUEUE_OUTPUT = os.getenv("QUEUE_OUTPUT", "ocr-output")

BLOB_INPUT_CONTAINER = os.getenv("BLOB_INPUT_CONTAINER", "ocr-input")
BLOB_OUTPUT_CONTAINER = os.getenv("BLOB_OUTPUT_CONTAINER", "ocr-output")

# ---------- OCR ----------
# ---------- OCR ----------
OCR_LANG = "en"      # English + Tamil
USE_GPU = True

BATCH_SIZE = int(os.getenv("BATCH_SIZE", "16"))
QUEUE_VISIBILITY_TIMEOUT = 300

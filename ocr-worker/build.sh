#!/bin/bash
# Build script for OCR Worker Docker image

# Build from parent directory context to access shared module
cd "$(dirname "$0")/.."

echo "Building OCR Worker Docker image..."
docker build -t ocr-worker:latest -f ocr-worker/Dockerfile .

echo ""
echo "Build complete!"
echo "To run the container:"
echo "  docker run --gpus all --env-file .env ocr-worker:latest"

#!/bin/bash
# Build all Docker images for Linux server

echo "Building PDF Processing Images..."
echo ""

echo "[1/4] Building pdf-splitter..."
docker build -t naankaran/pdf-splitter:v1 -f pdf-splitter/Dockerfile .

echo ""
echo "[2/4] Building image-worker..."
docker build -t naankaran/image-worker:v1 -f image-worker/Dockerfile .

echo ""
echo "[3/4] Building ocr-worker (GPU)..."
docker build -t naankaran/ocr-worker:v1 -f ocr-worker/Dockerfile .

echo ""
echo "[4/4] Building csv-aggregator..."
docker build -t naankaran/csv-aggregator:v1 -f csv-aggregator/Dockerfile .

echo ""
echo "============================================"
echo "Build Complete!"
echo "============================================"
echo ""
echo "Images built:"
docker images | grep "naankaran"

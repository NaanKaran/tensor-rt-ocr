#!/bin/bash
# Start NVIDIA MPS for multi-process GPU sharing

export CUDA_VISIBLE_DEVICES=0
export CUDA_MPS_PIPE_DIRECTORY=/tmp/nvidia-mps
export CUDA_MPS_LOG_DIRECTORY=/tmp/nvidia-log

mkdir -p $CUDA_MPS_PIPE_DIRECTORY
mkdir -p $CUDA_MPS_LOG_DIRECTORY

# Set compute mode to exclusive process
nvidia-smi -i 0 -c EXCLUSIVE_PROCESS

# Start MPS daemon
nvidia-cuda-mps-control -d

echo "MPS daemon started"
echo "get_server_list" | nvidia-cuda-mps-control
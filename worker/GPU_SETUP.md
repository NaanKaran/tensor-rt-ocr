# GPU Setup Guide for PaddleOCR Worker

## Prerequisites

Before installing the GPU-enabled packages, ensure you have the following installed on your system:

### 1. NVIDIA GPU Driver
- Download and install the latest NVIDIA GPU driver from [NVIDIA Driver Downloads](https://www.nvidia.com/download/index.aspx)
- Verify installation:
  ```bash
  nvidia-smi
  ```
  This should display your GPU information and driver version.

### 2. CUDA Toolkit
- **For CUDA 11.8** (Recommended for most systems):
  - Download from [CUDA 11.8 Downloads](https://developer.nvidia.com/cuda-11-8-0-download-archive)

- **For CUDA 12.0**:
  - Download from [CUDA 12.0 Downloads](https://developer.nvidia.com/cuda-12-0-0-download-archive)

- Verify CUDA installation:
  ```bash
  nvcc --version
  ```

### 3. cuDNN (CUDA Deep Neural Network library)
- Download cuDNN from [NVIDIA cuDNN](https://developer.nvidia.com/cudnn)
- Extract and copy files to your CUDA installation directory
- Recommended version: cuDNN 8.x for CUDA 11.8 or 12.0

## Installation Steps

### Step 1: Check Your CUDA Version
```bash
nvcc --version
```
or
```bash
nvidia-smi
```
Note the CUDA version displayed (e.g., 11.8 or 12.0)

### Step 2: Uninstall CPU Version (if installed)
```bash
pip uninstall paddlepaddle -y
```

### Step 3: Install GPU-Enabled Packages

#### Option A: For CUDA 11.8
```bash
pip install paddlepaddle-gpu==2.6.2.post118 -f https://www.paddlepaddle.org.cn/whl/windows/mkl/avx/stable.html
```

#### Option B: For CUDA 12.0
```bash
pip install paddlepaddle-gpu==2.6.2.post120 -f https://www.paddlepaddle.org.cn/whl/windows/mkl/avx/stable.html
```

#### Option C: Latest Version (adjust CUDA version accordingly)
```bash
# For CUDA 11.8
pip install paddlepaddle-gpu -i https://pypi.tuna.tsinghua.edu.cn/simple

# For CUDA 12.0
pip install paddlepaddle-gpu==2.6.2.post120
```

### Step 4: Install All Requirements
```bash
cd d:\KK\tensor-rt-ocr\worker
pip install -r requirements.txt
```

### Step 5: Verify GPU Installation
Run this Python script to verify:
```python
import paddle
print(f"PaddlePaddle version: {paddle.__version__}")
print(f"Compiled with CUDA: {paddle.is_compiled_with_cuda()}")

if paddle.is_compiled_with_cuda():
    gpu_count = paddle.device.cuda.device_count()
    print(f"GPU count: {gpu_count}")

    for i in range(gpu_count):
        print(f"GPU {i}: {paddle.device.cuda.get_device_name(i)}")
        print(f"  Compute Capability: {paddle.device.cuda.get_device_capability(i)}")
```

## Quick Installation (All-in-One)

For CUDA 11.8 (most common):
```bash
pip uninstall paddlepaddle paddlepaddle-gpu -y
pip install paddlepaddle-gpu==2.6.2.post118
pip install paddleocr==2.7.0.3 opencv-python==4.6.0.66 numpy==1.26.4
pip install azure-storage-blob azure-storage-queue python-dotenv tqdm
```

For CUDA 12.0:
```bash
pip uninstall paddlepaddle paddlepaddle-gpu -y
pip install paddlepaddle-gpu==2.6.2.post120
pip install paddleocr==2.7.0.3 opencv-python==4.6.0.66 numpy==1.26.4
pip install azure-storage-blob azure-storage-queue python-dotenv tqdm
```

## Testing the Worker

Run the GPU-enabled worker:
```bash
cd d:\KK\tensor-rt-ocr\worker
python worker_pytorch-gpu.py
```

You should see output like:
```
PaddlePaddle version: 2.6.2
✓ PaddlePaddle compiled with CUDA
✓ Available GPUs: 1
  GPU 0: NVIDIA GeForce RTX 3060 (Compute Capability: (8, 6))

Loading PaddleOCR model (English + Tamil) on GPU...
✓ PaddleOCR loaded on GPU
✓ English + Tamil enabled
```

## Troubleshooting

### Issue: "DLL load failed" or CUDA errors
**Solution:**
- Ensure CUDA Toolkit is properly installed
- Add CUDA bin directory to PATH: `C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v11.8\bin`
- Reinstall Visual C++ Redistributables

### Issue: GPU not detected
**Solution:**
- Run `nvidia-smi` to verify driver installation
- Check if your GPU supports the CUDA version (Compute Capability >= 3.5)
- Ensure PaddlePaddle GPU version matches your CUDA version

### Issue: Out of memory errors
**Solution:**
- Reduce `rec_batch_num` in the OCR configuration (currently set to 6)
- Process fewer tiles at once
- Monitor GPU memory usage with `nvidia-smi`

### Issue: Slow performance on GPU
**Solution:**
- Ensure you're not using integrated GPU (check with `nvidia-smi`)
- Verify CUDA is properly installed and PATH is set
- Check GPU utilization with `nvidia-smi -l 1`

## Performance Expectations

With GPU acceleration, you should see:
- **CPU Processing:** ~0.5-2s per tile (depending on CPU)
- **GPU Processing:** ~0.05-0.2s per tile (depending on GPU)

Expected speedup: **5-10x faster** with GPU

## Additional Resources

- [PaddlePaddle Installation Guide](https://www.paddlepaddle.org.cn/install/quick)
- [PaddleOCR Documentation](https://github.com/PaddlePaddle/PaddleOCR)
- [CUDA Installation Guide](https://docs.nvidia.com/cuda/cuda-installation-guide-microsoft-windows/)

FROM nvidia/cuda:11.8.0-cudnn8-devel-ubuntu20.04

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DEBIAN_FRONTEND=noninteractive
ENV KMP_DUPLICATE_LIB_OK=TRUE
ENV OMP_NUM_THREADS=4
ENV MKL_NUM_THREADS=4

ENV LD_LIBRARY_PATH=/usr/local/cuda-11.8/lib64:/usr/local/cuda/lib64:/usr/lib/x86_64-linux-gnu:$LD_LIBRARY_PATH
ENV CUDA_HOME=/usr/local/cuda-11.8
ENV PATH=/usr/local/cuda-11.8/bin:$PATH

RUN apt-get update && apt-get install -y \
    python3.9 \
    python3.9-dev \
    python3-pip \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    libgomp1 \
    libgl1-mesa-glx \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN ln -sf /usr/bin/python3.9 /usr/bin/python && \
    ln -sf /usr/bin/pip3 /usr/bin/pip

RUN python -m pip install --upgrade pip==24.0 setuptools wheel

RUN echo "/usr/local/cuda-11.8/lib64" > /etc/ld.so.conf.d/cuda.conf && \
    echo "/usr/lib/x86_64-linux-gnu" >> /etc/ld.so.conf.d/cuda.conf && \
    ldconfig

WORKDIR /app

RUN pip install --no-cache-dir \
    paddlepaddle-gpu==2.6.1 \
    -f https://www.paddlepaddle.org.cn/whl/linux/mkl/avx/stable.html

COPY ocr-worker/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shared/ /app/shared/
COPY ocr-worker/ /app/

RUN python -c "import paddle; print('Paddle:', paddle.__version__); print('CUDA:', paddle.is_compiled_with_cuda())"

CMD ["python", "worker.py"]
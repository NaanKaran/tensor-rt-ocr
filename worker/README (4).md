# 🗳️ Voter ID OCR Worker (PaddleOCR)

High-accuracy OCR worker for **Indian voter list tile images**, optimized for:
- Small printed fonts
- Fixed layouts
- English text (Tamil-ready)
- Azure Queue + Blob based pipelines

This worker is designed for **local testing on Windows (Conda)** and **production deployment on Linux/Docker**.

---

## 🚀 Features

- PaddleOCR (PP-OCR v3) for printed text
- Azure Queue based job ingestion
- Azure Blob for input/output
- Tile-based OCR processing
- Detailed performance metrics
- Safe handling of OpenMP conflicts on Windows
- `.env` based configuration
- Production-ready logging

---

## 📁 Project Structure

```
tensor-rt-ocr/
│
├── worker/
│   ├── worker_pytorch.py
│   ├── config.py
│   ├── .env
│
├── requirements.txt
└── README.md
```

---

## ⚙️ Environment Setup (Local – Windows)

### 1️⃣ Create Conda Environment
```bash
conda create -n ocr39 python=3.9 -y
conda activate ocr39
```

---

### 2️⃣ Install NumPy via Conda (CRITICAL)
```bash
conda install -y numpy=1.26.4
```

---

### 3️⃣ Install Python Dependencies
```bash
pip install -r requirements.txt --no-deps
```

> ⚠️ NumPy must stay managed by **Conda**, not pip.

---

### 4️⃣ Verify Installation
```bash
python - <<EOF
import numpy, cv2, paddle
from paddleocr import PaddleOCR

print("NumPy:", numpy.__version__)
print("OpenCV:", cv2.__version__)
print("Paddle:", paddle.__version__)

ocr = PaddleOCR(lang="en", use_gpu=False)
print("PaddleOCR OK")
EOF
```

---

## 🔐 Configuration (`.env`)

Create `worker/.env`:

```env
AZURE_CONNECTION_STRING=DefaultEndpointsProtocol=...
QUEUE_INPUT=ocr-input
QUEUE_OUTPUT=ocr-output
BLOB_INPUT_CONTAINER=ocr-input
BLOB_OUTPUT_CONTAINER=ocr-output

# Windows OpenMP fix
KMP_DUPLICATE_LIB_OK=TRUE
OMP_NUM_THREADS=4
MKL_NUM_THREADS=4
```

---

## ▶️ Running the Worker

```bash
conda activate ocr39
python worker/worker_pytorch.py
```

Expected output:
```
Starting OCR Worker (PaddleOCR GPU | English + Tamil)
✓ PaddleOCR loaded
✓ Processing tiles...
```

---

## 📥 Azure Queue Message Format

```json
{
  "ac_no": "1",
  "booth_no": "187",
  "page_no": 3,
  "tile_count": 30,
  "tiles_prefix": "ac_1/booth_187/page_3/"
}
```

---

## 📤 Output JSON Structure

```json
{
  "ac_no": "1",
  "booth_no": "187",
  "page_no": 3,
  "total_tiles": 30,
  "ocr_results": [
    {
      "tile_path": "...",
      "text": "NAME AGE GENDER ...",
      "line_count": 5,
      "processing_time": 0.42
    }
  ],
  "performance": {
    "ocr_time": 12.3,
    "avg_time_per_tile": 0.41
  }
}
```

---

## 🐳 Production Deployment (Recommended)

For production:
- Use **Docker (Linux)**
- Use `paddlepaddle-gpu`
- Remove OpenMP workaround
- Scale **1 worker per GPU**

Windows + Conda is recommended **only for local testing**.

---

## 🧠 Known Limitations

- PaddleOCR supports **one language per model**
- For English + Tamil, run **dual OCR passes**
- GPU batching is limited (PaddleOCR limitation)

---

## 🧪 Tested Versions

| Component | Version |
|--------|--------|
| Python | 3.9 |
| NumPy | 1.26.4 |
| OpenCV | 4.6.0 |
| PaddlePaddle | 2.6.2 |
| PaddleOCR | 2.7.0.3 |

---

## 📌 Next Enhancements

- Tamil OCR pass + merge
- Field extraction (Name, Age, Gender)
- Confidence-based validation
- Docker + GPU deployment
- Kubernetes scaling

---

## 👨‍💻 Maintainer

**Karunakaran R**  
OCR & Document AI Pipeline

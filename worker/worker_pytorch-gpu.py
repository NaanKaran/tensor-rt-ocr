"""
OCR Worker for Voter ID Cards - Printed Text Recognition
Uses PaddleOCR (English + Tamil) for high-accuracy voter tile OCR
"""

# ================== VERY TOP OF FILE ==================
import os

# 1️⃣ OpenMP fix (you already had this)
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

# 2️⃣ cuDNN DLL visibility fix (THIS IS THE KEY PART)
CONDA_PREFIX = os.environ.get("CONDA_PREFIX")
if CONDA_PREFIX:
    os.environ["PATH"] = (
        os.path.join(CONDA_PREFIX, "Library", "bin")
        + ";"
        + os.environ.get("PATH", "")
    )

# (Optional) limit CPU threads
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("MKL_NUM_THREADS", "4")
# ======================================================

import json
import time
import cv2
import numpy as np
from datetime import datetime
from azure.storage.queue import QueueServiceClient
from azure.storage.blob import BlobServiceClient
from paddleocr import PaddleOCR
from tqdm import tqdm

from config import *

print("Starting OCR Worker (PaddleOCR GPU | English)")

# ---------- Azure ----------
queue_service = QueueServiceClient.from_connection_string(
    AZURE_CONNECTION_STRING
)
blob_service = BlobServiceClient.from_connection_string(
    AZURE_CONNECTION_STRING
)

input_queue = queue_service.get_queue_client(QUEUE_INPUT)
output_queue = queue_service.get_queue_client(QUEUE_OUTPUT)

input_container = blob_service.get_container_client(BLOB_INPUT_CONTAINER)
output_container = blob_service.get_container_client(BLOB_OUTPUT_CONTAINER)

# ---------- GPU VERIFICATION ----------
try:
    import paddle
    print(f"PaddlePaddle version: {paddle.__version__}")

    if paddle.is_compiled_with_cuda():
        print("✓ PaddlePaddle compiled with CUDA")
        gpu_count = paddle.device.cuda.device_count()
        print(f"✓ Available GPUs: {gpu_count}")

        if gpu_count > 0:
            for i in range(gpu_count):
                gpu_name = paddle.device.cuda.get_device_name(i)
                gpu_capability = paddle.device.cuda.get_device_capability(i)
                print(f"  GPU {i}: {gpu_name} (Compute Capability: {gpu_capability})")
            use_gpu = True
        else:
            print("⚠ No GPU detected, falling back to CPU")
            use_gpu = False
    else:
        print("⚠ PaddlePaddle not compiled with CUDA, using CPU")
        use_gpu = False
except Exception as e:
    print(f"⚠ GPU verification failed: {e}")
    print("  Falling back to CPU")
    use_gpu = False

# ---------- OCR MODEL ----------
print(f"\nLoading PaddleOCR model (English ) on {'GPU' if use_gpu else 'CPU'}...")

ocr = PaddleOCR(
    lang="en",
    use_gpu=use_gpu,
    use_angle_cls=False,          # voter tiles are straight
    det_db_box_thresh=0.3,        # better small printed text
    det_limit_side_len=960,
    rec_batch_num=6,
    show_log=False,
)

print(f"✓ PaddleOCR loaded on {'GPU' if use_gpu else 'CPU'}")
print("✓ English + Tamil enabled")

# ---------- MAIN LOOP ----------
while True:
    messages = input_queue.receive_messages(
        messages_per_page=1,   # Process one page job at a time
        visibility_timeout=QUEUE_VISIBILITY_TIMEOUT,
    )

    messages = list(messages)
    if not messages:
        time.sleep(2)
        continue

    for msg in messages:
        job_start_time = time.time()

        try:
            print(f"\n{'='*60}")
            print(f"Raw message content: {msg.content}")
            print(f"Message ID: {msg.id}")
            print(f"{'='*60}")

            data = json.loads(msg.content)

        except Exception as e:
            print(f"✗ Invalid message JSON: {e}")
            input_queue.delete_message(msg)
            continue

        print(
            f"Processing: AC {data['ac_no']}, "
            f"Booth {data['booth_no']}, "
            f"Page {data['page_no']}"
        )

        print(f"Tiles: {data['tile_count']} from {data['tiles_prefix']}")

        images = []
        tile_paths = []

        # ---------- LOAD TILES ----------
        load_start_time = time.time()
        print(f"→ Loading {data['tile_count']} tiles from blob storage...")

        with tqdm(total=data["tile_count"], desc="Loading tiles", unit="tile") as pbar:
            for tile_idx in range(data["tile_count"]):
                tile_path = f"{data['tiles_prefix']}tile_{tile_idx:03d}.jpg"

                try:
                    blob = input_container.get_blob_client(tile_path)
                    raw = blob.download_blob().readall()

                    img = cv2.imdecode(
                        np.frombuffer(raw, np.uint8),
                        cv2.IMREAD_COLOR,   # IMPORTANT: color image
                    )

                    if img is not None:
                        images.append(img)
                        tile_paths.append(tile_path)
                    else:
                        print(f"⚠ Failed to decode {tile_path}")

                except Exception as e:
                    print(f"✗ Error loading {tile_path}: {e}")

                pbar.update(1)

        load_time = time.time() - load_start_time

        if not images:
            print("✗ No valid tiles found, skipping message")
            input_queue.delete_message(msg)
            continue

        print(f"✓ Loaded {len(images)} tiles in {load_time:.2f}s ({load_time/len(images):.3f}s per tile)")

        # ---------- OCR ----------
        all_results = []
        ocr_start_time = time.time()
        print(f"→ Processing {len(images)} tiles with PaddleOCR...")

        with tqdm(total=len(images), desc="OCR Processing", unit="tile") as pbar:
            for idx, (img, tile_path) in enumerate(zip(images, tile_paths)):
                tile_ocr_start = time.time()

                try:
                    result = ocr.ocr(img, cls=False)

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

                    tile_ocr_time = time.time() - tile_ocr_start

                    all_results.append({
                        "tile_path": tile_path,
                        "text": " ".join(full_text_lines),
                        "lines": detected_lines,
                        "line_count": len(detected_lines),
                        "processing_time": round(tile_ocr_time, 3),
                    })

                    pbar.set_postfix({"last_tile": f"{tile_ocr_time:.2f}s"})

                except Exception as e:
                    print(f"✗ OCR failed on {tile_path}: {e}")
                    all_results.append({
                        "tile_path": tile_path,
                        "text": "",
                        "error": str(e),
                    })

                pbar.update(1)

        ocr_time = time.time() - ocr_start_time
        print(f"✓ OCR completed in {ocr_time:.2f}s ({ocr_time/len(images):.3f}s per tile)")

        # ---------- SAVE RESULTS ----------
        save_start_time = time.time()
        print(f"→ Saving results to blob storage...")

        result = {
            "ac_no": data["ac_no"],
            "booth_no": data["booth_no"],
            "page_no": data["page_no"],
            "tiles_prefix": data["tiles_prefix"],
            "total_tiles": len(all_results),
            "ocr_engine": "PaddleOCR",
            "language": "en+ta",
            "ocr_results": all_results,
            "processed_at": datetime.utcnow().isoformat(),
            "performance": {
                "load_time": round(load_time, 3),
                "ocr_time": round(ocr_time, 3),
                "total_time": round(time.time() - job_start_time, 3),
                "tiles_count": len(all_results),
                "avg_time_per_tile": round(ocr_time / len(all_results), 3),
            }
        }

        result_path = (
            f"results/ac_{data['ac_no']}/"
            f"booth_{data['booth_no']}/"
            f"page_{data['page_no']}.json"
        )

        output_container.upload_blob(
            result_path,
            json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"),
            overwrite=True,
        )

        output_queue.send_message(
            json.dumps({
                "ac_no": data["ac_no"],
                "booth_no": data["booth_no"],
                "page_no": data["page_no"],
                "status": "done",
                "tiles_processed": len(all_results),
                "result_path": result_path,
                "processing_time": round(time.time() - job_start_time, 3),
            })
        )

        input_queue.delete_message(msg)

        save_time = time.time() - save_start_time
        total_time = time.time() - job_start_time

        print(f"✓ Results saved in {save_time:.2f}s to: {result_path}")
        print(f"\n{'='*60}")
        print(f"JOB SUMMARY:")
        print(f"  Total tiles processed: {len(all_results)}")
        print(f"  Load time: {load_time:.2f}s")
        print(f"  OCR time: {ocr_time:.2f}s")
        print(f"  Save time: {save_time:.2f}s")
        print(f"  Total time: {total_time:.2f}s")
        print(f"  Avg per tile: {total_time/len(all_results):.3f}s")
        print(f"{'='*60}")

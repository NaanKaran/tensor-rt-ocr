# Large-Scale OCR Strategy - 60-70 Million Records

## Problem Statement

**Total Records**: 60-70 million (6-7 crore)
**Current Throughput**: 80-120 msg/s (8 OCR workers)
**Estimated Time**: ~7 days (UNACCEPTABLE for production!)

---

## 🎯 Recommended Strategy (Multi-Phased Approach)

### **Phase 1: Maximize Single A100 (Immediate - Day 1)**

#### Configuration Changes

```yaml
# docker-compose.yml - Optimized for maximum A100 utilization
ocr-worker:
  replicas: 12  # Increase from 8
  cpus: '4'
  memory: 8G
  environment:
    CUDA_MEMORY_FRACTION: "0.065"  # 5.2GB per worker (12 × 5.2GB = 62.4GB)
    OCR_REC_BATCH_NUM: "64"  # Double batch size (was 32)
    OCR_DET_BATCH_NUM: "32"  # Double batch size (was 16)
```

**Expected Performance**:
- Throughput: **150-180 msg/s** (50% improvement)
- Total Time: **60M ÷ 165 msg/s = 4.2 days**

#### Deployment

```bash
# Update and redeploy
sudo docker service scale ocr-pipeline_ocr-worker=12

# Monitor GPU utilization (should be 75-80GB / 81GB)
watch -n 1 nvidia-smi
```

---

### **Phase 2: Batch Processing with Checkpoints (Day 1-2)**

Instead of processing all 60M at once, use the batch processor:

#### Strategy

```bash
# Split into 60 batches of ~1M records each
python batch_processor.py \
    --ac-start 1 \
    --ac-end 234 \
    --batches 60 \
    --checkpoint production_run.json \
    --drain-threshold 10000
```

**Benefits**:
1. ✅ **Resume on failure**: If anything crashes, resume from checkpoint
2. ✅ **Better monitoring**: Track progress batch-by-batch
3. ✅ **Resource control**: Prevent queue from growing too large
4. ✅ **Parallel processing**: Can run multiple batch processors if needed

#### How It Works

```
Batch 1: AC 1-4   → Enqueue → Wait for queue drain → Checkpoint
Batch 2: AC 5-8   → Enqueue → Wait for queue drain → Checkpoint
Batch 3: AC 9-12  → Enqueue → Wait for queue drain → Checkpoint
...
Batch 60: AC 231-234 → Enqueue → Wait for queue drain → Complete
```

**Timeline**:
- Each batch: ~1M records ÷ 165 msg/s = **1.7 hours**
- 60 batches × 1.7 hours = **102 hours = 4.25 days**
- With checkpoint overhead: **4.5 days total**

---

### **Phase 3: Aggressive Scaling (If Time-Critical)**

If 4.5 days is still too slow, scale more aggressively:

#### Option 3A: Push A100 to Absolute Limit

```yaml
ocr-worker:
  replicas: 16  # Maximum workers
  CUDA_MEMORY_FRACTION: "0.05"  # 4GB per worker (16 × 4GB = 64GB)
  OCR_REC_BATCH_NUM: "128"  # Very large batches
```

**Expected**: 220-280 msg/s
**Time**: **60M ÷ 250 = 2.8 days**

**Risk**: Higher chance of OOM errors, may need tuning

---

#### Option 3B: Add Second A100 GPU

If your VM can support it or you can provision another VM:

```yaml
# Split workload across 2 GPUs
# VM 1: AC 1-117   (30M records)
# VM 2: AC 118-234 (30M records)

# Each VM:
ocr-worker:
  replicas: 12
```

**Expected**: 165 msg/s × 2 GPUs = 330 msg/s combined
**Time**: **30M ÷ 165 = 2.1 days per GPU (parallel) = 2.1 days total**

---

#### Option 3C: Multi-VM Distributed Processing

Use multiple Azure VMs with GPUs:

```
VM 1 (A100): AC 1-58    → 15M records → 1.05 days
VM 2 (A100): AC 59-116  → 15M records → 1.05 days
VM 3 (A100): AC 117-175 → 15M records → 1.05 days
VM 4 (A100): AC 176-234 → 15M records → 1.05 days
```

**Total Time**: **1.05 days (26 hours)** - All run in parallel!

**Cost**: 4x VM cost for 1 day vs 1x VM for 4 days (similar total cost)

---

## 📊 Comparison Table

| Strategy | Replicas | GPUs | Throughput | Time | Cost | Risk |
|----------|----------|------|-----------|------|------|------|
| **Current** | 8 | 1 A100 | 100 msg/s | 7 days | Baseline | Low |
| **Phase 1** | 12 | 1 A100 | 165 msg/s | 4.2 days | Same | Low |
| **Phase 2** | 12 + Batching | 1 A100 | 165 msg/s | 4.5 days | Same | Very Low |
| **Phase 3A** | 16 | 1 A100 | 250 msg/s | 2.8 days | Same | Medium |
| **Phase 3B** | 12 | 2 A100s | 330 msg/s | 2.1 days | 2x | Low |
| **Phase 3C** | 12 | 4 A100s | 660 msg/s | 1.05 days | 4x | Low |

---

## 🚀 Recommended Implementation Plan

### **Week 1: Immediate Improvements**

**Day 1 - Morning**:
```bash
# 1. Scale OCR workers to 12
sudo docker service scale ocr-pipeline_ocr-worker=12

# 2. Update batch sizes
# Edit docker-compose.yml environment variables
# Redeploy stack
```

**Day 1 - Afternoon**:
```bash
# 3. Test batch processor with small batch
python batch_processor.py \
    --ac-start 1 \
    --ac-end 10 \
    --batches 2 \
    --checkpoint test_run.json

# 4. Monitor and validate
```

**Day 2 - Full Production**:
```bash
# 5. Start full production run
python batch_processor.py \
    --ac-start 1 \
    --ac-end 234 \
    --batches 60 \
    --checkpoint production_run.json \
    --drain-threshold 10000
```

**Expected Completion**: Day 6-7 (4.5 days of processing)

---

### **Week 2: If Time-Critical**

**Option A - Single A100 Maximum**:
```bash
# Push to 16 workers with smaller memory
sudo docker service scale ocr-pipeline_ocr-worker=16
# Edit docker-compose.yml: CUDA_MEMORY_FRACTION: "0.05"
```

**Option B - Multi-GPU**:
```bash
# Provision second VM with A100
# Split dataset: VM1 (AC 1-117), VM2 (AC 118-234)
# Run batch processors in parallel
```

---

## 📈 Progress Monitoring

### Real-Time Dashboard

Create a monitoring script:

```bash
#!/bin/bash
# monitor_large_scale.sh

while true; do
    clear
    echo "=== LARGE-SCALE OCR MONITORING ==="
    echo ""

    # Checkpoint progress
    if [ -f "checkpoints/production_run.json" ]; then
        python3 << 'EOF'
import json
with open("checkpoints/production_run.json", "r") as f:
    data = json.load(f)
    print(f"Batches: {data['completed_batches']}/{data['total_batches']}")
    completed_pct = (data['completed_batches'] / data['total_batches']) * 100
    print(f"Progress: {completed_pct:.1f}%")
EOF
    fi

    echo ""
    echo "Queue Depths:"
    python3 << 'EOF'
from shared.azure_utils import AzureConnectionPool
from shared import config

pool = AzureConnectionPool()
pool.initialize(config.CONNECTION_STRING)

for name in [config.QUEUE_NAME_PDF, config.QUEUE_NAME_IMAGE, config.QUEUE_NAME_OCR]:
    q = pool.get_queue_service_client().get_queue_client(name)
    depth = q.get_queue_properties().approximate_message_count
    print(f"{name}: {depth:,} messages")
EOF

    echo ""
    echo "GPU Status:"
    nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw \
               --format=csv,noheader,nounits

    echo ""
    echo "Docker Services:"
    sudo docker service ls | grep ocr-pipeline

    sleep 10
done
```

Make executable and run:
```bash
chmod +x monitor_large_scale.sh
./monitor_large_scale.sh
```

---

## 🔧 Optimizations for Very Large Scale

### 1. Pipeline Parallelism

Instead of waiting for each batch to fully complete, pipeline them:

```python
# Advanced: Process batches with overlapping
# Batch 1: Enqueue (done) → Processing → OCR
# Batch 2: Enqueue → Processing (started while Batch 1 in OCR)
# Batch 3: Enqueue (queued while Batch 1-2 processing)
```

### 2. Compress Queue Messages

Reduce queue message size for faster transmission:

```python
# Use short keys instead of full names
message = {
    "a": ac_no,      # instead of "ac_no"
    "b": booth_no,   # instead of "booth_no"
    "p": blob_path   # instead of "blob_path"
}
```

**Impact**: 30-40% smaller messages = faster queue operations

### 3. Increase Queue Workers

The bottleneck might shift as OCR speeds up:

```bash
# Scale image-worker to match OCR throughput
sudo docker service scale ocr-pipeline_image-worker=12

# Scale pdf-splitter if needed
sudo docker service scale ocr-pipeline_pdf-splitter=6
```

---

## 💰 Cost Optimization

### Spot Instances (If using Azure VMs)

Use Azure Spot VMs for 70-90% cost savings:

```bash
# Create spot VM with A100
az vm create \
    --name ocr-worker-spot \
    --resource-group myResourceGroup \
    --image Ubuntu2204 \
    --size Standard_NC24ads_A100_v4 \
    --priority Spot \
    --max-price -1  # Pay up to regular price
```

**Trade-off**: May be evicted, but with checkpointing you can resume

### Auto-Shutdown After Completion

```bash
# Add to batch_processor.py at end of main()
import subprocess

if success:
    logger.info("All batches completed. Auto-shutting down VM in 30 minutes...")
    subprocess.run(["shutdown", "-h", "+30"])
```

---

## 🎯 Final Recommendation

**For 60-70 Million Records, I recommend**:

### **Best Approach: Phase 2 (Batch Processing with 12 Workers)**

**Why**:
- ✅ Lowest risk (proven technology)
- ✅ Resumable (checkpoint system)
- ✅ No additional cost
- ✅ Predictable timeline (4.5 days)
- ✅ Easy monitoring

**Timeline**:
- Day 1: Setup and testing
- Day 2-6: Production processing (4.5 days)
- Day 7: Validation and cleanup

**Total**: **7 days** from start to finish (including setup)

### **If Time-Critical (Need <48 hours): Phase 3C (Multi-VM)**

**Why**:
- ✅ Fastest option (26 hours)
- ✅ Proven scalability
- ✅ Same cost as running 1 VM for 4 days
- ✅ Better fault tolerance (if one VM fails, others continue)

**Timeline**:
- Day 1 Morning: Provision 4 VMs
- Day 1 Afternoon-Day 2: Processing (26 hours)
- Day 2 Evening: Validation

**Total**: **2 days** from start to finish

---

## 📝 Summary

| Requirement | Recommended Approach | Timeline | Cost |
|-------------|---------------------|----------|------|
| **Standard** | Phase 2 (12 workers + batching) | 4.5 days | Baseline |
| **Fast** | Phase 3A (16 workers aggressive) | 2.8 days | Same |
| **Urgent** | Phase 3C (4 VMs parallel) | 1.05 days | 4x VM (same total) |

**My Recommendation**: Start with **Phase 2** today. If after 1 day you need faster results, scale to **Phase 3C** (multi-VM).

The batch processor with checkpointing gives you the flexibility to switch strategies mid-processing without losing progress!

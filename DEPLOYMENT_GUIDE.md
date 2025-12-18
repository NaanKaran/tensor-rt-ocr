# Deployment Guide - High Throughput OCR Pipeline

## Quick Start

### 1. Deploy with Docker Swarm (Required for Replicas)

```bash
# Initialize Docker Swarm (if not already)
docker swarm init

# Deploy the stack
docker stack deploy -c docker-compose.yml ocr-pipeline
```

### 2. Monitor Deployment

```bash
# Check services
docker service ls

# Expected output:
# NAME                          REPLICAS   IMAGE
# ocr-pipeline_pdf-splitter     4/4        naankaran/pdf-splitter:latest
# ocr-pipeline_image-worker     8/8        naankaran/image-worker:latest
# ocr-pipeline_ocr-worker       2/2        naankaran/ocr-worker:latest

# View logs
docker service logs -f ocr-pipeline_image-worker
docker service logs -f ocr-pipeline_pdf-splitter
docker service logs -f ocr-pipeline_ocr-worker
```

### 3. Start Queue Producer

```bash
# Enqueue jobs for ACs 1-234
python queue-producer/producer.py --ac-start 1 --ac-end 234
```

---

## Important Notes

### Docker Compose vs Docker Swarm

**Docker Compose** (Regular):
- ❌ Does NOT support `deploy.replicas`
- ❌ Cannot scale workers automatically
- ✅ Simpler for development

**Docker Swarm** (Production):
- ✅ Supports `deploy.replicas`
- ✅ Load balancing across replicas
- ✅ Automatic service recovery
- ✅ Required for high throughput

### Command Differences

```bash
# Docker Compose (DON'T USE for production)
docker-compose up -d

# Docker Swarm (USE THIS)
docker stack deploy -c docker-compose.yml ocr-pipeline
```

---

## Scaling Services

### Scale Up (More Workers)

```bash
# Scale image-worker to 16 replicas
docker service scale ocr-pipeline_image-worker=16

# Scale pdf-splitter to 8 replicas
docker service scale ocr-pipeline_pdf-splitter=8
```

### Scale Down (Save Resources)

```bash
# Scale image-worker to 4 replicas
docker service scale ocr-pipeline_image-worker=4

# Scale pdf-splitter to 2 replicas
docker service scale ocr-pipeline_pdf-splitter=2
```

---

## Monitoring

### Check Queue Depth

```python
# monitor_queue.py
from shared.azure_utils import AzureConnectionPool
from shared import config

pool = AzureConnectionPool()
pool.initialize(config.CONNECTION_STRING)

queue_client = pool.get_queue_service_client().get_queue_client(config.QUEUE_NAME_IMAGE)
props = queue_client.get_queue_properties()

print(f"Queue: {config.QUEUE_NAME_IMAGE}")
print(f"Messages: {props.approximate_message_count}")
```

### Watch Resource Usage

```bash
# CPU and memory per service
docker stats

# Service status
watch -n 2 'docker service ls'
```

---

## Troubleshooting

### Services Not Starting

```bash
# Check service status
docker service ps ocr-pipeline_image-worker --no-trunc

# View error logs
docker service logs ocr-pipeline_image-worker
```

### Swarm Not Initialized

```bash
# Initialize swarm
docker swarm init

# If on multi-node setup, join workers
docker swarm join-token worker
```

### Update Stack After Code Changes

```bash
# Rebuild images
docker-compose build

# Update running stack
docker stack deploy -c docker-compose.yml ocr-pipeline
```

---

## Performance Tuning

### Optimal Settings

For **1000 msg/sec** throughput:

```yaml
# docker-compose.yml
pdf-splitter:
  replicas: 4-6

image-worker:
  replicas: 8-12

ocr-worker:
  replicas: 2-4  # Add more if GPU available
```

### Monitor and Adjust

1. **Queue growing?** → Add more replicas
2. **Workers idle?** → Reduce replicas
3. **High CPU (>90%)?** → Add more CPU or reduce parallelism
4. **OOM errors?** → Increase memory limits

---

## Shutdown

### Stop All Services

```bash
# Remove the stack
docker stack rm ocr-pipeline

# Verify stopped
docker service ls
```

### Leave Swarm (Optional)

```bash
# Leave swarm mode
docker swarm leave --force
```

---

## Production Checklist

- [ ] Docker Swarm initialized
- [ ] All environment variables set in `.env`
- [ ] Azure credentials configured
- [ ] GPU runtime available for ocr-worker
- [ ] Sufficient disk space for temp files
- [ ] Network connectivity to Azure Storage
- [ ] Monitoring setup (logs, metrics)
- [ ] Alerting configured for errors
- [ ] Backup and recovery plan

---

## Expected Performance

| Metric | Target | How to Verify |
|--------|--------|---------------|
| Throughput | 1000 msg/s | Monitor queue depth decreasing |
| Queue Latency | <60s | Check visibility timeout |
| CPU Usage | 70-80% | `docker stats` |
| Memory Usage | <80% of limit | `docker stats` |
| Error Rate | <1% | Check DLQ count |

---

## Support

For issues or questions:
1. Check logs: `docker service logs <service-name>`
2. Review [THROUGHPUT_OPTIMIZATIONS.md](THROUGHPUT_OPTIMIZATIONS.md)
3. Monitor queue depth and worker status
4. Adjust replicas based on performance

# Image Worker Refactoring Summary

## Changes Made

### 1. Added Progress Tracking with tqdm
- **File**: `image-worker/requirements.txt`
  - Added `tqdm` dependency for progress bars

- **File**: `image-worker/worker.py`
  - Imported `tqdm` library
  - Added progress bar for tile cropping and uploading
  - Shows real-time progress: `Booth {booth_no} Page {page_no}: 30/30 tiles`
  - Progress bar is disabled when `LOG_LEVEL=DEBUG` to avoid conflicts with debug logs

### 2. Dead Letter Queue (DLQ) Implementation
- **File**: `shared/config.py`
  - Added DLQ queue names:
    - `QUEUE_NAME_PDF_DLQ` (default: `pdf-split-queue-dlq`)
    - `QUEUE_NAME_IMAGE_DLQ` (default: `image-processing-queue-dlq`)
    - `QUEUE_NAME_OCR_DLQ` (default: `ocr-queue-dlq`)
  - Added `MAX_RETRY_ATTEMPTS` configuration (default: 3)

- **File**: `image-worker/worker.py`
  - Added DLQ client initialization
  - Implemented `send_to_dlq()` method to handle failed messages
  - Added retry count tracking in messages
  - Automatic retry logic with configurable max attempts
  - Failed messages are sent to DLQ after max retries exceeded

### 3. Enhanced Error Handling
- **Return Values**: Changed from `bool` to `(success: bool, error_reason: str)`
  - Allows tracking of specific failure reasons
  - Error messages are included in DLQ entries

- **Retry Logic**:
  - Messages track their retry count
  - On failure, messages are requeued with incremented retry count
  - After max retries, messages go to DLQ with full context

### 4. Processing Statistics
- Added statistics tracking:
  - `processed`: Successfully processed messages
  - `failed`: Failed processing attempts
  - `dlq`: Messages sent to Dead Letter Queue
- Statistics are logged on worker shutdown

### 5. Improved Logging
- Added attempt counter: `(Attempt 1/3)`
- Separated download, bbox extraction, and upload timings
- Better error context with specific failure reasons
- Statistics summary on shutdown

## DLQ Message Format

Messages sent to the DLQ include:
```json
{
  "original_message": { /* original message data */ },
  "error_reason": "Specific error description",
  "retry_count": 3,
  "failed_at": "2025-12-18T12:34:56.789",
  "worker_id": "image-worker-001"
}
```

## Configuration

### Environment Variables

```bash
# DLQ Queue Names (optional)
QUEUE_NAME_IMAGE_DLQ=image-processing-queue-dlq

# Max retry attempts before DLQ (optional, default: 3)
MAX_RETRY_ATTEMPTS=3
```

## Benefits

1. **Better Visibility**: tqdm progress bars show real-time processing status
2. **Fault Tolerance**: Failed messages don't get lost, they go to DLQ
3. **Debuggability**: DLQ messages include full error context and retry history
4. **Production Ready**: Automatic retry logic reduces transient failure impact
5. **Monitoring**: Statistics tracking helps identify processing patterns

## No Logic Changes

All refactoring maintains the original processing logic:
- Same bounding box detection algorithm
- Same tile extraction (30 tiles per page)
- Same image processing pipeline
- Same queue flow (image → OCR)

Only added:
- Progress tracking
- Error handling
- Retry mechanism
- Statistics

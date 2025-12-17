"""
Azure Storage utilities shared across all services
"""
import logging

logger = logging.getLogger(__name__)


def ensure_blob_container(blob_service_client, container_name: str):
    """
    Ensure blob container exists, create if it doesn't

    Args:
        blob_service_client: Azure BlobServiceClient
        container_name: Name of container to ensure exists
    """
    try:
        container_client = blob_service_client.get_container_client(container_name)
        if not container_client.exists():
            container_client.create_container()
            logger.info(f"Created blob container: {container_name}")
        else:
            logger.debug(f"Blob container already exists: {container_name}")
    except Exception as e:
        logger.warning(f"Error ensuring blob container {container_name}: {e}")


def ensure_queue(queue_service_client, queue_name: str):
    """
    Ensure queue exists, create if it doesn't

    Args:
        queue_service_client: Azure QueueServiceClient
        queue_name: Name of queue to ensure exists

    Returns:
        QueueClient for the queue
    """
    try:
        queue_client = queue_service_client.get_queue_client(
            queue_name,
            message_decode_policy=None
        )

        # Try to get properties - will fail if queue doesn't exist
        try:
            queue_client.get_queue_properties()
            logger.debug(f"Queue already exists: {queue_name}")
        except:
            queue_client.create_queue()
            logger.info(f"Created queue: {queue_name}")

        return queue_client

    except Exception as e:
        logger.error(f"Error ensuring queue {queue_name}: {e}")
        raise

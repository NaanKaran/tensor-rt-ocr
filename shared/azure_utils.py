"""
Azure Storage utilities shared across all services
"""
import logging
from threading import Lock
from azure.storage.blob import BlobServiceClient
from azure.storage.queue import QueueServiceClient

logger = logging.getLogger(__name__)


class AzureConnectionPool:
    """
    Singleton connection pool for Azure Storage clients.
    Reuses TCP connections for better performance.
    """
    _instance = None
    _lock = Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def initialize(self, connection_string: str):
        """Initialize connection pool with connection string"""
        if self._initialized:
            return

        with self._lock:
            if not self._initialized:
                # Optimized blob client with connection pooling
                self.blob_client = BlobServiceClient.from_connection_string(
                    connection_string,
                    max_single_put_size=4*1024*1024,  # 4MB chunks
                    max_block_size=4*1024*1024,
                    connection_timeout=20,
                    read_timeout=60
                )

                # Queue client with connection pooling
                self.queue_client = QueueServiceClient.from_connection_string(
                    connection_string,
                    connection_timeout=20,
                    read_timeout=60
                )

                self._initialized = True
                logger.info("Azure connection pool initialized")

    def get_blob_service_client(self) -> BlobServiceClient:
        """Get shared blob service client"""
        if not self._initialized:
            raise RuntimeError("Connection pool not initialized. Call initialize() first.")
        return self.blob_client

    def get_queue_service_client(self) -> QueueServiceClient:
        """Get shared queue service client"""
        if not self._initialized:
            raise RuntimeError("Connection pool not initialized. Call initialize() first.")
        return self.queue_client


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

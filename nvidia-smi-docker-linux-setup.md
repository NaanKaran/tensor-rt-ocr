# Stop Docker
sudo systemctl stop docker docker.socket

# Re-configure NVIDIA runtime
sudo nvidia-ctk runtime configure --runtime=docker

# Check the config
cat /etc/docker/daemon.json

# Start Docker
sudo systemctl start docker

# Verify runtime is registered
docker info | grep -i runtime

# Test GPU access
docker run --rm --runtime=nvidia nvidia/cuda:12.2.0-base-ubuntu22.04 nvidia-smi



docker rm -f $(docker ps -aq) 2>/dev/null
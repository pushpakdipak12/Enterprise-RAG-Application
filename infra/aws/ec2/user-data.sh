#!/bin/bash
# EC2 user data for Amazon Linux 2023: Docker, the compose plugin, buildx, git and 2 GB of swap.
# Paste it into "Advanced details -> User data" when you launch the instance (or --user-data file://...).
# It installs software only; you copy the app and .env yourself (infra/aws/README.md, step 4).
set -euxo pipefail
dnf update -y
dnf install -y docker git
systemctl enable --now docker
usermod -aG docker ec2-user
ARCH=$(uname -m)
mkdir -p /usr/local/lib/docker/cli-plugins
curl -fsSL "https://github.com/docker/compose/releases/download/v2.29.7/docker-compose-linux-${ARCH}" -o /usr/local/lib/docker/cli-plugins/docker-compose
BX_ARCH=$([ "$ARCH" = "aarch64" ] && echo arm64 || echo amd64)
curl -fsSL "https://github.com/docker/buildx/releases/download/v0.17.1/buildx-v0.17.1.linux-${BX_ARCH}" -o /usr/local/lib/docker/cli-plugins/docker-buildx
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose /usr/local/lib/docker/cli-plugins/docker-buildx
# swap helps a 2 GB instance through the first build and ingest
if [ ! -f /swapfile ]; then
  dd if=/dev/zero of=/swapfile bs=1M count=2048
  chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo "/swapfile swap swap defaults 0 0" >> /etc/fstab
fi

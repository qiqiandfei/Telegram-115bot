#!/bin/bash
set -e

echo "Building complete frontend and application image..."
docker build -f Dockerfile.full -t qiqiandfei/115-bot:beta .

echo "Build completed successfully!"

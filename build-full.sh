#!/bin/bash
set -e

echo "Building complete frontend and application image..."
docker build -f Dockerfile.full -t qiqiandfei/115bot:v3.5.0-beta .

echo "Build completed successfully!"

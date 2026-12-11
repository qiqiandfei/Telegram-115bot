#!/bin/bash
set -e

force_frontend=false
if [ "${1:-}" = "--force" ] || [ "${1:-}" = "-f" ]; then
    force_frontend=true
fi

frontend_needs_build=false
if [ ! -f web/dist/index.html ]; then
    frontend_needs_build=true
elif find web/src web/index.html web/package.json web/package-lock.json -type f -newer web/dist/index.html -print -quit | grep -q .; then
    frontend_needs_build=true
fi

if [ "$force_frontend" = true ] || [ "$frontend_needs_build" = true ]; then
    echo "Building latest frontend..."
    (
        cd web
        npm run build
    )
else
    echo "Frontend is current, reusing web/dist..."
fi

echo "Building application image..."
docker build -f Dockerfile -t qiqiandfei/115bot:v3.5.0-beta .

echo "Build completed successfully!"

# 显示镜像大小
echo "Image sizes:"
docker images | grep 115bot

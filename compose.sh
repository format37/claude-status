#!/bin/bash
# Standard scriptlab redeploy: ensure shared net, rebuild, recreate.
set -e

echo "Deploying claude-status-relay..."

if ! docker network ls | grep -q "mcp-shared"; then
    echo "Creating mcp-shared network..."
    docker network create mcp-shared
fi

docker compose down 2>/dev/null || true
docker compose up -d --build --remove-orphans

echo "Done. Internal health check:"
echo "  docker exec claude-status-relay python -c \"import urllib.request;print(urllib.request.urlopen('http://localhost:8099/healthz').read())\""

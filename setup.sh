#!/bin/bash
set -e

# Setup script for agentic logger

echo "🚀 Starting Agentic Logger Setup..."

# Check Docker
if ! command -v docker &> /dev/null; then
    echo "❌ Docker not found. Please install Docker."
    exit 1
fi

if ! docker compose version &> /dev/null; then
    echo "❌ Docker Compose v2 not found. Please install the docker compose plugin."
    exit 1
fi

echo "✅ Docker found"

# With sudo, files still belong to the person who ran it, and in their home
AS_USER=()
if [ -n "$SUDO_USER" ] && [ "$SUDO_USER" != root ]; then
    AS_USER=(sudo -u "$SUDO_USER")
    HOME=$(getent passwd "$SUDO_USER" | cut -d: -f6)
    export HOME
fi

# Copy env file if not exists
if [ ! -f .env ]; then
    echo "⚠️  .env not found, creating it from .env.example..."
    "${AS_USER[@]}" cp .env.example .env
fi

echo "✅ Environment configured"

# Folders shared with the containers. Made here, because Docker would make them owned by root
IMAGES=$(./image-folder.sh)
"${AS_USER[@]}" mkdir -p logs backend/logs "$IMAGES"

echo "✅ Directories created"

# Build images
echo "🔨 Building Docker images..."
docker compose build

echo "✅ Images built successfully"

# Start services
echo "🚀 Starting services..."
docker compose up -d

# Wait until the API answers through its own health check
echo "⏳ Waiting for the API..."
for _ in $(seq 60); do
    HEALTH=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q backend)" 2>/dev/null || true)
    [ "$HEALTH" = healthy ] && break
    sleep 2
done
if [ "$HEALTH" != healthy ]; then
    echo "❌ The API did not start. Its last messages:"
    docker compose logs --tail 20 backend
    exit 1
fi
echo "✅ Services started"

echo ""
echo "════════════════════════════════════════"
echo "✅ Setup Complete!"
echo "════════════════════════════════════════"
echo ""
echo "Services running:"
echo "  API:           http://localhost:8000"
echo "  UI:            http://localhost:3000"
echo "  PostgreSQL:    localhost:5432"
echo ""
echo "Next steps:"
echo "  1. Visit: http://localhost:3000"
echo "  2. Start capturing: ./capture.sh"
echo ""

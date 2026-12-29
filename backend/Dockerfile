FROM python:3.11-slim

WORKDIR /app

# Install system dependencies (including Tesseract, xdotool, xclip)
RUN apt-get update && apt-get install -y \
    gcc \
    postgresql-client \
    curl \
    tesseract-ocr \
    libtesseract-dev \
    xdotool \
    xclip \
    wl-clipboard \
    x11-utils \
    imagemagick \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.16.0 --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create logs directory
RUN mkdir -p /app/logs

# Folders shared with the host, see docker-compose.yml
ENV HF_HOME=/cache/huggingface IMAGE_DIR=/images PYTHONDONTWRITEBYTECODE=1

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -f http://localhost:8000/health || exit 1

# Give up root, then run gunicorn. Copied out of /app, which a folder of the host replaces
COPY entrypoint.sh /usr/local/bin/agentic-logger-entrypoint
# Not COPY --chmod, which needs the buildx plugin
RUN chmod 755 /usr/local/bin/agentic-logger-entrypoint
ENTRYPOINT ["agentic-logger-entrypoint"]
CMD ["gunicorn", "--workers", "1", "--threads", "4", "--bind", "0.0.0.0:8000", "--timeout", "120", "--chdir", "/app", "app:create_app()"]

# Production Dockerfile for SSC AI Telegram Notifier (Render Background Worker)
# Uses official Playwright Python image with Linux system libraries for Chromium.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

# Prevent Python bytecode files and buffer-free stdout/stderr for real-time logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# Install Python dependencies first to leverage Docker layer caching
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install chromium

# Copy application source files (.dockerignore excludes secrets, local DB, logs, tests)
COPY . .

# Prepare writable app and Render persistent disk mount directory for non-root execution
RUN mkdir -p /var/data \
    && chown -R pwuser:pwuser /app /var/data /ms-playwright

# Run headless Chromium safely as the built-in non-root Playwright user
USER pwuser

CMD ["python", "-u", "main.py"]

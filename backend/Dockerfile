# IntelliAttend Backend - Production Dockerfile

FROM python:3.11-slim

# Deploy traceability — overridden by CI build args, "unknown" for local builds
ARG GIT_SHA=unknown
ARG BUILD_TIME=unknown
ENV GIT_SHA=$GIT_SHA BUILD_TIME=$BUILD_TIME

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements
#
# requirements.txt is the RUNTIME set only: exact pins, no test framework, no
# linter, no type checker. The development set lives in requirements-dev.txt
# and is never installed into this image. Regenerate the lock with:
#
#     pip-compile requirements.in -o requirements.txt
#
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Official question-paper PDFs are rendered by headless Chromium through
# Playwright (Phase 11). Install the bundled browser plus its OS libraries into
# a shared path that the non-root runtime user can read. At runtime the app
# launches this bundled Chromium (PDF_BROWSER_CHANNEL is cleared below).
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
ENV PDF_BROWSER_CHANNEL=""
RUN playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

# Copy application code
COPY . .

# Make the browser readable by the unprivileged runtime user.
RUN chmod -R a+rX /ms-playwright

# Create non-root user
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health || exit 1

# Run application
# ws-ping-interval/timeout: enable server-side WebSocket pings so half-open
# board connections are detected and closed instead of lingering silently.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4", "--ws-ping-interval", "10", "--ws-ping-timeout", "30"]

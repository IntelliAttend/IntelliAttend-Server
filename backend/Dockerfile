# IntelliAttend Titan - Production Dockerfile
FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Set timezone for Mumbai region (TOTP Sync)
ENV TZ=Asia/Kolkata

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create non-root user
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

# Cloud Run expects port 8080
EXPOSE 8080

# Run FastAPI with 4 workers for production scale
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "4"]

# VNExtract Production Container for Hugging Face Spaces (Free 2 vCPU / 16GB RAM, Port 7860)
FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2 \
    OPENBLAS_NUM_THREADS=2 \
    NUMEXPR_NUM_THREADS=2 \
    PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python \
    VNEXTRACT_ENV=production \
    VNEXTRACT_AUTO_SEED=0 \
    VNEXTRACT_DATA_DIR=/data/vnextract \
    PORT=7860 \
    HOME=/home/user \
    PYTHONPATH=/app:/app/inference/web_app

# System libraries for OpenCV, PaddleOCR, and PyMuPDF
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    libsm6 \
    libxext6 \
    libxrender1 \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Non-root user required by Hugging Face Spaces
RUN useradd -m -u 1000 user
WORKDIR /app

COPY --chown=user:user requirements-prod.txt /app/requirements-prod.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/requirements-prod.txt

COPY --chown=user:user . /app

RUN mkdir -p /app/data/storage /data/vnextract /app/backups /app/logs /app/inference/web_app/static/temp_previews /home/user/.paddleocr \
    && chown -R user:user /app /data/vnextract /home/user

USER user
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/api/v1/health')" || exit 1

# Single Gunicorn worker (4 threads) to honor inference_lock & protect RAM
CMD ["gunicorn", "--workers", "1", "--threads", "4", "--timeout", "300", "--bind", "0.0.0.0:7860", "--chdir", "inference/web_app", "app:app"]

# One image for the local backlog run and both Cloud Run jobs
# (fetch-reports, process-reports). Secrets and settings are passed in at
# run time with --env-file / environment variables, never baked in.
FROM python:3.12-slim

# Print logs right away (Cloud Run reads stdout) and keep the image small.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Tesseract OCR is a system program, so it comes from apt, not pip.
# The Debian package includes English language data.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install libraries before copying the code, so code changes don't
# reinstall everything on rebuild.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY code/ ./code/

# Run as a non-root user.
RUN useradd --create-home appuser
USER appuser

# Default command; each Cloud Run job overrides it with its own script.
CMD ["python", "code/pipeline.py"]

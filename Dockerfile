# Use official Python image as base image
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}
USER root

# Set working directory
WORKDIR /app

# Install system dependencies and clean up apt cache
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    nodejs \
    npm \
    wv \
    default-mysql-client && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Install dependencies before copying source so local code changes can reuse it.
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt && \
    pip install gunicorn

# .dockerignore excludes all instance data, credentials, uploads and QA artifacts.
COPY . /app

# Create non-privileged user and set file permissions
RUN (id appuser >/dev/null 2>&1 || useradd -m -u 1000 appuser) && \
    test "$(id -u appuser)" -eq 1000 && \
    mkdir -p /app/instance/sfi && \
    chown -R appuser:appuser /app && \
    chmod -R 755 /app && \
    # Make code directories read-only for appuser (prevent code modification)
    chmod -R 555 /app/model && \
    chmod -R 555 /app/api && \
    # Keep /app/instance writable for database and uploads
    chmod -R 700 /app/instance

# Switch to non-privileged user
USER appuser

# Set environment variables
ENV FLASK_ENV=production \
    GUNICORN_CMD_ARGS="--workers=5 --threads=2 --bind=0.0.0.0:8605 --timeout=30 --access-logfile -"

# Expose application port
EXPOSE 8605

# Create any missing DB tables, then start Gunicorn server
CMD ["bash", "-c", "umask 077; cd /app && python -c 'from __init__ import app, db; from main import *; app.app_context().push(); db.create_all()' && exec gunicorn --chdir /app main:app"]

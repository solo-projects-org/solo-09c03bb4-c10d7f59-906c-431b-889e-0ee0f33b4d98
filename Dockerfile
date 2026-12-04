FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RW_DB_PATH=/app/data/road_weather.db

WORKDIR /app

# Install dependencies first so source changes do not invalidate the layer.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Data directory is provided by the compose named volume; create it for plain `docker run`.
RUN mkdir -p /app/data

EXPOSE 8000

# Seed the demo dataset only when RW_SEED_ON_START=1 (set in docker-compose.yml).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

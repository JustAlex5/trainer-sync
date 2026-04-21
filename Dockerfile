FROM python:3.12-slim

WORKDIR /app

# Install deps first (layer cache — only rebuilds when pyproject.toml changes)
COPY pyproject.toml .
RUN pip install --no-cache-dir -e . 2>/dev/null || true

# Copy source
COPY . .
# Re-install in case pyproject changed
RUN pip install --no-cache-dir -e .

# State DB lives in a volume, not inside the image
VOLUME ["/data"]
ENV STATE_DB_PATH=/data/state.db

CMD ["python", "-m", "trainer_sync", "run"]

FROM python:3.12-slim

WORKDIR /app

# Copy everything first (simpler and safer)
COPY . .

# Install dependencies from pyproject.toml
RUN pip install --no-cache-dir -e .

# State DB volume
VOLUME ["/data"]
ENV STATE_DB_PATH=/data/state.db

# Run your CLI
CMD ["python", "-m", "trainer_sync.cli", "run"]
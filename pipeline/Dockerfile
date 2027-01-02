FROM python:3.12-slim

# Print logs immediately instead of buffering them
ENV PYTHONUNBUFFERED=1

WORKDIR /app
COPY tfi_logger.py tfi_vehicles.py .

# The database is written to /data, which docker-compose.yml mounts from the server
CMD ["python", "tfi_logger.py", "--db", "/data/tfi_trip_updates.db"]

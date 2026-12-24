FROM python:3.13-slim
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
COPY . /app
RUN mkdir -p /data
WORKDIR /app/backend
ENV DB_PATH=/data/sessions.db
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# One worker keeps SQLite writes and background dinner workflows consistent.
CMD ["sh", "-c", "mkdir -p /data && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]

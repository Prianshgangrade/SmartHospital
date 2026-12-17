FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    WORK_DIR=/app/.work \
    SERVICE_NAME=notification-service \
    PORT=8000

RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --gid 10001 appgroup && \
    useradd --uid 10001 --gid 10001 --shell /sbin/nologin --create-home appuser

WORKDIR /app

COPY requirements/base.txt requirements/services.txt ./requirements/
RUN pip install --no-cache-dir -r requirements/services.txt

COPY common ./common
COPY events ./events
COPY services/notification ./services/notification

RUN mkdir -p /app/.work && chown -R appuser:appgroup /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + (os.getenv('PORT') or '8000') + '/health', timeout=3)"

CMD ["sh", "-c", "exec uvicorn services.notification.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

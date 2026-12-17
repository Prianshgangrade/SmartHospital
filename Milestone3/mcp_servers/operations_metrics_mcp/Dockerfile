FROM python:3.12.8-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    WORK_DIR=/app/.work \
    SERVICE_NAME=operations-metrics-mcp \
    PORT=8000

RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --gid 10001 appgroup && \
    useradd --uid 10001 --gid 10001 --shell /sbin/nologin --create-home appuser

WORKDIR /app

COPY requirements/base.txt requirements/mcp.txt ./requirements/
RUN pip install --no-cache-dir -r requirements/mcp.txt

COPY common ./common
COPY guardrails ./guardrails
COPY mcp_servers/__init__.py mcp_servers/backend.py ./mcp_servers/
COPY mcp_servers/operations_metrics_mcp ./mcp_servers/operations_metrics_mcp

RUN mkdir -p /app/.work && chown -R appuser:appgroup /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + (os.getenv('PORT') or '8000') + '/health', timeout=3)"

CMD ["sh", "-c", "exec uvicorn mcp_servers.operations_metrics_mcp.server:app --host 0.0.0.0 --port ${PORT:-8000}"]

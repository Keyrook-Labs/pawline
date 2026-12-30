# ---- web build ---------------------------------------------------------------
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- runtime -----------------------------------------------------------------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PAWLINE_DB_PATH=/data/pawline.db \
    PAWLINE_STATIC_DIR=/app/web/dist \
    PORT=8000
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server/ server/
COPY --from=web /web/dist web/dist
RUN groupadd --system --gid 10001 pawline \
    && useradd --uid 10001 --gid pawline --system --no-create-home pawline \
    && mkdir -p /data && chown 10001:10001 /data
# Platform persistent volumes (Render/Fly) mount as root: hand /data to uid 10001 before dropping privileges.
ENTRYPOINT ["/bin/sh", "-c", "if [ \"$(id -u)\" = 0 ]; then chown -R 10001:10001 /data && exec setpriv --reuid=10001 --regid=10001 --clear-groups \"$@\"; fi; exec \"$@\"", "entrypoint"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/api/health', timeout=4)"
# One worker: call sessions, the console hub and the rate limiter live in process memory.
CMD ["/bin/sh", "-c", "exec uvicorn server.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1 --proxy-headers --forwarded-allow-ips='*'"]

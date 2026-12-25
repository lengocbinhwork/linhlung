FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Ho_Chi_Minh

WORKDIR /app

# Cài dependency theo requirements.lock (đã ghim version + SHA256 của toàn bộ cây phụ thuộc).
# Muốn bỏ qua lock (ví dụ cần nâng cấp khẩn cấp): docker build --build-arg USE_LOCK=0 .
COPY requirements.txt requirements.lock ./
ARG USE_LOCK=1
RUN if [ "$USE_LOCK" = "1" ] && [ -s requirements.lock ]; then \
        pip install --no-cache-dir --require-hashes -r requirements.lock; \
    else \
        echo "[build] requirements.lock thiếu/không dùng -> cài từ requirements.txt"; \
        pip install --no-cache-dir -r requirements.txt; \
    fi

COPY . .

RUN useradd -m -u 10001 botuser \
    && mkdir -p /app/data /app/backups /app/chat_logs \
    && chown -R botuser:botuser /app

USER botuser

HEALTHCHECK --interval=60s --timeout=10s --start-period=20s --retries=3 \
    CMD python3 -m services.health_monitor --check || exit 1

CMD ["python3", "main.py"]

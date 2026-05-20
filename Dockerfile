# syntax=docker/dockerfile:1
# Supports linux/amd64 and linux/arm64.
# Build: docker buildx build --platform linux/amd64,linux/arm64 -t you/csv-processor:latest --push .

# ── build stage ───────────────────────────────────────────────────────────────
FROM python:3.12-slim AS builder
WORKDIR /build

# Install to an isolated prefix so only our deps are copied to the runtime image.
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── runtime stage ─────────────────────────────────────────────────────────────
FROM python:3.12-slim
WORKDIR /app

RUN adduser --system --no-create-home --uid 1000 appuser

COPY --from=builder /install /usr/local
COPY app/ app/

RUN mkdir -p data && chown appuser data

USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# syntax=docker/dockerfile:1
FROM docker:29-cli AS dockercli

FROM python:3.12-slim AS builder

ENV VIRTUAL_ENV=/opt/venv
RUN python -m venv "$VIRTUAL_ENV"
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

WORKDIR /build
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

FROM python:3.12-slim AS runtime

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 mutante \
    && mkdir -p /work /app/data \
    && chown -R mutante:mutante /work /app/data
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
ENV VIRTUAL_ENV=/opt/venv
ENV TMPDIR=/work
ENV PATH="$VIRTUAL_ENV/bin:$PATH"
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PORT=8000
ENV HOST=0.0.0.0
ENV MUTANTE_DB_PATH=/app/data/mutante.db

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY app ./app
COPY static ./static
COPY samples ./samples
RUN chown -R mutante:mutante /app

USER mutante
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; p = os.environ.get('PORT', '8000'); urllib.request.urlopen('http://localhost:' + p + '/api/health', timeout=3)"

CMD ["sh", "-c", "uvicorn app.main:app --host ${HOST:-0.0.0.0} --port ${PORT:-8000}"]

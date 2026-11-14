# Home speed test app: Flask + gunicorn + the official Ookla speedtest CLI.
FROM docker.io/library/python:3.12-slim

ARG TARGETARCH
ARG OOKLA_VERSION=1.2.0

# The Ookla CLI is a standalone binary, not a Python package. Pick the build
# that matches the CPU (aarch64 on a 64-bit Raspberry Pi).
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
 && case "${TARGETARCH:-$(dpkg --print-architecture)}" in \
      arm64|aarch64) OOKLA_ARCH=aarch64 ;; \
      amd64|x86_64)  OOKLA_ARCH=x86_64 ;; \
      armhf|arm)     OOKLA_ARCH=armhf ;; \
      *) echo "unsupported arch" && exit 1 ;; \
    esac \
 && curl -fsSL "https://install.speedtest.net/app/cli/ookla-speedtest-${OOKLA_VERSION}-linux-${OOKLA_ARCH}.tgz" \
    | tar -xz -C /usr/local/bin speedtest \
 && chmod +x /usr/local/bin/speedtest \
 && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY speedtest_app ./speedtest_app

ENV TZ=America/New_York \
    SPEEDTEST_DB=/data/speedtest.db \
    BACKUP_DIR=/backups \
    PYTHONUNBUFFERED=1 \
    HOME=/data

VOLUME ["/data", "/backups"]
EXPOSE 8000

# 2 workers so the page stays responsive while "Run test now" is busy.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "150", \
     "--access-logfile", "-", "speedtest_app:create_app()"]

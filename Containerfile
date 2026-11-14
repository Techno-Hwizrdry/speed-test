# Home speed test app: Flask + gunicorn + the official Ookla speedtest CLI.
FROM docker.io/library/python:3.12-slim

ARG OOKLA_VERSION=1.2.0

# The Ookla CLI is a standalone binary, not a Python package. `uname -m` gives
# Ookla's arch name directly (aarch64 on a 64-bit Pi, x86_64 on a PC).
RUN apt-get update && apt-get install -y --no-install-recommends curl \
 && curl -fsSL "https://install.speedtest.net/app/cli/ookla-speedtest-${OOKLA_VERSION}-linux-$(uname -m).tgz" \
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

# Runs with host networking (rootless slirp4netns capped downloads at ~100 Mbps),
# so bind to the Pi's loopback only; Apache is the front door for the LAN.
# 2 workers so the page stays responsive while "Run test now" is busy.
CMD ["gunicorn", "--bind", "127.0.0.1:8080", "--workers", "2", "--timeout", "150", \
     "--access-logfile", "-", "speedtest_app:create_app()"]

"""Runs the Ookla speedtest CLI (a standalone binary) and records the result."""

import fcntl
import json
import os
import subprocess
import time

from . import db
from .config import Config


def _failure(message: str) -> dict:
    return {"ts": int(time.time()), "ok": 0, "error": message[:500]}


def parse_output(stdout: str) -> dict:
    """Pick the `"type": "result"` object out of the CLI's JSON output."""
    for line in reversed(stdout.strip().splitlines()):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") == "result":
            return _from_result(obj)
    return _failure("no result in speedtest output: " + stdout.strip()[-300:])


def _from_result(r: dict) -> dict:
    server = r.get("server") or {}
    ping = r.get("ping") or {}
    # Ookla reports bandwidth in bytes per second.
    to_mbps = lambda section: round(
        (r.get(section) or {}).get("bandwidth", 0) * 8 / 1_000_000, 2
    )
    return {
        "ts": int(time.time()),
        "ok": 1,
        "download_mbps": to_mbps("download"),
        "upload_mbps": to_mbps("upload"),
        "ping_ms": ping.get("latency"),
        "jitter_ms": ping.get("jitter"),
        "packet_loss": r.get("packetLoss"),
        "server_id": server.get("id"),
        "server_name": server.get("name"),
        "server_location": server.get("location"),
        "isp": r.get("isp"),
        "result_url": (r.get("result") or {}).get("url"),
        "error": None,
    }


def _error_message(stdout: str, stderr: str, code: int) -> str:
    for text in (stderr, stdout):
        for line in reversed(text.strip().splitlines()):
            try:
                obj = json.loads(line)
                if obj.get("message"):
                    return obj["message"]
            except json.JSONDecodeError:
                if line.strip():
                    return line.strip()
    return f"speedtest exited with code {code}"


def run_speedtest(cfg: Config) -> dict:
    cmd = [
        cfg.speedtest_bin,
        "--accept-license",
        "--accept-gdpr",
        "--format=json",
        "--progress=no",
    ]
    if cfg.server_id:
        cmd += ["--server-id", cfg.server_id]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=cfg.timeout, check=False
        )
    except FileNotFoundError:
        return _failure(f"speedtest binary not found: {cfg.speedtest_bin}")
    except subprocess.TimeoutExpired:
        return _failure(f"speedtest timed out after {cfg.timeout}s")
    if proc.returncode != 0:
        return _failure(_error_message(proc.stdout, proc.stderr, proc.returncode))
    return parse_output(proc.stdout)


class AlreadyRunning(Exception):
    pass


def run_and_record(cfg: Config) -> dict:
    """Run one test, store it (failures too), and purge data past retention.

    A lock file stops the hourly cron run and the "Run now" button from overlapping.
    """
    lock_path = os.path.join(os.path.dirname(cfg.db_path) or ".", ".speedtest.lock")
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning("a speed test is already running")
        result = run_speedtest(cfg)
        conn = db.connect(cfg.db_path)
        try:
            db.insert_result(conn, result)
            db.purge_older_than(conn, cfg.retention_days)
        finally:
            conn.close()
        return result

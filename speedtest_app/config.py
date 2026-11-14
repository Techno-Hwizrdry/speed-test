"""Settings, read from environment variables so the container can override them."""

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Config:
    db_path: str = field(
        default_factory=lambda: os.environ.get("SPEEDTEST_DB", "/data/speedtest.db")
    )
    speedtest_bin: str = field(
        default_factory=lambda: os.environ.get("SPEEDTEST_BIN", "speedtest")
    )
    # Optional: pin a specific Ookla server id so results are comparable over time.
    server_id: str = field(
        default_factory=lambda: os.environ.get("SPEEDTEST_SERVER_ID", "")
    )
    timeout: int = field(
        default_factory=lambda: int(os.environ.get("SPEEDTEST_TIMEOUT", "120"))
    )
    # Two years, so this year can be compared with last year.
    retention_days: int = field(
        default_factory=lambda: int(os.environ.get("RETENTION_DAYS", "730"))
    )
    backup_dir: str = field(
        default_factory=lambda: os.environ.get("BACKUP_DIR", "/backups")
    )
    backup_keep: int = field(
        default_factory=lambda: int(os.environ.get("BACKUP_KEEP", "14"))
    )
    tz_name: str = field(
        default_factory=lambda: os.environ.get("TZ", "America/New_York")
    )

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.tz_name)

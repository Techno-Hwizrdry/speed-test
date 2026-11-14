"""Consistent online backup of the SQLite DB, keeping the newest N copies."""

import glob
import os
import sqlite3
import time

from .config import Config


def backup(cfg: Config) -> str:
    os.makedirs(cfg.backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(cfg.backup_dir, f"speedtest-{stamp}.db")
    src = sqlite3.connect(cfg.db_path)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)  # safe while the app is writing
    finally:
        dst.close()
        src.close()
    old = sorted(glob.glob(os.path.join(cfg.backup_dir, "speedtest-*.db")))[
        : -cfg.backup_keep
    ]
    for path in old:
        os.remove(path)
    return dest

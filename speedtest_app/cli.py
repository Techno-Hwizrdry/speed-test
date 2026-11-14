"""Command line entry points, used by cron:

python -m speedtest_app.cli run      # one speed test (hourly)
python -m speedtest_app.cli backup   # snapshot the DB (daily)
python -m speedtest_app.cli purge    # drop data older than RETENTION_DAYS
"""

import argparse
import random
import sys
import time

from . import backup, db, runner
from .config import Config


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="speedtest_app")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="run one speed test and store it")
    sub.add_parser("backup", help="write a DB snapshot to BACKUP_DIR")
    sub.add_parser("purge", help="delete results older than RETENTION_DAYS")
    demo = sub.add_parser(
        "seed-demo", help="fill the DB with fake history (for trying the UI)"
    )
    demo.add_argument("--days", type=int, default=730)
    args = p.parse_args(argv)
    cfg = Config()

    if args.cmd == "run":
        try:
            r = runner.run_and_record(cfg)
        except runner.AlreadyRunning as e:
            print(e, file=sys.stderr)
            return 1
        if r["ok"]:
            print(
                f"down {r['download_mbps']} Mbps, up {r['upload_mbps']} Mbps, ping {r['ping_ms']} ms, "
                f"server {r['server_name']} ({r['server_location']})"
            )
            return 0
        print("FAILED:", r["error"], file=sys.stderr)
        return 2
    if args.cmd == "backup":
        print(backup.backup(cfg))
        return 0
    if args.cmd == "purge":
        c = db.connect(cfg.db_path)
        print(f"deleted {db.purge_older_than(c, cfg.retention_days)} rows")
        return 0
    if args.cmd == "seed-demo":
        c = db.connect(cfg.db_path)
        now = int(time.time()) // 3600 * 3600
        rng = random.Random(1)
        for t in range(now - args.days * 86400, now, 3600):
            if rng.random() < 0.02:
                c.execute(
                    "INSERT INTO results (ts, ok, error) VALUES (?, 0, 'demo failure')",
                    (t,),
                )
                continue
            hour = time.localtime(t).tm_hour
            evening = 0.75 if 19 <= hour <= 23 else 1.0  # evening slowdown
            growth = 1 + (t - (now - args.days * 86400)) / (args.days * 86400) * 0.3
            c.execute(
                "INSERT INTO results (ts, ok, download_mbps, upload_mbps, ping_ms, jitter_ms, server_name, server_location) "
                "VALUES (?, 1, ?, ?, ?, ?, 'Demo Server', 'Demo City')",
                (
                    t,
                    round(rng.gauss(300, 30) * evening * growth, 2),
                    round(rng.gauss(20, 2) * growth, 2),
                    round(rng.gauss(14, 3), 1),
                    round(abs(rng.gauss(2, 1)), 1),
                ),
            )
        c.commit()
        print("seeded")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())

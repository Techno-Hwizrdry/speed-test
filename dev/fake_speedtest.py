#!/usr/bin/env python3
"""Stand-in for the Ookla CLI when developing on a machine without it.
Usage: SPEEDTEST_BIN=dev/fake_speedtest.py python -m speedtest_app.cli run"""

import json
import random
import sys
import time

if random.random() < 0.1:
    print(
        json.dumps(
            {
                "type": "log",
                "level": "error",
                "message": "Cannot read: Timeout occurred in connect.",
            }
        ),
        file=sys.stderr,
    )
    sys.exit(2)
time.sleep(1)
print(
    json.dumps(
        {
            "type": "result",
            "timestamp": "2026-11-14T00:00:00Z",
            "ping": {
                "jitter": round(random.uniform(0.5, 4), 3),
                "latency": round(random.uniform(8, 25), 3),
            },
            "download": {"bandwidth": int(random.uniform(250, 320) * 125000)},
            "upload": {"bandwidth": int(random.uniform(18, 22) * 125000)},
            "packetLoss": 0,
            "isp": "Example ISP",
            "server": {
                "id": 12345,
                "name": "Example Server",
                "location": "New York, NY",
            },
            "result": {
                "url": "https://www.speedtest.net/result/c/00000000-0000-0000-0000-000000000000"
            },
        }
    )
)

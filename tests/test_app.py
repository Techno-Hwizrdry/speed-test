import json
import os
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from speedtest_app import backup, create_app, db, runner, stats
from speedtest_app.config import Config

NY = ZoneInfo("America/New_York")
FAKE = os.path.join(os.path.dirname(__file__), "..", "dev", "fake_speedtest.py")


@pytest.fixture
def cfg(tmp_path):
    return Config(
        db_path=str(tmp_path / "t.db"),
        speedtest_bin=FAKE,
        backup_dir=str(tmp_path / "bk"),
        backup_keep=2,
    )


def test_parse_output_converts_bytes_to_mbps():
    out = json.dumps(
        {
            "type": "result",
            "download": {"bandwidth": 37_500_000},
            "upload": {"bandwidth": 2_500_000},
            "ping": {"latency": 10.5, "jitter": 1.2},
            "server": {"id": 1, "name": "S", "location": "L"},
        }
    )
    r = runner.parse_output('{"type":"log","message":"hi"}\n' + out)
    assert (
        r["ok"] == 1
        and r["download_mbps"] == 300.0
        and r["upload_mbps"] == 20.0
        and r["ping_ms"] == 10.5
    )


def test_failed_run_is_recorded(cfg):
    bad = Config(db_path=cfg.db_path, speedtest_bin="/nonexistent/speedtest")
    r = runner.run_and_record(bad)
    assert r["ok"] == 0 and "not found" in r["error"]
    assert (
        db.connect(cfg.db_path)
        .execute("SELECT COUNT(*) FROM results WHERE ok=0")
        .fetchone()[0]
        == 1
    )


def test_purge_keeps_two_years(cfg):
    c = db.connect(cfg.db_path)
    now = 1_800_000_000
    for days_ago in (10, 729, 731):
        db.insert_result(c, {"ts": now - days_ago * 86400, "ok": 1})
    assert db.purge_older_than(c, 730, now=now) == 1


def test_windows_and_dst_day():
    # rolling windows that end today
    w = stats.window_for("week", date(2026, 11, 17))
    assert (w.start, w.end) == (date(2026, 11, 11), date(2026, 11, 18))
    assert w.title() == "Nov 11 – Nov 17, 2026"
    w = stats.window_for("week", date(2026, 11, 17), -1)
    assert (w.start, w.end) == (date(2026, 11, 4), date(2026, 11, 11))
    m = stats.window_for("month", date(2026, 1, 15))
    assert (m.start, m.end) == (date(2025, 12, 17), date(2026, 1, 16))
    assert m.title() == "Dec 17, 2025 – Jan 15, 2026"
    assert stats.window_for("month", date(2026, 1, 15), -1).end == m.start
    y = stats.window_for("year", date(2026, 11, 17))
    assert (y.start, y.end) == (date(2025, 12, 1), date(2026, 12, 1))
    assert y.title() == "Dec 2025 – Nov 2026"
    assert stats.window_for("year", date(2026, 11, 17), -1).end == y.start
    assert stats.year_earlier(m).start == date(2024, 12, 17)
    # DST ends Nov 1 2026 in New York: that day has 25 hourly slots
    d = stats.window_for("day", date(2026, 11, 1))
    s = stats.build_series([], d, NY, datetime(2027, 1, 1, tzinfo=NY))
    assert len(s["labels"]) == 25


def test_failed_hour_is_a_gap_and_year_rolls_up():
    w = stats.window_for("day", date(2026, 11, 13))
    start, _ = w.bounds(NY)
    rows = [
        {
            "ts": start + 60,
            "ok": 1,
            "download_mbps": 100,
            "upload_mbps": 10,
            "ping_ms": 9,
        },
        {
            "ts": start + 3600 + 60,
            "ok": 0,
            "download_mbps": None,
            "upload_mbps": None,
            "ping_ms": None,
        },
        {
            "ts": start + 7200 + 60,
            "ok": 1,
            "download_mbps": 200,
            "upload_mbps": 20,
            "ping_ms": 11,
        },
    ]
    s = stats.build_series(rows, w, NY, datetime(2026, 11, 14, tzinfo=NY))
    assert s["down_avg"][:3] == [100, None, 200]
    assert s["summary"]["failures"] == 1 and s["summary"]["down"] == (150, 100, 200)
    y = stats.build_series(
        rows,
        stats.window_for("year", date(2026, 11, 13)),
        NY,
        datetime(2026, 12, 31, tzinfo=NY),
    )
    i = y["labels"].index("Nov 2026")
    assert (y["down_avg"][i], y["down_min"][i], y["down_max"][i]) == (150, 100, 200)


def test_rolling_week_month_and_year():
    """Data from Fri Nov 13 to Mon Nov 16 2026 evening, viewed on Nov 16."""
    now = datetime(2026, 11, 16, 22, 12, tzinfo=NY)
    rows = [
        {
            "ts": int(datetime(2026, 11, d, h, 7, tzinfo=NY).timestamp()),
            "ok": 1,
            "download_mbps": 999 if (d, h) == (14, 20) else 900 + d,
            "upload_mbps": 50,
            "ping_ms": 12,
        }
        for d in (13, 14, 15, 16)
        for h in range(22)
        if (d, h) >= (13, 15)
    ]

    def series(period, offset=0):
        w = stats.window_for(period, now.date(), offset)
        s, e = w.bounds(NY)
        return stats.build_series([r for r in rows if s <= r["ts"] < e], w, NY, now)

    week = series("week")  # the last 7 days: Tue Nov 10 to Mon Nov 16
    assert week["labels"] == [
        "Tue Nov 10",
        "Wed Nov 11",
        "Thu Nov 12",
        "Fri Nov 13",
        "Sat Nov 14",
        "Sun Nov 15",
        "Mon Nov 16",
    ]
    assert week["down_avg"][:3] == [None] * 3
    assert week["down_avg"][3] == 913 and week["down_avg"][5:] == [915, 916]
    assert 914 < week["down_avg"][4] < 999  # Sat average includes the spike
    assert series("week", -1)["down_avg"] == [None] * 7  # Nov 3 to Nov 9
    month = series("month")  # one point per day, the last 30 days
    assert month["labels"][0] == "Oct 18" and month["labels"][-1] == "Nov 16"
    assert len(month["labels"]) == 30
    assert month["line"] == "max" and month["down_avg"][-4:] == [913, 999, 915, 916]
    assert month["down_avg"][:-4] == [None] * 26
    year = series("year")  # Dec 2025 to Nov 2026
    assert year["labels"][0] == "Dec 2025" and year["labels"][-1] == "Nov 2026"
    assert len(year["labels"]) == 12
    assert [v for v in year["down_avg"] if v is not None] == [year["down_avg"][-1]]
    assert year["rollup"] and month["rollup"] and week["rollup"]


def test_pages_render(cfg, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["x"])
    runner.run_and_record(cfg)
    client = create_app(cfg).test_client()
    for q in (
        "",
        "?period=week",
        "?period=month&offset=-1",
        "?period=year&compare=1",
    ):
        assert client.get("/" + q).status_code == 200
    assert client.get("/panel?period=year").status_code == 200
    r = client.post("/run")
    assert r.status_code == 200 and r.headers["HX-Trigger"] == "refreshPanel"


def test_backup_rotates(cfg):
    db.connect(cfg.db_path).close()
    import time as t

    paths = []
    for _ in range(3):
        paths.append(backup.backup(cfg))
        t.sleep(1.1)
    assert sorted(os.listdir(cfg.backup_dir)) == sorted(
        os.path.basename(p) for p in paths[1:]
    )


def test_runs_pagination(cfg):
    c = db.connect(cfg.db_path)
    for i in range(30):
        db.insert_result(c, {"ts": 1_800_000_000 + i * 3600, "ok": 0, "error": f"e{i}"})
    client = create_app(cfg).test_client()
    page1 = client.get("/runs").get_data(as_text=True)
    assert (
        page1.count('class="failed"') == 24
        and "Older" in page1
        and "Newer" not in page1
    )
    page2 = client.get("/runs?page=2").get_data(as_text=True)
    assert (
        page2.count('class="failed"') == 6 and "Newer" in page2 and "Older" not in page2
    )
    assert "e29" in page1 and "e0" in page2  # newest first


def test_table_follows_view(cfg):
    """Day lists every run; week, month and year list each day's or month's highs."""
    c = db.connect(cfg.db_path)
    now = datetime.now(NY)
    today = now.date()
    for days_ago, hour, down in ((0, 0, 100), (0, 0, 300), (2, 1, 200), (40, 1, 50)):
        d = today - timedelta(days=days_ago)
        ts = datetime(d.year, d.month, d.day, hour, 7, tzinfo=NY).timestamp()
        db.insert_result(
            c,
            {
                "ts": int(ts),
                "ok": 1,
                "download_mbps": down,
                "upload_mbps": down / 10,
                "ping_ms": down / 20,
            },
        )
    client = create_app(cfg).test_client()

    day = client.get("/panel?period=day").get_data(as_text=True)
    assert (
        "Recent runs" in day and day.count("<tr>") == 1 + 4
    )  # every run, newest first

    week = client.get("/panel?period=week").get_data(as_text=True)
    assert 'hx-swap-oob="true"' in week and "Daily highs" in week
    body = week[week.index("Daily highs") :]
    days = {today, today - timedelta(days=2)}
    assert body.count("<tr>") == 1 + len(days)  # header + days with runs only
    first = body[body.index("<tbody>") :]
    assert today.strftime("%a %b %-d") in first.split("</tr>")[0]
    assert "<td>300.0</td>" in first.split("</tr>")[0]  # the day's highest

    month = client.get("/?period=month").get_data(as_text=True)
    body = month[month.index("Daily highs") :]
    assert body.count("<tr>") == 1 + 2  # only days with runs; day 40 is outside

    year = client.get("/?period=year").get_data(as_text=True)
    body = year[year.index("Monthly highs") :]
    months = {
        (d.year, d.month) for d in (today - timedelta(days=n) for n in (0, 2, 40))
    }
    assert body.count("<tr>") == 1 + len(months)  # only months with runs
    assert "<td>300.0</td>" in body.split("</tr>")[1]  # this month's highest

    # "Run test now" answers with the table for the view the browser is on
    run = client.post("/run", headers={"HX-Current-URL": "http://pi/?period=year"})
    assert "Monthly highs" in run.get_data(as_text=True)


def test_column_help_tooltips(cfg):
    client = create_app(cfg).test_client()
    home = client.get("/").get_data(as_text=True)
    assert 'id="tip"' in home and 'aria-label="What does Jitter mean?"' in home
    month = client.get("/panel?period=month").get_data(as_text=True)
    assert "finished successfully that day." in month
    year = client.get("/panel?period=year").get_data(as_text=True)
    assert "finished successfully that month." in year


def test_export_csv_covers_the_selected_window(cfg):
    """Export holds every run in the view's window, not just one table page."""
    import csv
    import io

    c = db.connect(cfg.db_path)
    today = datetime.now(NY).date()
    for days_ago in (0, 0, 2, 40, 400):
        d = today - timedelta(days=days_ago)
        ts = datetime(d.year, d.month, d.day, 0, 7, tzinfo=NY).timestamp()
        db.insert_result(
            c,
            {
                "ts": int(ts),
                "ok": 1,
                "download_mbps": 100,
                "upload_mbps": 10,
                "server_name": "S",
            },
        )
    db.insert_result(
        c,
        {
            "ts": int(
                datetime(
                    today.year, today.month, today.day, 0, 30, tzinfo=NY
                ).timestamp()
            ),
            "ok": 0,
            "error": "boom",
        },
    )
    for i in range(30):  # more runs today than one table page holds
        ts = datetime(today.year, today.month, today.day, 0, 0, i, tzinfo=NY)
        db.insert_result(
            c,
            {
                "ts": int(ts.timestamp()),
                "ok": 1,
                "download_mbps": 1,
                "upload_mbps": 1,
            },
        )
    client = create_app(cfg).test_client()

    def export(q):
        r = client.get("/export" + q)
        assert r.status_code == 200 and r.mimetype == "text/csv"
        assert "attachment" in r.headers["Content-Disposition"]
        return list(csv.DictReader(io.StringIO(r.get_data(as_text=True))))

    day = export("?period=day")  # just today, every run on all table pages
    assert len(day) == 2 + 1 + 30
    assert {r["status"] for r in day} == {"ok", "failed"}
    assert any(r["error"] == "boom" for r in day)
    assert [r["time"] for r in day] == sorted(r["time"] for r in day)
    # week, month and year: one row per day (or month) with runs, like the table
    week = export("?period=week")
    two_ago = today - timedelta(days=2)
    assert [r["day"] for r in week] == [str(two_ago), str(today)]
    assert week[1]["highest_down_mbps"] == "100.0" and week[1]["runs"] == "32"
    assert [r["day"] for r in export("?period=month")] == [str(two_ago), str(today)]
    months = sorted(
        {(today - timedelta(days=n)).strftime("%Y-%m") for n in (0, 2, 40)}
    )  # 400 days ago is outside
    assert [r["month"] for r in export("?period=year")] == months
    assert len(export("?period=day&offset=-2")) == 1
    assert (
        f"speedtest-day-{today}.csv"
        in client.get("/export").headers["Content-Disposition"]
    )

    panel = client.get("/panel?period=week&offset=-1").get_data(as_text=True)
    assert 'href="/export?period=week&amp;offset=-1"' in panel
    panel = client.get("/panel?period=day&offset=-1").get_data(as_text=True)
    assert 'href="/export?period=day&amp;offset=-1"' in panel

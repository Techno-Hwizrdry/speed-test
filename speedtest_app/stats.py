"""Turns raw hourly results into chart series for a day, week, month or year.

The day view uses one slot per hour; a failed or missing run leaves the slot
empty (None), which Chart.js draws as a gap. Longer views roll up to average,
min and max per slot: the week by day, the month by day, the year by month.
The month view draws each day's highest result instead of its average.

Week, month and year are rolling windows that end today: the last 7 days, the
last 30 days, and the last 12 months (this month included).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dtime
from typing import Any
from zoneinfo import ZoneInfo

PERIODS = ("day", "week", "month", "year")

# One chart point per this much time, for each view.
GRANULARITY = {"day": "hour", "week": "day", "month": "day", "year": "month"}
# Which per-slot value the main line shows, for each view.
LINE = {"month": "max"}


@dataclass
class Window:
    period: str
    start: date  # inclusive, local date
    end: date  # exclusive, local date

    def bounds(self, tz: ZoneInfo) -> tuple[int, int]:
        s = datetime.combine(self.start, dtime(), tzinfo=tz)
        e = datetime.combine(self.end, dtime(), tzinfo=tz)
        return int(s.timestamp()), int(e.timestamp())

    def title(self) -> str:
        last = self.end - timedelta(days=1)
        if self.period == "day":
            return self.start.strftime("%A, %B %-d, %Y")
        if self.period == "year":
            return f"{self.start.strftime('%b %Y')} – {last.strftime('%b %Y')}"
        fmt = "%b %-d" if self.start.year == last.year else "%b %-d, %Y"
        return f"{self.start.strftime(fmt)} – {last.strftime('%b %-d, %Y')}"


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


# Length in days of the rolling week and month windows.
ROLLING_DAYS = {"week": 7, "month": 30}


def window_for(period: str, today: date, offset: int = 0) -> Window:
    """offset 0 is the window ending today, -1 the one before it, and so on."""
    if period == "day":
        s = today + timedelta(days=offset)
        return Window(period, s, s + timedelta(days=1))
    if period in ROLLING_DAYS:
        n = ROLLING_DAYS[period]
        e = today + timedelta(days=1 + offset * n)
        return Window(period, e - timedelta(days=n), e)
    if period == "year":  # 12 calendar months, ending with this month
        e = _add_months(today.replace(day=1), 1 + offset * 12)
        return Window(period, _add_months(e, -12), e)
    raise ValueError(f"unknown period {period!r}")


def _year_back(d: date) -> date:
    if d.month == 2 and d.day == 29:
        return date(d.year - 1, 2, 28)
    return d.replace(year=d.year - 1)


def year_earlier(w: Window) -> Window:
    """The same period one year back, for the comparison overlay."""
    if w.period == "week":  # 52 weeks back keeps the same weekdays
        back = timedelta(weeks=52)
        return Window("week", w.start - back, w.end - back)
    if w.period == "year":
        return Window("year", _add_months(w.start, -12), _add_months(w.end, -12))
    s = _year_back(w.start)
    return Window(w.period, s, s + (w.end - w.start))


def _agg(values: list[float]) -> tuple:
    if not values:
        return None, None, None
    return (
        round(sum(values) / len(values), 2),
        round(min(values), 2),
        round(max(values), 2),
    )


def table_rows(series: dict, period: str, tz: ZoneInfo) -> list[dict]:
    """One row per chart point, newest first: the slot's highest download and
    upload and its lowest ping. Month leaves out days with no runs."""
    fmt = "%B %Y" if series["granularity"] == "month" else "%a %b %-d"
    rows = [
        {
            "label": datetime.fromtimestamp(ts, tz).strftime(fmt),
            "down": series["down_max"][i],
            "up": series["up_max"][i],
            "ping": series["ping_min"][i],
            "runs": series["count"][i],
        }
        for i, ts in enumerate(series["starts"])
    ]
    if period == "month":
        rows = [r for r in rows if r["runs"]]
    return rows[::-1]


def build_series(
    rows, w: Window, tz: ZoneInfo, now: datetime, granularity: str = "auto"
) -> dict:
    """rows: iterables with ts, ok, download_mbps, upload_mbps, ping_ms."""
    if granularity == "auto":
        granularity = GRANULARITY[w.period]
    start_ts, end_ts = w.bounds(tz)
    now_ts = int(now.timestamp())

    # Build the list of slots: (key, label)
    slots: list[tuple] = []
    if granularity == "hour":
        t = start_ts
        while t < end_ts:
            local = datetime.fromtimestamp(t, tz)
            if w.period == "day":
                label = local.strftime("%-I %p")
            elif w.period == "week":
                label = local.strftime("%a %-I %p")
            else:
                label = local.strftime("%b %-d %-I %p")
            slots.append((t // 3600, label, t))
            t += 3600
    elif granularity == "day":
        d = w.start
        while d < w.end:
            slots.append(
                (
                    d,
                    d.strftime("%a %b %-d" if w.period == "week" else "%b %-d"),
                    int(datetime.combine(d, dtime(), tzinfo=tz).timestamp()),
                )
            )
            d += timedelta(days=1)
    elif granularity == "week":  # weeks start on Monday, clipped to the window
        d = w.start - timedelta(days=w.start.weekday())
        while d < w.end:
            first = max(d, w.start)
            slots.append(
                (
                    d,
                    "Wk of " + first.strftime("%b %-d"),
                    int(datetime.combine(first, dtime(), tzinfo=tz).timestamp()),
                )
            )
            d += timedelta(weeks=1)
    elif granularity == "month":
        d = w.start.replace(day=1)
        while d < w.end:
            slots.append(
                (
                    (d.year, d.month),
                    d.strftime("%b %Y"),
                    int(datetime.combine(d, dtime(), tzinfo=tz).timestamp()),
                )
            )
            d = _add_months(d, 1)
    else:
        raise ValueError(f"unknown granularity {granularity!r}")

    def key_of(ts: int):
        if granularity == "hour":
            return ts // 3600
        d = datetime.fromtimestamp(ts, tz).date()
        if granularity == "day":
            return d
        if granularity == "week":
            return d - timedelta(days=d.weekday())
        return (d.year, d.month)

    buckets: dict = {}
    runs = failures = 0
    all_down: list[float] = []
    all_up: list[float] = []
    all_ping: list[float] = []
    for r in rows:
        runs += 1
        if not r["ok"]:
            failures += 1
            continue
        b = buckets.setdefault(key_of(r["ts"]), ([], [], []))
        for lst, total, v in (
            (b[0], all_down, r["download_mbps"]),
            (b[1], all_up, r["upload_mbps"]),
            (b[2], all_ping, r["ping_ms"]),
        ):
            if v is not None:
                lst.append(v)
                total.append(v)

    out: dict[str, Any] = {
        k: []
        for k in (
            "labels",
            "down_avg",
            "down_min",
            "down_max",
            "up_avg",
            "up_min",
            "up_max",
            "ping_avg",
            "ping_min",
            "count",
            "starts",
        )
    }
    for key, label, slot_ts in slots:
        if slot_ts > now_ts:  # don't draw the future
            break
        down, up, ping = buckets.get(key, ([], [], []))
        da, dmin, dmax = _agg(down)
        ua, umin, umax = _agg(up)
        out["labels"].append(label)
        out["down_avg"].append(da)
        out["down_min"].append(dmin)
        out["down_max"].append(dmax)
        out["up_avg"].append(ua)
        out["up_min"].append(umin)
        out["up_max"].append(umax)
        pa, pmin, _ = _agg(ping)
        out["ping_avg"].append(pa)
        out["ping_min"].append(pmin)
        out["count"].append(len(down))  # successful runs in this slot
        out["starts"].append(slot_ts)

    out["line"] = LINE.get(w.period, "avg")
    if out["line"] == "max":
        out["down_avg"], out["up_avg"] = out["down_max"], out["up_max"]
    out["granularity"] = granularity
    out["rollup"] = granularity != "hour"
    out["summary"] = {
        "runs": runs,
        "failures": failures,
        "down": _agg(all_down),
        "up": _agg(all_up),
        "ping": _agg(all_ping),
    }
    return out

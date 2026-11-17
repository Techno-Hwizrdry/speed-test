"""Turns raw hourly results into chart series for a day, week, month or year.

The day view uses one slot per hour; a failed or missing run leaves the slot
empty (None), which Chart.js draws as a gap. Longer views roll up to average,
min and max per slot: the week by day, the month by day, the year by month.
The month view draws each day's highest result instead of its average.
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
        if self.period == "day":
            return self.start.strftime("%A, %B %-d, %Y")
        if self.period == "week":
            last = self.end - timedelta(days=1)
            return f"{self.start.strftime('%b %-d')} – {last.strftime('%b %-d, %Y')}"
        if self.period == "month":
            return self.start.strftime("%B %Y")
        return str(self.start.year)


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def window_for(period: str, today: date, offset: int = 0) -> Window:
    """offset 0 is the current period, -1 the previous one, and so on."""
    if period == "day":
        s = today + timedelta(days=offset)
        return Window(period, s, s + timedelta(days=1))
    if period == "week":  # weeks start on Monday
        s = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
        return Window(period, s, s + timedelta(days=7))
    if period == "month":
        s = _add_months(today.replace(day=1), offset)
        return Window(period, s, _add_months(s, 1))
    if period == "year":
        s = date(today.year + offset, 1, 1)
        return Window(period, s, date(s.year + 1, 1, 1))
    raise ValueError(f"unknown period {period!r}")


def year_earlier(w: Window) -> Window:
    """The same period one year back, for the comparison overlay."""
    if w.period == "day":
        s = (
            w.start.replace(year=w.start.year - 1)
            if not (w.start.month == 2 and w.start.day == 29)
            else date(w.start.year - 1, 2, 28)
        )
        return Window("day", s, s + timedelta(days=1))
    if w.period == "week":  # 52 weeks back keeps the same weekday
        return Window(
            "week", w.start - timedelta(weeks=52), w.end - timedelta(weeks=52)
        )
    if w.period == "month":
        return Window("month", _add_months(w.start, -12), _add_months(w.end, -12))
    return Window("year", date(w.start.year - 1, 1, 1), date(w.start.year, 1, 1))


def _agg(values: list[float]) -> tuple:
    if not values:
        return None, None, None
    return (
        round(sum(values) / len(values), 2),
        round(min(values), 2),
        round(max(values), 2),
    )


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
        out["ping_avg"].append(_agg(ping)[0])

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

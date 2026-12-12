"""Home internet speed test dashboard."""

import csv
import io
import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

from flask import (
    Flask,
    Response,
    make_response,
    render_template,
    request,
    url_for,
)

from . import db, runner, stats
from .config import Config

# Recent runs page size for the day view; the other views show one row per
# chart point instead (see table_context).
RUNS_PER_PAGE = 24

# Day view CSV export columns: local time and status, then the rest of db.COLUMNS.
EXPORT_HEADER = (
    "time",
    "status",
    "download_mbps",
    "upload_mbps",
    "ping_ms",
    "jitter_ms",
    "packet_loss",
    "server_id",
    "server_name",
    "server_location",
    "isp",
    "result_url",
    "error",
)


def create_app(cfg: Config | None = None) -> Flask:
    app = Flask(__name__)
    cfg = cfg or Config()
    app.config["SPEEDTEST"] = cfg

    def conn():
        return db.connect(cfg.db_path)

    def view_params(args=None):
        args = request.args if args is None else args
        period = args.get("period", "day")
        if period not in stats.PERIODS:
            period = "day"
        try:
            offset = min(0, int(args.get("offset", 0)))
        except ValueError:
            offset = 0
        compare = args.get("compare") == "1"
        return period, offset, compare

    def window_series(period: str, offset: int):
        now = datetime.now(cfg.tz)
        w = stats.window_for(period, now.date(), offset)
        c = conn()
        try:
            rows = db.rows_between(c, *w.bounds(cfg.tz))
        finally:
            c.close()
        return w, now, stats.build_series(rows, w, cfg.tz, now)

    def panel_context():
        period, offset, compare = view_params()
        w, now, series = window_series(period, offset)
        c = conn()
        try:
            if compare:
                prev = stats.year_earlier(w)
                prev_series = stats.build_series(
                    db.rows_between(c, *prev.bounds(cfg.tz)),
                    prev,
                    cfg.tz,
                    now,
                )
                n = len(series["labels"])
                pad = lambda xs: (xs + [None] * n)[:n]
                series["prev_down_avg"] = pad(prev_series["down_avg"])
                series["prev_up_avg"] = pad(prev_series["up_avg"])
                series["prev_title"] = prev.title()
        finally:
            c.close()

        def link(**changes):
            p = {
                "period": period,
                "offset": offset,
                "compare": "1" if compare else None,
            }
            p.update(changes)
            return url_for(
                "panel",
                **{
                    k: v
                    for k, v in p.items()
                    if v not in (None, "", 0) or k == "period"
                },
            )

        def page(**changes):
            return link(**changes).replace("/panel", "/", 1)

        return {
            "period": period,
            "offset": offset,
            "compare": compare,
            "title": w.title(),
            "series": series,
            "series_json": json.dumps(series),
            "link": link,
            "page": page,
            "export_url": url_for(
                "export",
                period=period,
                offset=offset if offset else None,
            ),
            "periods": stats.PERIODS,
        }

    def table_context(period: str, offset: int, series=None) -> dict:
        """The table under the chart: every run for the day view, otherwise
        one row per chart point (a day, or a month for the year view) with
        its highest download and upload."""
        if period == "day":
            return runs_context()
        if series is None:
            series = window_series(period, offset)[2]
        return {
            "period_rows": stats.table_rows(series, cfg.tz),
            "row_unit": series["granularity"],
        }

    def runs_context(page: int = 1) -> dict:
        """One page of the Recent runs table, newest first."""
        size = RUNS_PER_PAGE
        page = max(1, page)
        c = conn()
        try:
            # one extra row tells us whether an older page exists
            rows = db.recent(c, size + 1, (page - 1) * size)
        finally:
            c.close()
        runs = [
            dict(r) | {"local": datetime.fromtimestamp(r["ts"], cfg.tz)}
            for r in rows[:size]
        ]
        return {
            "runs": runs,
            "runs_page": page,
            "has_older": len(rows) > size,
        }

    def current_view() -> tuple[str, int]:
        """The view the page is on, from the URL htmx reports (kept by hx-push-url)."""
        query = parse_qs(urlparse(request.headers.get("HX-Current-URL", "")).query)
        period, offset, _ = view_params({k: v[0] for k, v in query.items()})
        return period, offset

    @app.get("/")
    def index():
        ctx = panel_context()
        return render_template(
            "index.html",
            **table_context(ctx["period"], ctx["offset"], ctx["series"]),
            **ctx,
        )

    @app.get("/panel")
    def panel():
        # The table follows the view, so send it along (out of band).
        ctx = panel_context()
        return render_template("_panel.html", **ctx) + render_template(
            "_runs.html",
            **table_context(ctx["period"], ctx["offset"], ctx["series"]),
            oob=True,
        )

    @app.get("/runs")
    def runs():
        return render_template(
            "_runs.html", **runs_context(request.args.get("page", 1, type=int))
        )

    @app.get("/export")
    def export():
        """The selected window as CSV, oldest first, matching the table under
        the chart: every run for the day view, otherwise one row per day (or
        month, for the year view) with its highs, as in the table."""
        period, offset, _ = view_params()
        w, _, series = window_series(period, offset)
        last = w.end - timedelta(days=1)
        span = str(w.start) if w.start == last else f"{w.start}_to_{last}"
        name = f"speedtest-{period}-{span}"
        out = io.StringIO()
        writer = csv.writer(out)
        if period == "day":
            c = conn()
            try:
                rows = db.rows_between(c, *w.bounds(cfg.tz))
            finally:
                c.close()
            writer.writerow(EXPORT_HEADER)
            for r in rows:
                writer.writerow(
                    [
                        datetime.fromtimestamp(r["ts"], cfg.tz).isoformat(),
                        "ok" if r["ok"] else "failed",
                        *(r[k] for k in db.COLUMNS[2:]),
                    ]
                )
        else:
            unit = series["granularity"]  # "day" or "month"
            fmt = "%Y-%m" if unit == "month" else "%Y-%m-%d"
            writer.writerow(
                (unit, "highest_down_mbps", "highest_up_mbps", "lowest_ping_ms", "runs")
            )
            for i, ts in enumerate(series["starts"]):
                if series["count"][i]:  # like the table, skip slots with no runs
                    writer.writerow(
                        [
                            datetime.fromtimestamp(ts, cfg.tz).strftime(fmt),
                            series["down_max"][i],
                            series["up_max"][i],
                            series["ping_min"][i],
                            series["count"][i],
                        ]
                    )
        return Response(
            out.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
        )

    @app.post("/run")
    def run_now():
        message = None
        try:
            result = runner.run_and_record(cfg)
            if not result["ok"]:
                message = "Test failed: " + (result.get("error") or "unknown error")
        except runner.AlreadyRunning:
            message = "A test is already running. Try again in a minute."
        resp = make_response(
            render_template(
                "_runs.html", **table_context(*current_view()), message=message
            )
        )
        resp.headers["HX-Trigger"] = "refreshPanel"
        return resp

    @app.get("/healthz")
    def healthz():
        c = conn()
        try:
            c.execute("SELECT 1")
        finally:
            c.close()
        return "ok"

    return app

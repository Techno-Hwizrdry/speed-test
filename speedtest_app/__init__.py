"""Home internet speed test dashboard."""

import json
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from flask import Flask, make_response, render_template, request, url_for

from . import db, runner, stats
from .config import Config

# Recent runs page size for each view: hours in a day, days in a week/month, months in a year.
RUNS_PER_PAGE = {"day": 24, "week": 7, "month": 30, "year": 12}


def create_app(cfg: Config | None = None) -> Flask:
    app = Flask(__name__)
    cfg = cfg or Config()
    app.config["SPEEDTEST"] = cfg

    def conn():
        return db.connect(cfg.db_path)

    def view_params():
        period = request.args.get("period", "day")
        if period not in stats.PERIODS:
            period = "day"
        try:
            offset = min(0, int(request.args.get("offset", 0)))
        except ValueError:
            offset = 0
        compare = request.args.get("compare") == "1"
        gran = request.args.get("gran", "day")
        if gran not in ("day", "week"):
            gran = "day"
        return period, offset, compare, gran

    def panel_context():
        period, offset, compare, gran = view_params()
        now = datetime.now(cfg.tz)
        w = stats.window_for(period, now.date(), offset)
        granularity = gran if period == "year" else "hour"
        c = conn()
        try:
            series = stats.build_series(
                db.rows_between(c, *w.bounds(cfg.tz)), w, cfg.tz, now, granularity
            )
            if compare:
                prev = stats.year_earlier(w)
                prev_series = stats.build_series(
                    db.rows_between(c, *prev.bounds(cfg.tz)),
                    prev,
                    cfg.tz,
                    now,
                    granularity,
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
                "gran": gran if period == "year" else None,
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
            "gran": gran,
            "title": w.title(),
            "series": series,
            "series_json": json.dumps(series),
            "link": link,
            "page": page,
            "periods": stats.PERIODS,
        }

    def runs_context(period: str, page: int = 1) -> dict:
        """One page of the Recent runs table, newest first, sized for the view."""
        size = RUNS_PER_PAGE.get(period, RUNS_PER_PAGE["day"])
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
            "runs_period": period,
            "has_older": len(rows) > size,
        }

    def current_period() -> str:
        """The view the page is on, from the URL htmx reports (kept by hx-push-url)."""
        query = parse_qs(urlparse(request.headers.get("HX-Current-URL", "")).query)
        return query.get("period", ["day"])[0]

    @app.get("/")
    def index():
        return render_template(
            "index.html", **runs_context(view_params()[0]), **panel_context()
        )

    @app.get("/panel")
    def panel():
        # The table's page size follows the view, so send it along (out of band).
        return render_template("_panel.html", **panel_context()) + render_template(
            "_runs.html", **runs_context(view_params()[0]), oob=True
        )

    @app.get("/runs")
    def runs():
        return render_template(
            "_runs.html",
            **runs_context(
                request.args.get("period", "day"), request.args.get("page", 1, type=int)
            ),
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
                "_runs.html", **runs_context(current_period()), message=message
            )
        )
        resp.headers["HX-Trigger"] = "refreshPanel"
        return resp

    @app.get("/healthz")
    def healthz():
        c = conn()
        c.execute("SELECT 1")
        c.close()
        return "ok"

    return app

"""One-page HTML dashboard: recent jobs, failures, stage timings, top clips and strategy comparison.

    .venv/bin/python -m ytclipper.dashboard      # writes output/dashboard.html
"""

import html

from . import jobs
from .config import OUT
from .report import strategy_table

CSS = """body{font-family:system-ui,sans-serif;margin:24px;color:#1d1d1f}h1{margin:0 0 4px}
h2{margin-top:28px;border-bottom:2px solid #0b3d91;color:#0b3d91}table{border-collapse:collapse;width:100%;
font-size:14px}th,td{border:1px solid #d5dbe5;padding:5px 8px;text-align:left}th{background:#eef2f9}
.cards{display:flex;gap:12px}.card{border:1px solid #d5dbe5;border-radius:8px;padding:10px 16px}
.card b{font-size:24px;display:block}.failed{color:#b3261e;font-weight:600}.done{color:#1e7d43}"""


def table(rows, cols) -> str:
    if not rows:
        return "<p>No data yet.</p>"
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(
        f"<td class='{html.escape(str(r[c]))}'>{html.escape(str(r[c] if r[c] is not None else ''))}</td>"
        for c in cols) + "</tr>" for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def build(db) -> str:
    one = lambda q: db.execute(q).fetchone()[0]  # noqa: E731
    cards = {"Clips made": one("SELECT COUNT(*) FROM clips"),
             "Uploaded": one("SELECT COUNT(*) FROM clips WHERE status='uploaded'"),
             "Failed stages": one("SELECT COUNT(*) FROM jobs WHERE status='failed'"),
             "Total views": one("SELECT COALESCE(SUM(views),0) FROM stats s WHERE fetched_at="
                                "(SELECT MAX(fetched_at) FROM stats WHERE youtube_id=s.youtube_id)")}
    recent = db.execute("SELECT finished_at, video_id, campaign, stage, status, attempts, seconds, error FROM jobs "
                        "ORDER BY started_at DESC LIMIT 25").fetchall()
    timing = db.execute("SELECT stage, COUNT(*) AS runs, ROUND(AVG(seconds),1) AS avg_seconds FROM jobs "
                        "WHERE status='done' GROUP BY stage").fetchall()
    rows, strat = strategy_table(db)
    top = sorted(rows, key=lambda r: r["views"] or 0, reverse=True)[:15]
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>YT Clipper dashboard</title>"
            f"<style>{CSS}</style></head><body><h1>YT Clipper dashboard</h1><p>Updated {jobs.now()} UTC</p>"
            "<div class='cards'>" + "".join(f"<div class='card'><b>{v}</b>{k}</div>" for k, v in cards.items())
            + "</div><h2>Top clips</h2>" + table(top, ["title", "campaign", "hook_style", "model", "views",
                                                        "avg_view_pct", "youtube_id"])
            + "<h2>What works (strategy comparison)</h2>"
            + table(strat, ["by", "group", "clips", "avg_views", "avg_retention_pct", "enough_data"])
            + "<h2>Average stage time</h2>" + table(timing, ["stage", "runs", "avg_seconds"])
            + "<h2>Recent jobs</h2>" + table(recent, ["finished_at", "video_id", "campaign", "stage", "status",
                                                       "attempts", "seconds", "error"])
            + "</body></html>")


def main():
    out = OUT / "dashboard.html"
    OUT.mkdir(exist_ok=True)
    out.write_text(build(jobs.connect()), encoding="utf-8")
    print(f"Dashboard: {out}")


if __name__ == "__main__":
    main()

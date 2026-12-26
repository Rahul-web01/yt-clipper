"""Which strategies work? Compare clips by model, hook style, length and layout using the latest stats.

    .venv/bin/python -m ytclipper.report
"""

from . import jobs

LATEST = """
SELECT c.*, s.views, s.avg_view_pct FROM clips c
JOIN stats s ON s.youtube_id = c.youtube_id
WHERE s.fetched_at = (SELECT MAX(fetched_at) FROM stats WHERE youtube_id = c.youtube_id)
"""


def length_bucket(d) -> str:
    d = d or 0
    return "<30s" if d < 30 else "30-45s" if d < 45 else "45-60s" if d < 60 else "60s+"


def compare(rows, key_fn, label: str, min_n: int = 3):
    """Average views and retention per group; groups with fewer than min_n clips are marked as too small."""
    groups = {}
    for r in rows:
        groups.setdefault(key_fn(r) or "unknown", []).append(r)
    out = []
    for k, rs in groups.items():
        views = sum(r["views"] or 0 for r in rs) / len(rs)
        pct = [r["avg_view_pct"] for r in rs if r["avg_view_pct"] is not None]
        out.append({"by": label, "group": k, "clips": len(rs), "avg_views": round(views, 1),
                    "avg_retention_pct": round(sum(pct) / len(pct), 1) if pct else None,
                    "enough_data": len(rs) >= min_n})
    return sorted(out, key=lambda x: x["avg_views"], reverse=True)


def strategy_table(db):
    rows = db.execute(LATEST).fetchall()
    result = []
    for label, fn in (("hook style", lambda r: r["hook_style"]), ("model", lambda r: r["model"]),
                      ("length", lambda r: length_bucket(r["duration"])), ("layout", lambda r: r["layout"]),
                      ("campaign", lambda r: r["campaign"])):
        result += compare(rows, fn, label)
    return rows, result


def main():
    rows, table = strategy_table(jobs.connect())
    if not rows:
        print("No stats yet. Upload clips with upload.py, then run: .venv/bin/python -m ytclipper.stats")
        return
    print(f"{len(rows)} Shorts with stats\n")
    for r in table:
        note = "" if r["enough_data"] else "  (too few clips to trust)"
        print(f"{r['by']:<11} {r['group']:<34} n={r['clips']:<4} views={r['avg_views']:<8} "
              f"retention={r['avg_retention_pct']}%{note}")


if __name__ == "__main__":
    main()

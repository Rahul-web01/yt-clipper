"""Daily job: pull views and watch time for every uploaded Short into the job database.

    .venv/bin/python -m ytclipper.stats            # all channels that have uploads
Uses the logins saved by upload.py (needs the yt-analytics.readonly scope: run upload.py login again once).
"""

from datetime import date, timedelta

from . import jobs


def fetch_channel(db, channel: str, ids: list[str]) -> int:
    import upload  # root-level script holding the OAuth helpers
    from googleapiclient.discovery import build

    yt = upload.youtube_for(channel)
    analytics = build("youtubeAnalytics", "v2", credentials=yt._http.credentials, cache_discovery=False)
    today, n = jobs.now()[:10], 0
    for i in range(0, len(ids), 50):  # Data API: 50 ids per call
        batch = ids[i:i + 50]
        stats = {v["id"]: v["statistics"] for v in
                 yt.videos().list(part="statistics", id=",".join(batch)).execute().get("items", [])}
        rows = analytics.reports().query(
            ids="channel==MINE", startDate="2020-01-01", endDate=(date.today() + timedelta(days=1)).isoformat(),
            metrics="averageViewDuration,averageViewPercentage", dimensions="video",
            filters="video==" + ",".join(batch)).execute().get("rows", [])
        watch = {r[0]: (r[1], r[2]) for r in rows}
        for vid, s in stats.items():
            avg_s, avg_pct = watch.get(vid, (None, None))
            db.execute("INSERT OR REPLACE INTO stats VALUES (?,?,?,?,?,?,?)",
                       (vid, today, int(s.get("viewCount", 0)), int(s.get("likeCount", 0)),
                        int(s.get("commentCount", 0)), avg_s, avg_pct))
            n += 1
    db.commit()
    return n


def main():
    db = jobs.connect()
    channels = {}
    for r in db.execute("SELECT channel, youtube_id FROM clips WHERE status='uploaded' AND youtube_id IS NOT NULL"):
        channels.setdefault(r["channel"], []).append(r["youtube_id"])
    if not channels:
        print("No uploaded clips in the job database yet.")
    for ch, ids in channels.items():
        try:
            print(f"{ch}: saved stats for {fetch_channel(db, ch, ids)} Shorts")
        except SystemExit as e:
            print(f"{ch}: {e}")


if __name__ == "__main__":
    main()

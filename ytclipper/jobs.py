"""Job database (SQLite): stage status with retries, finished clips, upload state and view stats."""

import json
import sqlite3
import time
from datetime import datetime, timezone

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  video_id TEXT, campaign TEXT, name TEXT, stage TEXT, status TEXT, attempts INTEGER DEFAULT 0,
  error TEXT, seconds REAL, started_at TEXT, finished_at TEXT,
  PRIMARY KEY (video_id, campaign, name, stage));
CREATE TABLE IF NOT EXISTS clips (
  path TEXT PRIMARY KEY, video_id TEXT, campaign TEXT, name TEXT, title TEXT, model TEXT, hook TEXT,
  hook_style TEXT, duration REAL, segments TEXT, layout TEXT, status TEXT DEFAULT 'ready',
  youtube_id TEXT, channel TEXT, created_at TEXT, uploaded_at TEXT);
CREATE TABLE IF NOT EXISTS stats (
  youtube_id TEXT, fetched_at TEXT, views INTEGER, likes INTEGER, comments INTEGER,
  avg_view_seconds REAL, avg_view_pct REAL, PRIMARY KEY (youtube_id, fetched_at));
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def stage_status(db, key: tuple, stage: str):
    row = db.execute("SELECT status FROM jobs WHERE video_id=? AND campaign=? AND name=? AND stage=?",
                     (*key, stage)).fetchone()
    return row["status"] if row else None


def run_stage(db, key: tuple, stage: str, fn, attempts: int = 3, backoff: float = 5.0, retry_on=(Exception,)):
    """Run one pipeline stage, record it, retry with growing waits (5 s, 15 s) on failure."""
    for n in range(1, attempts + 1):
        t0 = time.time()
        db.execute("INSERT INTO jobs (video_id, campaign, name, stage, status, attempts, started_at) "
                   "VALUES (?,?,?,?, 'running', ?, ?) ON CONFLICT(video_id, campaign, name, stage) "
                   "DO UPDATE SET status='running', "
                   "attempts=excluded.attempts, started_at=excluded.started_at, error=NULL",
                   (*key, stage, n, now()))
        db.commit()
        try:
            result = fn()
        except retry_on as e:
            db.execute("UPDATE jobs SET status='failed', error=?, finished_at=? WHERE video_id=? AND campaign=? "
                       "AND name=? AND stage=?", (str(e)[:500], now(), *key, stage))
            db.commit()
            if n == attempts:
                raise
            wait = backoff * (3 ** (n - 1))
            print(f"  {stage} failed ({str(e)[:100]}), retry {n + 1}/{attempts} in {wait:.0f}s")
            time.sleep(wait)
            continue
        db.execute("UPDATE jobs SET status='done', seconds=?, finished_at=? WHERE video_id=? AND campaign=? "
                   "AND name=? AND stage=?", (round(time.time() - t0, 2), now(), *key, stage))
        db.commit()
        return result


def add_clip(db, path, key: tuple, h, hook_style: str, layout: str):
    db.execute("INSERT OR REPLACE INTO clips (path, video_id, campaign, name, title, model, hook, hook_style, "
               "duration, segments, layout, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?, 'ready', ?)",
               (str(path), *key, h.title, h.model, h.hook, hook_style, round(h.duration, 1),
                json.dumps(h.segments), layout, now()))
    db.commit()


def mark_uploaded(db, path, youtube_id: str, channel: str):
    db.execute("INSERT INTO clips (path, status) VALUES (?, 'ready') ON CONFLICT(path) DO NOTHING", (str(path),))
    db.execute("UPDATE clips SET status='uploaded', youtube_id=?, channel=?, uploaded_at=? WHERE path=?",
               (youtube_id, channel, now(), str(path)))
    db.commit()


def upload_status(db, path):
    row = db.execute("SELECT status, youtube_id FROM clips WHERE path=?", (str(path),)).fetchone()
    return (row["status"], row["youtube_id"]) if row else (None, None)

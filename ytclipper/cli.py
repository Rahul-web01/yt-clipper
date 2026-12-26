"""Command line: wires the steps together (download -> transcribe -> highlights -> render -> metadata)."""

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import jobs
from .config import OUT, ROOT, WORK
from .download import get_video
from .highlights import HighlightError, pick_highlights
from .metadata import hook_style, safe_name, write_metadata
from .music import music_highlights
from .render import LAYOUTS, render_clip, wrap_lines
from .transcribe import transcribe


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Make YouTube Shorts from a long video using free AI models.")
    ap.add_argument("source", help="YouTube URL or local video file")
    ap.add_argument("--clips", type=int, default=3)
    ap.add_argument("--min", type=int, default=45, help="min clip seconds")
    ap.add_argument("--max", type=int, default=90, help="max clip seconds")
    ap.add_argument("--whisper", default="small", help="tiny/base/small/medium (bigger = better, slower)")
    ap.add_argument("--layout", choices=list(LAYOUTS), help="crop (one person), fit (podcasts), zoom")
    ap.add_argument("--name", help="folder name for this video's clips (default: the video title)")
    ap.add_argument("--campaign", help="name of a file in campaigns/ with rules, on-screen text and hashtags")
    ap.add_argument("--used", help="JSON file of [start,end] ranges already clipped from this source")
    ap.add_argument("--workers", type=int, default=3, help="clips rendered at the same time (1 = one by one)")
    ap.add_argument("--keep-video", action="store_true", help="keep the downloaded video after rendering")
    ap.add_argument("--force", action="store_true", help="redo even if this job already finished")
    return ap.parse_args(argv)


def load_campaign(name: str | None) -> dict:
    if not name:
        return {}
    cf = ROOT / "campaigns" / f"{name}.json"
    if not cf.exists():
        sys.exit(f"No campaign file {cf}. Available: {', '.join(p.stem for p in (ROOT / 'campaigns').glob('*.json'))}")
    camp = json.loads(cf.read_text(encoding="utf-8"))
    print(f"Campaign: {camp.get('name', name)}")
    return camp


def music_titles(clips, camp: dict, campaign: str):
    """Rotate the campaign's text bank across runs so clips don't repeat the same line."""
    bank = camp.get("text_bank") or ["live performance"]
    pos_file = WORK / f"{campaign}.textpos"
    pos = int(pos_file.read_text()) if pos_file.exists() else 0
    pos_file.write_text(str(pos + len(clips)))
    suffix = camp.get("title_suffix", "")
    for i, h in enumerate(clips):
        line = bank[(pos + i) % len(bank)]
        flat = line.replace("\n", " - ")
        h.title = f"{flat} | {suffix}" if suffix and len(flat) + len(suffix) + 3 <= 100 else flat[:100]
        h.onscreen, h.description = line, camp.get("caption", "")


def render_all(tasks: list[dict], workers: int):
    if workers <= 1 or len(tasks) <= 1:
        return [render_clip(t) for t in tasks]
    with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as ex:  # ffmpeg encodes in parallel
        return list(ex.map(render_clip, tasks))


def log_timings(video_id: str, timings: dict, workers: int):
    f = WORK / "timings.csv"
    new = not f.exists()
    with f.open("a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["time", "video_id", "workers", *timings])
        w.writerow([jobs.now(), video_id, workers, *(round(v, 1) for v in timings.values())])
    print("Timings: " + ", ".join(f"{k} {v:.0f}s" for k, v in timings.items()))


def main(argv=None):
    a = parse_args(argv)
    camp = load_campaign(a.campaign)
    used_f = Path(a.used) if a.used else None
    used = json.loads(used_f.read_text()) if used_f and used_f.exists() else []
    db = jobs.connect()
    timings, t = {}, time.time()

    video = get_video(a.source)
    timings["download"] = time.time() - t
    campaign = a.campaign or "no-campaign"
    folder = OUT / safe_name(campaign) / safe_name(a.name or video.title)
    key = (video.video_id, campaign, folder.name)
    if not a.force and jobs.stage_status(db, key, "render") == "done" and any(folder.glob("*.mp4")):
        print(f"Already done: {folder} (use --force to redo)")
        return

    music = camp.get("mode") == "music"
    words = []
    try:
        if music:
            t = time.time()
            clips = jobs.run_stage(db, key, "highlights", lambda: music_highlights(video.path, a.clips, a.min, a.max))
            music_titles(clips, camp, campaign)
            timings["highlights"] = time.time() - t
        else:
            t = time.time()
            tr = jobs.run_stage(db, key, "transcribe", lambda: transcribe(video, a.whisper))
            timings["transcribe"] = time.time() - t
            if not tr.lines:
                sys.exit("No speech found in the video.")
            words, t = tr.words, time.time()
            clips = jobs.run_stage(
                db, key, "highlights",
                lambda: pick_highlights(tr, a.clips, a.min, a.max, camp.get("rules", ""),
                                        camp.get("banned_words", []), used),
                backoff=30, retry_on=(HighlightError,))
            timings["highlights"] = time.time() - t
            if used_f:
                used_f.parent.mkdir(parents=True, exist_ok=True)
                used_f.write_text(json.dumps(used + [list(s) for h in clips for s in h.segments]))
    except HighlightError as e:
        sys.exit(f"\n{e}")

    folder.mkdir(parents=True, exist_ok=True)
    layout = a.layout or camp.get("layout", "crop")
    tasks, names = [], []
    for i, h in enumerate(clips, 1):
        name = f"{i:02d} - {safe_name((h.onscreen or h.title).replace(chr(10), ' - '), 60)}"
        names.append(name)
        print(f"Clip {i}: " + ", ".join(f"{s:.0f}-{e:.0f}s" for s, e in h.segments) + f"  {h.title}")
        tasks.append({
            "video": str(video.path), "segments": h.segments, "words": words, "out": str(folder / f"{name}.mp4"),
            "max": a.max, "music": music, "layout": layout, "tag": f"{video.video_id}-{i}",
            "overlay": wrap_lines(h.onscreen) if music else camp.get("overlay", ""),
            "hook": h.hook if camp.get("hook", True) and not music else "",
        })
    t = time.time()
    print(f"Rendering {len(tasks)} clip(s), {min(a.workers, len(tasks))} at a time...")
    jobs.run_stage(db, key, "render", lambda: render_all(tasks, a.workers), attempts=2)
    timings["render"] = time.time() - t

    for h, name in zip(clips, names):
        write_metadata(folder / f"{name}.txt", h, camp)
        jobs.add_clip(db, folder / f"{name}.mp4", key, h, hook_style(h.hook), layout)
    if video.downloaded and not a.keep_video:  # transcript is cached; the big video file is not needed any more
        video.path.unlink(missing_ok=True)
    log_timings(video.video_id, timings, a.workers)
    print(f"\nDone. Your Shorts are in: {folder}")

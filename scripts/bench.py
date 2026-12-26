"""Benchmark: render the same clips one by one vs in parallel, and time Whisper on a 5-minute sample.

    .venv/bin/python scripts/bench.py work/445xxQIT-sQ.mp4 445xxQIT-sQ
"""

import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ytclipper import jobs  # noqa: E402
from ytclipper.cli import render_all  # noqa: E402
from ytclipper.config import CACHE, FFMPEG, WORK  # noqa: E402


def main(video: str, video_id: str):
    db = jobs.connect()
    rows = db.execute("SELECT segments, layout FROM clips WHERE video_id=? ORDER BY created_at DESC LIMIT 3",
                      (video_id,)).fetchall()
    words = json.loads(next(CACHE.glob(f"{video_id}.*.json")).read_text())["words"]
    out = WORK / "bench"
    out.mkdir(parents=True, exist_ok=True)
    res = {}
    for workers in (1, 3):
        tasks = [{"video": video, "segments": json.loads(r["segments"]), "words": words, "max": 90, "music": False,
                  "layout": r["layout"], "tag": f"bench{workers}-{i}", "out": str(out / f"w{workers}-{i}.mp4"),
                  "hook": "Test hook"} for i, r in enumerate(rows)]
        t = time.time()
        render_all(tasks, workers)
        res[f"render {len(tasks)} clips, workers={workers}"] = time.time() - t

    import numpy as np  # Whisper speed on 5 minutes of audio (decoded with ffmpeg, as in the pipeline)
    from faster_whisper import WhisperModel

    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-i", video, "-t", "300", "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], check=True, capture_output=True).stdout
    sample = np.frombuffer(raw, dtype=np.float32)
    for compute, vad in (("float32", False), ("int8", True)):
        m = WhisperModel("small", device="cpu", compute_type=compute)
        t = time.time()
        list(m.transcribe(sample, word_timestamps=True, vad_filter=vad)[0])
        res[f"whisper small 5 min audio, {compute}, vad={vad}"] = time.time() - t
    for k, v in res.items():
        print(f"| {k} | {v:.0f} s |")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

"""Step 2: speech to text on your own machine (faster-whisper), cached by video id."""

import hashlib
import json
import subprocess

from .config import CACHE, FFMPEG, WORK
from .models import Transcript, Video


def cache_path(video: Video, model_size: str):
    return CACHE / f"{video.video_id}.{model_size}.json"


def _device():
    """Use an NVIDIA GPU if there is one, else the CPU with 8-bit weights."""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception:
        pass
    return "cpu", "int8"


def transcribe(video: Video, model_size: str = "small") -> Transcript:
    cache = cache_path(video, model_size)
    tag = hashlib.md5(str(video.path.resolve()).encode()).hexdigest()[:8]
    stem = video.path.stem
    legacy = [p for p in (WORK / f"{stem}.{tag}.{model_size}.transcript.json",  # caches from older versions
                          WORK / f"{stem}.{model_size}.transcript.json") if p.exists()
              and not (p.name.count(".") == 3 and stem in ("long-form", "video", "source"))]
    if not cache.exists() and legacy:
        CACHE.mkdir(parents=True, exist_ok=True)
        legacy[0].rename(cache)
    if cache.exists():
        print("Using saved transcript.")
        d = json.loads(cache.read_text())
        return Transcript([tuple(x) for x in d["lines"]], [tuple(x) for x in d["words"]])

    import numpy as np
    from faster_whisper import WhisperModel

    device, compute = _device()
    print(f"Transcribing with Whisper '{model_size}' on {device} ({compute})...")
    # Decode with ffmpeg ourselves: 16 kHz mono float32 is exactly what Whisper expects.
    raw = subprocess.run(
        [FFMPEG, "-loglevel", "error", "-i", str(video.path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        check=True, capture_output=True,
    ).stdout
    model = WhisperModel(model_size, device=device, compute_type=compute)
    segments, _ = model.transcribe(np.frombuffer(raw, dtype=np.float32), word_timestamps=True, vad_filter=True)
    lines, words = [], []
    for s in segments:
        lines.append((s.start, s.end, s.text.strip()))
        words += [(w.start, w.end, w.word.strip()) for w in s.words or []]
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"lines": lines, "words": words}))
    return Transcript(lines, words)

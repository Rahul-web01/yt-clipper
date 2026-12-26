"""Music mode: no speech to read, so pick the loudest moments with a strong opening (no AI)."""

import subprocess

from .config import FFMPEG
from .models import Highlight


def loudness(path, rate: int = 8000, step_s: float = 0.5):
    """RMS loudness per 0.5 s window."""
    import numpy as np

    raw = subprocess.run([FFMPEG, "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate),
                          "-f", "f32le", "-"], check=True, capture_output=True).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    step = int(rate * step_s)
    if len(audio) <= step:
        return np.array([0.0])
    return np.sqrt(np.convolve(audio ** 2, np.ones(step) / step, mode="valid")[::step])


def pick_loud(rms, n: int, mn: int, mx: int) -> list[Highlight]:
    total = len(rms) * 0.5
    length = min(max(mn, 15), mx, max(total - 1, 1))
    win, opening = int(length * 2), 6  # window and first 3 s, in 0.5 s steps
    scores = sorted(((rms[i:i + win].mean() + rms[i:i + opening].mean(), i * 0.5)
                     for i in range(max(len(rms) - win, 1))), reverse=True)
    picked = []
    for _, start in scores:
        if all(abs(start - p) >= length for p in picked):
            picked.append(start)
        if len(picked) == n:
            break
    return [Highlight([(st, st + length)]) for st in sorted(picked)]


def music_highlights(path, n, mn, mx) -> list[Highlight]:
    print("Music mode: finding the most powerful moments by sound...")
    return pick_loud(loudness(path), n, mn, mx)

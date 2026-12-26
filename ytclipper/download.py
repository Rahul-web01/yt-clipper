"""Step 1: get the source video (YouTube link or local file)."""

import hashlib
import sys
from pathlib import Path

from .config import FFMPEG, WORK
from .models import Video


class _QuietLog:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def local_id(path: Path) -> str:
    """Stable id for a local file: name + short hash of its full path."""
    return f"{path.stem}-{hashlib.md5(str(path.resolve()).encode()).hexdigest()[:8]}"


def get_video(source: str) -> Video:
    p = Path(source)
    if p.exists():
        return Video(p.resolve(), p.stem, local_id(p))
    import yt_dlp

    WORK.mkdir(exist_ok=True)
    opts = {
        "outtmpl": str(WORK / "%(id)s.%(ext)s"),
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b",
        "merge_output_format": "mp4",
        "ffmpeg_location": FFMPEG,
        "js_runtimes": {"node": {}, "deno": {}},  # YouTube needs a JS runtime
        "quiet": True,
        "noprogress": True,
        "logger": _QuietLog(),
    }
    print("Downloading video...")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(source, download=True)
            path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    except yt_dlp.utils.DownloadError as e:
        sys.exit(f"\nCould not download that video.\n  Reason: {str(e).replace('ERROR: ', '')[:200]}\n"
                 "Copy the full link from your browser's address bar and put it in quotes.")
    return Video(path, info.get("title") or path.stem, info.get("id") or path.stem, downloaded=True)


if __name__ == "__main__":  # prefetch: python -m ytclipper.download <url>
    print(get_video(sys.argv[1]).path)

"""Step 4: cut each highlight into a 9:16 Short with captions, hook and progress bar (ffmpeg)."""

import subprocess
from pathlib import Path

from .config import FFMPEG, FONT, WORK

LAYOUTS = {
    # crop: fill the screen with the middle of the picture (one person talking)
    "crop": "crop=ih*9/16:ih,scale=1080:1920",
    # zoom: square crop of the middle (speaker ~2x bigger), blurred copy above and below
    "zoom": ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
             "boxblur=25:5[bg];[b]crop=ih:ih,scale=1080:1080[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2"),
    # fit: whole picture in the middle, blurred copy behind it (podcasts with 2+ people)
    "fit": ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
            "boxblur=25:5[bg];[b]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2"),
}
CAPTION_STYLE = ("Fontname=Arial,Fontsize=19,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                 "BackColour=&H80000000,Outline=4,Shadow=2,Alignment=2,MarginV=90")


def fmt_ts(t: float) -> str:
    """Seconds -> SRT time HH:MM:SS,mmm."""
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def caption_cues(words, start, end, per_line=3):
    """Group words inside [start, end] into cues of `per_line` words, times relative to start."""
    inside = [(ws, we, w) for ws, we, w in words if ws >= start and we <= end and w]
    cues = [inside[i:i + per_line] for i in range(0, len(inside), per_line)]
    return [(c[0][0] - start, c[-1][1] - start, " ".join(w for _, _, w in c).upper()) for c in cues]


def write_srt(words, start, end, path: Path, per_line=3):
    with path.open("w", encoding="utf-8") as f:
        for i, (a, b, text) in enumerate(caption_cues(words, start, end, per_line), 1):
            f.write(f"{i}\n{fmt_ts(a)} --> {fmt_ts(b)}\n{text}\n\n")


def wrap_lines(text: str, width=24) -> str:
    out, line = [], ""
    for w in text.split():
        if line and len(line) + 1 + len(w) > width:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    return "\n".join(out + [line])


def shift_words(words, segs):
    """Move word timings onto the timeline of the joined clip."""
    out, off = [], 0.0
    for a, b in segs:
        out += [(ws - a + off, we - a + off, w) for ws, we, w in words if ws >= a and we <= b]
        off += b - a
    return out


def join_segments(video: Path, segs, out: Path):
    """Stitch several [start, end] parts into one file, in order."""
    parts = "".join(f"[0:v]trim={a:.2f}:{b:.2f},setpts=PTS-STARTPTS[v{i}];"
                    f"[0:a]atrim={a:.2f}:{b:.2f},asetpts=PTS-STARTPTS[a{i}];" for i, (a, b) in enumerate(segs))
    fc = parts + "".join(f"[v{i}][a{i}]" for i in range(len(segs))) + f"concat=n={len(segs)}:v=1:a=1[v][a]"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(video), "-filter_complex", fc,
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                    "-c:a", "aac", "-b:a", "192k", str(out)], check=True)


def build_filter(dur: float, layout: str, overlay_file: Path | None, hook_file: Path | None) -> str:
    vf = LAYOUTS[layout]
    # thin yellow progress bar along the bottom keeps viewers watching to the end
    vf += f",drawbox=x=0:y=ih-16:w=iw*t/{max(dur, 1):.2f}:h=16:color=0xFFD23F@0.95:t=fill"
    if overlay_file:
        vf += (f",drawtext=expansion=none:fontfile='{FONT}':textfile='{overlay_file}':fontsize=54:fontcolor=white"
               ":text_align=C:line_spacing=10:box=1:boxcolor=black@0.6:boxborderw=18:x=(w-text_w)/2:y=170")
    if hook_file:  # big yellow hook, first 3.5 seconds only
        vf += (f",drawtext=expansion=none:fontfile='{FONT}':textfile='{hook_file}':fontsize=62:fontcolor=0xFFD23F"
               ":text_align=C:line_spacing=12:borderw=5:bordercolor=black:x=(w-text_w)/2:y=360:enable='lt(t,3.5)'")
    return vf


def cut(video: Path, start, end, srt: Path | None, out: Path, overlay="", layout="crop", hook="") -> bool:
    font_ok = Path(FONT).exists()
    of = hf = None
    if overlay and font_ok:
        of = out.with_suffix(".overlay.txt")
        of.write_text(overlay, encoding="utf-8")
    if hook and font_ok:
        hf = out.with_suffix(".hook.txt")
        hf.write_text(wrap_lines(hook.upper(), 22), encoding="utf-8")
    vf = build_filter(end - start, layout, of, hf)
    base = [FFMPEG, "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(video)]
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k", str(out)]
    try:
        if srt is None:  # music mode: no captions
            subprocess.run(base + ["-vf", vf] + enc, check=True)
            return True
        srt_arg = str(srt).replace("\\", "/").replace(":", "\\:")
        try:
            subprocess.run(base + ["-vf", f"{vf},subtitles='{srt_arg}':force_style='{CAPTION_STYLE}'"] + enc,
                           check=True)
            return True
        except subprocess.CalledProcessError:
            print("  Caption burn-in failed, saving clip without captions (the .srt file is next to it).")
            subprocess.run(base + ["-vf", vf] + enc, check=True)
            return False
    finally:
        for f in (of, hf):
            if f:
                f.unlink(missing_ok=True)


def render_clip(job: dict) -> str:
    """Render one Short. Takes a plain dict so it can run in a separate process."""
    segs, words, out = job["segments"], job["words"], Path(job["out"])
    src, s, e = Path(job["video"]), segs[0][0], segs[-1][1]
    joined = None
    if len(segs) > 1:
        WORK.mkdir(parents=True, exist_ok=True)
        joined = WORK / f"joined-{job['tag']}.mp4"
        join_segments(src, segs, joined)
        src, words, s, e = joined, shift_words(words, segs), 0.0, sum(b - a for a, b in segs)
    e = min(e, s + job["max"])
    srt = None
    if not job["music"]:
        srt = out.with_suffix(".srt")
        write_srt(words, s, e, srt)
    try:
        cut(src, s, e, srt, out, job.get("overlay", ""), job["layout"], job.get("hook", ""))
    finally:
        if joined:
            joined.unlink(missing_ok=True)
    return str(out)

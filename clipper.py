"""YouTube Shorts clipper.

Pipeline: download (yt-dlp) -> transcribe locally (faster-whisper) ->
pick highlights with a free model through OmniRoute -> cut a vertical 9:16
clip with burned-in captions (ffmpeg) -> write title/description/hashtags.

Claude/Anthropic models are blocked on purpose: this only uses the free
providers connected in OmniRoute (Gemini, Groq, OpenRouter free models).

Usage:
    .venv/bin/python clipper.py "<youtube url or local video file>" [--clips 3]
"""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import imageio_ffmpeg
from dotenv import dotenv_values
from openai import OpenAI

ROOT = Path(__file__).parent
WORK = ROOT / "work"
OUT = ROOT / "output"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
BLOCKED = ("claude", "anthropic")
# Only use providers you connected yourself with your own free API keys.
# OmniRoute also lists built-in third-party routes (dva/, ddgw/, cfp/, auto/...) that are skipped.
ALLOWED_PREFIXES = ("gemini/", "groq/", "openrouter/")
PREFERRED = (
    "groq/openai/gpt-oss-120b", "gemini/gemini-3.1-flash-lite", "gemini/gemini-3.7-flash",
    "gemini/gemini-3.8-flash", "groq/openai/gpt-oss-20b", "groq/qwen/qwen3.8-27b", "openrouter/",
)
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "image", "compound", "allam", "lyria",
              "transcribe", "gemini-2.5", "argon")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
CHUNK_CHARS = 12_000  # ~3k tokens: fits Groq's free 8k-tokens-per-minute limit


# ---------- 1. Download ----------
class _QuietLog:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def safe_name(text: str, limit=70) -> str:
    """Turn a title into a readable file/folder name."""
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    keep = "".join(ch if ch.isalnum() or ch in " -&!$,()" else "" for ch in text)
    return " ".join(keep.split())[:limit].strip() or "untitled"


def get_video(source: str):
    """Returns (video path, video title)."""
    p = Path(source)
    if p.exists():
        return p.resolve(), p.stem
    import yt_dlp

    WORK.mkdir(exist_ok=True)
    opts = {
        "outtmpl": str(WORK / "%(id)s.%(ext)s"),
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b",
        "merge_output_format": "mp4",
        "ffmpeg_location": FFMPEG,
        "js_runtimes": {"node": {}, "deno": {}},  # YouTube needs a JS runtime; Node is already installed
        "quiet": True,
        "noprogress": True,
        "logger": _QuietLog(),  # errors are shown once, in plain words, below
    }
    print("Downloading video...")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(source, download=True)
            path = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
            title = info.get("title") or path.stem
    except yt_dlp.utils.DownloadError as e:
        sys.exit(
            f"\nCould not download that video.\n  Reason: {str(e).replace('ERROR: ', '')[:200]}\n"
            "Copy the full link from your browser's address bar (it looks like "
            "https://www.youtube.com/watch?v=jNQXAC9IVRw) and put it in quotes."
        )
    return path, title


# ---------- 2. Transcribe (runs on your PC, free) ----------
def transcribe(video: Path, model_size: str):
    from faster_whisper import WhisperModel

    # key by stem + short hash of the full path, so two files both named e.g. long-form.mp4 never share a transcript
    import hashlib
    tag = hashlib.md5(str(Path(video).resolve()).encode()).hexdigest()[:8]
    cache = WORK / f"{video.stem}.{tag}.{model_size}.transcript.json"
    old = WORK / f"{video.stem}.{model_size}.transcript.json"
    if not cache.exists() and old.exists() and video.stem not in ("long-form", "video", "source"):
        old.rename(cache)  # migrate old unique-name caches
    if cache.exists():
        print("Using saved transcript (delete it in work/ to redo).")
        d = json.loads(cache.read_text())
        return [tuple(x) for x in d["lines"]], [tuple(x) for x in d["words"]]
    print(f"Transcribing with Whisper '{model_size}' on your CPU (first run downloads the model)...")
    import numpy as np

    # Decode audio with ffmpeg ourselves (16 kHz mono float), avoiding PyAV version issues.
    raw = subprocess.run(
        [FFMPEG, "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
        check=True, capture_output=True,
    ).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(audio, word_timestamps=True, vad_filter=True)
    words = []
    lines = []
    for s in segments:
        lines.append((s.start, s.end, s.text.strip()))
        for w in s.words or []:
            words.append((w.start, w.end, w.word.strip()))
    WORK.mkdir(exist_ok=True)
    cache.write_text(json.dumps({"lines": lines, "words": words}))
    return lines, words


# ---------- 3. Pick highlights via OmniRoute (free models only) ----------
def make_client():
    env = dotenv_values(ROOT / ".env")
    key = (env.get("OMNIROUTE_API_KEY") or "").strip()
    if not key:
        sys.exit("OMNIROUTE_API_KEY is empty in .env. Paste your OmniRoute key there first.")
    client = OpenAI(
        base_url=env.get("OMNIROUTE_BASE_URL") or "http://localhost:20128/v1",
        api_key=key, timeout=120, max_retries=0,  # move on to the next free model instead of hanging
    )
    forced = (env.get("OMNIROUTE_MODEL") or "").strip()
    return client, forced


def candidate_models(client, forced: str):
    if forced:
        if any(b in forced.lower() for b in BLOCKED) or not forced.startswith(ALLOWED_PREFIXES):
            sys.exit("Only your own gemini/, groq/ or openrouter/ models are allowed (no Claude).")
        return [forced]
    try:
        ids = [m.id for m in client.models.list().data]
    except Exception as e:
        if "Connection" in type(e).__name__ or "connect" in str(e).lower():
            sys.exit("\nOmniRoute is not running. Start it with:  omniroute serve --daemon --no-open\n"
                     "Then run this command again (the transcript is saved, so it will be quick).")
        raise
    ids = [
        i for i in ids
        if i.startswith(ALLOWED_PREFIXES)
        and not any(b in i.lower() for b in BLOCKED + SKIP_WORDS)
    ]
    ranked = []
    for pref in PREFERRED:
        ranked += [i for i in ids if i.startswith(pref) and i not in ranked]
    return ranked[:6] or ids[:6]


PROMPT = """You are a YouTube Shorts editor. Below is part of a timestamped transcript
(numbers in brackets are seconds from the start of the video).
Pick the {n} best self-contained moments for Shorts. Each must be {mn}-{mx} seconds long.
Every clip must deliver ONE complete, useful point that a viewer can learn from and apply:
include the context needed to understand it, the key idea or story, and the takeaway or conclusion.
Never cut in the middle of an explanation and never pick a moment that needs earlier context to make sense.
Start on a strong, attention-grabbing sentence that belongs to that point (skip greetings and small talk),
and end only after the point is finished, at the end of a sentence.
Prefer practical lessons, surprising facts backed by an explanation, and memorable stories with a clear message.
A clip may join 2-3 separate parts of the transcript ("segments") when they cover the SAME theme and together
give more useful points (e.g. a problem, then the fix, then the result). Order them so they flow naturally and
make sense back to back; each segment must start and end on full sentences. Total length {mn}-{mx} seconds.
If one continuous part is already complete, use a single segment.
{rules}
Give each a score from 1 to 10 for how likely it is to go viral.

Reply with ONLY a JSON array, no other text:
[{{"segments": [[12.3, 40.0], [310.5, 338.0]], "score": 8, "title": "catchy title under 60 chars",
   "hook": "on-screen hook for the first 3 seconds, max 7 words, true to what is said",
   "description": "1-2 sentence description", "hashtags": ["#shorts", "#tag"]}}]

Transcript:
{transcript}"""


def chunk_transcript(lines):
    """Compact '[start] text' lines, split into parts small enough for free models."""
    parts, cur = [], ""
    for s, e, t in lines:
        row = f"[{s:.0f}-{e:.0f}] {t}\n"
        if cur and len(cur) + len(row) > CHUNK_CHARS:
            parts.append(cur)
            cur = ""
        cur += row
    if cur:
        parts.append(cur)
    return parts


def ask_models(client, models, prompt):
    last_err = None
    for model in models:
        for attempt in range(3):
            try:
                print(f"  asking {model}...")
                r = client.chat.completions.create(
                    model=model, temperature=0.4, messages=[{"role": "user", "content": prompt}]
                )
                text = r.choices[0].message.content or ""
                m = re.search(r"\[.*\]", text, re.S)
                if not m:
                    raise ValueError("no JSON list in reply")
                clips = []
                for c in json.loads(m.group(0)):
                    try:
                        sg = segs(c)
                    except (KeyError, ValueError, TypeError):
                        continue
                    c["segments"], c["start"], c["end"] = sg, sg[0][0], sg[-1][1]
                    clips.append(c)
                if clips:
                    return clips
                break
            except Exception as e:
                last_err = e
                msg = str(e)
                if ("429" in msg or "rate limit" in msg.lower()) and attempt < 2:
                    wait = re.search(r"try again in ([\d.]+)s", msg)
                    secs = min(float(wait.group(1)) + 1 if wait else 30, 65)
                    print(f"    free-tier limit reached, waiting {secs:.0f}s...")
                    time.sleep(secs)
                    continue
                print(f"    {model} failed: {msg[:150]}")
                break
    print(f"  no model could handle this part. Last error: {str(last_err)[:150]}")
    return []


def segs(c):
    """Clip parts as [[start, end], ...]; accepts the new 'segments' list or old start/end."""
    raw = c.get("segments") or [[c["start"], c["end"]]]
    out = [[float(s), float(e)] for s, e in raw if float(e) > float(s)]
    if not out:
        raise ValueError("no segments")
    return out


def pick_highlights(lines, n, mn, mx, rules="", banned=(), used=()):
    client, forced = make_client()
    models = candidate_models(client, forced)
    parts = chunk_transcript(lines)
    per_part = n if len(parts) == 1 else max(2, -(-n // len(parts)) + 1)
    found = []
    for i, part in enumerate(parts, 1):
        print(f"Finding highlights in part {i}/{len(parts)} via OmniRoute...")
        found += ask_models(client, models, PROMPT.format(n=per_part, mn=mn, mx=mx, transcript=part,
                                                           rules=f"Campaign rules you MUST follow: {rules}" if rules else ""))
    ok = []
    for c in found:
        try:
            sg = segs(c)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        c["segments"], c["start"], c["end"] = sg, sg[0][0], sg[-1][1]
        s0 = sg[0][0]
        dur = sum(e - s for s, e in sg)
        text = " ".join(t for s, e, t in lines if any(e > a and s < b for a, b in sg)).lower()
        bad = [b for b in banned if b in text]
        if dur < mn - 1:
            print(f"  skipped {s0:.0f}s: too short ({dur:.0f}s, campaign needs {mn}+)")
        elif bad:
            print(f"  skipped {s0:.0f}s: mentions {bad[0]!r} (not allowed)")
        elif any(a < ue and b > us for us, ue in used for a, b in sg):
            print(f"  skipped {s0:.0f}s: already clipped before")
        else:
            ok.append(c)
    found = ok
    if not found:
        sys.exit("No model returned usable highlights. Try again in a few minutes (free limits reset).")
    found.sort(key=lambda c: float(c.get("score", 0) or 0), reverse=True)
    best = sorted(found[:n], key=lambda c: float(c["start"]))
    print(f"Picked the {len(best)} best of {len(found)} highlights.")
    return best


# ---------- 4. Cut vertical clip with captions ----------
def fmt_ts(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02}:{int(m):02}:{int(s):02},{int(round((s % 1) * 1000)):03}"


def write_srt(words, start, end, path: Path, per_line=3):
    chunk, items = [], []
    for ws, we, w in words:
        if ws >= start and we <= end and w:
            chunk.append((ws, we, w))
            if len(chunk) == per_line:
                items.append(chunk)
                chunk = []
    if chunk:
        items.append(chunk)
    with path.open("w", encoding="utf-8") as f:
        for i, c in enumerate(items, 1):
            f.write(f"{i}\n{fmt_ts(c[0][0] - start)} --> {fmt_ts(c[-1][1] - start)}\n")
            f.write(" ".join(w for _, _, w in c).upper() + "\n\n")


# ---------- Music mode: find the loudest, most powerful moments (no AI, no speech) ----------
def music_highlights(video: Path, n: int, mn: int, mx: int):
    import numpy as np

    print("Music mode: finding the most powerful moments by sound...")
    raw = subprocess.run(
        [FFMPEG, "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "8000", "-f", "f32le", "-"],
        check=True, capture_output=True,
    ).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    step = 4000  # 0.5 s
    rms = np.sqrt(np.convolve(audio ** 2, np.ones(step) / step, mode="valid")[::step]) if len(audio) > step else np.array([0.0])
    total = len(rms) * 0.5
    length = min(max(mn, 15), mx, max(total - 1, 1))
    win, opening = int(length * 2), 6  # window and first 3 s, in 0.5 s steps
    scores = []
    for i in range(0, max(len(rms) - win, 1)):
        # loud overall + a strong opening (the brief wants clips to open on the best moment)
        scores.append((rms[i:i + win].mean() + rms[i:i + opening].mean(), i * 0.5))
    scores.sort(reverse=True)
    picked = []
    for _, start in scores:
        if all(abs(start - p) >= length for p in picked):
            picked.append(start)
        if len(picked) == n:
            break
    return [{"start": st, "end": st + length} for st in sorted(picked)]


def wrap_lines(text: str, width=24):
    out, line = [], ""
    for w in text.split():
        if line and len(line) + 1 + len(w) > width:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    return "\n".join(out + [line])


LAYOUTS = {
    # crop: fill the screen with the middle of the picture (good for one person talking)
    "crop": "crop=ih*9/16:ih,scale=1080:1920",
    # fit: whole picture in the middle, blurred copy behind it (good for podcasts with 2+ people)
    # zoom: square crop of the middle (speaker about 2x bigger), blurred copy above and below
    "zoom": ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
             "boxblur=25:5[bg];[b]crop=ih:ih,scale=1080:1080[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2"),
    "fit": ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
            "boxblur=25:5[bg];[b]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2"),
}


def join_segments(video: Path, sg, out: Path):
    """Stitch several [start, end] parts of the video into one file, in order."""
    n = len(sg)
    parts = "".join(f"[0:v]trim={a:.2f}:{b:.2f},setpts=PTS-STARTPTS[v{i}];"
                    f"[0:a]atrim={a:.2f}:{b:.2f},asetpts=PTS-STARTPTS[a{i}];" for i, (a, b) in enumerate(sg))
    fc = parts + "".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(video), "-filter_complex", fc,
                   "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                   "-c:a", "aac", "-b:a", "192k", str(out)], check=True)


def shift_words(words, sg):
    """Move word timings onto the joined timeline."""
    out, off = [], 0.0
    for a, b in sg:
        out += [(ws - a + off, we - a + off, w) for ws, we, w in words if ws >= a and we <= b]
        off += b - a
    return out


def cut(video: Path, start, end, srt: Path, out: Path, overlay: str = "", layout: str = "crop", hook: str = ""):
    vf = LAYOUTS[layout]
    # thin yellow progress bar along the bottom keeps viewers watching to the end
    vf += f",drawbox=x=0:y=ih-16:w=iw*t/{max(end - start, 1):.2f}:h=16:color=0xFFD23F@0.95:t=fill"
    if overlay and Path(FONT).exists():
        tf = out.with_suffix(".overlay.txt")
        tf.write_text(overlay, encoding="utf-8")
        vf += (f",drawtext=expansion=none:fontfile='{FONT}':textfile='{tf}':fontsize=54:fontcolor=white"
               ":text_align=C:line_spacing=10:box=1:boxcolor=black@0.6:boxborderw=18:x=(w-text_w)/2:y=170")
    if hook and Path(FONT).exists():  # big yellow hook, first 3.5 seconds only
        hf = out.with_suffix(".hook.txt")
        hf.write_text(wrap_lines(hook.upper(), 22), encoding="utf-8")
        vf += (f",drawtext=expansion=none:fontfile='{FONT}':textfile='{hf}':fontsize=62:fontcolor=0xFFD23F"
               ":text_align=C:line_spacing=12:borderw=5:bordercolor=black:x=(w-text_w)/2:y=360"
               ":enable='lt(t,3.5)'")
    base = [FFMPEG, "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", str(video)]
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k", str(out)]
    if srt is None:  # music mode: no captions, live audio untouched
        subprocess.run(base + ["-vf", vf] + enc, check=True)
        return True
    style = ("Fontname=Arial,Fontsize=19,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
             "BackColour=&H80000000,Outline=4,Shadow=2,Alignment=2,MarginV=90")
    srt_arg = str(srt).replace("\\", "/").replace(":", "\\:")
    try:
        subprocess.run(base + ["-vf", f"{vf},subtitles='{srt_arg}':force_style='{style}'"] + enc, check=True)
        return True
    except subprocess.CalledProcessError:
        print("  Caption burn-in failed, saving clip without captions (the .srt file is next to it).")
        subprocess.run(base + ["-vf", vf] + enc, check=True)
        return False


def main():
    ap = argparse.ArgumentParser(description="Make YouTube Shorts from a long video using free AI models.")
    ap.add_argument("source", help="YouTube URL or local video file")
    ap.add_argument("--clips", type=int, default=3)
    ap.add_argument("--min", type=int, default=45, help="min clip seconds")
    ap.add_argument("--max", type=int, default=90, help="max clip seconds")
    ap.add_argument("--whisper", default="small", help="tiny/base/small/medium (bigger = better, slower)")
    ap.add_argument("--layout", choices=list(LAYOUTS), help="crop (one person) or fit (podcasts, shows everyone)")
    ap.add_argument("--name", help="folder name for this video's clips (default: the video title)")
    ap.add_argument("--campaign", help="name of a file in campaigns/ (e.g. thecut) with rules, on-screen text and hashtags")
    ap.add_argument("--used", help="JSON file of [start,end] ranges already clipped from this source; skipped and updated")
    a = ap.parse_args()
    used_f = Path(a.used) if a.used else None
    used = json.loads(used_f.read_text()) if used_f and used_f.exists() else []

    camp = {}
    if a.campaign:
        cf = ROOT / "campaigns" / f"{a.campaign}.json"
        if not cf.exists():
            sys.exit(f"No campaign file {cf}. Available: {', '.join(p.stem for p in (ROOT / 'campaigns').glob('*.json'))}")
        camp = json.loads(cf.read_text(encoding="utf-8"))
        print(f"Campaign: {camp.get('name', a.campaign)}")
    video, video_title = get_video(a.source)
    music = camp.get("mode") == "music"
    if music:
        words = []
        bank = camp.get("text_bank") or ["live performance"]
        clips = music_highlights(video, a.clips, a.min, a.max)
        # rotate the text bank across runs so clips from different videos don't repeat the same line
        pos_file = WORK / f"{a.campaign}.textpos"
        pos = int(pos_file.read_text()) if pos_file.exists() else 0
        pos_file.write_text(str(pos + len(clips)))
        for i, c in enumerate(clips):
            line = bank[(pos + i) % len(bank)]
            flat = line.replace("\n", " - ")
            suffix = camp.get("title_suffix", "")
            c["title"] = f"{flat} | {suffix}" if suffix and len(flat) + len(suffix) + 3 <= 100 else flat[:100]
            c["onscreen"] = line
            c["description"] = camp.get("caption", "")
            c["hashtags"] = []
    else:
        lines, words = transcribe(video, a.whisper)
        if not lines:
            sys.exit("No speech found in the video.")
        clips = pick_highlights(lines, a.clips, a.min, a.max, camp.get("rules", ""), camp.get("banned_words", []), used)
        if used_f:
            used_f.parent.mkdir(parents=True, exist_ok=True)
            used_f.write_text(json.dumps(used + [sg for c in clips for sg in c["segments"]]))

    # output/<campaign>/<video title>/01 - <clip title>.mp4  (easy to find)
    group = safe_name(a.campaign or "no-campaign")
    folder = OUT / group / safe_name(a.name or video_title)
    folder.mkdir(parents=True, exist_ok=True)
    for i, c in enumerate(clips, 1):
        s, e = float(c["start"]), min(float(c["end"]), float(c["start"]) + a.max)
        src, cw = video, words
        if not music and len(c.get("segments", [])) > 1:
            sg = c["segments"]
            print(f"Cutting clip {i}: {len(sg)} parts " + ", ".join(f"{x:.0f}-{y:.0f}s" for x, y in sg)
                  + f"  {c.get('title', '')}")
            src = WORK / f"joined-{i}.mp4"
            join_segments(video, sg, src)
            cw = shift_words(words, sg)
            s, e = 0.0, sum(y - x for x, y in sg)
        else:
            print(f"Cutting clip {i}: {s:.1f}s - {e:.1f}s  {c.get('title', '')}")
        name = f"{i:02d} - {safe_name((c.get('onscreen') or c.get('title', '')).replace(chr(10), ' - '), 60)}"
        srt = None
        if not music:
            srt = folder / f"{name}.srt"
            write_srt(cw, s, e, srt)
        overlay = wrap_lines(c["onscreen"]) if music else camp.get("overlay", "")
        cut(src, s, e, srt, folder / f"{name}.mp4", overlay,
            a.layout or camp.get("layout", "crop"), c.get("hook", "") if camp.get("hook", True) and not music else "")
        (folder / f"{name}.hook.txt").unlink(missing_ok=True)
        (folder / f"{name}.overlay.txt").unlink(missing_ok=True)
        (folder / f"{name}.txt").write_text(
            f"TITLE: {c.get('title', '')}\n\nDESCRIPTION: {c.get('description', '')}\n\n"
            f"HASHTAGS: {' '.join(dict.fromkeys(camp.get('hashtags', []) + c.get('hashtags', [])))}\n"
            + (f"\nCALL TO ACTION: {camp['cta']}\n" if camp.get("cta") else ""),
            encoding="utf-8",
        )
    print(f"\nDone. Your Shorts are in: {folder}")


if __name__ == "__main__":
    main()

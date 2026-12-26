"""Step 3: ask free LLMs (through OmniRoute) for the best moments, then check them in code."""

import json
import re
import time

from openai import OpenAI

from . import config as C
from .models import Highlight, Transcript


class HighlightError(RuntimeError):
    pass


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


def make_client() -> OpenAI:
    if not C.OMNIROUTE_API_KEY:
        raise HighlightError("OMNIROUTE_API_KEY is empty in .env.")
    # no SDK retries: on failure we move straight to the next free model
    return OpenAI(base_url=C.OMNIROUTE_BASE_URL, api_key=C.OMNIROUTE_API_KEY, timeout=120, max_retries=0)


def rank_models(ids: list[str], forced: str = "") -> list[str]:
    """Keep only your own free providers, drop non-chat models, order by preference (max 6)."""
    if forced:
        if any(b in forced.lower() for b in C.BLOCKED) or not forced.startswith(C.ALLOWED_PREFIXES):
            raise HighlightError("OMNIROUTE_MODEL must be one of your own free providers (no Claude).")
        return [forced]
    skip = C.BLOCKED + C.SKIP_WORDS
    ids = [i for i in ids if i.startswith(C.ALLOWED_PREFIXES) and not any(b in i.lower() for b in skip)]
    ranked = []
    for pref in C.PREFERRED:
        ranked += [i for i in ids if i.startswith(pref) and i not in ranked]
    return ranked[:6] or ids[:6]


def candidate_models(client: OpenAI) -> list[str]:
    try:
        ids = [m.id for m in client.models.list().data]
    except Exception as e:
        if "connect" in f"{type(e).__name__} {e}".lower():
            raise HighlightError("OmniRoute is not running. Start it: systemctl --user start omniroute") from e
        raise
    return rank_models(ids, C.OMNIROUTE_MODEL)


def chunk_transcript(lines, limit: int = C.CHUNK_CHARS) -> list[str]:
    """Compact '[start-end] text' rows, split on line boundaries into parts small enough for free models."""
    parts, cur = [], ""
    for s, e, t in lines:
        row = f"[{s:.0f}-{e:.0f}] {t}\n"
        if cur and len(cur) + len(row) > limit:
            parts.append(cur)
            cur = ""
        cur += row
    return parts + [cur] if cur else parts


def parse_reply(text: str, model: str = "") -> list[Highlight]:
    """LLM output is untrusted: pull out the JSON array, keep only items that validate."""
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        raise ValueError("no JSON list in reply")
    data = json.loads(m.group(0))
    out = []
    for d in data if isinstance(data, list) else []:
        try:
            out.append(Highlight.from_dict(d, model))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return out


def ask_models(client: OpenAI, models: list[str], prompt: str) -> list[Highlight]:
    last_err = None
    for model in models:  # fallback chain
        for attempt in range(3):  # retries only for rate limits
            try:
                print(f"  asking {model}...")
                r = client.chat.completions.create(model=model, temperature=0.4,
                                                   messages=[{"role": "user", "content": prompt}])
                clips = parse_reply(r.choices[0].message.content, model)
                if clips:
                    return clips
                break
            except Exception as e:
                last_err, msg = e, str(e)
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


def overlaps(segs, ranges) -> bool:
    return any(a < ue and b > us for us, ue in ranges for a, b in segs)


def filter_highlights(found, lines, mn, banned=(), used=()) -> list[Highlight]:
    """Business rules checked in code, never trusted to the model."""
    ok = []
    for h in found:
        text = " ".join(t for s, e, t in lines if overlaps([(s, e)], h.segments)).lower()
        bad = [b for b in banned if b.lower() in text]
        if h.duration < mn - 1:
            print(f"  skipped {h.start:.0f}s: too short ({h.duration:.0f}s, needs {mn}+)")
        elif bad:
            print(f"  skipped {h.start:.0f}s: mentions {bad[0]!r} (not allowed)")
        elif overlaps(h.segments, used):
            print(f"  skipped {h.start:.0f}s: already clipped before")
        else:
            ok.append(h)
    return ok


def best_of(found: list[Highlight], n: int) -> list[Highlight]:
    """Top n by score, then back in video order."""
    return sorted(sorted(found, key=lambda h: h.score, reverse=True)[:n], key=lambda h: h.start)


def pick_highlights(tr: Transcript, n, mn, mx, rules="", banned=(), used=()) -> list[Highlight]:
    client = make_client()
    models = candidate_models(client)
    parts = chunk_transcript(tr.lines)
    per_part = n if len(parts) == 1 else max(2, -(-n // len(parts)) + 1)
    found = []
    for i, part in enumerate(parts, 1):  # map: each chunk gives candidates
        print(f"Finding highlights in part {i}/{len(parts)} via OmniRoute...")
        rule_text = f"Campaign rules you MUST follow: {rules}" if rules else ""
        found += ask_models(client, models, PROMPT.format(n=per_part, mn=mn, mx=mx, transcript=part, rules=rule_text))
    found = filter_highlights(found, tr.lines, mn, banned, used)
    if not found:
        raise HighlightError("No model returned usable highlights (free limits may reset in a few minutes).")
    best = best_of(found, n)  # reduce: rank globally
    print(f"Picked the {len(best)} best of {len(found)} highlights.")
    return best

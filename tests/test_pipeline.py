import json
import subprocess
from pathlib import Path

import pytest

from ytclipper import jobs
from ytclipper.cli import load_campaign
from ytclipper.config import FFMPEG, ROOT
from ytclipper.highlights import best_of, chunk_transcript, filter_highlights, parse_reply, rank_models
from ytclipper.metadata import hook_style, metadata_text, safe_name
from ytclipper.models import Highlight
from ytclipper.render import caption_cues, fmt_ts, render_clip, shift_words, wrap_lines, write_srt
from ytclipper.report import compare, length_bucket

LINES = [(0, 10, "Welcome to the show."), (10, 40, "Here is how to price your product."),
         (40, 70, "Use the buy now button."), (70, 120, "Then raise prices every quarter.")]


# ---------- formatting ----------
@pytest.mark.parametrize("sec,expected", [(0, "00:00:00,000"), (61.5, "00:01:01,500"),
                                          (3725.042, "01:02:05,042"), (59.9996, "00:01:00,000"), (-3, "00:00:00,000")])
def test_fmt_ts(sec, expected):
    assert fmt_ts(sec) == expected


def test_wrap_lines_keeps_width():
    out = wrap_lines("one two three four five six seven", width=10)
    assert all(len(line) <= 10 for line in out.split("\n"))
    assert out.replace("\n", " ") == "one two three four five six seven"


def test_safe_name_strips_bad_chars():
    assert safe_name("What's / up? <ok>") == "Whats up ok"
    assert safe_name("???") == "untitled"


# ---------- captions ----------
WORDS = [(1.0, 1.4, "hello"), (1.4, 1.8, "big"), (1.8, 2.2, "world"), (2.2, 2.6, "again"), (9.0, 9.5, "outside")]


def test_caption_cues_groups_and_offsets():
    cues = caption_cues(WORDS, 1.0, 3.0, per_line=3)
    assert cues == [(0.0, pytest.approx(1.2), "HELLO BIG WORLD"), (pytest.approx(1.2), pytest.approx(1.6), "AGAIN")]


def test_write_srt(tmp_path):
    p = tmp_path / "c.srt"
    write_srt(WORDS, 1.0, 3.0, p)
    assert p.read_text().startswith("1\n00:00:00,000 --> 00:00:01,200\nHELLO BIG WORLD\n\n2\n")


def test_shift_words_onto_joined_timeline():
    words = [(10, 11, "a"), (12, 13, "b"), (50, 51, "c"), (90, 91, "dropped")]
    assert shift_words(words, [(10, 20), (50, 60)]) == [(0, 1, "a"), (2, 3, "b"), (10, 11, "c")]


# ---------- LLM output parsing ----------
def test_parse_reply_handles_prose_and_fences():
    text = 'Sure! Here you go:\n```json\n[{"segments": [[10, 40], [70, 100]], "score": 8, "title": "T"}]\n```'
    (h,) = parse_reply(text, "groq/x")
    assert h.segments == [(10.0, 40.0), (70.0, 100.0)] and h.duration == 60 and h.model == "groq/x"


def test_parse_reply_accepts_old_start_end_and_drops_bad_items():
    text = '[{"start": 5, "end": 50}, {"start": 9}, {"segments": [[30, 10]]}, "junk", {"start": "x", "end": 2}]'
    hs = parse_reply(text)
    assert [(h.start, h.end) for h in hs] == [(5.0, 50.0)]


@pytest.mark.parametrize("bad", ["", "no json here", None])
def test_parse_reply_without_json_raises(bad):
    with pytest.raises(ValueError):
        parse_reply(bad)


def test_parse_reply_broken_json_raises():
    with pytest.raises(json.JSONDecodeError):
        parse_reply('[{"start": 1, "end": ]')


# ---------- business rules ----------
def test_filter_skips_short_banned_and_used():
    hs = [Highlight([(10, 40)]), Highlight([(10, 20)]), Highlight([(40, 70)]), Highlight([(70, 120)])]
    ok = filter_highlights(hs, LINES, mn=25, banned=["buy now"], used=[[100, 110]])
    assert ok == [hs[0]]  # too short, banned word, already used


def test_best_of_ranks_by_score_then_time():
    hs = [Highlight([(300, 350)], score=9), Highlight([(10, 60)], score=5), Highlight([(100, 150)], score=7)]
    assert [h.start for h in best_of(hs, 2)] == [100, 300]


def test_chunk_transcript_splits_on_lines():
    parts = chunk_transcript(LINES, limit=60)
    assert len(parts) > 1 and "".join(parts).count("\n") == len(LINES)
    assert all(p.endswith("\n") for p in parts)


def test_rank_models_whitelist_and_order():
    ids = ["dva/claude-opus", "gemini/gemini-3.7-flash", "groq/whisper-large", "groq/openai/gpt-oss-120b", "auto/x"]
    assert rank_models(ids) == ["groq/openai/gpt-oss-120b", "gemini/gemini-3.7-flash"]
    with pytest.raises(RuntimeError):
        rank_models(ids, forced="dva/claude-opus")


# ---------- campaigns and metadata ----------
def test_every_campaign_file_is_valid():
    for f in (ROOT / "campaigns").glob("*.json"):
        camp = load_campaign(f.stem)
        assert isinstance(camp.get("hashtags", []), list), f.name
        assert isinstance(camp.get("banned_words", []), list), f.name


def test_metadata_text_merges_tags_without_duplicates():
    h = Highlight([(0, 50)], title="T", description="D", hashtags=["#shorts", "#ebaylive"])
    text = metadata_text(h, {"hashtags": ["#ebaylive"], "cta": "Watch more"})
    assert "HASHTAGS: #ebaylive #shorts" in text and "CALL TO ACTION: Watch more" in text


@pytest.mark.parametrize("hook,style", [("Why do startups fail?", "question"), ("3 pricing mistakes", "number"),
                                        ("Stop doing this", "statement"), ("", "none")])
def test_hook_style(hook, style):
    assert hook_style(hook) == style


# ---------- job database ----------
def test_run_stage_retries_then_succeeds(tmp_path):
    db = jobs.connect(tmp_path / "j.sqlite")
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 2:
            raise RuntimeError("temporary")
        return "ok"

    assert jobs.run_stage(db, ("v", "c", "n"), "render", flaky, backoff=0) == "ok"
    row = db.execute("SELECT status, attempts FROM jobs").fetchone()
    assert (row["status"], row["attempts"]) == ("done", 2)


def test_run_stage_gives_up(tmp_path):
    db = jobs.connect(tmp_path / "j.sqlite")

    def always_down():
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        jobs.run_stage(db, ("v", "c", "n"), "render", always_down, attempts=2, backoff=0)
    assert jobs.stage_status(db, ("v", "c", "n"), "render") == "failed"


def test_upload_tracking(tmp_path):
    db = jobs.connect(tmp_path / "j.sqlite")
    jobs.add_clip(db, "/x/a.mp4", ("v", "c", "n"), Highlight([(0, 50)], title="T"), "none", "fit")
    assert jobs.upload_status(db, "/x/a.mp4") == ("ready", None)
    jobs.mark_uploaded(db, "/x/a.mp4", "YT123", "main")
    assert jobs.upload_status(db, "/x/a.mp4") == ("uploaded", "YT123")


def test_strategy_compare():
    rows = [{"hook_style": "question", "views": 100, "avg_view_pct": 60}] * 3 + \
           [{"hook_style": "statement", "views": 10, "avg_view_pct": None}]
    out = compare(rows, lambda r: r["hook_style"], "hook style")
    assert out[0]["group"] == "question" and out[0]["avg_views"] == 100 and out[0]["enough_data"]
    assert out[1]["avg_retention_pct"] is None and not out[1]["enough_data"]
    assert length_bucket(50) == "45-60s"


# ---------- end to end: render a real 20-second clip ----------
def test_render_clip_end_to_end(tmp_path):
    src = tmp_path / "sample.mp4"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "20", "-c:v", "libx264", "-c:a", "aac",
                    "-shortest", str(src)], check=True)
    words = [(t, t + 0.4, f"word{t}") for t in range(1, 19)]
    out = tmp_path / "clip.mp4"
    render_clip({"video": str(src), "segments": [(2.0, 8.0), (12.0, 18.0)], "words": words, "out": str(out),
                 "max": 90, "music": False, "layout": "fit", "tag": "test", "hook": "Does it work?"})
    assert out.exists() and out.stat().st_size > 10_000
    probe = subprocess.run([FFMPEG, "-i", str(out)], capture_output=True, text=True).stderr
    assert "1080x1920" in probe
    dur = probe.split("Duration: ")[1].split(",")[0]
    h, m, s = dur.split(":")
    assert 11 <= int(h) * 3600 + int(m) * 60 + float(s) <= 13  # two 6 s parts joined
    assert Path(str(out).replace(".mp4", ".srt")).exists()

"""Step 5: file names and the title/description/hashtags file for each Short."""

from pathlib import Path

from .models import Highlight


def safe_name(text: str, limit=70) -> str:
    """Turn a title into a readable file/folder name."""
    text = text.replace("’", "'").replace("‘", "'")
    keep = "".join(ch if ch.isalnum() or ch in " -&!$,()" else "" for ch in text)
    return " ".join(keep.split())[:limit].strip() or "untitled"


def hook_style(hook: str) -> str:
    """Rough hook type, used to compare which style keeps viewers."""
    h = hook.strip()
    if not h:
        return "none"
    if h.endswith("?"):
        return "question"
    if any(ch.isdigit() for ch in h):
        return "number"
    return "statement"


def metadata_text(h: Highlight, camp: dict) -> str:
    tags = " ".join(dict.fromkeys(camp.get("hashtags", []) + h.hashtags))  # campaign tags first, no duplicates
    text = f"TITLE: {h.title}\n\nDESCRIPTION: {h.description}\n\nHASHTAGS: {tags}\n"
    if camp.get("cta"):
        text += f"\nCALL TO ACTION: {camp['cta']}\n"
    return text


def write_metadata(path: Path, h: Highlight, camp: dict):
    path.write_text(metadata_text(h, camp), encoding="utf-8")

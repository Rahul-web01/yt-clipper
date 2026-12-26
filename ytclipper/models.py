"""Plain data passed between pipeline steps, so each step can be tested and swapped on its own."""

from dataclasses import dataclass, field
from pathlib import Path

Segment = tuple[float, float]


@dataclass
class Video:
    path: Path
    title: str
    video_id: str
    downloaded: bool = False  # True if we fetched it (safe to delete after rendering)


@dataclass
class Transcript:
    lines: list[tuple[float, float, str]]  # (start, end, sentence)
    words: list[tuple[float, float, str]]  # (start, end, word)


@dataclass
class Highlight:
    segments: list[Segment]
    title: str = ""
    hook: str = ""
    description: str = ""
    hashtags: list[str] = field(default_factory=list)
    score: float = 0.0
    onscreen: str = ""  # music mode: fixed on-screen line
    model: str = ""  # which LLM picked it (for later analysis)

    @property
    def start(self) -> float:
        return self.segments[0][0]

    @property
    def end(self) -> float:
        return self.segments[-1][1]

    @property
    def duration(self) -> float:
        return sum(e - s for s, e in self.segments)

    @classmethod
    def from_dict(cls, d: dict, model: str = "") -> "Highlight":
        """Build from LLM JSON. Accepts {"segments": [[s, e], ...]} or the older {"start", "end"}."""
        raw = d.get("segments") or [[d["start"], d["end"]]]
        segs = [(float(s), float(e)) for s, e in raw if float(e) > float(s)]
        if not segs:
            raise ValueError("no valid segments")
        tags = d.get("hashtags") or []
        return cls(segs, str(d.get("title", "")), str(d.get("hook", "")), str(d.get("description", "")),
                   [str(t) for t in tags] if isinstance(tags, list) else [], float(d.get("score") or 0), model=model)

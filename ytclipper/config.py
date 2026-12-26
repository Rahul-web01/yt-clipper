"""Paths, model lists and settings. Values can be overridden in .env."""

from pathlib import Path

import imageio_ffmpeg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
ENV = {k: (v or "").strip() for k, v in dotenv_values(ROOT / ".env").items()}

WORK = ROOT / "work"
CACHE = WORK / "cache"
OUT = ROOT / "output"
DB_PATH = Path(ENV.get("JOBS_DB") or WORK / "jobs.sqlite")
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
FONT = ENV.get("FONT_PATH") or "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

OMNIROUTE_BASE_URL = ENV.get("OMNIROUTE_BASE_URL") or "http://localhost:20128/v1"
OMNIROUTE_API_KEY = ENV.get("OMNIROUTE_API_KEY", "")
OMNIROUTE_MODEL = ENV.get("OMNIROUTE_MODEL", "")

# Paid models are never used; only providers connected with your own free keys.
BLOCKED = ("claude", "anthropic")
ALLOWED_PREFIXES = ("gemini/", "groq/", "openrouter/", "mistral/", "cerebras/", "nvidia/")
PREFERRED = (
    "groq/openai/gpt-oss-120b", "gemini/gemini-3.1-flash-lite", "gemini/gemini-3.7-flash",
    "gemini/gemini-3.8-flash", "groq/openai/gpt-oss-20b", "groq/qwen/qwen3.8-27b", "openrouter/",
)
SKIP_WORDS = ("whisper", "tts", "guard", "embed", "image", "compound", "allam", "lyria",
              "transcribe", "gemini-2.5", "argon")
CHUNK_CHARS = 12_000  # ~3k tokens: fits Groq's free 8k-tokens-per-minute limit

TELEGRAM_BOT_TOKEN = ENV.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = ENV.get("TELEGRAM_CHAT_ID", "")

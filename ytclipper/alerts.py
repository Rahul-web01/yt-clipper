"""Send a short status message to Telegram (free bot). Does nothing if no bot is set in .env."""

import json
import sys
import urllib.request

from .config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


def notify(text: str) -> bool:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        return False
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        data=json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status == 200
    except Exception as e:
        print(f"Telegram alert failed: {e}")
        return False


if __name__ == "__main__":  # python -m ytclipper.alerts "message"
    print("sent" if notify(" ".join(sys.argv[1:])) else "not sent (no TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID)")

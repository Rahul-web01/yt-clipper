"""Upload finished Shorts to your YouTube channels (official YouTube API).

Setup once: put client_secret.json (from your personal Google Cloud project) in this folder.

    .venv/bin/python upload.py login main          # link a channel and name it "main"
    .venv/bin/python upload.py channels            # list linked channels
    .venv/bin/python upload.py show output/ID      # print titles/descriptions to paste by hand
    .venv/bin/python upload.py send output/ID --channel main [--privacy private] [--start 2026-11-24 --time 18:00]

Each channel's login is saved in channels/<name>.json on this PC only.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
SECRET = ROOT / "client_secret.json"
CHANNELS = ROOT / "channels"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",  # views + watch time for stats.py
]


# ---------- reading clips ----------
def read_clips(folder: Path):
    if not folder.is_dir():
        sys.exit(f"Folder not found: {folder}")
    clips = []
    for mp4 in sorted(m for m in folder.glob("*.mp4") if not m.name.upper().startswith("SKIP")):
        txt = mp4.with_suffix(".txt")
        meta = {"TITLE": mp4.stem, "DESCRIPTION": "", "HASHTAGS": "", "CALL TO ACTION": ""}
        if txt.exists():
            key = None
            for line in txt.read_text(encoding="utf-8").splitlines():
                head, _, rest = line.partition(":")
                if head in meta:
                    key, meta[key] = head, rest.strip()
                elif key and line.strip():
                    meta[key] += "\n" + line.strip()
        tags = [t for t in meta["HASHTAGS"].split() if t.startswith("#")]
        if "#shorts" not in [t.lower() for t in tags]:
            tags.insert(0, "#shorts")
        clips.append({
            "file": mp4,
            "title": meta["TITLE"][:100],
            "description": "\n\n".join(
                x for x in (meta["DESCRIPTION"], meta["CALL TO ACTION"], " ".join(tags)) if x)[:5000],
            "tags": [t.lstrip("#") for t in tags][:15],
        })
    if not clips:
        sys.exit(f"No clips (.mp4 files) in {folder}")
    return clips


def show(folder: Path):
    for i, c in enumerate(read_clips(folder), 1):
        print(f"===== {c['file'].name} =====")
        print(f"TITLE:\n{c['title']}\n")
        print(f"DESCRIPTION:\n{c['description']}\n")


# ---------- channel login ----------
def token_path(name: str) -> Path:
    if not name.replace("-", "").replace("_", "").isalnum():
        sys.exit("Channel name: use letters, numbers, - or _ only (e.g. main, gaming, clips2).")
    return CHANNELS / f"{name}.json"


def youtube_for(name: str, allow_login=False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    path = token_path(name)
    creds = Credentials.from_authorized_user_file(str(path), SCOPES) if path.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        if not allow_login:
            sys.exit(f"Channel '{name}' is not linked yet. Run: .venv/bin/python upload.py login {name}")
        if not SECRET.exists():
            sys.exit("client_secret.json is missing. Download it from your Google Cloud project into this folder.")
        from google_auth_oauthlib.flow import InstalledAppFlow
        print("A browser window will open. Sign in with your PERSONAL Google account and pick the channel.")
        flow = InstalledAppFlow.from_client_secrets_file(str(SECRET), SCOPES)
        creds = flow.run_local_server(port=0, prompt="consent select_account")
    CHANNELS.mkdir(exist_ok=True)
    path.write_text(creds.to_json())
    path.chmod(0o600)
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def channel_title(yt):
    items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    return items[0]["snippet"]["title"] if items else "(no channel found on this account)"


def login(name: str):
    yt = youtube_for(name, allow_login=True)
    print(f"Linked '{name}' -> YouTube channel: {channel_title(yt)}")


def list_channels():
    files = sorted(CHANNELS.glob("*.json")) if CHANNELS.exists() else []
    if not files:
        print("No channels linked yet. Run: .venv/bin/python upload.py login main")
    for f in files:
        try:
            print(f"{f.stem}: {channel_title(youtube_for(f.stem))}")
        except Exception as e:
            print(f"{f.stem}: login expired, run login again ({str(e)[:80]})")


# ---------- uploading ----------
def send(folder: Path, name: str, privacy: str, start: str | None, at: str, every: int):
    from googleapiclient.http import MediaFileUpload

    from ytclipper import jobs

    db = jobs.connect()
    clips = read_clips(folder)
    yt = youtube_for(name)
    print(f"Uploading {len(clips)} clip(s) to: {channel_title(yt)}")
    when = None
    if start:
        when = datetime.fromisoformat(f"{start}T{at}").astimezone()  # your local time zone
        privacy = "private"  # YouTube requires private for scheduled videos
    for c in clips:
        done_marker = c["file"].with_suffix(f".uploaded-{name}")
        if jobs.upload_status(db, c["file"].resolve())[0] == "uploaded" or done_marker.exists():
            print(f"  {c['file'].name}: already uploaded to '{name}', skipping")
            continue
        status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
        if when:
            status["publishAt"] = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        body = {
            "snippet": {"title": c["title"], "description": c["description"],
                        "tags": c["tags"], "categoryId": "24"},
            "status": status,
        }
        print(f"  {c['file'].name}: uploading '{c['title']}'" + (f" (goes live {when:%d %b %H:%M})" if when else ""))
        req = yt.videos().insert(part="snippet,status", body=body,
                                 media_body=MediaFileUpload(str(c["file"]), chunksize=-1, resumable=True))
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        vid = resp["id"]
        done_marker.write_text(json.dumps({"id": vid, "url": f"https://youtube.com/shorts/{vid}"}))
        jobs.mark_uploaded(db, c["file"].resolve(), vid, name)
        print(f"    done: https://youtube.com/shorts/{vid}")
        if when:
            when += timedelta(days=every)
    print("\nNote: until Google approves your project, uploads stay private. Check them in YouTube Studio.")


def main():
    ap = argparse.ArgumentParser(description="Upload Shorts to your YouTube channels.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("login", help="link a channel"); p.add_argument("name")
    sub.add_parser("channels", help="list linked channels")
    p = sub.add_parser("show", help="print titles/descriptions to paste by hand"); p.add_argument("folder")
    p = sub.add_parser("send", help="upload all clips in a folder")
    p.add_argument("folder")
    p.add_argument("--channel", required=True)
    p.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    p.add_argument("--start", help="schedule: first clip's date, e.g. 2026-11-24")
    p.add_argument("--time", default="18:00", help="schedule: time of day, e.g. 18:00")
    p.add_argument("--every", type=int, default=1, help="schedule: days between clips")
    a = ap.parse_args()

    if a.cmd == "login":
        login(a.name)
    elif a.cmd == "channels":
        list_channels()
    elif a.cmd == "show":
        show(Path(a.folder))
    else:
        send(Path(a.folder), a.channel, a.privacy, a.start, a.time, a.every)


if __name__ == "__main__":
    main()

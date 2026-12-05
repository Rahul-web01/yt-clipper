# YT Clipper

**Turn one long podcast or concert video into ready-to-post YouTube Shorts, automatically.**

Give it a YouTube link or a video file. It transcribes the audio, uses an LLM to find the most engaging 20–60 second moments, cuts them into vertical 9:16 clips with burned-in captions, writes a title, description and hashtags for each, and can upload them to YouTube on a schedule.

I built it to run four Shorts channels for paid clipping campaigns (Whop Content Rewards). It has produced and scheduled **89+ Shorts across 4 channels and 11 campaigns**, with a nightly job that creates fresh clips while I sleep.

## Demo

**See real output:** every Short on these channels was cut, captioned and titled by this tool.

| Channel | Content |
|---|---|
| [Encore Clips](https://www.youtube.com/@EncoreClips1/shorts) | Live concert moments (music mode) |
| [The Hard Road Clips](https://www.youtube.com/@TheHardRoadClips/shorts) | Recovery and athlete interviews |
| [The Founder Files](https://www.youtube.com/@TheFounderFilesShorts/shorts) | Startup and business podcast clips |
| [Love & Dating Shorts](https://www.youtube.com/@LoveAndDatingShorts/shorts) | Dating and relationship podcast clips |

**One example, start to finish:**

```bash
.venv/bin/python clipper.py "https://www.youtube.com/watch?v=m35J9bbifTg" --campaign rideout --clips 3
```

From a full-length interview, this produced the 9:16 clip [▶ The Drug I Never Thought I'd Do](https://youtube.com/shorts/fcyK8sZ4w3c), with burned-in captions, plus this metadata file, written automatically:

```text
TITLE: The Drug I Never Thought I'd Do

DESCRIPTION: Former NBA player Chris Herren reflects on the moment he first
tried heroin and the devastation that followed.

HASHTAGS: #theothersideofhard #kenrideout #shorts #chrisherren #recovery #addiction

CALL TO ACTION: From The Other Side of Hard with Ken Rideout. Full episode on
YouTube. @ken_rideout
```

## How it works

```
YouTube URL / video file
        │
        ▼
  yt-dlp download ──► faster-whisper transcription (word-level timestamps)
        │
        ▼
  LLM highlight picker ──► best moments + hook titles, following each
  (Groq / Gemini, with      campaign's rules (banned topics, on-screen
   automatic fallback)      text, hashtags, call to action)
        │
        ▼
  FFmpeg ──► 9:16 crop or blurred "fit" layout, burned-in captions,
             text overlay  ──► clip.mp4 + clip.txt (title/desc/tags) + clip.srt
        │
        ▼
  YouTube Data API v3 ──► scheduled uploads, one channel per campaign
```

## Features

- **AI highlight detection:** the transcript is chunked and sent to an LLM that returns timestamped highlights. Free-tier models are tried in order (Groq → Gemini → OpenRouter) with retries and timeouts, so one rate-limited provider never stalls the run.
- **Music mode:** for concert footage with no speech, highlights are picked from audio loudness peaks instead of the transcript.
- **Campaign configs:** each brand's brief lives in `campaigns/<name>.json` (on-screen text bank, banned topics, hashtags, credit line), so a new campaign is a new JSON file, not new code.
- **Two layouts:** `crop` fills the screen with one speaker; `fit` keeps the whole frame on a blurred background for multi-person podcasts.
- **Multi-channel uploader:** OAuth per channel, scheduled publishing (one clip per day or custom intervals), and duplicate detection so re-runs never double-post.
- **Nightly automation:** `nightly.sh` rotates through source videos per channel and drops new clips into a dated queue, with a lock file so runs never overlap.
- **Runs locally for free:** only the highlight-picking step calls an API, using your own free-tier keys.

## Tech stack

Python · FFmpeg · faster-whisper · yt-dlp · OpenAI-compatible LLM APIs (Groq, Gemini) · YouTube Data API v3 · Google OAuth · Bash / cron

## Quick start

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # add your API key
.venv/bin/python clipper.py "https://www.youtube.com/watch?v=VIDEO_ID" --clips 5
```

Clips appear in `output/<video id>/` as `clipN.mp4`, `clipN.txt` and `clipN.srt`.

### Options

| Option | Default | Meaning |
|---|---|---|
| `--clips 5` | 3 | Number of Shorts to make |
| `--min 20` / `--max 59` | 20 / 59 | Clip length range, in seconds |
| `--whisper medium` | small | Transcription model: tiny, base, small, medium |
| `--campaign rideout` | none | Apply a campaign brief from `campaigns/rideout.json` |
| `--layout fit` | crop | `fit` = whole frame on blurred background, `crop` = fill with the center |

### Uploading to YouTube

```bash
.venv/bin/python upload.py login main                       # link a channel once (OAuth)
.venv/bin/python upload.py send output/VIDEO_ID --channel main --start 2026-12-10 --time 18:00
```

This needs a Google Cloud project with the YouTube Data API v3 enabled and a Desktop OAuth client saved as `client_secret.json`. Until Google approves the project, API uploads stay private.

## Project structure

```
clipper.py      download → transcribe → pick highlights → cut clips
upload.py       YouTube OAuth, scheduled multi-channel uploads
nightly.sh      unattended nightly clip generation
campaigns/      one JSON brief per clipping campaign
```

## Responsible use

Only clip videos you own or have permission to use, such as paid clipping programs that supply the footage. Review each clip before posting.

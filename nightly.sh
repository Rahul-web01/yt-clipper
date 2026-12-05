#!/bin/bash
# Nightly: make 3 fresh Shorts per focus channel with the local clipper (no Claude).
# Sources rotate from nightly-sources.txt (channel|campaign|url). Output: upload-queue/daily/<date>/<channel>/
cd "$(dirname "$0")" || exit 1
exec 9>/tmp/yt-nightly.lock; flock -n 9 || exit 0
D=$(date +%F); LOG="$PWD/work/nightly.log"; OUTQ="upload-queue/daily/$D"
echo "=== $D $(date +%T)" >> "$LOG"
export PATH="$HOME/.nvm/versions/node/v24.22.3/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
STARTED=0
if ! curl -s -o /dev/null localhost:20128/v1/models; then
  (cd ~ && nohup omniroute serve >> "$LOG" 2>&1 &) ; STARTED=1; sleep 40
fi
for CH in hardroad rahulsingh bestmoments; do
  mapfile -t SRC < <(grep "^$CH|" nightly-sources.txt)
  [ ${#SRC[@]} -eq 0 ] && continue
  IDX_F="work/nightly-$CH.idx"; IDX=$(cat "$IDX_F" 2>/dev/null || echo 0)
  LINE=${SRC[$((IDX % ${#SRC[@]}))]}; echo $((IDX + 1)) > "$IDX_F"
  IFS='|' read -r _ CAMP URL <<< "$LINE"
  ID=$(basename "$URL" | sed 's/.*v=//')
  NAME="$CH-$D-$(date +%H%M)"
  echo "$CH: $CAMP $URL" >> "$LOG"
  timeout 3h .venv/bin/python clipper.py "$URL" --campaign "$CAMP" --clips 3 --min 20 --max 50 \
    --name "$NAME" --used "work/used/$ID.json" >> "$LOG" 2>&1 || echo "$CH FAILED" >> "$LOG"
  mkdir -p "$OUTQ/$CH" && cp "output/$CAMP/$NAME/"* "$OUTQ/$CH/" 2>/dev/null
done
[ $STARTED = 1 ] && (cd ~ && omniroute stop >> "$LOG" 2>&1)
echo "done $(date +%T)" >> "$LOG"

#!/bin/bash
# Nightly: make 3 fresh Shorts per focus channel with the local clipper.
# Sources rotate from nightly-sources.txt (channel|campaign|url). Output: upload-queue/daily/<date>/<channel>/
cd "$(dirname "$0")" || exit 1
env_get() { grep -m1 "^$1=" .env 2>/dev/null | cut -d= -f2-; }
NODE_BIN=$(env_get NODE_BIN); LOCK=$(env_get NIGHTLY_LOCK)
CHANNELS=$(env_get NIGHTLY_CHANNELS); CHANNELS=${CHANNELS:-"hardroad rahulsingh bestmoments"}
BASE=$(env_get OMNIROUTE_BASE_URL); BASE=${BASE:-http://localhost:20128/v1}
exec 9>"${LOCK:-work/nightly.lock}"; flock -n 9 || exit 0          # only one run at a time
D=$(date +%F); LOG="$PWD/work/nightly.log"; OUTQ="upload-queue/daily/$D"
echo "=== $D $(date +%T)" >> "$LOG"
export PATH="${NODE_BIN:+$NODE_BIN:}$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
PY=.venv/bin/python

# Make sure OmniRoute answers: poll every 2 s for up to 90 s instead of a fixed sleep.
healthy() { curl -s -o /dev/null --max-time 3 "$BASE/models"; }
if ! healthy; then
  systemctl --user start omniroute 2>/dev/null || (cd ~ && nohup omniroute serve >> "$LOG" 2>&1 &)
  for _ in $(seq 45); do healthy && break; sleep 2; done
  if ! healthy; then
    echo "OmniRoute did not start within 90 s" >> "$LOG"
    $PY -m ytclipper.alerts "nightly $D: FAILED, OmniRoute did not start"; exit 1
  fi
fi

# Pick each channel's next source (round-robin).
declare -A CAMP URL NAME
for CH in $CHANNELS; do
  mapfile -t SRC < <(grep "^$CH|" nightly-sources.txt)
  [ ${#SRC[@]} -eq 0 ] && continue
  IDX_F="work/nightly-$CH.idx"; IDX=$(cat "$IDX_F" 2>/dev/null || echo 0)
  IFS='|' read -r _ CAMP[$CH] URL[$CH] <<< "${SRC[$((IDX % ${#SRC[@]}))]}"; echo $((IDX + 1)) > "$IDX_F"
  NAME[$CH]="$CH-$D-$(date +%H%M)"
done

OK=0; TOTAL=0; FAILED=""; PREFETCH=""
CHS=("${!URL[@]}")
for i in "${!CHS[@]}"; do
  CH=${CHS[$i]}; NEXT=${CHS[$((i + 1))]:-}
  [ -n "$PREFETCH" ] && wait "$PREFETCH"
  # download the next channel's video while this one is transcribed and rendered
  if [ -n "$NEXT" ]; then $PY -m ytclipper.download "${URL[$NEXT]}" >> "$LOG" 2>&1 & PREFETCH=$!; else PREFETCH=""; fi
  ID=$(basename "${URL[$CH]}" | sed 's/.*v=//')
  echo "$CH: ${CAMP[$CH]} ${URL[$CH]}" >> "$LOG"
  TOTAL=$((TOTAL + 1))
  if timeout 3h $PY clipper.py "${URL[$CH]}" --campaign "${CAMP[$CH]}" --clips 3 --min 20 --max 50 \
       --name "${NAME[$CH]}" --used "work/used/$ID.json" >> "$LOG" 2>&1; then
    OK=$((OK + 1))
    mkdir -p "$OUTQ/$CH" && cp "output/${CAMP[$CH]}/${NAME[$CH]}/"* "$OUTQ/$CH/" 2>/dev/null
  else
    FAILED="$FAILED $CH"; echo "$CH FAILED" >> "$LOG"
  fi
done
[ -n "$PREFETCH" ] && wait "$PREFETCH"
echo "done $(date +%T)" >> "$LOG"
MSG="nightly $D: $OK/$TOTAL channels OK"
[ -n "$FAILED" ] && MSG="$MSG, failed:$FAILED (see work/nightly.log)"
$PY -m ytclipper.alerts "$MSG" >> "$LOG" 2>&1

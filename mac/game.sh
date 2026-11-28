#!/bin/zsh
# Development console: run console commands or Python in the running game
# (through the bridge's /dev/run, this Mac only) and print what they printed.
#   mac/game.sh on                   turn the dev console on (writes a token)
#   mac/game.sh off                  turn it off (deletes the token)
#   mac/game.sh 'simsight.objdiag puddle'    a console command
#   mac/game.sh -p 'services.get_active_sim()'   Python (a final expression is printed)
#   mac/game.sh -p - < snippet.py    Python from a file or stdin
#   mac/game.sh log [lines]          the end of the mod's log (SimSight.log)
# Never for players: with the dev-console file present, anyone on this Mac
# who can read it can run code in the game.
set -euo pipefail
DATA="$HOME/Library/Application Support/SimSightCompanion"
TOKEN_FILE="$DATA/dev-console"
MODS="$HOME/Documents/Electronic Arts/The Sims 4/Mods/SimSight"
PORT="${SIMSIGHT_PORT:-47800}"

case "${1:-}" in
  on)
    mkdir -p "$DATA"
    (umask 077 && openssl rand -hex 24 > "$TOKEN_FILE")
    echo "Dev console on (token in $TOKEN_FILE). The game must run a SimSight build with the dev console."
    exit 0 ;;
  off)
    rm -f "$TOKEN_FILE"
    echo "Dev console off."
    exit 0 ;;
  log)
    tail -n "${2:-60}" "$MODS/SimSight.log"
    exit 0 ;;
  ""|-h|--help)
    sed -n 2,11p "$0" | sed 's/^# \{0,1\}//'
    exit 0 ;;
esac

[[ -f "$TOKEN_FILE" ]] || { echo "Dev console is off: run  mac/game.sh on" >&2; exit 1; }
if [[ "$1" == -p ]]; then
  src="${2:?Python source or - for stdin}"
  [[ "$src" == - ]] && src="$(cat)"
  body=$(python3 -c 'import json,sys; print(json.dumps({"python": sys.argv[1]}))' "$src")
else
  body=$(python3 -c 'import json,sys; print(json.dumps({"console": " ".join(sys.argv[1:])}))' "$@")
fi

answer=$(curl -sS --max-time 40 -X POST "http://127.0.0.1:$PORT/dev/run" \
  -H "Authorization: Bearer $(cat "$TOKEN_FILE")" -H 'Content-Type: application/json' \
  --data-binary "$body") || { echo "The bridge does not answer on port $PORT (is the game running?)" >&2; exit 1; }
python3 -c '
import json, sys
raw = sys.stdin.read()
try:
    a = json.loads(raw)
except ValueError:
    sys.exit("bridge: " + (raw.strip() or "no answer") + "  (is this SimSight build new enough, and the dev console on?)")
if a.get("output"):
    sys.stdout.write(a["output"] if a["output"].endswith("\n") else a["output"] + "\n")
if not a.get("ok"):
    sys.exit("game: " + (a.get("reason") or "failed"))
' <<<"$answer"

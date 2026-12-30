#!/usr/bin/env bash
# Run from the Ubuntu deployment user's terminal. The key is never written to disk.
set -euo pipefail
umask 077
cd "$HOME/classics-ubuntu"
d="$HOME/classics-fullscan"
test -s "$d/job.sqlite"
test -s "$d/fullscan.py"
name="classics-reader-$(date +%s)"
pipe="$d/$name.fifo"
mkfifo -m600 "$pipe"
read -rsp 'DeepSeek API key: ' token
echo
test -n "$token"
sudo -n docker compose run -d -e PYTHONPATH=/app --no-deps --name "$name" \
  -v "$d:/state" --entrypoint python app -B /state/fullscan.py \
  --state /state/job.sqlite --run --key-pipe "/state/$name.fifo" --workers 24 </dev/null
printf '%s' "$token" | timeout 45 tee "$pipe" >/dev/null
unset token
printf 'sudo docker logs -f %s\n' "$name"

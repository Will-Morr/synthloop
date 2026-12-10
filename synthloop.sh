#!/usr/bin/env bash
# Start SynthLoop as a systemd user service (outlives this terminal), then follow its logs.
# Ctrl+C stops following, not the app; ./stop.sh stops the app.
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
mkdir -p logs
if [ -n "$SYNTHLOOP_UNIT" ]; then
  exec .venv/bin/python -u -m synthloop.core "$@" >> logs/core.log 2>&1
fi
if ss -tln | grep -q ':8765 '; then
  echo "SynthLoop already running"
else
  systemctl --user reset-failed synthloop 2>/dev/null
  systemd-run --user -q --unit=synthloop --setenv=SYNTHLOOP_UNIT=1 --working-directory="$PWD" \
    -- "$PWD/synthloop.sh" "$@" && echo "SynthLoop started"
fi
echo "Following logs (Ctrl+C to detach; ./stop.sh to quit)"
exec tail -n 15 -F logs/core.log logs/livepath.log logs/scsynth.log | grep --line-buffered -v "Node .* not found"

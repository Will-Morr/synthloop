#!/usr/bin/env bash
# Start SynthLoop as its own systemd user service so it outlives the terminal (or agent) that launched it.
# scsynth + livepath keep running across core restarts.
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
mkdir -p logs
if [ -z "$SYNTHLOOP_UNIT" ]; then
  systemctl --user reset-failed synthloop 2>/dev/null
  systemd-run --user -q --unit=synthloop --setenv=SYNTHLOOP_UNIT=1 --working-directory="$PWD" \
    -- "$PWD/synthloop.sh" "$@" && echo "SynthLoop started (logs: $PWD/logs/core.log, stop: ./stop.sh)"
  exit
fi
exec .venv/bin/python -u -m synthloop.core "$@" >> logs/core.log 2>&1

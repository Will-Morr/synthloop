#!/usr/bin/env bash
# Start (or reattach to) SynthLoop. scsynth + livepath keep running across core restarts.
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
mkdir -p logs
exec .venv/bin/python -u -m synthloop.core "$@" 2>&1 | tee -a logs/core.log

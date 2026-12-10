<img src="assets/icon.svg" width="64" height="64" alt="">

# SynthLoop

A low-latency MIDI synth + keyboard-driven looper. SuperCollider makes the sound,
Python runs the looper, and a dark web UI shows waveforms and patch controls.

## Run

```bash
./synthloop.sh      # starts the `synthloop` user service, opens the UI, follows logs (Ctrl+C detaches)
./stop.sh           # stops everything (scsynth and livepath persist otherwise)
```

Logs are in `logs/`: `core.log` (looper actions, commits with take length, MIDI and UI connects, reloads,
scheduler stalls), `livepath.log`, and `scsynth.log`, all timestamped except scsynth's.

Needs `supercollider-server pipewire-jack` (apt). For realtime priority, be in the `pipewire` group.

## Keys (UI window focused)

Channels are the keyboard's diagonal columns, named by the bottom key: `Z X C V B N M , . /`.

| Key | Action |
|---|---|
| `Q` | start recording (press again to restart the take) |
| bottom row `Z…/` | while recording: commit the take to that channel; otherwise: mute / unmute it |
| `Shift` + bottom row | clear channel |
| `1…0` | choose live patch |
| `Backspace` | undo last take |
| `Esc` | cancel recording |

**Loop length:** the first take sets it, snapped to whole bars at the set BPM (turn off *snap bars* for free time).
Later takes snap to the nearest division or multiple of the loop (½, ¼, 2×…), so a 1-bar phrase
fills a 4-bar loop automatically. Takes are recorded as MIDI and replayed through their patch, with timestamps,
so playback is sample-accurate.

## Patches

`patches/*.toml` — oscillators, ADSR, filter, LFO, fx, plus a `[map]` table that ties physical
inputs (`modwheel`, `slider`, `sustain`, `ccN`) to any parameter. Edit in the UI or the file; saves hot-reload.

```toml
[map.modwheel]
param = "cutoff"
min = 300.0
max = 9000.0
curve = "exp"
```

## Architecture

```
Keyrig ──USB MIDI──► livepath (own process, RT priority) ──OSC──► scsynth ──JACK/PipeWire──► out
                         │ timestamped events                       ▲ timestamped bundles
                         ▼                                          │
                     core (looper, patches, UI server) ─────────────┘
                         ▲ websocket
                     UI (Chrome app window)
```

- **livepath** handles nothing but live notes, so nothing competes with that path.
- **Hot reload:** UI files live-reload in place; `patches/*.toml`, `patches.py`, and `logic.py` reload
  inside the running core; edits to `core.py`/`state.py`/`config.py` restart core in place. scsynth and
  livepath keep running and loops keep their phase (`session.json`).
- **Latency:** `SC_QUANTUM` in `config.py` (default 128 frames ≈ 2.7 ms). 64 hung this ThinkPad's
  SOF sound card without realtime priority; try it again once you're in the `pipewire` group.

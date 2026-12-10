"""Shared constants: ports, node ids, bus layout, key layout."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATCH_DIR = ROOT / "patches"
UI_DIR = ROOT / "ui"
SESSION_FILE = ROOT / "session.json"
SESSIONS_DIR = ROOT / "sessions"
LOG_DIR = ROOT / "logs"

SC_PORT = 57110
SC_QUANTUM = 128       # audio buffer frames @48k; 64 = 1.33ms, 128 = 2.67ms
LIVE_CFG_PORT = 57131   # core -> livepath config
CORE_EVT_PORT = 57132   # livepath -> core midi events
HTTP_PORT = 8765

MIDI_PORT_HINT = "keyrig"  # case-insensitive match; falls back to first non-Through port

# 0 = live channel, 1..10 = loop channels
N_CH = 11
VOICE_ROOT = 900
STRIP_GROUP = 950
def ch_group(k): return 1000 + k
def strip_node(k): return 2000 + k
def ch_bus(k): return 16 + k   # mono private audio buses

LIVE_NODE_RANGE = (100_000, 200_000)
LOOP_NODE_RANGE = (200_000, 1_000_000)

# Columns go up-and-left: bottom (assign), home (mute), top, number (patch select)
COLUMNS = [
    ("KeyZ", "KeyA", "KeyQ", "Digit1"),
    ("KeyX", "KeyS", "KeyW", "Digit2"),
    ("KeyC", "KeyD", "KeyE", "Digit3"),
    ("KeyV", "KeyF", "KeyR", "Digit4"),
    ("KeyB", "KeyG", "KeyT", "Digit5"),
    ("KeyN", "KeyH", "KeyY", "Digit6"),
    ("KeyM", "KeyJ", "KeyU", "Digit7"),
    ("Comma", "KeyK", "KeyI", "Digit8"),
    ("Period", "KeyL", "KeyO", "Digit9"),
    ("Slash", "Semicolon", "KeyP", "Digit0"),
]
CH_LABELS = ["LIVE", "Z", "X", "C", "V", "B", "N", "M", ",", ".", "/"]

# Named MIDI inputs usable in patch [map] tables
INPUTS = {"modwheel": 1, "slider": 7, "volume": 7, "sustain": 64}


def log(*parts):
    import time
    t = time.time()
    stamp = time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t % 1 * 1000):03d}"
    print(stamp, *parts, flush=True)

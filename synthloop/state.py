"""Looper state. Persisted fields survive core restarts via session.json."""
import json
from dataclasses import asdict, dataclass, field

from . import config


def default_mix():
    return {"gain": 0.8, "tone": 0.5, "reverb": 0.0, "delay": 0.0, "pan": 0.0}


@dataclass
class Channel:
    # layer: {id, patch, length, notes: [[phase, dur, note, vel, args]], ccs: [[phase, param, value, target]]}
    layers: list = field(default_factory=list)
    muted: bool = False
    patch: str | None = None
    mix: dict = field(default_factory=default_mix)


@dataclass
class State:
    channels: list = field(default_factory=lambda: [Channel() for _ in range(config.N_CH)])
    loop_len: float | None = None
    t0: float = 0.0
    bpm: float = 120.0
    quantize: bool = True
    live_patch: str | None = None
    master: float = 0.8
    history: list = field(default_factory=list)  # (ch, layer_id) commits, for undo
    next_layer: int = 1

    def to_json(self):
        return json.dumps(asdict(self))

    @classmethod
    def load(cls):
        if not config.SESSION_FILE.exists():
            return cls()
        return cls.from_dict(json.loads(config.SESSION_FILE.read_text()))

    @classmethod
    def from_dict(cls, d):
        d = dict(d, channels=[Channel(**c) for c in d["channels"]])
        return cls(**d)

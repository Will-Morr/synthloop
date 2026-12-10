"""Patch files (TOML) -> SuperCollider SynthDefs. Hot-reloaded by core."""
import math
import tomllib

from . import config

LN2 = math.log(2)

# section -> {param: default}; flattened param names are what [map] and n_set use
SECTIONS = {
    "osc": {"semi2": 0.0, "detune": 0.0, "mix": 0.0, "noise": 0.0, "pw": 0.5},
    "env": {"attack": 0.005, "decay": 0.2, "sustain": 0.7, "release": 0.3},
    "filter": {"cutoff": 4000.0, "res": 0.2, "env_amt": 0.0, "keytrack": 0.0},
    "lfo": {"lfo_rate": 5.0, "lfo_pitch": 0.0, "lfo_cutoff": 0.0},
    "voice": {"amp": 0.4, "bend_range": 2.0},
}
FX = {"drive": 0.0, "delay": 0.0, "delay_time": 0.375, "delay_fb": 0.35, "reverb": 0.0, "room": 0.6}
STRUCT = {"wave": "saw", "wave2": "none", "type": "lpf"}  # compile-time choices
WAVES = ["sine", "saw", "square", "tri", "noise", "none"]
FILTERS = ["lpf", "moog", "hpf", "bpf", "none"]
LFO_KEYS = {"rate": "lfo_rate", "pitch": "lfo_pitch", "cutoff": "lfo_cutoff"}


def load(path):
    raw = tomllib.loads(path.read_text())
    p = {"name": raw.get("name", path.stem), "file": path.name,
         "wave": raw.get("osc", {}).get("wave", "saw"),
         "wave2": raw.get("osc", {}).get("wave2", "none"),
         "type": raw.get("filter", {}).get("type", "lpf"),
         "params": {}, "fx": dict(FX), "map": raw.get("map", {})}
    for sec, defaults in SECTIONS.items():
        src = raw.get(sec, {})
        for k, v in defaults.items():
            key = k.removeprefix("lfo_") if sec == "lfo" else k
            p["params"][k] = float(src.get(key, v))
    p["fx"].update({k: float(v) for k, v in raw.get("fx", {}).items() if k in FX})
    return p


def to_toml(p):
    """Inverse of load(), used when the UI edits a patch."""
    out = {"name": p["name"]}
    for sec, defaults in SECTIONS.items():
        out[sec] = {}
        for k in defaults:
            key = k.removeprefix("lfo_") if sec == "lfo" else k
            out[sec][key] = p["params"][k]
    out["osc"] = {"wave": p["wave"], "wave2": p["wave2"], **out["osc"]}
    out["filter"] = {"type": p["type"], **out["filter"]}
    out["fx"] = p["fx"]
    out["map"] = p["map"]
    import tomli_w
    return tomli_w.dumps(out)


def defname(p):
    return "p_" + p["file"].removesuffix(".toml")


def resolve_map(p):
    """[map] table -> list of {cc, param, lo, hi, curve, target}."""
    out = []
    for inp, m in p["map"].items():
        cc = config.INPUTS.get(inp) or int(inp.removeprefix("cc"))
        param = m["param"]
        target = "strip" if param in FX or param == "gain" else "voice"
        out.append({"cc": cc, "param": param, "lo": float(m.get("min", 0)),
                    "hi": float(m.get("max", 1)), "curve": m.get("curve", "lin"),
                    "target": target})
    return out


def map_value(m, v127):
    x = v127 / 127
    if m["curve"] == "exp" and m["lo"] > 0:
        return m["lo"] * (m["hi"] / m["lo"]) ** x
    return m["lo"] + (m["hi"] - m["lo"]) * x


def _osc(u, wave, f, pw):
    if wave == "sine": return u.SinOsc.ar(frequency=f)
    if wave == "saw": return u.Saw.ar(frequency=f)
    if wave == "square": return u.Pulse.ar(frequency=f, width=pw)
    if wave == "tri": return u.LFTri.ar(frequency=f)
    if wave == "noise": return u.WhiteNoise.ar()
    return 0


def build_voice(p):
    from supriya import Envelope, SynthDefBuilder, ugens as u
    ctl = dict(freq=440.0, vel=0.8, gate=1.0, bend=0.0, out=16.0, cutoff_mul=1.0, **p["params"])
    with SynthDefBuilder(**ctl) as b:
        lfo = u.SinOsc.kr(frequency=b["lfo_rate"])
        f = b["freq"] * (b["bend"] * (LN2 / 12)).exponential() \
            * (lfo * b["lfo_pitch"] * (LN2 / 12)).exponential()
        sig = _osc(u, p["wave"], f, b["pw"])
        if p["wave2"] != "none":
            f2 = f * ((b["semi2"] / 12 + b["detune"] / 1200) * LN2).exponential()
            sig = sig * (1 - b["mix"]) + _osc(u, p["wave2"], f2, b["pw"]) * b["mix"]
        sig = sig + u.WhiteNoise.ar() * b["noise"]
        env = u.EnvGen.kr(envelope=Envelope.adsr(b["attack"], b["decay"], b["sustain"], b["release"]),
                          gate=b["gate"], done_action=2)
        if p["type"] != "none":
            cut = b["cutoff"] * b["cutoff_mul"] * (1 + b["env_amt"] * env) \
                * ((b["freq"] / 261.6).log2() * b["keytrack"] * LN2).exponential() \
                * (lfo * b["lfo_cutoff"] * LN2).exponential()
            cut = cut.clip(20, 18000)
            rq = (1 - b["res"] * 0.95).clip(0.05, 1)
            if p["type"] == "lpf": sig = u.RLPF.ar(source=sig, frequency=cut, reciprocal_of_q=rq)
            if p["type"] == "moog": sig = u.MoogFF.ar(source=sig, frequency=cut, gain=b["res"] * 3.8)
            if p["type"] == "hpf": sig = u.RHPF.ar(source=sig, frequency=cut, reciprocal_of_q=rq)
            if p["type"] == "bpf": sig = u.BPF.ar(source=sig, frequency=cut, reciprocal_of_q=rq)
        u.Out.ar(bus=b["out"], source=sig * env * b["vel"] * b["amp"])
    return b.build(name=defname(p))


def build_strip():
    """Per-channel mixer strip: drive, delay, reverb, gain/mute, scope reporting."""
    from supriya import SynthDefBuilder, ugens as u
    with SynthDefBuilder(in_bus=16.0, gain=0.8, mute=0.0, master=0.8, pan=0.0, id=0.0, **FX) as b:
        sig = u.In.ar(bus=b["in_bus"])
        sig = sig + ((sig * (1 + b["drive"] * 12)).tanh() * 0.6 - sig) * b["drive"].clip(0, 1)
        fb = u.LocalIn.ar(channel_count=1)
        d = u.DelayC.ar(source=sig + fb * b["delay_fb"], maximum_delay_time=2.0, delay_time=b["delay_time"])
        u.LocalOut.ar(source=d)
        sig = sig + d * b["delay"]
        sig = u.FreeVerb.ar(source=sig, mix=b["reverb"], room_size=b["room"], damping=0.4)
        sig = sig * u.Lag.kr(source=b["gain"] * b["master"] * (1 - b["mute"]), lag_time=0.03)
        trig = u.Impulse.kr(frequency=60)
        reset = u.Delay1.kr(source=trig)
        u.SendReply.kr(trigger=trig, command_name="/scope", reply_id=b["id"],
                       source=[u.RunningMax.ar(source=sig, trigger=reset),
                               u.RunningMin.ar(source=sig, trigger=reset)])
        u.Out.ar(bus=0, source=u.Pan2.ar(source=sig, position=b["pan"]))
    return b.build(name="sl_strip")


def build_master():
    from supriya import SynthDefBuilder, ugens as u
    with SynthDefBuilder() as b:
        sig = u.In.ar(bus=0, channel_count=2)
        u.ReplaceOut.ar(bus=0, source=u.Limiter.ar(source=u.LeakDC.ar(source=sig), level=0.95, duration=0.005))
    return b.build(name="sl_master")


def load_all():
    return {f.name: load(f) for f in sorted(config.PATCH_DIR.glob("*.toml"))}

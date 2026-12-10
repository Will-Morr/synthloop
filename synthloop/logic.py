"""Looper behaviour. Hot-reloaded on save; all state lives on `app` (see core.App)."""
import json
import math
import re
import time
from dataclasses import asdict

from . import config, osc
from . import patches as P
from .state import State

LOOKAHEAD = 0.08  # seconds of loop events sent ahead as timestamped bundles
PREROLL = 0.3     # notes this long before Q still count (people start playing as they hit Q)
SUBDIVS = (1, 2, 3, 4, 6, 8, 12, 16)
MULTS = (2, 4)

BOTTOM = {c[0]: i + 1 for i, c in enumerate(config.COLUMNS)}
NUMBER = {c[3]: i for i, c in enumerate(config.COLUMNS)}


# ---- keyboard ----

def on_key(app, code, shift, now):
    st = app.st
    if code == "KeyQ":
        pre = [(t, m) for t, m in app.recent if t >= now - PREROLL]
        missed = sum(1 for t, m in app.recent
                     if now - 2 <= t < now - PREROLL and m[0] & 0xF0 == 0x90 and m[2] > 0)
        pre_notes = sum(1 for t, m in pre if m[0] & 0xF0 == 0x90 and m[2] > 0)
        config.log(f"rec: {'start' if app.rec is None else 'restart'} "
                   f"(pre-roll kept {pre_notes} notes, {missed} earlier notes in last 2s not included)")
        app.rec = {"start": now, "events": pre, "cc": dict(app.cc_state)}
    elif code == "Escape":
        if app.rec:
            config.log("rec: cancelled")
        app.rec = None
    elif code == "Backspace":
        undo(app)
    elif code in BOTTOM:
        ch = BOTTOM[code]
        if shift:
            clear_channel(app, ch)
        elif app.rec:
            commit(app, ch, now)
        else:
            set_mute(app, ch, not st.channels[ch].muted)
    elif code in NUMBER:
        files = sorted(app.patches)
        if NUMBER[code] < len(files):
            select_patch(app, files[NUMBER[code]])
    else:
        return
    app.changed()


def on_midi(app, t, m):
    app.recent.append((t, m))
    kind = m[0] & 0xF0
    if kind == 0xB0:
        app.cc_state[m[1]] = m[2]
    if app.rec is not None:
        app.rec["events"].append((t, m))


# ---- recording ----

def commit(app, ch, now):
    st, rec = app.st, app.rec
    app.rec = None
    patch = app.patches.get(st.live_patch)
    if not patch:
        return
    maps = P.resolve_map(patch)
    cc = dict(rec["cc"])
    voice_args = lambda: {m["param"]: P.map_value(m, cc[m["cc"]])
                          for m in maps if m["target"] == "voice" and m["cc"] in cc}
    notes, ccs, open_, deferred, pedal = [], [], {}, [], False

    def close(n, t):
        t_on, vel, args = open_.pop(n)
        if pedal:
            deferred.append((t_on, n, vel, args))
        else:
            notes.append([t_on, t - t_on, n, vel, args])

    for t, m in rec["events"]:
        kind = m[0] & 0xF0
        if kind == 0x90 and m[2] > 0:
            if m[1] in open_:
                close(m[1], t)
            open_[m[1]] = (t, (m[2] / 127) ** 1.5, voice_args())
        elif kind in (0x80, 0x90) and m[1] in open_:
            close(m[1], t)
        elif kind == 0xB0:
            cc[m[1]] = m[2]
            if m[1] == 64:
                pedal = m[2] >= 64
                if not pedal:
                    notes.extend([t_on, t - t_on, n, vel, a] for t_on, n, vel, a in deferred)
                    deferred.clear()
            for mp in maps:
                if mp["cc"] == m[1]:
                    ccs.append([t, mp["param"], P.map_value(mp, m[2]), mp["target"]])
        elif kind == 0xE0:
            semis = ((m[1] | (m[2] << 7)) - 8192) / 8192 * patch["params"]["bend_range"]
            ccs.append([t, "bend", semis, "voice"])
    pedal = False
    for n in list(open_):
        close(n, now)
    notes.extend([t_on, now - t_on, n, vel, a] for t_on, n, vel, a in deferred)
    if not notes:
        config.log(f"commit {config.CH_LABELS[ch]}: no notes recorded, ignored")
        return

    first = min(n[0] for n in notes)
    raw = now - first
    if st.loop_len is None:
        length = raw
        if st.quantize:
            bar = 240 / st.bpm
            length = max(1, round(raw / bar)) * bar
        st.loop_len, st.t0 = length, first
        app.sched_until = now - 0.005  # so the first note's repeat at exactly `now` isn't skipped
    else:
        cands = [st.loop_len / k for k in SUBDIVS] + [st.loop_len * k for k in MULTS]
        length = min(cands, key=lambda c: abs(math.log(raw / c)))

    # Fold onto the loop grid; anything past one take-length would duplicate.
    keep = lambda t: t < first + length - 0.01
    layer = {
        "id": st.next_layer, "patch": st.live_patch, "length": length,
        "notes": sorted([(t - st.t0) % length, min(d, length - 0.01), n, v, a]
                        for t, d, n, v, a in notes if keep(t)),
        "ccs": sorted([(t - st.t0) % length, p, v, tg]
                      for t, p, v, tg in ccs if first <= t and keep(t)),
    }
    st.next_layer += 1
    c = st.channels[ch]
    if not c.layers:
        c.mix["reverb"], c.mix["delay"] = patch["fx"]["reverb"], patch["fx"]["delay"]
    c.layers.append(layer)
    c.patch = st.live_patch
    st.history.append([ch, layer["id"]])
    config.log(f"commit {config.CH_LABELS[ch]}: {len(layer['notes'])} notes, {length:.3f}s "
               f"({length * st.bpm / 240:.2f} bars, played {raw:.3f}s), loop {st.loop_len:.3f}s, "
               f"patch {st.live_patch}, take {len(c.layers)}")
    apply_channel(app, ch)
    if c.muted:
        set_mute(app, ch, False)


def undo(app):
    st = app.st
    if not st.history:
        return
    ch, lid = st.history.pop()
    config.log(f"undo: removed take from {config.CH_LABELS[ch]}")
    c = st.channels[ch]
    c.layers = [l for l in c.layers if l["id"] != lid]
    app.send_sc(osc.n_set(config.ch_group(ch), {"gate": 0}))
    apply_channel(app, ch)
    _maybe_reset(app)


def clear_channel(app, ch):
    st = app.st
    if st.channels[ch].layers:
        config.log(f"clear {config.CH_LABELS[ch]}")
    st.channels[ch].layers = []
    st.history = [h for h in st.history if h[0] != ch]
    app.send_sc(osc.n_set(config.ch_group(ch), {"gate": 0}))
    apply_channel(app, ch)
    _maybe_reset(app)


def clear_all(app):
    for ch in range(1, config.N_CH):
        clear_channel(app, ch)


def _maybe_reset(app):
    """Empty looper -> next take sets a fresh loop length."""
    if not any(c.layers for c in app.st.channels) and app.st.loop_len:
        config.log("looper empty: next take sets loop length")
        app.st.loop_len = None


def set_mute(app, ch, muted):
    app.st.channels[ch].muted = muted
    config.log(f"{'mute' if muted else 'unmute'} {config.CH_LABELS[ch]}")
    app.send_sc(osc.n_set(config.strip_node(ch), {"mute": float(muted)}))
    if muted:
        app.send_sc(osc.n_set(config.ch_group(ch), {"gate": 0}))


# ---- patches / mixing ----

def select_patch(app, file):
    st = app.st
    config.log(f"live patch: {file}")
    st.live_patch = file
    app.cc_state = {}
    p = app.patches[file]
    st.channels[0].mix["reverb"], st.channels[0].mix["delay"] = p["fx"]["reverb"], p["fx"]["delay"]
    app.send_live(live_config(app))
    apply_channel(app, 0)


def live_config(app):
    p = app.patches.get(app.st.live_patch)
    if not p:
        return {"def": None, "map": []}
    return {"def": P.defname(p), "map": P.resolve_map(p), "bend_range": p["params"]["bend_range"]}


def apply_channel(app, ch):
    c = app.st.channels[ch]
    p = app.patches.get(app.st.live_patch if ch == 0 else c.patch)
    fx = dict(p["fx"]) if p else {}
    fx.update(reverb=c.mix["reverb"], delay=c.mix["delay"], gain=c.mix["gain"],
              pan=c.mix["pan"], mute=float(c.muted))
    app.send_sc(osc.n_set(config.strip_node(ch), fx))
    # empty strips are paused to save DSP (reverb/delay per strip is the main cost)
    app.send_sc(osc.msg("/n_run", config.strip_node(ch), int(ch == 0 or bool(c.layers))))
    app.send_sc(osc.n_set(config.ch_group(ch), {"cutoff_mul": 4 ** (c.mix["tone"] * 2 - 1)}))


def set_mix(app, ch, param, v):
    app.st.channels[ch].mix[param] = v
    apply_channel(app, ch)
    app.dirty = True


def set_master(app, v):
    app.st.master = v
    app.send_sc(osc.n_set(config.STRIP_GROUP, {"master": v}))
    app.dirty = True


# ---- playback ----

def tick(app, now):
    st = app.st
    if not st.loop_len:
        return
    # resume from where we left off (events up to a tick late still play); skip ahead after long stalls
    a = app.sched_until if now - app.sched_until < 0.2 else now
    b = now + LOOKAHEAD
    if b <= a:
        return
    for ch in range(1, config.N_CH):
        c = st.channels[ch]
        if c.muted:
            continue
        for layer in c.layers:
            p = app.patches.get(layer["patch"])
            if not p:
                continue
            L = layer["length"]
            for k in range(math.floor((a - st.t0) / L), math.floor((b - st.t0) / L) + 1):
                cs = st.t0 + k * L
                for phase, dur, n, vel, args in layer["notes"]:
                    t = cs + phase
                    if a <= t < b:
                        node = app.alloc_node()
                        args = {"freq": 440 * 2 ** ((n - 69) / 12), "vel": vel,
                                "out": config.ch_bus(ch), **args}
                        app.send_sc(osc.bundle(t, [osc.s_new(P.defname(p), node, config.ch_group(ch), args)]))
                        app.send_sc(osc.bundle(t + dur, [osc.n_set(node, {"gate": 0})]))
                for phase, param, v, target in layer["ccs"]:
                    t = cs + phase
                    if a <= t < b:
                        node = config.ch_group(ch) if target == "voice" else config.strip_node(ch)
                        app.send_sc(osc.bundle(t, [osc.n_set(node, {param: v})]))
    app.sched_until = b


# ---- named sessions ----

def session_files():
    d = config.SESSIONS_DIR
    return sorted(d.glob("*.json"), key=lambda f: -f.stat().st_mtime) if d.exists() else []


def save_session(app, name):
    name = re.sub(r"[^\w-]+", "-", name.strip()).strip("-")
    if not name:
        return
    st = app.st
    used = {l["patch"] for c in st.channels for l in c.layers} | {st.live_patch}
    data = {"saved": time.strftime("%Y-%m-%d %H:%M:%S"), "state": asdict(st),
            "patches": {f: (config.PATCH_DIR / f).read_text() for f in used if f in app.patches}}
    config.SESSIONS_DIR.mkdir(exist_ok=True)
    (config.SESSIONS_DIR / f"{name}.json").write_text(json.dumps(data))
    config.log(f"session saved: {name} ({sum(len(c.layers) for c in st.channels)} takes)")


def load_session(app, name):
    data = json.loads((config.SESSIONS_DIR / f"{name}.json").read_text())
    if any(c.layers for c in app.st.channels):
        save_session(app, "_before-load")
    # Restore saved patches without clobbering ones edited since: changed ones come back as copies.
    remap = {}
    for f, text in data["patches"].items():
        path = config.PATCH_DIR / f
        if not path.exists():
            path.write_text(text)
        elif path.read_text() != text:
            new = f"{path.stem}-{name}.toml"
            (config.PATCH_DIR / new).write_text(re.sub(r'^name = "(.*)"', rf'name = "\1 ({name})"', text, count=1, flags=re.M))
            remap[f] = new
    st = State.from_dict(data["state"])
    st.live_patch = remap.get(st.live_patch, st.live_patch)
    for c in st.channels:
        c.patch = remap.get(c.patch, c.patch)
        for l in c.layers:
            l["patch"] = remap.get(l["patch"], l["patch"])
    for ch in range(config.N_CH):
        app.send_sc(osc.n_set(config.ch_group(ch), {"gate": 0}))
    now = time.time()
    st.t0 = now + 0.3  # restart loops from the top, after new synthdefs have loaded
    app.sched_until, app.rec, app.st = now, None, st
    app.load_patches()
    set_master(app, st.master)
    config.log(f"session loaded: {name} (saved {data['saved']})"
               + (f", patches restored as copies: {remap}" if remap else ""))


# ---- UI ----

def handle_ui(app, msg):
    t = msg["t"]
    if t == "key":
        now = time.time()
        ts = msg.get("ts", now)  # browser keydown time: same clock, excludes UI->core delay
        if now - ts > 0.03:
            config.log(f"key {msg['code']}: arrived {(now - ts) * 1000:.0f} ms late")
        on_key(app, msg["code"], msg.get("shift", False), min(ts, now))
    elif t == "mix":
        set_mix(app, msg["ch"], msg["param"], float(msg["v"]))
    elif t == "master":
        set_master(app, float(msg["v"]))
    elif t == "mute":
        set_mute(app, msg["ch"], msg["v"]); app.changed()
    elif t == "clear":
        clear_channel(app, msg["ch"]); app.changed()
    elif t == "clear_all":
        clear_all(app); app.changed()
    elif t == "select_patch":
        select_patch(app, msg["file"]); app.changed()
    elif t == "settings":
        for k in ("bpm", "quantize"):
            if k in msg:
                setattr(app.st, k, msg[k])
        app.changed()
    elif t == "save_session":
        save_session(app, msg["name"]); app.changed()
    elif t == "load_session":
        load_session(app, msg["name"]); app.changed()
    elif t == "patch_edit":
        app.edit_patch(msg["file"], msg["field"], msg["v"])


def snapshot(app):
    st = app.st
    return {
        "t": "state", "now": time.time(),
        "loop_len": st.loop_len, "t0": st.t0, "bpm": st.bpm, "quantize": st.quantize,
        "master": st.master, "live_patch": st.live_patch, "midi": app.midi_port,
        "rec": app.rec["start"] if app.rec else None, "error": app.error,
        "labels": config.CH_LABELS, "columns": config.COLUMNS,
        "sessions": [f.stem for f in session_files()],
        "patches": [{**p, "map": p["map"]} for _, p in sorted(app.patches.items())],
        "channels": [{
            "muted": c.muted, "patch": c.patch, "mix": c.mix,
            "layers": [{"length": l["length"], "patch": l["patch"],
                        "notes": [[n[0], n[1], n[2]] for n in l["notes"]]} for l in c.layers],
        } for c in st.channels],
    }

"""Live MIDI -> scsynth, in its own process so nothing competes with the note path.

Also forwards every MIDI event (timestamped) to core for recording.
"""
import json
import os
import socket
import sys
import time

import rtmidi

from . import config, osc
from .patches import map_value

SC = ("127.0.0.1", config.SC_PORT)
CORE = ("127.0.0.1", config.CORE_EVT_PORT)

out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
cfg = {"def": None, "map": [], "bend_range": 2.0, "params": {}}
held = {}          # note -> node
sustained = set()  # nodes waiting for pedal up
st = {"sustain": False, "bend": 0.0, "over": {}, "next": config.LIVE_NODE_RANGE[0]}
GROUP, STRIP, BUS = config.ch_group(0), config.strip_node(0), config.ch_bus(0)


def send(m):
    out.sendto(m, SC)


def new_id():
    n = st["next"]
    st["next"] = n + 1 if n + 1 < config.LIVE_NODE_RANGE[1] else config.LIVE_NODE_RANGE[0]
    return n


def release(node):
    send(osc.n_set(node, {"gate": 0}))


def on_midi(event, _data):
    m, _ = event
    now = time.time()
    kind = m[0] & 0xF0
    if kind == 0x90 and m[2] > 0 and cfg["def"]:
        if m[1] in held:
            release(held.pop(m[1]))
        node = new_id()
        held[m[1]] = node
        args = {"freq": 440 * 2 ** ((m[1] - 69) / 12), "vel": (m[2] / 127) ** 1.5,
                "bend": st["bend"], "out": BUS, **st["over"]}
        send(osc.s_new(cfg["def"], node, GROUP, args))
    elif kind == 0x80 or kind == 0x90:
        node = held.pop(m[1], None)
        if node is not None:
            sustained.add(node) if st["sustain"] else release(node)
    elif kind == 0xB0:
        if m[1] == 64:
            st["sustain"] = m[2] >= 64
            if not st["sustain"]:
                for node in sustained:
                    release(node)
                sustained.clear()
        for mp in cfg["map"]:
            if mp["cc"] == m[1]:
                v = map_value(mp, m[2])
                if mp["target"] == "voice":
                    st["over"][mp["param"]] = v
                    send(osc.n_set(GROUP, {mp["param"]: v}))
                else:
                    send(osc.n_set(STRIP, {mp["param"]: v}))
    elif kind == 0xE0:
        st["bend"] = ((m[1] | (m[2] << 7)) - 8192) / 8192 * cfg["bend_range"]
        send(osc.n_set(GROUP, {"bend": st["bend"]}))
    out.sendto(json.dumps({"t": now, "m": m}).encode(), CORE)


def pick_port(ports):
    for i, p in enumerate(ports):
        if config.MIDI_PORT_HINT in p.lower():
            return i
    for i, p in enumerate(ports):
        if "through" not in p.lower() and "synthloop" not in p.lower():
            return i
    return None


def main():
    try:
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(70))
        config.log("livepath: realtime priority on")
    except PermissionError:
        config.log("livepath: no realtime priority (join the 'pipewire' group)")

    cfg_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cfg_sock.bind(("127.0.0.1", config.LIVE_CFG_PORT))
    cfg_sock.settimeout(1.0)
    midi = rtmidi.MidiIn(name="synthloop")
    port_name = None

    while True:
        ports = midi.get_ports()
        if port_name and port_name not in ports:
            config.log(f"livepath: disconnected {port_name}")
            midi.close_port()
            port_name = None
            for node in list(held.values()) + list(sustained):
                release(node)
            held.clear(); sustained.clear()
        if not port_name:
            i = pick_port(ports)
            if i is not None:
                midi.open_port(i)
                midi.ignore_types(sysex=True, timing=True, active_sense=True)
                midi.set_callback(on_midi)
                port_name = ports[i]
                config.log(f"livepath: connected {port_name}")
        out.sendto(json.dumps({"status": port_name}).encode(), CORE)
        try:
            data, _ = cfg_sock.recvfrom(65536)
        except socket.timeout:
            continue
        c = json.loads(data)
        if c.get("quit"):
            return 0
        if c.get("panic"):
            for node in list(held.values()) + list(sustained):
                release(node)
            held.clear(); sustained.clear()
            continue
        if c.get("def") != cfg["def"]:
            st["over"] = {}
        cfg.update(c)


if __name__ == "__main__":
    sys.exit(main())

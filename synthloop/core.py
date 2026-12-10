"""Core process: owns scsynth session, looper state, UI server and hot reload.

scsynth and livepath run as separate long-lived processes, so restarting core
(automatic when core.py/state.py change) doesn't drop audio or MIDI.
"""
import asyncio
import collections
import importlib
import json
import mimetypes
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback

from pythonosc.osc_message import OscMessage
from watchfiles import awatch
from websockets.asyncio.server import broadcast, serve
from websockets.exceptions import ConnectionClosed
from websockets.datastructures import Headers
from websockets.http11 import Response

from . import config, logic, osc
from . import patches as P
from .state import State

MASTER_NODE = 3000


class App:
    def __init__(self):
        self.st = State.load()
        self.patches = {}
        self.clients = set()
        self.cc_state = {}
        self.rec = None
        self.recent = collections.deque(maxlen=1024)  # recent MIDI events, for record pre-roll
        self.sched_until = 0.0
        self.next_node = config.LOOP_NODE_RANGE[0]
        self.midi_port = None
        self.live_seen = 0.0
        self.sc_seen = 0.0
        self.error = None
        self.dirty = False
        self.scope = {}
        self.pending_done = 0
        self.sc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sc.bind(("127.0.0.1", 0))
        self.sc.setblocking(False)
        self.live = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    # -- io used by logic --
    def send_sc(self, dgram):
        self.sc.sendto(dgram, ("127.0.0.1", config.SC_PORT))

    def send_live(self, cfg):
        self.live.sendto(json.dumps(cfg).encode(), ("127.0.0.1", config.LIVE_CFG_PORT))

    def alloc_node(self):
        n = self.next_node
        self.next_node = n + 1 if n + 1 < config.LOOP_NODE_RANGE[1] else config.LOOP_NODE_RANGE[0]
        return n

    def changed(self):
        self.dirty = True
        self.broadcast(logic.snapshot(self))

    def broadcast(self, msg):
        broadcast(self.clients, json.dumps(msg))

    def run_logic(self, fn, *args):
        """Hot-reloaded code may be mid-edit; report errors instead of dying."""
        try:
            fn(self, *args)
        except Exception:
            self.error = traceback.format_exc(limit=3)
            config.log(self.error)
            self.broadcast({"t": "error", "error": self.error})

    # -- patches --
    def load_patches(self):
        loaded, errors = {}, []
        for f in sorted(config.PATCH_DIR.glob("*.toml")):
            try:
                p = P.load(f)
                self.send_sc(osc.msg("/d_recv", P.build_voice(p).compile()))
                loaded[f.name] = p
            except Exception as e:
                errors.append(f"{f.name}: {e}")
                config.log("patch error:", errors[-1])
        self.patches = loaded
        self.error = "\n".join(errors) or None
        if self.st.live_patch not in loaded and loaded:
            self.st.live_patch = sorted(loaded)[0]
        self.send_live(logic.live_config(self))
        for ch in range(config.N_CH):
            logic.apply_channel(self, ch)

    def edit_patch(self, file, field, v):
        p = self.patches[file]
        if field in ("wave", "wave2", "type", "name"):
            p[field] = v
        elif field in p["fx"]:
            p["fx"][field] = float(v)
        else:
            p["params"][field] = float(v)
            # instant feedback on held live notes; file save recompiles for new ones
            if file == self.st.live_patch:
                self.send_sc(osc.n_set(config.ch_group(0), {field: float(v)}))
        (config.PATCH_DIR / file).write_text(P.to_toml(p))

    # -- scsynth --
    def on_sc(self, data):
        m = OscMessage(data)
        if m.address == "/scope":
            self.scope.setdefault(int(m.params[1]), []).append(m.params[2:4])
        elif m.address == "/status.reply":
            self.sc_seen = time.time()
        elif m.address == "/done":
            self.pending_done -= 1
        elif m.address == "/fail" and "not found" not in str(m.params):
            config.log("scsynth:", m.params)

    async def ensure_scsynth(self):
        for attempt in range(44):
            self.send_sc(osc.msg("/status"))
            await asyncio.sleep(0.25)
            if self.sc_seen:
                return
            if attempt == 3:
                # running but deaf means its audio callback stalled; replace it
                subprocess.run(["pkill", "-x", "scsynth"])
                config.log("core: booting scsynth")
                spawn(["pw-jack", "-p", str(config.SC_QUANTUM), "-s", "48000", "scsynth", "-u", str(config.SC_PORT),
                       "-i", "0", "-o", "2", "-R", "0", "-m", "131072", "-a", "1024"], "scsynth")
        raise SystemExit("scsynth did not start; see logs/scsynth.log")

    async def setup_server(self):
        self.send_sc(osc.msg("/notify", 1))
        defs = [P.build_strip(), P.build_master()]
        self.pending_done = len(defs)
        for d in defs:
            self.send_sc(osc.msg("/d_recv", d.compile()))
        self.load_patches()
        for _ in range(40):
            if self.pending_done <= 0:
                break
            await asyncio.sleep(0.05)
        self.send_sc(osc.msg("/n_free", config.VOICE_ROOT, config.STRIP_GROUP, MASTER_NODE))
        self.send_sc(osc.msg("/g_new", config.VOICE_ROOT, 0, 0))
        for k in range(config.N_CH):
            self.send_sc(osc.msg("/g_new", config.ch_group(k), 1, config.VOICE_ROOT))
        self.send_sc(osc.msg("/g_new", config.STRIP_GROUP, 3, config.VOICE_ROOT))
        for k in range(config.N_CH):
            self.send_sc(osc.s_new("sl_strip", config.strip_node(k), config.STRIP_GROUP,
                                   {"in_bus": config.ch_bus(k), "id": k, "master": self.st.master}, action=1))
        self.send_sc(osc.s_new("sl_master", MASTER_NODE, config.STRIP_GROUP, {}, action=3))
        for k in range(config.N_CH):
            logic.apply_channel(self, k)
        autoconnect()

    # -- livepath --
    def on_live(self, data):
        msg = json.loads(data)
        if "status" in msg:
            self.live_seen = time.time()
            if msg["status"] != self.midi_port:
                config.log("midi:", msg["status"] or "disconnected")
                self.midi_port = msg["status"]
                self.broadcast(logic.snapshot(self))
        else:
            self.run_logic(logic.on_midi, msg["t"], msg["m"])

    async def ensure_livepath(self):
        await asyncio.sleep(1.5)  # an existing livepath announces itself within ~1s
        while True:
            if time.time() - self.live_seen > 3:
                config.log("core: starting livepath")
                spawn([sys.executable, "-m", "synthloop.livepath"], "livepath")
                await asyncio.sleep(1.5)
                self.send_live(logic.live_config(self))
            await asyncio.sleep(1)


def spawn(cmd, name):
    config.LOG_DIR.mkdir(exist_ok=True)
    log = open(config.LOG_DIR / f"{name}.log", "a")
    subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=config.ROOT,
                     start_new_session=True)


def autoconnect():
    """Link scsynth's JACK outputs to the default PipeWire sink if not already linked."""
    if not shutil.which("pw-link"):
        return
    links = subprocess.run(["pw-link", "-l"], capture_output=True, text=True).stdout
    if "SuperCollider:out_1" in links and "|->" in links.split("SuperCollider:out_1", 1)[1][:200]:
        return
    meta = subprocess.run(["pw-metadata", "0", "default.audio.sink"], capture_output=True, text=True).stdout
    sink = json.loads(meta.split("value:'", 1)[1].split("'", 1)[0])["name"]
    for i, side in ((1, "FL"), (2, "FR")):
        subprocess.run(["pw-link", f"SuperCollider:out_{i}", f"{sink}:playback_{side}"],
                       capture_output=True)


class Udp(asyncio.DatagramProtocol):
    def __init__(self, fn):
        self.fn = fn

    def datagram_received(self, data, addr):
        self.fn(data)


def http(conn, req):
    if req.path == "/ws":
        return None
    name = req.path.split("?")[0].lstrip("/") or "index.html"
    f = (config.UI_DIR / name).resolve()
    if config.UI_DIR not in f.parents or not f.is_file():
        return conn.respond(404, "not found")
    body = f.read_bytes()
    ct = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    return Response(200, "OK", Headers({"Content-Type": ct, "Content-Length": str(len(body)),
                                        "Cache-Control": "no-store"}), body)


async def main():
    app = App()
    loop = asyncio.get_running_loop()
    await loop.create_datagram_endpoint(lambda: Udp(app.on_sc), sock=app.sc)
    await loop.create_datagram_endpoint(lambda: Udp(app.on_live),
                                        local_addr=("127.0.0.1", config.CORE_EVT_PORT))
    await app.ensure_scsynth()
    await app.setup_server()
    app.sched_until = time.time()

    async def ws_handler(ws):
        app.clients.add(ws)
        config.log(f"ui: connected ({len(app.clients)} open)")
        await ws.send(json.dumps(logic.snapshot(app)))
        try:
            async for raw in ws:
                app.run_logic(logic.handle_ui, json.loads(raw))
        except ConnectionClosed:
            pass
        finally:
            app.clients.discard(ws)
            config.log(f"ui: disconnected ({len(app.clients)} open)")

    async def scheduler():
        last = time.time()
        while True:
            now = time.time()
            if now - last > 0.05:  # loop events are sent 80ms ahead; stalls near that cause late notes
                config.log(f"scheduler: stalled {(now - last) * 1000:.0f} ms")
            last = now
            app.run_logic(logic.tick, now)
            await asyncio.sleep(0.01)

    async def scope_pump():
        while True:
            await asyncio.sleep(1 / 30)
            if app.clients and app.scope:
                d, app.scope = app.scope, {}
                app.broadcast({"t": "scope", "now": time.time(), "d": d})

    async def saver():
        while True:
            await asyncio.sleep(1)
            if app.dirty:
                app.dirty = False
                config.SESSION_FILE.write_text(app.st.to_json())

    async def watcher():
        global logic
        async for changes in awatch(config.PATCH_DIR, config.UI_DIR, config.ROOT / "synthloop"):
            files = {os.path.basename(p) for _, p in changes
                     if "__pycache__" not in p and not os.path.basename(p).startswith("sed")}
            if any(f.endswith(".toml") for f in files):
                app.load_patches()
            if "livepath.py" in files:
                app.send_live({"quit": True})
                app.live_seen = 0
            if files & {"core.py", "state.py", "config.py", "osc.py"}:
                config.log("core: restarting for", files)
                config.SESSION_FILE.write_text(app.st.to_json())
                os.execv(sys.executable, [sys.executable, "-m", "synthloop.core", "--no-window"])
            if "patches.py" in files or "logic.py" in files:
                try:
                    importlib.reload(P)
                    logic = importlib.reload(logic)
                    app.load_patches()
                    app.error = None
                    config.log("core: reloaded", files)
                except Exception:
                    app.error = traceback.format_exc(limit=3)
                    config.log(app.error)
            ui = [f for f in files if (config.UI_DIR / f).exists()]
            if ui:
                app.broadcast({"t": "reload", "css_only": all(f.endswith(".css") for f in ui)})
            app.broadcast(logic.snapshot(app))

    async with serve(ws_handler, "127.0.0.1", config.HTTP_PORT, process_request=http):
        config.log(f"core: UI at http://127.0.0.1:{config.HTTP_PORT}")
        if "--no-window" not in sys.argv:
            loop.call_later(2.5, open_window, app)
        await asyncio.gather(scheduler(), scope_pump(), saver(), watcher(), app.ensure_livepath())


def open_window(app):
    if app.clients:
        return
    profile = os.path.expanduser("~/.config/synthloop/chrome")
    browser = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    spawn([browser, f"--app=http://127.0.0.1:{config.HTTP_PORT}", f"--user-data-dir={profile}",
           "--class=SynthLoop"], "browser")


if __name__ == "__main__":
    asyncio.run(main())

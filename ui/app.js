// SynthLoop UI: renders core state, forwards keys, draws scopes + rolls.
const $ = (s) => document.querySelector(s);
const SCOPE_N = 240; // 4s of 60Hz peak frames
let ws, S = null, clockOff = 0;
const scopes = Array.from({ length: 11 }, () => ({ mx: new Float32Array(SCOPE_N), mn: new Float32Array(SCOPE_N), i: 0 }));

const PARAMS = {
  osc: [["semi2", -24, 24, 1], ["detune", 0, 50], ["mix", 0, 1], ["noise", 0, 1], ["pw", 0.05, 0.95]],
  env: [["attack", 0.001, 4, "exp"], ["decay", 0.01, 4, "exp"], ["sustain", 0, 1], ["release", 0.01, 6, "exp"]],
  filter: [["cutoff", 40, 18000, "exp"], ["res", 0, 1], ["env_amt", 0, 10], ["keytrack", 0, 1]],
  lfo: [["lfo_rate", 0.05, 20, "exp"], ["lfo_pitch", 0, 2], ["lfo_cutoff", 0, 3]],
  voice: [["amp", 0, 1], ["bend_range", 0, 24, 1]],
  fx: [["drive", 0, 1], ["delay", 0, 1], ["delay_time", 0.01, 2], ["delay_fb", 0, 0.95], ["reverb", 0, 1], ["room", 0, 1]],
};
const WAVES = ["sine", "saw", "square", "tri", "noise", "none"];
const FILTERS = ["lpf", "moog", "hpf", "bpf", "none"];

// ---- connection ----
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => $("#conn").classList.add("on");
  ws.onclose = () => { $("#conn").classList.remove("on"); setTimeout(connect, 500); };
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.t === "state") { clockOff = m.now - Date.now() / 1000; render(m); }
    else if (m.t === "scope") pushScope(m.d);
    else if (m.t === "error") showError(m.error);
    else if (m.t === "reload") {
      if (m.css_only) { const l = $("link[rel=stylesheet]"); l.href = "style.css?v=" + Date.now(); }
      else location.reload();
    }
  };
}
const send = (m) => ws && ws.readyState === 1 && ws.send(JSON.stringify(m));
const now = () => Date.now() / 1000 + clockOff;
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

// ---- keys ----
const HANDLED = /^(Key[A-Z]|Digit\d|Comma|Period|Slash|Semicolon|Escape|Backspace)$/;
addEventListener("keydown", (e) => {
  if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t.tagName === "INPUT" && t.type !== "range" && t.type !== "checkbox") return;
  if (!HANDLED.test(e.code)) return;
  e.preventDefault();
  send({ t: "key", code: e.code, shift: e.shiftKey, ts: (performance.timeOrigin + e.timeStamp) / 1000 });
  const ch = S && S.columns.findIndex((c) => c[0] === e.code);
  if (ch >= 0) { const el = document.querySelectorAll(".ch")[ch]; el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 150); }
});

// ---- static DOM ----
function buildChannels(st) {
  const root = $("#channels");
  root.innerHTML = "";
  for (let k = 1; k < 11; k++) {
    const keys = st.columns[k - 1].map((c) => c.replace(/^(Key|Digit)/, "").replace("Comma", ",").replace("Period", ".").replace("Slash", "/").replace("Semicolon", ";"));
    const el = document.createElement("div");
    el.className = "ch";
    el.innerHTML = `
      <div class="ch-head"><span class="ch-key">${st.labels[k]}</span></div>
      <div class="ch-patch"></div>
      <canvas class="roll" height="54"></canvas>
      <canvas class="scope" height="40"></canvas>
      ${["gain", "tone", "reverb", "delay"].map((p) => `<div class="row"><span>${p.slice(0, 4)}</span><input type="range" min="0" max="1" step="0.01" data-p="${p}"></div>`).join("")}
      <div class="btns"><button class="mute">mute</button><button class="clr">clear</button></div>`;
    el.querySelectorAll("input").forEach((i) => i.addEventListener("input", () => send({ t: "mix", ch: k, param: i.dataset.p, v: +i.value })));
    el.querySelector(".mute").onclick = () => send({ t: "mute", ch: k, v: !S.channels[k].muted });
    el.querySelector(".clr").onclick = () => send({ t: "clear", ch: k });
    root.appendChild(el);
  }
}

function setVal(el, v) { if (document.activeElement !== el) el.value = v; }

// ---- render state ----
let builtFor = null, editorFor = null;
function render(st) {
  S = st;
  if (!builtFor) { buildChannels(st); builtFor = true; }
  $("#midi").classList.toggle("on", !!st.midi);
  $("#midi span").textContent = st.midi || "no midi";
  $("#rec").classList.toggle("on", st.rec != null);
  setVal($("#bpm"), st.bpm);
  $("#quant").checked = st.quantize;
  setVal($("#master"), st.master);
  const bar = 240 / st.bpm;
  $("#looplen").textContent = st.loop_len ? `${st.loop_len.toFixed(2)}s · ${(st.loop_len / bar).toFixed(2)} bars` : "no loop — first take sets length";
  const nb = st.loop_len ? Math.max(1, Math.round(st.loop_len / (bar / 4))) : 0;
  $("#beats").innerHTML = nb && nb <= 64 ? Array.from({ length: nb }, (_, i) => `<div class="${(i + 1) % 4 ? "" : "bar"}"></div>`).join("") : "";
  showError(st.error);
  const opts = `<option value="">load session…</option>` + st.sessions.map((n) => `<option>${n}</option>`).join("");
  if ($("#sload").innerHTML !== opts && document.activeElement !== $("#sload")) $("#sload").innerHTML = opts;

  const cur = st.patches.find((p) => p.file === st.live_patch);
  $("#livename").textContent = cur ? cur.name : "—";
  $("#patchlist").innerHTML = st.patches.map((p, i) =>
    `<div class="patch ${p.file === st.live_patch ? "sel" : ""}" data-f="${p.file}"><b>${(i + 1) % 10}</b>${p.name}</div>`).join("");
  document.querySelectorAll(".patch").forEach((el) => el.onclick = () => send({ t: "select_patch", file: el.dataset.f }));

  document.querySelectorAll(".ch").forEach((el, i) => {
    const c = st.channels[i + 1];
    el.classList.toggle("muted", c.muted);
    el.classList.toggle("has", c.layers.length > 0);
    const pn = st.patches.find((p) => p.file === c.patch);
    el.querySelector(".ch-patch").textContent = c.layers.length ? `${pn ? pn.name : c.patch} · ${c.layers.length} take${c.layers.length > 1 ? "s" : ""}` : "empty";
    el.querySelectorAll("input").forEach((inp) => setVal(inp, c.mix[inp.dataset.p]));
    el.querySelector(".mute").classList.toggle("on", c.muted);
  });

  const key = JSON.stringify(cur);
  if (cur && key !== editorFor && !$("#edbody").contains(document.activeElement)) { buildEditor(cur); editorFor = key; }
}

function showError(e) { const el = $("#error"); el.hidden = !e; el.textContent = e || ""; }

// ---- patch editor ----
const toSlider = (v, lo, hi, exp) => exp ? Math.log(v / lo) / Math.log(hi / lo) : (v - lo) / (hi - lo);
const fromSlider = (x, lo, hi, exp) => exp ? lo * (hi / lo) ** x : lo + (hi - lo) * x;
const fmt = (v) => Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 10 ? v.toFixed(1) : v.toFixed(3);

function buildEditor(p) {
  $("#edname").textContent = p.name;
  $("#edfile").textContent = "patches/" + p.file;
  const sel = (field, opts) => `<label class="prm"><span>${field}</span><select data-f="${field}">${opts.map((o) => `<option ${o === p[field] ? "selected" : ""}>${o}</option>`).join("")}</select><span></span></label>`;
  let html = "";
  for (const [sec, list] of Object.entries(PARAMS)) {
    html += `<div class="sec"><h3>${sec}</h3>`;
    if (sec === "osc") html += sel("wave", WAVES) + sel("wave2", WAVES);
    if (sec === "filter") html += sel("type", FILTERS);
    for (const [f, lo, hi, mode] of list) {
      const v = sec === "fx" ? p.fx[f] : p.params[f];
      const exp = mode === "exp";
      const step = mode === 1 ? 1 / (hi - lo) : 0.001;
      html += `<div class="prm"><span>${f}</span><input type="range" min="0" max="1" step="${step}" value="${toSlider(v, lo, hi, exp)}"
        data-f="${f}" data-lo="${lo}" data-hi="${hi}" data-exp="${exp ? 1 : ""}"><span>${fmt(v)}</span></div>`;
    }
    html += "</div>";
  }
  html += `<div class="sec"><h3>map</h3>${Object.entries(p.map).map(([inp, m]) => `<div class="map">${inp} → <b>${m.param}</b> ${m.min ?? 0}…${m.max ?? 1}${m.curve === "exp" ? " exp" : ""}</div>`).join("") || '<div class="map">edit [map] in the patch file</div>'}</div>`;
  $("#edbody").innerHTML = html;
  const throttled = {};
  $("#edbody").querySelectorAll("input").forEach((i) => {
    const val = () => fromSlider(+i.value, +i.dataset.lo, +i.dataset.hi, !!i.dataset.exp);
    const push = () => send({ t: "patch_edit", file: p.file, field: i.dataset.f, v: val() });
    i.addEventListener("input", () => {
      i.nextElementSibling.textContent = fmt(val());
      if (!throttled[i.dataset.f]) { throttled[i.dataset.f] = setTimeout(() => { throttled[i.dataset.f] = 0; push(); }, 80); }
    });
    i.addEventListener("change", () => { push(); i.blur(); });
  });
  $("#edbody").querySelectorAll("select").forEach((s) => s.addEventListener("change", () => {
    send({ t: "patch_edit", file: p.file, field: s.dataset.f, v: s.value }); s.blur();
  }));
}

// ---- header controls ----
$("#bpm").addEventListener("change", (e) => send({ t: "settings", bpm: +e.target.value }));
$("#quant").addEventListener("change", (e) => { send({ t: "settings", quantize: e.target.checked }); e.target.blur(); });
$("#master").addEventListener("input", (e) => send({ t: "master", v: +e.target.value }));
$("#ssave").onclick = (e) => {
  const n = $("#sname").value.trim();
  if (n) send({ t: "save_session", name: n });
  e.target.blur();
};
$("#sname").addEventListener("keydown", (e) => { if (e.key === "Enter") { $("#ssave").click(); e.target.blur(); } });
$("#sload").addEventListener("change", (e) => {
  if (e.target.value) { send({ t: "load_session", name: e.target.value }); $("#sname").value = e.target.value; }
  e.target.blur();
});
$("#clearall").onclick = (e) => { send({ t: "clear_all" }); e.target.blur(); };

// ---- drawing ----
function pushScope(d) {
  for (const [id, frames] of Object.entries(d)) {
    const s = scopes[+id];
    if (!s) continue;
    for (const [mx, mn] of frames) { s.mx[s.i] = mx; s.mn[s.i] = mn; s.i = (s.i + 1) % SCOPE_N; }
  }
}

function fit(c) {
  const w = c.clientWidth * devicePixelRatio, h = c.clientHeight * devicePixelRatio;
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  return c.getContext("2d");
}

function drawScope(c, s, color) {
  const g = fit(c), w = c.width, h = c.height;
  g.clearRect(0, 0, w, h);
  g.strokeStyle = color;
  g.lineWidth = Math.max(1, w / SCOPE_N);
  g.beginPath();
  for (let j = 0; j < SCOPE_N; j++) {
    const k = (s.i + j) % SCOPE_N, x = (j / SCOPE_N) * w;
    const y1 = h / 2 - Math.min(1, s.mx[k]) * h / 2, y2 = h / 2 - Math.max(-1, s.mn[k]) * h / 2;
    g.moveTo(x, y1); g.lineTo(x, Math.max(y2, y1 + 1));
  }
  g.stroke();
}

function drawRoll(c, ch, phase) {
  const g = fit(c), w = c.width, h = c.height;
  g.clearRect(0, 0, w, h);
  if (!ch.layers.length || !S.loop_len) return;
  const span = Math.max(S.loop_len, ...ch.layers.map((l) => l.length));
  let lo = 127, hi = 0;
  ch.layers.forEach((l) => l.notes.forEach((n) => { lo = Math.min(lo, n[2]); hi = Math.max(hi, n[2]); }));
  const rng = Math.max(12, hi - lo + 1), nh = Math.max(2, h / rng);
  ch.layers.forEach((l, li) => {
    g.fillStyle = css(["--accent", "--accent2", "--accent3"][li % 3]);
    for (let rep = 0; rep < span / l.length - 1e-6; rep++) {
      g.globalAlpha = rep ? 0.4 : 0.9;
      for (const [ph, dur, n] of l.notes) {
        const x = ((rep * l.length + ph) / span) * w, y = h - ((n - lo + 1) / rng) * h, nw = Math.max(2, (dur / span) * w);
        g.fillRect(x, y, nw, nh - 1);
        if (x + nw > w) g.fillRect(x - w, y, nw, nh - 1); // wraps past loop end
      }
    }
  });
  g.globalAlpha = 1;
  const t = now(), x = (((t - S.t0) % span + span) % span) / span * w;
  g.fillStyle = css("--text"); g.fillRect(x, 0, 1.5 * devicePixelRatio, h);
}

function frame() {
  if (S) {
    const t = now();
    if (S.loop_len) $("#head").style.width = `${(((t - S.t0) % S.loop_len + S.loop_len) % S.loop_len) / S.loop_len * 100}%`;
    else $("#head").style.width = "0";
    drawScope($("#livescope"), scopes[0], css("--accent"));
    document.querySelectorAll(".ch").forEach((el, i) => {
      const c = S.channels[i + 1];
      drawRoll(el.querySelector(".roll"), c);
      drawScope(el.querySelector(".scope"), scopes[i + 1], css(c.muted ? "--mute" : "--accent2"));
    });
  }
  requestAnimationFrame(frame);
}

connect();
requestAnimationFrame(frame);

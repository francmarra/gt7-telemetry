"use strict";

const HISTORY_S = 15;
const TRAIL = 30;
const WAIT_MS = 2000;
const $ = (id) => document.getElementById(id);

const panel = $("panel");
const leds = $("leds");
for (let i = 0; i < 10; i++) {
  const led = document.createElement("div");
  led.className = "led " + (i < 4 ? "g" : i < 7 ? "y" : "r");
  leds.appendChild(led);
}

let ws = null;
let snap = null;
let lastMsg = 0;
let drawPending = false;
let history = [];  // {t, thr, brk}
let trail = [];    // {lo, la}

function fmtTime(s) {
  if (s === null || s === undefined) return "—";
  const m = Math.floor(s / 60);
  return `${m}:${(s - m * 60).toFixed(3).padStart(6, "0")}`;
}

function setText(id, text) {
  const el = $(id);
  if (el.textContent !== text) el.textContent = text;
}

function fitCanvas(c) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(c.clientWidth * dpr);
  const h = Math.round(c.clientHeight * dpr);
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  const ctx = c.getContext("2d");
  return { ctx, w, h, dpr };
}

function drawTrace() {
  const { ctx, w, h, dpr } = fitCanvas($("trace"));
  ctx.clearRect(0, 0, w, h);
  if (history.length < 2) return;
  const tEnd = history[history.length - 1].t;
  const x = (t) => w - ((tEnd - t) / HISTORY_S) * w;
  const y = (v) => h - 2 * dpr - v * (h - 4 * dpr);
  ctx.lineWidth = 2 * dpr;
  for (const [key, color] of [["thr", "#2ecc71"], ["brk", "#e74c3c"]]) {
    ctx.strokeStyle = color;
    ctx.beginPath();
    history.forEach((p, i) => (i ? ctx.lineTo(x(p.t), y(p[key])) : ctx.moveTo(x(p.t), y(p[key]))));
    ctx.stroke();
  }
}

function drawGG(s) {
  const { ctx, w, h, dpr } = fitCanvas($("gg"));
  ctx.clearRect(0, 0, w, h);
  const radii = s.envelope ? s.envelope.radii_g : [];
  const maxR = Math.max(1.5, ...radii.filter((r) => r !== null)) * 1.15;
  const cx = w / 2, cy = h / 2, scale = Math.min(w, h) / 2 / maxR;
  // lateral to the right, acceleration up, braking down
  const px = (lo, la) => [cx + la * scale, cy - lo * scale];

  ctx.strokeStyle = "#262c33";
  ctx.lineWidth = dpr;
  for (const g of [0.5, 1.0, 1.5]) {
    ctx.beginPath();
    ctx.arc(cx, cy, g * scale, 0, 2 * Math.PI);
    ctx.stroke();
  }
  ctx.beginPath();
  ctx.moveTo(cx, 0); ctx.lineTo(cx, h); ctx.moveTo(0, cy); ctx.lineTo(w, cy);
  ctx.stroke();

  if (radii.length) {  // sector i spans atan2(lat, long) in [-π + i·2π/n, -π + (i+1)·2π/n)
    const n = radii.length;
    ctx.strokeStyle = "#8a949e";
    ctx.lineWidth = 2 * dpr;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i <= n; i++) {
      const r = radii[i % n];
      if (r === null) { started = false; continue; }
      const th = -Math.PI + ((i % n) + 0.5) * (2 * Math.PI) / n;
      const [x, y] = px(r * Math.cos(th), r * Math.sin(th));
      started ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
      started = true;
    }
    ctx.stroke();
  }

  trail.forEach((p, i) => {
    const [x, y] = px(p.lo, p.la);
    ctx.fillStyle = `rgba(232, 236, 240, ${(i + 1) / trail.length * 0.4})`;
    ctx.beginPath();
    ctx.arc(x, y, 2.5 * dpr, 0, 2 * Math.PI);
    ctx.fill();
  });
  const [x, y] = px(s.g.long, s.g.lat);
  ctx.fillStyle = "#f1c40f";
  ctx.beginPath();
  ctx.arc(x, y, 6 * dpr, 0, 2 * Math.PI);
  ctx.fill();
}

function render() {
  drawPending = false;
  const s = snap;
  if (!s) return;
  panel.classList.toggle("inactive", !s.active);

  [...leds.children].forEach((led, i) => led.classList.toggle("on", i < s.leds));
  leds.classList.toggle("limiter", s.limiter);
  leds.classList.toggle("shift", s.shift_now && !s.limiter);

  for (const tyre of document.querySelectorAll(".tyre")) {
    const t = s.tyres[tyre.dataset.w];
    tyre.className = "tyre " + (t && t.state ? t.state : "");
    tyre.querySelector(".temp").textContent = t ? `${Math.round(t.temp_c)}°` : "—";
    tyre.querySelector(".slip").textContent =
      t && t.slip !== null ? `slip ${(t.slip * 100).toFixed(0)}%` : "";
  }

  setText("gear", s.gear === 0 ? "N" : String(s.gear));
  setText("speed", String(Math.round(s.speed_kmh)));
  setText("rpm", String(Math.round(s.rpm)));

  const delta = $("delta");
  if (s.delta_s === null) {
    setText("delta", "—");
    delta.className = "delta";
  } else {
    const d = Math.round(s.delta_s * 1000) / 1000;  // sign from the shown value: no "−0.000"
    setText("delta", (d > 0 ? "+" : d < 0 ? "−" : "") + Math.abs(d).toFixed(3));
    delta.className = "delta " + (d < 0 ? "gain" : d > 0 ? "loss" : "");
  }
  setText("current", fmtTime(s.current_s));
  setText("last", fmtTime(s.last_s));
  setText("best", fmtTime(s.best_s));
  setText("lap", s.lap > 0 ? String(s.lap) : "—");

  setText("pct", s.g.pct === null ? "" : `${Math.round(s.g.pct)} %`);
  setText("prov", s.envelope && s.envelope.provisional ? "· provisional envelope" : "");
  setText("source", s.source);
  setText("loss", `${s.loss_pct.toFixed(1)}% lost`);
  $("loss").classList.toggle("warn", s.loss_pct > 5);
  setText("hint", s.source === "KEYBOARD" ? "drive with W A S D" : "");

  drawTrace();
  drawGG(s);
}

function onSnapshot(s) {
  if (history.length && s.t < history[history.length - 1].t) { history = []; trail = []; }
  history.push({ t: s.t, thr: s.throttle, brk: s.brake });
  while (history.length && history[0].t < s.t - HISTORY_S) history.shift();
  trail.push({ lo: s.g.long, la: s.g.lat });
  if (trail.length > TRAIL) trail.shift();
  snap = s;
  if (!drawPending) { drawPending = true; requestAnimationFrame(render); }
}

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { lastMsg = Date.now(); };
  ws.onmessage = (e) => {
    lastMsg = Date.now();
    onSnapshot(JSON.parse(e.data));
  };
  ws.onclose = () => {
    setText("status", "disconnected");
    $("status").classList.add("bad");
    setTimeout(connect, 1000);
  };
}

setInterval(() => {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  const quiet = Date.now() - lastMsg;
  const waiting = quiet > WAIT_MS;
  setText("status", waiting ? `waiting for data… ${Math.floor(quiet / 1000)} s` : "connected");
  $("status").classList.toggle("bad", waiting);
}, 250);

// keyboard simulator input
const keys = { w: false, a: false, s: false, d: false };
function sendKeys() {
  if (snap && snap.source === "KEYBOARD" && ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(keys));
  }
}
function onKey(e, down) {
  const k = e.key.toLowerCase();
  if (!(k in keys) || e.repeat || keys[k] === down) return;
  keys[k] = down;
  sendKeys();
}
window.addEventListener("keydown", (e) => onKey(e, true));
window.addEventListener("keyup", (e) => onKey(e, false));
window.addEventListener("blur", () => {
  for (const k in keys) keys[k] = false;
  sendKeys();
});
window.addEventListener("resize", () => { if (snap) render(); });

connect();

"use strict";

const $ = (id) => document.getElementById(id);
const WHEELS = ["fl", "fr", "rl", "rr"];

const leds = $("leds");
for (let i = 0; i < 10; i++) {
  const led = document.createElement("div");
  led.className = "led " + (i < 4 ? "g" : i < 7 ? "y" : "r");
  leds.appendChild(led);
}

let snap = null;
let drawPending = false;
let scaleTop = 0;

function setText(el, text) {
  if (typeof el === "string") el = $(el);
  if (el.textContent !== text) el.textContent = text;
}

function fmtTime(s) {
  if (s === null || s === undefined) return "—";
  const m = Math.floor(s / 60);
  return `${m}:${(s - m * 60).toFixed(3).padStart(6, "0")}`;
}

function fmtLitres(v) {
  return v === null || v === undefined ? "—" : v.toFixed(1);
}

// rev scale in thousands up to the car's limit (the real dash shows 3..8, the last two red)
function drawScale(limitRpm) {
  const top = Math.max(1, Math.round(limitRpm / 1000));
  if (top === scaleTop) return;
  scaleTop = top;
  const scale = $("scale");
  scale.textContent = "";
  for (let k = Math.max(1, top - 5); k <= top; k++) {
    const span = document.createElement("span");
    span.textContent = String(k);
    if (k >= top - 1) span.className = "red";
    scale.appendChild(span);
  }
}

function render() {
  drawPending = false;
  const s = snap;
  if (!s) return;
  $("race1").classList.toggle("inactive", !s.active);

  [...leds.children].forEach((led, i) => led.classList.toggle("on", i < s.leds));
  leds.classList.toggle("limiter", s.limiter);
  leds.classList.toggle("shift", s.shift_now && !s.limiter);
  drawScale(s.rpm_limit || Math.max(s.rpm, s.shift_rpm || 0, 6000));

  setText("gear", s.gear === 0 ? "N" : String(s.gear));
  setText("rpm", String(Math.round(s.rpm)));
  setText("speed", String(Math.round(s.speed_kmh)));
  setText("thr", String(Math.round(s.throttle * 100)));
  setText("brk", String(Math.round(s.brake * 100)));
  const aid = s.tcs ? "TCS" : s.asm ? "ASM" : "—";
  setText($("aid").querySelector("span"), aid);
  $("aid").classList.toggle("on", s.tcs || s.asm);

  for (const w of WHEELS) {
    const t = s.tyres[w];
    const slip = $(`slip-${w}`);
    setText(slip.querySelector("span"), t && t.slip !== null ? `${Math.round(t.slip * 100)}%` : "—");
    const temp = $(`temp-${w}`);
    setText(temp.querySelector("span"), t ? `${Math.round(t.temp_c)}°` : "—");
    temp.className = "cell " + (t && t.state ? { cold: "cold", ok: "ok", hot: "hot" }[t.state] : "");
    $(`lock-${w}`).classList.toggle("on", Boolean(t && t.lockup));
  }

  const f = s.fuel;
  setText("fuel-pct", f.pct === null ? "—" : `${Math.round(f.pct)}%`);
  setText("fuel-stint", fmtLitres(f.stint));
  setText("fuel-lap", fmtLitres(f.last_lap));
  setText("fuel-pred", fmtLitres(f.pred));
  setText("lap", s.lap > 0 ? String(s.lap) : "—");
  setText("loss", `${s.loss_pct.toFixed(1)}%`);
  setText("source", s.source);
  setText("hint", s.source === "KEYBOARD" ? "drive with W A S D" : "");

  setText("last", fmtTime(s.last_s));
  const box = $("diff-box");
  if (s.delta_s === null) {
    setText("diff", "—");
    box.className = "tile time";
    setText("pred", "—");
  } else {
    const d = Math.round(s.delta_s * 1000) / 1000;  // sign from the shown value: no "−0.000"
    setText("diff", (d > 0 ? "+" : d < 0 ? "−" : "") + Math.abs(d).toFixed(3));
    box.className = "tile time " + (d < 0 ? "gain" : d > 0 ? "loss" : "");
    setText("pred", fmtTime(s.best_s === null ? null : s.best_s + s.delta_s));
  }
}

startLive((s) => {
  snap = s;
  if (!drawPending) { drawPending = true; requestAnimationFrame(render); }
});

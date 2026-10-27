"use strict";

// Shared by every layout: WebSocket with reconnect, the #status line and WASD input for the
// keyboard simulator. Each layout calls startLive(onSnapshot).
function startLive(onSnapshot) {
  const WAIT_MS = 2000;
  const status = document.getElementById("status");
  let ws = null;
  let lastMsg = 0;
  let source = null;

  function setStatus(text, bad) {
    if (status.textContent !== text) status.textContent = text;
    status.classList.toggle("bad", bad);
  }

  function connect() {
    ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => { lastMsg = Date.now(); };
    ws.onmessage = (e) => {
      lastMsg = Date.now();
      const s = JSON.parse(e.data);
      source = s.source;
      onSnapshot(s);
    };
    ws.onclose = () => {
      setStatus("disconnected", true);
      setTimeout(connect, 1000);
    };
  }

  setInterval(() => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const quiet = Date.now() - lastMsg;
    const waiting = quiet > WAIT_MS;
    setStatus(waiting ? `waiting for data… ${Math.floor(quiet / 1000)} s` : "connected", waiting);
  }, 250);

  const keys = { w: false, a: false, s: false, d: false };
  function sendKeys() {
    if (source === "KEYBOARD" && ws && ws.readyState === WebSocket.OPEN) {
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

  connect();
}

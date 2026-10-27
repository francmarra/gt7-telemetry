# GT7 Live Dashboard (Phase 2) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `gt7 live` shows telemetry in real time in a browser dashboard (from the PS5, a recorded session, or a WASD keyboard simulator), and `gt7 app` follows the session being recorded.

**Architecture:** A frame source (`Capture`, `ReplaySource`, `KeyboardSim`) feeds `LiveState` (pure calculations → JSON snapshot); `LiveServer` (Starlette + uvicorn in a thread) pushes the latest snapshot over `/ws` at ~30 Hz to a canvas page and receives WASD input back. With `--ps5` the frames are also written by the existing `SessionWriter` (2 s chunks), which the Streamlit app picks up as a live session.

**Tech Stack:** Python 3.12, uv, existing phase 1 stack; new runtime deps already installed with Streamlit 1.65: starlette 1.7, uvicorn 0.54, websockets 17.2. Plain HTML/JS/canvas, no framework.

**Spec:** `docs/superpowers/specs/2026-10-14-gt7-live-dashboard-design.md` — the "Decisões da revisão (2026-10-27)" section overrides the rest of it. Read both before any task.

## Global Constraints

- Branch: continue on `feat/phase1` (phase 1 is not merged anywhere yet; there is no remote).
- No new downloads: `starlette`, `uvicorn`, `websockets` are declared in `pyproject.toml` but are already in the venv. Do **not** add `httpx` — test the server with real uvicorn + `websockets.sync.client`.
- UI/CLI copy, code, comments, README and commit messages in English.
- Ports: UDP **33740** (capture, existing), HTTP **8765** (dashboard). Port in use → `port <N> is in use — is another gt7 running?` on stderr, exit code **1**, no traceback.
- Snapshots published at most every **1/30 s**; the server keeps only the latest one.
- `live` writes sessions in **2 s** chunks; `record` keeps **10 s**.
- Keyboard sim: **60 Hz**, `car_id = 0`, track `keyboard-sim`, compound `RM`, never written to disk; fixed envelope **1.3 g**; a lap closes every **2000 m**.
- `--keyboard` and `--demo` never write sessions.
- Quality gates before every commit: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest -q`.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Snapshot schema (contract between Task 2, 5, 6 and 7)

```python
{
  "source": "PS5" | "DEMO" | "KEYBOARD",
  "active": bool,              # False in menu / paused / loading / not on track
  "loss_pct": float,
  "speed_kmh": float, "rpm": float, "gear": int,
  "leds": int,                 # 0..10
  "limiter": bool,             # rpm >= rev limit -> all LEDs red
  "throttle": float, "brake": float,   # 0..1
  "lap": int,
  "current_s": float | None, "last_s": float | None, "best_s": float | None,
  "delta_s": float | None,     # + = slower than best
  "tyres": {"fl"|"fr"|"rl"|"rr": {"temp_c": float, "state": "cold"|"ok"|"hot"|None, "slip": float | None}},
  "g": {"long": float, "lat": float, "pct": float | None},   # pct = % of envelope
  "envelope": {"radii_g": list[float], "provisional": bool} | None,
  "t": float,                  # packet-clock time of the frame, s
}
```

## Review Focus

1. **Old sessions after the schema change** (frames.parquet / parts without `rpm_alert_*` columns, incl. the phase 1 demo session): must load with 0 in the new columns, never crash. Test in Task 1.
2. **Demo source looping** (packet counter and lap number jump back at the end of the session): `LiveState` must keep the best lap and restart the current lap, not produce a negative or huge lap time. Test in Task 2 (`test_counter_reset_restarts_current_lap`).
3. **Malformed or hostile WebSocket input** (non-JSON, wrong keys, non-bool values, huge message): ignored, connection and server survive. Test in Task 5.
4. **Crashed (stale) session vs live session** — both have `frames.parts/` and no `frames.parquet`: only a session whose `meta.json` changed in the last **30 s** is "LIVE". Test in Task 7.
5. **Ctrl+C during `live --ps5`**: server, source and writer closed in that order and the session is merged (`frames.parquet` exists). Test in Task 6 via `--duration`.

---

### Task 1: Rev-limit fields in the frame

**Files:**
- Modify: `src/gt7telemetry/capture/frame.py`, `src/gt7telemetry/capture/packet.py`, `src/gt7telemetry/__init__.py` (`PARSER_VERSION = 2`), `src/gt7telemetry/replay/reader.py` (`load_frames`), `src/gt7telemetry/recorder/writer.py` (`read_parts`, only if needed for the backfill)
- Modify: `tests/helpers/packets.py` (`_INTS`), `tests/helpers/synth.py` (`stadium_lap` columns + new `to_frames`)
- Test: `tests/test_packet.py`, `tests/test_replay.py`

**Interfaces:**
- Produces: `TelemetryFrame.rpm_alert_min: int`, `TelemetryFrame.rpm_alert_max: int` (appended as the **last two** fields). `tests.helpers.synth.to_frames(df: pd.DataFrame) -> list[TelemetryFrame]`. `stadium_lap` sets `rpm_alert_min=6500`, `rpm_alert_max=7500`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_packet.py
def test_parses_rev_alert_rpm() -> None:
    f = parse_packet(build_plain_packet(rpm_alert_min=6500, rpm_alert_max=7800), 0.0)
    assert f is not None and (f.rpm_alert_min, f.rpm_alert_max) == (6500, 7800)

# tests/test_replay.py
def test_old_session_without_rev_alert_columns_loads_with_zero(tmp_path: Path) -> None:
    df = session(1).drop(columns=["rpm_alert_min", "rpm_alert_max"])
    path = write_session(tmp_path, df)
    frames = list(iter_frames(path))
    assert frames and all(f.rpm_alert_min == 0 and f.rpm_alert_max == 0 for f in frames)

def test_old_parts_without_rev_alert_columns_load_with_zero(tmp_path: Path) -> None:
    # same, but the frames live in frames.parts/part-00001.parquet and there is no frames.parquet
```

- [ ] **Step 2: Run** `uv run pytest tests/test_packet.py tests/test_replay.py -q` → FAIL (unknown field / KeyError).
- [ ] **Step 3: Implement.** Offsets `_RPM_ALERT_MIN, _RPM_ALERT_MAX = 0x88, 0x8A`, both `<H`. In the reader, missing `rpm_alert_*` columns are filled with 0 before `df[list(FRAME_COLUMNS)]` (both the `frames.parquet` and the parts path). Add the two ints to `_INTS` in the test packet builder.
- [ ] **Step 4: Run** the full suite → all pass (the phase 1 tests must not need edits beyond the helpers).
- [ ] **Step 5: Commit** `feat(capture): parse the rev-limit alert RPM from the packet`

---

### Task 2: `LiveState`

**Files:**
- Create: `src/gt7telemetry/live/__init__.py` (empty), `src/gt7telemetry/live/state.py`
- Test: `tests/test_live_state.py`

**Interfaces:**
- Consumes: `TelemetryFrame` (Task 1); `TyreConfig`, `TempWindow`; `Envelope.limit_fraction`, `rotate_to_body`, `FORWARD`, `RIGHT`, `G` from `analysis.grip`; `NOMINAL_PERIOD_S`, `LAP_TIME_TOLERANCE_MS`, `LAST_LAP_SAMPLE_FRAMES` from `analysis.laps`; `MIN_SLIP_SPEED_MS`, `WHEELS` from `analysis.tyres`.
- Produces:
  - `class LiveState(tyres: TyreConfig, compound: str | None, source: str, envelope_for: Callable[[int], Envelope | None] = lambda car_id: None)`
  - `LiveState.update(frame: TelemetryFrame) -> None`
  - `LiveState.snapshot(loss_pct: float = 0.0) -> dict[str, Any]` (schema above; before any frame → `None` fields / zeros, `active=False`)
  - constants `LED_COUNT = 10`, `LED_START_FRACTION = 0.7`, `MIN_REV_LIMIT = 6000.0`, `ACCEL_SMOOTH_FRAMES = 9`

Calculation rules (the tests pin them):
- **Rev limit** = `rpm_alert_max` if > 0, else `max(max rpm seen, MIN_REV_LIMIT)`. LED start = `rpm_alert_min` if > 0, else `LED_START_FRACTION * limit`. `leds = clamp(ceil((rpm - start) / (limit - start) * 10), 0, 10)`; `limiter = rpm >= limit`.
- **Clock:** lap time = (packet_id − packet_id at lap start) × `NOMINAL_PERIOD_S`. `packet_id` going down = counter reset → restart the current lap (keep best).
- **Lap change** (`lap` = previous + 1, previous ≥ 1): the finished lap becomes *pending*; after `LAST_LAP_SAMPLE_FRAMES` frames of the new lap, `last_s` = median of `last_lap_ms` over them / 1000. The pending lap is **valid** iff no paused/loading frame during it and `|reported_ms − measured_ms| <= LAP_TIME_TOLERANCE_MS`; a valid lap faster than the best becomes the best and its `(distance, time)` trace becomes the delta reference. Pit detection is skipped live (`# shortcut: pit laps can become the best live lap; reuse detect_pit_stops if it shows up`).
- **`lap` goes down** (restart): discard the current lap, keep best.
- **Delta:** distance += `speed_ms × NOMINAL_PERIOD_S` per active frame; `delta_s = current_s − np.interp(distance, best_d, best_t)`; no best → `None`.
- **Inactive** (`not on_track or paused or loading`): `active=False`, distance not integrated, `delta_s` stays at its last value.
- **Tyres:** state `cold` below `window.low_c`, `hot` above `high_c`, else `ok`; `None` without a window. Slip `(|wheel_rps| × radius − speed) / speed`, `None` below `MIN_SLIP_SPEED_MS`.
- **G:** raw accel = Δvel / `NOMINAL_PERIOD_S` between consecutive frames, mean of the last `ACCEL_SMOOTH_FRAMES`, rotated with `rotate_to_body`, projected on `FORWARD`/`RIGHT`, ÷ `G`. `pct = 100 × envelope.limit_fraction(...)`; envelope requested once via `envelope_for(car_id)` on the first frame.

- [ ] **Step 1: Write the failing tests** (frames built with `synth.session`/`stadium_lap` + `to_frames`; tweak single frames with `dataclasses.replace`)

```python
def test_leds_use_packet_rev_alert()             # alert 6500/7500: rpm 6400→0, 7000→5, 7500→10 & limiter
def test_leds_fall_back_to_max_rpm_seen()        # alerts 0: limit = max(seen, 6000); start = 0.7*limit
def test_lap_times_after_lap_change()            # session(3): last_s ≈ lap1 time (±0.02); best_s set
def test_delta_one_second_slower_lap()           # lap1 at 40 m/s, lap2 uniformly +1.0 s: delta ≈ +0.5 (±0.05) at half distance, ≈ +1.0 (±0.05) at the end
def test_no_best_lap_gives_no_delta()            # during lap 1 → delta_s is None
def test_invalid_lap_never_becomes_best()        # lap with a paused frame, or reported time off by 0.5 s → best_s stays None
def test_tyre_states()                           # RM window 65..95: 40→"cold", 80→"ok", 100→"hot"; compound None → None
def test_slip_none_below_3_ms()
def test_point_on_envelope_boundary_is_100_pct() # Envelope(radii_g=np.full(36, 1.0), sessions=2), steady 1 g lateral (stadium_lap curve, v²/r = g) → pct ≈ 100 (±5)
def test_menu_frames_are_inactive_and_freeze_delta()
def test_restart_keeps_best_and_restarts_lap()   # lap 3 → lap 1
def test_counter_reset_restarts_current_lap()    # packet_id drops to 0 mid-lap: current_s small and ≥ 0, best kept
def test_snapshot_is_json_serialisable()         # json.dumps(snapshot()) works, before and after frames
```

- [ ] **Step 2: Run** `uv run pytest tests/test_live_state.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `LiveState` per the rules above. Keep per-frame work O(1) except `np.interp` on the best trace (store it as numpy arrays once per new best).
- [ ] **Step 4: Run** → PASS; full suite green.
- [ ] **Step 5: Commit** `feat(live): add LiveState with LEDs, lap times, delta, tyres and g-g`

---

### Task 3: `ReplaySource`

**Files:**
- Create: `src/gt7telemetry/live/sources.py`
- Test: `tests/test_live_sources.py`

**Interfaces:**
- Consumes: `replay.reader.iter_frames`, `NOMINAL_PERIOD_S`.
- Produces: `class ReplaySource(session_dir: Path, loop: bool = True, sleep: Callable[[float], None] = time.sleep)`, iterable of `TelemetryFrame`; `close() -> None`; attribute `loss_pct = 0.0`. Sources are duck-typed: anything iterable over `TelemetryFrame` with `close()` and `loss_pct` (`KeyboardSim` follows the same shape). The PS5 path uses `Capture` directly in the CLI (it needs the `CapturedPacket` for the writer).

- [ ] **Step 1: Write the failing tests**

```python
def test_replays_at_original_pace(tmp_path)   # 120 frames, fake sleep: sum(sleeps) ≈ 119/60 (±0.01), loop=False ends after 120 frames
def test_loops_until_closed(tmp_path)         # loop=True: more than 120 frames come out; close() from inside the loop ends iteration
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Sleep `(pid − prev_pid) × NOMINAL_PERIOD_S` between frames, clamped to `[0, 0.1]` (counter resets and gaps don't stall the replay).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(live): add ReplaySource for --demo`

---

### Task 4: `KeyboardSim`

**Files:**
- Create: `src/gt7telemetry/live/keyboard_sim.py`
- Test: `tests/test_keyboard_sim.py`

**Interfaces:**
- Consumes: `TelemetryFrame` (Task 1); `LiveState` (Task 2, in tests only).
- Produces: `class KeyboardSim(start_time: float = 0.0, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic)`; `set_keys(keys: dict[str, bool]) -> None` (keys `w/a/s/d`); `step() -> TelemetryFrame` (advances exactly `1/60` s, no sleeping); iterable (real-time loop: `step()` then sleep to hold 60 Hz); `close()`; `loss_pct = 0.0`. Constants: `HZ = 60`, `LAP_LENGTH_M = 2000.0`, `GRIP_G = 1.3`, `REV_LIMIT = 8000.0`, `RPM_ALERT_MIN = 6500`, `RPM_ALERT_MAX = 7900`, `UP_SHIFT = 0.95`, `DOWN_SHIFT = 0.55`, `PEDAL_RISE_S = 0.15`, `PEDAL_FALL_S = 0.10`, `START_TEMP_C = 40.0`, `AMBIENT_C = 25.0`.

Model (values not pinned here are the implementer's tuning):
- Pedals/steer: ramp toward 1 (or ±1) at `1/PEDAL_RISE_S` per s while held, back to 0 at `1/PEDAL_FALL_S` per s.
- Longitudinal: throttle × per-gear max accel (6 gears, decreasing), brake × 1.2 g, minus drag ∝ v². Speed never < 0.
- Gears: `rpm = max(idle, REV_LIMIT × v / top_speed[gear])`; up-shift above `UP_SHIFT × REV_LIMIT`, down-shift below `DOWN_SHIFT × REV_LIMIT`.
- Yaw: kinematic bicycle, `ψ̇ = −v·tan(steer × max_angle) / wheelbase` (**D = right turn ⇒ ψ decreases**, which gives `a_lat_g > 0` with `grip.RIGHT`). Combined demand above `GRIP_G` is scaled back onto the friction circle and the excess becomes rear-wheel slip (`wheel_rps` above `v / radius`).
- World: `vel = v·(sin ψ, 0, cos ψ)`, quaternion `(0, sin(ψ/2), 0, cos(ψ/2))` — same convention as `tests/helpers/synth.py`.
- Laps: `lap` starts at 1; every `LAP_LENGTH_M` of distance → `lap += 1`, `last_lap_ms` = lap ticks × 1000/60 (rounded), `best_lap_ms` = min so far (−1 before the first lap).
- Tyres: `dT/dt = k_heat × (|slip| + |a_lat_g|) − k_cool × (T − AMBIENT_C)`, start at `START_TEMP_C`; tuned so hard driving crosses the RM window (65–95 °C) within ~2 minutes.
- Frame: `car_id=0`, `on_track=True`, `paused=loading=False`, `packet_id` +1 per step, `t_recv = start_time + ticks/60`, fuel 50/100, `rpm_alert_min/max` from the constants.

- [ ] **Step 1: Write the failing tests**

```python
def test_pedal_ramp()                       # hold W: throttle ≈ 1 after 9 steps (0.15 s), back to 0 within 6 steps of release
def test_throttle_raises_speed_and_rpm()
def test_brake_stops_the_car()              # never negative speed
def test_gearbox_shifts_up_and_down()       # full throttle reaches gear ≥ 4; braking to ~5 m/s gets back to gear ≤ 2
def test_steer_right_gives_positive_lateral_g()   # frames fed to LiveState: hold W then W+D → g.lat > 0; W+A → < 0
def test_slip_rises_above_grip_limit()      # fast + full steer → rear slip > wheelspin threshold; gentle → ≈ 0
def test_tyres_heat_with_slip_and_cool_on_straight()
def test_lap_closes_every_2_km()            # drive until lap == 2: last_lap_ms > 0, best_lap_ms == last_lap_ms, LiveState reports a *valid* best
def test_frames_are_complete()              # every field set, no NaN; car_id == 0
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(live): add WASD keyboard simulator`

---

### Task 5: `LiveServer`

**Files:**
- Create: `src/gt7telemetry/live/server.py`, `src/gt7telemetry/live/static/dashboard.html` (minimal placeholder `<canvas id="gg">` + `<script src="/static/dashboard.js">`; the real page is Task 7)
- Modify: `pyproject.toml` (`starlette`, `uvicorn`, `websockets` in `dependencies`)
- Test: `tests/test_live_server.py`

**Interfaces:**
- Produces: `class PortInUseError(Exception)` with `.port: int` and message `port <N> is in use — is another gt7 running?`; `class LiveServer(port: int = 8765, host: str = "127.0.0.1", on_input: Callable[[dict[str, bool]], None] | None = None)`; `start() -> None` (raises `PortInUseError`; returns once uvicorn is serving, ≤ 5 s); `publish(snapshot: dict[str, Any]) -> None` (thread-safe); `stop() -> None`; `url: str` property. Routes: `GET /` → `dashboard.html`; `/static/*` → `live/static/`; `WS /ws`.

Design: `publish` stores `(version, snapshot)` under a lock. Each WebSocket handler runs a send loop (sleep 1/60 s; send when the version changed — so slow clients only ever get the latest, and every client gets every new version = broadcast) and a receive task. Inputs are accepted only as a JSON object with exactly the keys `w, a, s, d`, all `bool`; anything else is ignored. Messages > 1 KB are ignored. Port check: bind a TCP socket to `(host, port)` before starting uvicorn. uvicorn runs via `uvicorn.Server(Config(app, host, port, log_level="warning", ws="websockets"))` in a daemon thread; `stop()` sets `should_exit` and joins.

- [ ] **Step 1: Write the failing tests** (free port helper from `tests/helpers/fake_ps5.py` or a local one; client `websockets.sync.client.connect`)

```python
def test_index_serves_dashboard()           # urllib GET / → 200, contains '<canvas'
def test_ws_receives_published_snapshot()   # publish({"t": 1.0, ...}) → client gets it as JSON
def test_slow_client_gets_only_latest()     # publish 100 times without reading, then read → t == 99, and no backlog of 100 messages
def test_disconnecting_client_does_not_affect_others()
def test_wasd_input_reaches_callback()      # send {"w": true, "a": false, "s": false, "d": false} → on_input called with it
def test_malformed_input_is_ignored()       # "not json", {"w": 1}, {"x": true}, 10 KB string → no callback, connection still open, next valid input works
def test_port_in_use_raises()               # occupy the port with a socket → PortInUseError, .port matches
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement**; add the three deps to `pyproject.toml` and run `uv lock` (must not download anything — all are installed).
- [ ] **Step 4: Run** → PASS; `uv run mypy src` clean (uvicorn/starlette ship types).
- [ ] **Step 5: Commit** `feat(live): add LiveServer (Starlette + uvicorn, latest-only WebSocket)`

---

### Task 6: `gt7 live` command and port errors

**Files:**
- Modify: `src/gt7telemetry/cli.py`, `src/gt7telemetry/analysis/grip.py` (`load_envelope`), `README.md` (new "Live dashboard" section: the three commands and the port)
- Test: `tests/test_cli.py`, `tests/test_grip_envelope.py`

**Interfaces:**
- Consumes: `LiveState` (Task 2), `ReplaySource` (Task 3), `KeyboardSim` (Task 4), `LiveServer`, `PortInUseError` (Task 5), `SessionWriter(chunk_seconds=2.0)`, `read_meta`.
- Produces: `load_envelope(roots, car_id, track, current: tuple[pd.DataFrame, pd.DataFrame] | None, current_dir=None) -> Envelope` — with `current=None` no current-session points are added and `sessions == len(others)`. CLI: `gt7 live (--ps5 IP | --demo SESSION | --keyboard) [--track] [--tyres] [--sessions-dir sessions] [--no-raw] [--duration S] [--port 8765] [--no-browser]` plus the hidden `--send-port/--bind-port/--bind-host`. `LIVE_CHUNK_SECONDS = 2.0`, `PUBLISH_INTERVAL_S = 1 / 30`.

Flow of `_live`:
1. Source: `--ps5` → ask track/compound exactly like `record` (reuse `_ask_track`/`_ask_compound`, share the argument definitions with a helper instead of copying them), `Capture` + `SessionWriter`; `--demo` → `ReplaySource`, compound/track from `read_meta`; `--keyboard` → `KeyboardSim`, compound `RM`, `envelope_for` returns `Envelope(radii_g=np.full(36, 1.3), sessions=0)`.
2. PS5/demo `envelope_for(car_id)`: matching completed sessions under `--sessions-dir` (+ `sample_data`) → `load_envelope(..., current=None)`; none → `None`. (`# shortcut: loaded synchronously on the first frame; move to a thread if the first-frame stall is noticeable`)
3. `LiveServer(port, on_input=sim.set_keys if keyboard else None).start()`; unless `--no-browser`, `webbrowser.open(server.url)`; print `live dashboard at <url>; Ctrl+C to stop`.
4. Loop: PS5 → `writer.add(pkt)` then `state.update(pkt.frame)`; others → `state.update(frame)`; publish `state.snapshot(source.loss_pct)` at most every `PUBLISH_INTERVAL_S`. `--duration` stops via `threading.Timer` like `record`.
5. `finally`: `server.stop()` → source/capture `close()` → `writer.close(stats)`; print the saved path like `record`.
- `PortInUseError` → stderr message, return 1. `Capture(...)` raising `OSError` while binding (in `record` **and** `live`) → `port <bind_port> is in use — is another gt7 running?`, return 1.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_grip_envelope.py
def test_load_envelope_without_current_session()   # one matching session under roots → sessions == 1, radii > 0

# tests/test_cli.py  (fake LiveServer class monkeypatched into gt7telemetry.cli: records publishes, no network)
def test_live_parser_sources_are_mutually_exclusive()   # --ps5 x --keyboard → SystemExit; none → SystemExit
def test_live_ps5_records_and_publishes(tmp_path, monkeypatch)   # FakePS5 120 packets, --duration 1 --no-browser --track spa --tyres RM → exit 0, one session dir with frames.parquet, ≥ 1 published snapshot with source "PS5"
def test_live_demo_does_not_record(tmp_path, monkeypatch)        # --demo <synthetic session> --duration 0.5 → snapshots published, no new session dir
def test_live_keyboard_does_not_record(tmp_path, monkeypatch)    # --keyboard --duration 0.5 → snapshots with source "KEYBOARD", nothing written
def test_record_port_in_use(tmp_path, capsys)   # occupy UDP bind port → exit 1, "is in use" on stderr, no "Traceback"
def test_live_port_in_use(tmp_path, capsys, monkeypatch)   # fake server whose start() raises PortInUseError → exit 1, message
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** (+ README section).
- [ ] **Step 4: Run** → PASS; full suite green.
- [ ] **Step 5: Commit** `feat(cli): add gt7 live (PS5, demo, keyboard) and clear port-in-use errors`

---

### Task 7: Dashboard page

**Files:**
- Create/replace: `src/gt7telemetry/live/static/dashboard.html`, `dashboard.css`, `dashboard.js`
- Test: `tests/test_live_server.py` (extend `test_index_serves_dashboard`)

**Interfaces:**
- Consumes: the snapshot schema (Global Constraints) over `ws://<host>/ws`; sends `{"w","a","s","d"}` booleans.

Layout per the spec's "Híbrido A + B" diagram, one 16:9 dark screen, `font-variant-numeric: tabular-nums`, English labels (`CURRENT`, `LAST`, `BEST`, `waiting for data…`, `disconnected`):
- Top: 10 shift LEDs (green → yellow → red, all red + blink when `limiter`); 4 tyre boxes coloured by `state` (blue cold / green ok / red hot / grey `None`) with °C and slip %; big gear + km/h + rpm; big delta (green < 0, red > 0, `—` for `None`) and the three times (`m:ss.sss`).
- Bottom: canvas with throttle (green) and brake (red) over the last 15 s (history kept in the browser, keyed on `t`); G-G canvas with the envelope polygon (`radii_g` per sector; `−π…π` from `atan2(lat, long)`, same sectoring as `Envelope._sector`), current point, short trail and `pct` %, label `provisional envelope` when `provisional`.
- Corner: `loss_pct` (yellow > 5 %) and `source`.
- `active == false` → whole panel at 40 % opacity. No snapshot for > 2 s while connected → `waiting for data… N s`. Socket closed → `disconnected`, reconnect every 1 s.
- `source == "KEYBOARD"` → `keydown`/`keyup` for W/A/S/D send the full key state when it changes (ignore auto-repeat), and a hint `drive with W A S D` is shown. Release all keys on `blur`.

- [ ] **Step 1: Extend the test**: `GET /` contains `id="leds"`, `id="tyres"`, `id="trace"`, `id="gg"`; `GET /static/dashboard.js` and `/static/dashboard.css` → 200.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the page.
- [ ] **Step 4: Run** the test → PASS. **Manual check:** `uv run gt7 live --keyboard`, drive with WASD in the browser: pedals trace, gear/rpm/LEDs, tyres going blue → green, a lap after 2 km with delta on the next lap, G-G point inside the 1.3 g circle. Screenshot to `docs/live-keyboard.png`. Also `uv run gt7 live --demo .superpowers/sdd/2026-10-10-gt7-tyre-telemetry-phase1/demo/2026-10-10_1200_car3345`.
- [ ] **Step 5: Commit** `feat(live): add the race dashboard page`

---

### Task 8: App follows the live session

**Files:**
- Modify: `src/gt7telemetry/replay/reader.py` (add `is_live`), `src/gt7telemetry/app/main.py`
- Test: `tests/test_replay.py`, `tests/test_app.py`

**Interfaces:**
- Produces: `is_live(session_dir: Path, now: float | None = None) -> bool` — `frames.parts/` exists, no `frames.parquet`, `meta.json` modified within `LIVE_STALE_S = 30.0` s.

App changes:
- Session select label: `🔴 LIVE · <name>` for live sessions.
- Cache key of `analyse` adds `sessions_stamp: float` = max `meta.json` mtime over all sessions under the roots (fixes the phase 1 minor "cache not invalidated when new sessions for the same car/track are recorded"; the live session's own meta changes every 2 s, so it re-analyses too).
- `analyse(...)` wrapped in `try/except Exception` → `st.error(f"Could not analyse this session: {exc}")` and return (fixes the "raw traceback" minor).
- Live session only: a `@st.fragment(run_every=5)` watcher that reads the session's `meta.json` mtime and calls `st.rerun()` when it changed since the render (fragments cannot write to the sidebar, so the whole app reruns instead of the page body).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_replay.py
def test_is_live()     # parts + fresh meta → True; parts + meta older than 30 s (now=mtime+31) → False; frames.parquet → False

# tests/test_app.py
@pytest.mark.parametrize("page", ["Lap", "Corners", "Map", "Stints"])
def test_live_session_renders(tmp_path, monkeypatch, page)   # session(4) written only as frames.parts/part-00001.parquet, meta incomplete → label contains "LIVE", page renders without exception
def test_analysis_failure_shows_error(sessions_root, monkeypatch)   # monkeypatch gt7telemetry.analysis.pipeline.analyse_session to raise ValueError("boom") → at.error contains "Could not analyse", no exception
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; full suite + all gates green.
- [ ] **Step 5: Commit** `feat(app): follow the live session and show analysis errors instead of tracebacks`

---

## After the last task

- Update `.superpowers/sdd/2026-10-10-gt7-tyre-telemetry-phase1/progress.md`: the three phase 1 minors fixed here (traceback, port in use, cache) are closed.
- Stop before merge/push (no remote yet) and report.

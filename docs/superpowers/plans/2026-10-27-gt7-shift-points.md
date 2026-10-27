# GT7 Per-Car Shift Points — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Learn the ideal upshift RPM per car (and BoP H/M/L) from recorded sessions and turn the live dashboard's shift LEDs fluorescent blue at that RPM.

**Architecture:** `analysis/shift.py` fits one engine force curve per car from full-throttle samples of all gears (linear least squares with a shared drag term) and derives each gear's crossover RPM. `gt7 live` learns the points on the first frame (like the grip envelope), prints them, and `LiveState` adds `shift_rpm`/`shift_now` to the snapshot; the dashboard paints the LEDs blue.

**Tech Stack:** existing (numpy, pandas); no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-27-gt7-shift-points-design.md` (commit `9d766ba`). Read it before any task.

## Global Constraints

- Branch `feat/phase1`. No new dependencies.
- `--bop` accepts only `H`, `M`, `L`; stored in `meta.json` as `bop` (`null` when absent; old meta files without the key read as `null`).
- Session choice: same car + same BoP → same car, any BoP (incl. `null`) → none. Completed sessions only (`frames.parquet`), the **20** most recent.
- Useful samples: throttle ≥ **0.98**, brake **0**, |a_lat_g| < **0.3**, speed > **8 m/s**, same gear for ≥ **0.3 s**, `on_track`, not paused/loading. Slope correction: `a_long_g + vel_y / speed_ms`.
- Engine curve nodes every **250 rpm**; a node needs ≥ **30** samples. Crossover search step **25 rpm**.
- LEDs: fill from 70 % of the rev limit to `shift_rpm`; `rpm ≥ shift_rpm` → all **`#00e5ff`** with glow; limiter still blinks red; top gear never blue.
- Console output ASCII only (`->`, `|`): the Windows console may not encode `→`/`·`.
- Code, comments, CLI/UI copy, commits in English; commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Gates before every commit: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest -q`.

## Review Focus

1. **Low-speed traction limit** (1st gear wheelspin under-reads the engine): samples with rear slip > `wheelspin` threshold must not enter the fit, or 1→2 comes out early. Test in Task 2 (`test_wheelspin_samples_are_ignored`).
2. **Data that never reaches the needed RPM** (autopilot short-shifts): that gear gets `None` and the game's alert is used — never an extrapolated guess. Test in Task 2.
3. **Sessions of the same car with a different setup** (other gear ratios): ratios are a median, so a mix gives wrong points — known limitation, printed source line shows how many sessions were used. No test; listed in README.
4. **Gear 0 / reverse / top gear in the snapshot**: `shift_rpm` is `None`, LEDs never blue. Test in Task 3.
5. **A session in the roots with a corrupt `frames.parquet`**: skipped, learning continues. Test in Task 2 (`test_learn_skips_unreadable_session`).

---

### Task 1: `--bop` stored in the session

**Files:**
- Modify: `src/gt7telemetry/recorder/session.py` (`SessionMeta.bop: str | None = None`, last field), `src/gt7telemetry/recorder/writer.py` (`SessionWriter(..., bop: str | None = None)` → meta), `src/gt7telemetry/cli.py` (`--bop` in `_add_session_args`, `choices=["H", "M", "L"]`, `type=str.upper`; passed to both writers)
- Test: `tests/test_recorder.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `SessionMeta.bop`; `SessionWriter(root, *, track, compound, bop=None, ...)`; `args.bop: str | None` on `record` and `live`.

- [ ] **Step 1: Failing tests** — `test_writer_stores_bop` (writer with `bop="M"` → `read_meta(...).bop == "M"`); `test_old_meta_without_bop_reads_none` (meta.json without the key → `None`); `test_record_bop_flag` (`_record(tmp_path, "--track", "spa", "--tyres", "RM", "--bop", "m")` → meta `bop == "M"`); `test_bop_flag_rejects_other_values` (`--bop X` → `SystemExit`).
- [ ] **Step 2: Run** `uv run pytest tests/test_recorder.py tests/test_cli.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** full suite → PASS.
- [ ] **Step 5: Commit** `feat(cli): record the BoP version (--bop H/M/L) in the session meta`

---

### Task 2: Engine curve and shift points (`analysis/shift.py`)

**Files:**
- Create: `src/gt7telemetry/analysis/shift.py`
- Modify: `tests/helpers/synth.py` (add `accel_run`)
- Test: `tests/test_shift.py`

**Interfaces:**
- Consumes: `add_lap_ids`, `add_distance` (laps), `add_body_accel`, `G` (grip), `add_slip`, `WHEELS` (tyres), `load_frames`, `list_sessions`, `read_meta`, `FRAMES_FILE`, `load_tyre_config().wheelspin_slip`.
- Produces:
  - `@dataclass(frozen=True) class EngineFit: rpm_nodes: np.ndarray; force: np.ndarray` (NaN where < 30 samples)`; ratios: dict[int, float]` (rpm per m/s)`; c2: float; c0: float`
  - `@dataclass(frozen=True) class ShiftPoints: points: dict[int, float | None]` (key = gear shifted from)`; top_gear: int | None; source: str`
  - `useful_samples(frames: pd.DataFrame, wheelspin_slip: float) -> pd.DataFrame` (columns `gear, rpm, speed_ms, a_ms2`)
  - `fit_engine(sessions: Sequence[pd.DataFrame], wheelspin_slip: float) -> EngineFit | None` (None: < 2 gears with samples, or lstsq rank-deficient)
  - `shift_points(fit: EngineFit, rev_limit: float) -> dict[int, float | None]`
  - `learn_shift_points(roots: Sequence[Path], car_id: int, bop: str | None) -> ShiftPoints`
  - constants `MIN_THROTTLE = 0.98`, `MAX_LAT_G = 0.3`, `MIN_SPEED_MS = 8.0`, `SETTLE_S = 0.3`, `NODE_RPM = 250.0`, `MIN_NODE_SAMPLES = 30`, `SEARCH_STEP_RPM = 25.0`, `MAX_SESSIONS = 20`

Algorithm notes:
- Fit unknowns `[F(node_0..node_n), c2, c0]`; row per sample: `k_g·(1−w)` and `k_g·w` on the two nodes around its rpm (`w` = position between them), `−v²`, `−1`; target `a_ms2`. Drop nodes with < 30 samples (their columns removed → NaN in `force`).
- `shift_points`: for each gear `g` with a next gear `g+1` in `ratios`, scan `r` from the lowest defined node upwards by 25 rpm to `rev_limit`: need `F(r)` and `F(r·k_{g+1}/k_g)` both defined (interpolate between defined nodes only; undefined → stop with `None`); first `r` where `k_{g+1}·F(r·k_{g+1}/k_g) ≥ k_g·F(r)` → point; reaching `rev_limit` with everything defined → `rev_limit`. Any used `F ≤ 0` → `None`.
- `learn_shift_points`: sessions per the Global Constraints rule; `rev_limit` = max `rpm_alert_max` (> 0) over the frames, else max rpm; `top_gear` = highest gear in `ratios`; `source` e.g. `"car 3531, BoP M, 3 sessions"`, `"car 3531, any BoP, 2 sessions"`, `"no shift data for car 3531"`. Unreadable sessions are skipped.
- `synth.accel_run(force: Callable[[np.ndarray], np.ndarray], ratios: dict[int, float], shift_rpm: float, c2: float = 0.0004, c0: float = 0.1, hz: int = 60) -> pd.DataFrame`: straight-line full-throttle run from 5 m/s through all gears (shift when rpm ≥ `shift_rpm`, 0.2 s with throttle 0 during the shift), integrating `a = k_g·F(rpm) − c2·v² − c0`; frames in GT7 conventions (body −z forward, quaternion rotated by π like `stadium_lap`), `rpm_alert_max = shift_rpm`, one lap, valid packet ids/times.

- [ ] **Step 1: Failing tests** (`tests/test_shift.py`; truth computed by calling `shift_points` on an `EngineFit` built from the true `force` and ratios)

```python
def test_rising_power_shifts_at_the_limit()          # F rising over 3000-8000, ratios {1:400,2:290,3:220,4:175}, run to 8000 → every point == 8000 (±25)
def test_peaky_engine_shifts_before_the_limit()      # F peaks at 6000 then falls → points < 8000 and within ±50 rpm of truth
def test_wider_ratio_gap_shifts_later()              # same engine, 2nd gear taller → 1->2 point higher than with the close ratio
def test_missing_rpm_range_gives_none()              # run shifting at 6000 with rising F → points None (needs data up to 8000)
def test_braking_cornering_and_fresh_shifts_are_ignored()   # add frames with brake=1 / a_lat 1 g / right after a gear change → useful_samples drops them
def test_slope_is_corrected()                        # same run with a constant 3 % climb (vel_y) → points equal to the flat run (±50)
def test_wheelspin_samples_are_ignored()             # 1st-gear rear slip 0.3 on half the samples → 1->2 unchanged (±50)
def test_learn_prefers_same_bop_then_any_bop(tmp_path)   # sessions: car A bop M (peaky), car A bop H (rising), car A null, car B → (A, "M") uses only M; (A, "L") uses H+null ("any BoP"); (C, None) → points {} and "no shift data for car C"
def test_learn_uses_the_20_most_recent(tmp_path)     # 22 sessions → source says "20 sessions"
def test_learn_skips_unreadable_session(tmp_path)    # one frames.parquet overwritten with garbage → still learns from the others
```

- [ ] **Step 2: Run** `uv run pytest tests/test_shift.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `shift.py` and `synth.accel_run`.
- [ ] **Step 4: Run** → PASS; full suite green.
- [ ] **Step 5: Real-data check (ledger):** `uv run gt7 replay sessions/2026-10-27_1756_car3531 --reparse` (that session was stopped hard and has no `frames.parquet`), then `learn_shift_points([Path("sessions")], 3531, None)` → 2->3 and 4->5 within ±150 rpm of 7350 and 6850. Record the full output in the ledger; a miss is a finding, not a reason to tune the test.
- [ ] **Step 6: Commit** `feat(analysis): learn per-car shift points from full-throttle samples`

---

### Task 3: `shift_rpm` / `shift_now` in `LiveState`

**Files:**
- Modify: `src/gt7telemetry/live/state.py`
- Test: `tests/test_live_state.py`

**Interfaces:**
- Consumes: `ShiftPoints` (Task 2).
- Produces: `LiveState(..., shift_points_for: Callable[[int], ShiftPoints] | None = None)` (called once on the first frame, like `envelope_for`); snapshot gains `shift_rpm: float | None` and `shift_now: bool`.

Rules: gear ≤ 0 or ≥ `top_gear` → `None`; learned point for the gear → it; else `rpm_alert_min` if > 0; else `None`. `shift_now = shift_rpm is not None and rpm >= shift_rpm`. LEDs: `full = shift_rpm` when set, else the rev limit (no blue); start stays 70 % of the limit.

- [ ] **Step 1: Failing tests** — `test_shift_rpm_uses_learned_point` (points {2: 7350}, gear 2, rpm 7400 → shift_rpm 7350, shift_now, leds 10); `test_shift_rpm_falls_back_to_game_alert` (no point for gear 3 → 7300 from the frame); `test_top_gear_and_neutral_never_shift` (top_gear 6: gear 6 and gear 0 → shift_rpm None, shift_now False at 7900); `test_snapshot_is_json_serialisable` still passes with the new fields.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; full suite green.
- [ ] **Step 5: Commit** `feat(live): expose the shift point of the current gear in the snapshot`

---

### Task 4: `gt7 live` learns and prints the points; blue LEDs

**Files:**
- Modify: `src/gt7telemetry/cli.py`, `src/gt7telemetry/live/static/dashboard.js`, `src/gt7telemetry/live/static/dashboard.css`, `README.md` (Live dashboard: `--bop`, blue LEDs, how the points are learned, the setup limitation)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `learn_shift_points` (Task 2), `LiveState(shift_points_for=...)` (Task 3), `args.bop` (Task 1).

CLI: PS5 → `learn_shift_points(roots, car_id, args.bop)`; demo → the demo meta's `bop`; keyboard → `ShiftPoints({}, None, "keyboard simulator: using the game's alert")`. On the first frame print one line: `shift points (<source>): 1->2 7900 | 2->3 7350 | 5->6 game alert` (or the "no shift data" source alone). JS: `leds.classList.toggle("shift", s.shift_now)`; CSS `.leds.shift .led { background: #00e5ff; box-shadow: 0 0 12px #00e5ff; }`, the limiter rule keeps priority.

- [ ] **Step 1: Failing tests** — `test_live_prints_shift_points` (fake server; `--demo` of a synthetic `accel_run` session written under `--sessions-dir` with car 3345, bop M → stdout contains `shift points (car 3345, BoP M, 1 sessions)` and `1->2`); `test_live_without_history_prints_no_shift_data` (`--keyboard` → `using the game's alert`); `test_live_ps5_records_bop` (existing PS5 test + `--bop H` → meta `bop == "H"`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** CLI + JS/CSS + README.
- [ ] **Step 4: Run** → PASS; full suite green. **Manual check:** `uv run gt7 live --demo sessions/2026-10-27_1756_car3531` in the browser — LEDs turn blue around the learned points; screenshot to `docs/live-shift-blue.png`.
- [ ] **Step 5: Commit** `feat(live): blue shift lights at the learned shift point`

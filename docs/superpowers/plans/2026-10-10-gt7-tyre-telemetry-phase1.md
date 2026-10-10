# GT7 Tyre Telemetry — Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record GT7 telemetry from a PS5 and analyse it after the session with a tyre focus (per-wheel slip, % of grip limit, understeer/sideslip, temperature window, stint degradation) on top of a distance-aligned lap comparison, in a Streamlit app that also runs from a bundled sample session.

**Architecture:** One Python package `gt7telemetry` with `capture` (UDP + Salsa20 + parser), `recorder` (chunked Parquet + `meta.json` + `raw.bin`), `replay` (reads sessions back), `analysis` (`laps`, `tyres`, `grip`, `pipeline` — pure functions on DataFrames; only `grip.load_envelope` reads several sessions, via DuckDB), `app` (Streamlit) and `cli` (`gt7`). Analysis is built and tested on synthetic data first; the real sample session (Task 9) pins the axis/unit conventions and feeds the integration and app tests.

**Tech Stack:** Python 3.12, uv, pycryptodome (Salsa20 cipher only), pyarrow, pandas, numpy, DuckDB, Streamlit, Plotly; dev: pytest, ruff, mypy, pandas-stubs; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-10-10-gt7-telemetry-design.md` (commit `e4e3035`). Read it before any task.

## Global Constraints

- Phase 1 only. No live view, no LLM coach, no setup analysis, no automatic track recognition.
- The UDP/Salsa20 parser is our own code; do **not** depend on `gt-telem` or any GT7 library. pycryptodome is used only for the Salsa20 primitive.
- Protocol constants (verified against Nenkai PDTools, Bornhall gt7telemetry, snipem gt7dashboard): heartbeat sent to PS5 port **33739**, packets received on port **33740**; heartbeat every **10 s**; Salsa20 key = `b"Simulator Interface Packet GT7 ver 0.0"[:32]`; IV1 = little-endian uint32 at **0x40**; IV2 = IV1 XOR key-by-heartbeat (`A` **0xDEADBEAF**, `B` **0xDEADBEEF**, `~` **0x55FABB4F**); nonce = IV2 (LE, 4 B) + IV1 (LE, 4 B); decrypted magic = LE uint32 at 0x00 == **0x47375330** (`G7S0`); sizes `A` **296**, `B` **316**, `~` **344** bytes. The tool always uses heartbeat `~`.
- All frame values in SI units, converted in the parser.
- Laps aligned by distance, resampled every **1 m**.
- Valid lap: lap number changes, no `paused`/`loading` frames, computed time matches `last_lap_ms` within **±0.1 s**, not a pit in/out lap. Suspect lap: length differs **>2 %** from the session median; never a reference.
- Slip undefined below **3 m/s**. Default thresholds lock-up **−0.15**, wheelspin **+0.15** (in `tyres.toml`).
- No packets for **~5 s** → message `no data from <ip>, check the IP and that GT7 is running`; keep trying. Bad-magic ratio **>50 %** → protocol-change warning.
- Session written in chunks of **~10 s**; readable after a crash.
- Code, README, commit messages in English. MIT licence. Small incremental commits (one or more per task, never one giant commit). Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Quality gates before every commit: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest`.

## Review Focus

1. **Crash mid-recording** (process killed, no clean close): the session directory has `frames.parts/` but no `frames.parquet` → `load_frames` must still return all written chunks and `meta.incomplete` stays `True`. Test in Task 6.
2. **Laps without a usable reference time** — first lap of a session (`last_lap_ms == -1`), session starting mid-lap, race restart (lap counter goes back to 1): must be marked invalid, never crash, and restart laps must not merge with earlier laps. Test in Task 10.
3. **Packets without steering** (heartbeat `A` sessions / `steering` null): understeer is NaN and every app page still renders. Tests in Tasks 14 and 17.
4. **Car stationary or very slow** (pit box, grid, pause): no division warnings, slip/sideslip/understeer NaN and excluded from statistics and the envelope. Tests in Tasks 12 and 14.
5. **Reference and comparison laps of different length** (one ran wide, or a suspect lap): delta computed only on the common distance range; suspect laps not offered as reference. Tests in Tasks 11 and 17.

---

## File Structure

```
pyproject.toml, uv.lock, LICENSE, README.md, .gitignore, tyres.toml (user copy, optional, gitignored)
.github/workflows/ci.yml
src/gt7telemetry/
  __init__.py            # __version__, PARSER_VERSION
  default_tyres.toml     # packaged defaults
  config.py              # TyreConfig loading
  capture/
    __init__.py
    frame.py             # TelemetryFrame, FRAME_COLUMNS
    crypto.py            # decrypt / encrypt, protocol constants
    packet.py            # parse_packet (offsets)
    udp.py               # Capture, CaptureStats, PacketSequencer, CapturedPacket
  recorder/
    __init__.py
    session.py           # SessionMeta, Stint, read/write meta, session_dir_name
    raw.py               # raw.bin write/iterate
    writer.py            # SessionWriter (chunked parts → frames.parquet)
  replay/
    __init__.py
    reader.py            # load_frames, iter_frames, iter_raw_frames, reparse_session, list_sessions
  analysis/
    __init__.py
    laps.py              # lap ids, distance, lap table, resample, delta, corners
    tyres.py             # slip, temp window, pit stops, stints, trends
    grip.py              # body accel, sideslip, understeer, Envelope, load_envelope
    pipeline.py          # analyse_session, corner_table
  app/
    __init__.py
    main.py              # Streamlit entry: sidebar + page switch
    charts.py            # pure Plotly figure builders
    views/{__init__,lap,corners,map,stints}.py
  cli.py                 # gt7 record / replay / app
sample_data/<session>/   # real sample session (Task 9)
tests/
  helpers/{__init__,packets,synth,fake_ps5}.py
  fixtures/{real_packets.bin,sample_expectations.toml}
  test_*.py
```

---

### Task 1: Project scaffold, tooling and CI

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `LICENSE`, `src/gt7telemetry/__init__.py`, `tests/test_package.py`, `.github/workflows/ci.yml`, `uv.lock` (generated)

**Interfaces:**
- Produces: package `gt7telemetry` with `__version__ = "0.1.0"` and `PARSER_VERSION: int = 1`; console script `gt7 = "gt7telemetry.cli:main"` (cli lands in Task 8; declare entry now).

- [ ] **Step 1: Write the failing test** `tests/test_package.py`

```python
import gt7telemetry

def test_version_and_parser_version():
    assert gt7telemetry.__version__ == "0.1.0"
    assert isinstance(gt7telemetry.PARSER_VERSION, int) and gt7telemetry.PARSER_VERSION >= 1
```

- [ ] **Step 2: Create `pyproject.toml`** — `requires-python = ">=3.12"`, src layout, build backend `hatchling`; runtime deps `pycryptodome`, `pyarrow`, `pandas`, `numpy`, `duckdb`, `streamlit`, `plotly`; dev group `pytest`, `ruff`, `mypy`, `pandas-stubs`. Ruff: line length 100, rules `E,F,I,UP,B,SIM`. Mypy: `strict = true` on `src`, `ignore_missing_imports = true` for `duckdb`, `plotly`, `Crypto`. Pytest: `testpaths = ["tests"]`, `pythonpath = ["."]` (so `tests.helpers` imports).
- [ ] **Step 3: Run `uv sync` then `uv run pytest tests/test_package.py -v`** — Expected: FAIL (`__version__` missing) until `src/gt7telemetry/__init__.py` exists; then add it and re-run → PASS.
- [ ] **Step 4: Add `.gitignore`** (`.venv/`, `__pycache__/`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`, `sessions/`, `/tyres.toml`), **`LICENSE`** (MIT, `Copyright (c) 2026 Francisco Marracho` — confirm the exact name with Francisco before committing), and **`.github/workflows/ci.yml`**: on push/PR, `ubuntu-latest`, `astral-sh/setup-uv`, then `uv sync --locked`, `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`, `uv run pytest`.
- [ ] **Step 5: Run all quality gates** — Expected: all pass.
- [ ] **Step 6: Commit** (two commits: `chore: add project scaffold with uv, ruff, mypy and pytest`; `ci: add GitHub Actions workflow`).

---

### Task 2: Salsa20 decryption

**Files:**
- Create: `src/gt7telemetry/capture/__init__.py`, `src/gt7telemetry/capture/crypto.py`, `tests/test_crypto.py`

**Interfaces:**
- Produces (`gt7telemetry.capture.crypto`):
  - `KEY: bytes` (32 bytes), `MAGIC: int = 0x47375330`, `IV_OFFSET = 0x40`
  - `XOR_KEYS: dict[bytes, int] = {b"A": 0xDEADBEAF, b"B": 0xDEADBEEF, b"~": 0x55FABB4F}`
  - `PACKET_SIZES: dict[bytes, int] = {b"A": 296, b"B": 316, b"~": 344}`
  - `decrypt(packet: bytes, heartbeat: bytes = b"~") -> bytes | None` — returns plaintext, or `None` if shorter than `0x44` or magic mismatch. Never raises.
  - `encrypt(plain: bytes, iv1: int, heartbeat: bytes = b"~") -> bytes` — inverse used by tests and fixtures: encrypts the whole buffer with the nonce built from `iv1`, then overwrites bytes `0x40:0x44` with `iv1` (LE) in clear.

- [ ] **Step 1: Write failing tests**

```python
from gt7telemetry.capture.crypto import MAGIC, decrypt, encrypt

def _plain(size=344):
    buf = bytearray(size)
    buf[0:4] = MAGIC.to_bytes(4, "little")
    buf[0x4C:0x50] = b"\x01\x02\x03\x04"
    return bytes(buf)

def test_round_trip_all_heartbeats():
    for hb, size in ((b"A", 296), (b"B", 316), (b"~", 344)):
        enc = encrypt(_plain(size), iv1=0x12345678, heartbeat=hb)
        dec = decrypt(enc, heartbeat=hb)
        assert dec is not None and dec[0x4C:0x50] == b"\x01\x02\x03\x04"

def test_wrong_heartbeat_key_fails_magic():
    enc = encrypt(_plain(), iv1=7, heartbeat=b"~")
    assert decrypt(enc, heartbeat=b"A") is None

def test_garbage_and_truncated_never_raise():
    assert decrypt(b"") is None
    assert decrypt(b"\x00" * 0x43) is None
    assert decrypt(bytes(range(256)) + bytes(88)) is None
```

- [ ] **Step 2: Run `uv run pytest tests/test_crypto.py -v`** — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** with `Crypto.Cipher.Salsa20.new(key=KEY, nonce=nonce)`; nonce = `(iv1 ^ XOR_KEYS[hb]).to_bytes(4, "little") + iv1.to_bytes(4, "little")`.
- [ ] **Step 4: Run tests** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(capture): add GT7 Salsa20 packet decryption`.

---

### Task 3: TelemetryFrame and packet parser

**Files:**
- Create: `src/gt7telemetry/capture/frame.py`, `src/gt7telemetry/capture/packet.py`, `tests/helpers/__init__.py`, `tests/helpers/packets.py`, `tests/test_packet.py`

**Interfaces:**
- Consumes: `MAGIC` from Task 2.
- Produces:
  - `TelemetryFrame` — frozen, slotted dataclass with exactly these fields, in this order (this order is also `FRAME_COLUMNS: tuple[str, ...]` and the Parquet column order): `packet_id:int, t_recv:float, lap:int, laps_total:int, best_lap_ms:int, last_lap_ms:int, speed_ms:float, rpm:float, gear:int, throttle:float, brake:float, pos_x, pos_y, pos_z, vel_x, vel_y, vel_z, rot_qx, rot_qy, rot_qz, rot_qw, ang_vel_x, ang_vel_y, ang_vel_z` (floats), `tyre_temp_{fl,fr,rl,rr}, wheel_rps_{fl,fr,rl,rr}, tyre_radius_{fl,fr,rl,rr}, susp_height_{fl,fr,rl,rr}` (floats), `steering: float | None, tcs_active:bool, asm_active:bool, car_id:int, fuel:float, fuel_capacity:float, on_track:bool, paused:bool, loading:bool`.
  - `parse_packet(plain: bytes, t_recv: float) -> TelemetryFrame | None` — `None` if `len(plain) < 296` or magic mismatch; extra bytes beyond known fields ignored; `steering` is `None` when `len(plain) < 316`.
  - `tests/helpers/packets.py`: `build_plain_packet(size: int = 344, **fields: float | int | bool) -> bytes` (writes fields at the offsets below; flags from `on_track/paused/loading/asm_active/tcs_active`) and `build_encrypted_packet(size=344, iv1=1, heartbeat=b"~", **fields) -> bytes`.

Offsets (little-endian; `f`=float32, `h`=int16, `i`=int32, `B`=uint8):

| Field | Offset | Type | Conversion |
|---|---|---|---|
| pos x/y/z | 0x04/0x08/0x0C | f | — |
| vel x/y/z | 0x10/0x14/0x18 | f | — |
| rot qx/qy/qz/qw | 0x1C/0x20/0x24/0x28 | f | — |
| ang_vel x/y/z | 0x2C/0x30/0x34 | f | — |
| rpm | 0x3C | f | — |
| fuel / fuel_capacity | 0x44 / 0x48 | f | — |
| speed_ms | 0x4C | f | — |
| tyre_temp fl/fr/rl/rr | 0x60/0x64/0x68/0x6C | f | °C (kept) |
| packet_id | 0x70 | i | — |
| lap / laps_total | 0x74 / 0x76 | h | — |
| best_lap_ms / last_lap_ms | 0x78 / 0x7C | i | −1 = none |
| flags | 0x8E | h | bit0 on_track, bit1 paused, bit2 loading, bit10 asm_active, bit11 tcs_active |
| gear | 0x90 | B | `& 0x0F` |
| throttle / brake | 0x91 / 0x92 | B | `/ 255` |
| wheel_rps fl/fr/rl/rr | 0xA4/0xA8/0xAC/0xB0 | f | rad/s (sign kept) |
| tyre_radius fl/fr/rl/rr | 0xB4/0xB8/0xBC/0xC0 | f | m |
| susp_height fl/fr/rl/rr | 0xC4/0xC8/0xCC/0xD0 | f | — |
| car_id | 0x124 | i | — |
| steering | 0x128 | f | rad (only if len ≥ 316) |

- [ ] **Step 1: Write failing tests** `tests/test_packet.py`

```python
from gt7telemetry.capture.frame import FRAME_COLUMNS, TelemetryFrame
from gt7telemetry.capture.packet import parse_packet
from tests.helpers.packets import build_plain_packet

def test_parses_known_values():
    plain = build_plain_packet(speed_ms=50.0, lap=3, last_lap_ms=91234, throttle=255, brake=0,
                               gear=0x54, tyre_temp_fl=82.5, wheel_rps_rl=-150.0,
                               tyre_radius_rl=0.33, car_id=3345, steering=0.12,
                               on_track=True, tcs_active=True)
    f = parse_packet(plain, t_recv=10.0)
    assert f is not None
    assert (f.speed_ms, f.lap, f.last_lap_ms, f.car_id) == (50.0, 3, 91234, 3345)
    assert f.throttle == 1.0 and f.brake == 0.0 and f.gear == 4
    assert abs(f.tyre_temp_fl - 82.5) < 1e-4 and abs(f.wheel_rps_rl + 150.0) < 1e-3
    assert abs(f.steering - 0.12) < 1e-6
    assert f.on_track and f.tcs_active and not f.paused and not f.asm_active

def test_type_a_packet_has_no_steering():
    f = parse_packet(build_plain_packet(size=296, steering=0.5), t_recv=0.0)
    assert f is not None and f.steering is None

def test_extra_bytes_ignored_and_short_or_bad_magic_rejected():
    assert parse_packet(build_plain_packet() + b"\xff" * 40, 0.0) is not None
    assert parse_packet(build_plain_packet()[:295], 0.0) is None
    assert parse_packet(b"\x00" * 344, 0.0) is None

def test_frame_columns_match_dataclass():
    assert FRAME_COLUMNS == tuple(TelemetryFrame.__dataclass_fields__)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_packet.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `frame.py` and `packet.py` (`struct.unpack_from` per offset table; offsets as module constants).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(capture): parse decrypted packets into TelemetryFrame`.

---

### Task 4: UDP capture (heartbeat, sequencing, warnings)

**Files:**
- Create: `src/gt7telemetry/capture/udp.py`, `tests/helpers/fake_ps5.py`, `tests/test_udp.py`

**Interfaces:**
- Consumes: `decrypt` (Task 2), `parse_packet`, `TelemetryFrame` (Task 3), `build_encrypted_packet` (Task 3 helper).
- Produces:
  - `CapturedPacket` (frozen dataclass): `t_recv: float, raw: bytes, frame: TelemetryFrame`.
  - `CaptureStats` (dataclass): `received=0, decoded=0, bad_magic=0, out_of_order=0, lost=0`; property `bad_magic_ratio -> float`; property `loss_pct -> float` = `100 * lost / (decoded + lost)` (0 when empty).
  - `PacketSequencer(stats: CaptureStats)` with `accept(packet_id: int) -> bool`: first id accepted; `id <= last` → `out_of_order += 1`, return False; gap → `lost += id - last - 1`.
  - `Capture(ps5_ip: str, *, heartbeat: bytes = b"~", send_port: int = 33739, bind_port: int = 33740, heartbeat_interval: float = 10.0, no_data_timeout: float = 5.0, on_message: Callable[[str], None] = print)` with `stats: CaptureStats`, `packets() -> Iterator[CapturedPacket]` (infinite; caller breaks), `close()`, context manager. Sends heartbeat on start and every `heartbeat_interval`; on each `no_data_timeout` without data calls `on_message(f"no data from {ps5_ip}, check the IP and that GT7 is running")` and resends the heartbeat; once `received >= 300` and `bad_magic_ratio > 0.5`, calls `on_message("more than 50% of packets failed to decrypt: the GT7 protocol may have changed")` once.
  - `tests/helpers/fake_ps5.py`: `FakePS5(port: int, packets: list[bytes])` — thread that waits for any heartbeat on `port` (UDP, 127.0.0.1), then sends `packets` to the sender's address and records received heartbeats in `.heartbeats: list[bytes]`.

- [ ] **Step 1: Write failing tests** (use free ports from `socket.bind(("127.0.0.1", 0))`)

```python
def test_sequencer_counts_loss_and_drops_out_of_order():
    s = CaptureStats(); seq = PacketSequencer(s)
    assert [seq.accept(i) for i in (10, 11, 14, 13, 15)] == [True, True, True, False, True]
    assert (s.lost, s.out_of_order) == (2, 1)

def test_capture_receives_from_fake_ps5():
    pkts = [build_encrypted_packet(packet_id=i, speed_ms=float(i)) for i in range(1, 6)]
    # FakePS5 on send_port; Capture(ps5_ip="127.0.0.1", send_port=..., bind_port=...)
    # take 5 packets → frames 1..5 in order, fake.heartbeats[0] == b"~", stats.decoded == 5

def test_no_data_message_after_timeout():
    # Capture against a port nobody answers, no_data_timeout=0.2, collect on_message in a list,
    # iterate in a thread for 0.5 s → at least one message containing "no data from 127.0.0.1"

def test_protocol_warning_when_most_packets_bad():
    # FakePS5 sends 400 packets, 300 of them random bytes → exactly one warning message
    # containing "protocol may have changed"
```

- [ ] **Step 2: Run** `uv run pytest tests/test_udp.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** with a blocking `socket` + `settimeout(min(heartbeat_interval, no_data_timeout))`; `t_recv = time.time()`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(capture): add UDP capture with heartbeat, sequencing and warnings`.

---

### Task 5: Session metadata, raw.bin and chunked writer

**Files:**
- Create: `src/gt7telemetry/recorder/__init__.py`, `recorder/session.py`, `recorder/raw.py`, `recorder/writer.py`, `tests/test_recorder.py`

**Interfaces:**
- Consumes: `CapturedPacket`, `CaptureStats` (Task 4), `FRAME_COLUMNS` (Task 3), `PARSER_VERSION` (Task 1).
- Produces:
  - `Stint` dataclass: `first_lap_id: int, last_lap_id: int, compound: str | None, origin: Literal["detected", "manual"]`.
  - `SessionMeta` dataclass: `car_id: int | None, track: str, compound: str | None, started_at: str` (ISO 8601), `parser_version: int, heartbeat: str = "~", frames: int = 0, laps: int = 0, loss_pct: float = 0.0, incomplete: bool = True, stints: list[Stint] = []`.
  - `write_meta(session_dir: Path, meta: SessionMeta) -> None` (atomic: write tmp + replace), `read_meta(session_dir: Path) -> SessionMeta`.
  - `session_dir_name(started: datetime, car_id: int | None) -> str` → `"2026-10-10_1432_car3345"` (`"car-unknown"` when None).
  - `raw.py`: record = `struct.pack("<dH", t_recv, len(raw)) + raw`; `append_raw(fh: BinaryIO, t_recv: float, raw: bytes) -> None`; `iter_raw(path: Path) -> Iterator[tuple[float, bytes]]` (stops silently at a truncated tail).
  - `SessionWriter(root: Path, *, track: str, compound: str | None, heartbeat: bytes = b"~", keep_raw: bool = True, chunk_seconds: float = 10.0)`: `.add(pkt: CapturedPacket) -> None`, `.close(stats: CaptureStats) -> Path`, `.path: Path | None` (created on first packet, named from its timestamp and `car_id`). Every `chunk_seconds` of `t_recv` it writes `frames.parts/part-NNNNN.parquet` and rewrites `meta.json` with `incomplete=True`. `close()` flushes, concatenates parts into `frames.parquet`, deletes `frames.parts/`, writes meta with `frames`, `laps` (number of distinct `lap` values ≥ 1), `loss_pct`, `incomplete=False`. Ctrl+C is the normal stop and calls `close()`; only a crash leaves `incomplete=True`.

- [ ] **Step 1: Write failing tests**

```python
def test_session_dir_name():
    assert session_dir_name(datetime(2026, 10, 10, 14, 32), 3345) == "2026-10-10_1432_car3345"

def test_meta_round_trip_with_stints(tmp_path): ...
    # write_meta then read_meta returns an equal SessionMeta incl. Stint(1, 5, "RM", "detected")

def test_raw_round_trip_and_truncated_tail(tmp_path): ...
    # three records, then file truncated by 10 bytes → iter_raw yields first two only

def test_writer_chunks_and_consolidates(tmp_path):
    # 25 s of fake packets at 60 Hz (t_recv synthetic), chunk_seconds=10:
    # before close: frames.parts has 2 files and meta.incomplete is True
    # after close: frames.parquet has 1500 rows with columns == FRAME_COLUMNS,
    # frames.parts gone, meta.incomplete False, raw.bin yields 1500 records

def test_writer_without_raw(tmp_path): ...  # keep_raw=False → no raw.bin
```

- [ ] **Step 2: Run** `uv run pytest tests/test_recorder.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** (pyarrow `Table.from_pylist` per chunk; `pq.write_table`).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(recorder): write sessions as chunked Parquet with meta.json and raw.bin` (may split meta/raw and writer into two commits).

---

### Task 6: Replay and session reading

**Files:**
- Create: `src/gt7telemetry/replay/__init__.py`, `replay/reader.py`, `tests/test_replay.py`

**Interfaces:**
- Consumes: Tasks 2–5.
- Produces (`gt7telemetry.replay.reader`):
  - `load_frames(session_dir: Path) -> pd.DataFrame` — `frames.parquet`, or (after a crash) all `frames.parts/*.parquet` concatenated; sorted by `packet_id`; columns `FRAME_COLUMNS`.
  - `iter_frames(session_dir: Path) -> Iterator[TelemetryFrame]` — same interface as capture's frames.
  - `iter_raw_frames(session_dir: Path) -> Iterator[TelemetryFrame]` — decrypts/parses `raw.bin` with the heartbeat from `meta.json`, skipping undecodable records.
  - `reparse_session(session_dir: Path) -> int` — rewrites `frames.parquet` from `raw.bin` with the current parser, sets `meta.parser_version = PARSER_VERSION`, returns the frame count; raises `FileNotFoundError` without `raw.bin`.
  - `list_sessions(*roots: Path) -> list[Path]` — directories containing `meta.json`, newest first by `started_at`; missing roots ignored.

- [ ] **Step 1: Write failing tests**

```python
def test_load_frames_after_crash_reads_parts(tmp_path):
    # SessionWriter fed 25 s, NOT closed → load_frames returns the 1200 rows of the 2 written parts
    # and read_meta(...).incomplete is True          (Review Focus 1)

def test_iter_frames_matches_written(tmp_path): ...
def test_reparse_from_raw(tmp_path): ...       # delete frames.parquet, reparse → same row count, parser_version == PARSER_VERSION
def test_list_sessions_newest_first(tmp_path): ...
```

- [ ] **Step 2: Run** — Expected: FAIL. **Step 3: Implement.** **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(replay): read sessions back, recover crashed sessions and reparse raw.bin`.

---

### Task 7: Tyre configuration (`tyres.toml`)

**Files:**
- Create: `src/gt7telemetry/default_tyres.toml`, `src/gt7telemetry/config.py`, `tests/test_config.py`

**Interfaces:**
- Produces: `TempWindow(low_c: float, high_c: float)`, `TyreConfig(windows: dict[str, TempWindow], lockup_slip: float, wheelspin_slip: float)` (frozen dataclasses), `load_tyre_config(path: Path | None = None) -> TyreConfig` — explicit path, else `./tyres.toml` if it exists, else the packaged default (via `importlib.resources`).

`default_tyres.toml` (header comment: *approximate community values — edit to match your experience*):

```toml
[slip]
lockup = -0.15
wheelspin = 0.15

[windows]  # °C, approximate
CH = [40, 70]
CM = [40, 70]
CS = [40, 70]
SH = [50, 80]
SM = [50, 80]
SS = [50, 80]
RH = [70, 100]
RM = [65, 95]
RS = [60, 90]
IM = [40, 70]
W  = [30, 60]
```

- [ ] **Step 1: Write failing tests** — default load has `RM == TempWindow(65, 95)`, `lockup_slip == -0.15`, `wheelspin_slip == 0.15`; a `tyres.toml` in `tmp_path` passed explicitly overrides `RM`; `monkeypatch.chdir(tmp_path)` with a local `tyres.toml` is picked up automatically.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement** (`tomllib`). **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: add editable tyre configuration with temperature windows`.

---

### Task 8: CLI — `gt7 record` and `gt7 replay`

**Files:**
- Create: `src/gt7telemetry/cli.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `Capture` (Task 4), `SessionWriter` (Task 5), `reparse_session`, `load_frames` (Task 6), `load_tyre_config` (Task 7).
- Produces: `main(argv: list[str] | None = None) -> int` with argparse subcommands:
  - `record --ps5 IP [--track NAME] [--tyres COMPOUND] [--sessions-dir DIR=./sessions] [--no-raw] [--duration SECONDS] [--send-port 33739] [--bind-port 33740]`. Missing `--track` → `input("Track? ")` (non-empty, stored lowercase-slugged, e.g. `"Spa-Francorchamps"` → `"spa-francorchamps"`). Missing `--tyres` → `input("Tyre compound? [CH/CM/…/W] ")` re-asked until it is a key of `TyreConfig.windows`. Prints frames/loss once per 10 s; stops on Ctrl+C or `--duration`; always calls `writer.close(capture.stats)`; prints the session path.
  - `replay SESSION [--reparse]`: prints meta summary (car, track, compound, frames, loss %, incomplete); with `--reparse` runs `reparse_session` first.
  - `app` is added in Task 18.

- [ ] **Step 1: Write failing tests**

```python
def test_record_against_fake_ps5(tmp_path): # FakePS5 + main(["record","--ps5","127.0.0.1","--track","Spa",
    # "--tyres","RM","--duration","1","--sessions-dir",str(tmp_path),"--send-port",..,"--bind-port",..]) == 0
    # one session dir; meta.track == "spa", compound == "RM", incomplete is False

def test_record_prompts_until_valid_compound(tmp_path, monkeypatch):
    # inputs ["Spa", "XX", "rs"] → compound "RS" (case-insensitive), "XX" rejected

def test_replay_prints_summary(tmp_path, capsys): ...
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS; also `uv run gt7 --help` shows `record` and `replay`.
- [ ] **Step 5: Commit** `feat(cli): add gt7 record and gt7 replay commands`.

---

### Task 9: Real sample session and convention checks (MANUAL — needs Francisco and the PS5)

Analysis Tasks 10–15 use synthetic data and may proceed while this is pending; Tasks 16–19 need it.

**Files:**
- Create: `sample_data/<session>/` (`frames.parquet`, `meta.json`, no `raw.bin`), `tests/fixtures/real_packets.bin` (first 600 records of that session's `raw.bin`, raw.bin format), `tests/fixtures/sample_expectations.toml`, `tests/test_real_data.py`

**Interfaces:**
- Produces: `sample_expectations.toml` with `car_id`, `track`, `compound`, `valid_laps` (count Francisco expects), `best_lap_ms` (as shown in the game), `pit_stops` (0 or the number done).

- [ ] **Step 1: Francisco records** ~5–6 laps at one track with one car and one compound, ideally including one pit stop with a tyre change: `uv run gt7 record --ps5 <ip> --track <name> --tyres <compound>`. Notes the in-game best lap and car.
- [ ] **Step 2: Copy** the session to `sample_data/`, cut `tests/fixtures/real_packets.bin` (600 records), write `sample_expectations.toml`, delete `raw.bin` from the sample copy (keep the repo small; target < 10 MB).
- [ ] **Step 3: Write `tests/test_real_data.py`:**

```python
def test_real_packets_decode():
    frames = [parse_packet(decrypt(raw, b"~"), t) for t, raw in iter_raw(FIXTURE)]
    assert all(f is not None for f in frames)
    assert {f.car_id for f in frames} == {EXPECT["car_id"]}
    assert all(b.packet_id > a.packet_id for a, b in zip(frames, frames[1:]))
    assert all(0.15 < f.tyre_radius_fl < 0.6 for f in frames)

def test_wheel_speed_units_are_rad_per_s():
    # sample frames on track with speed_ms > 20 and |steering| < 0.02:
    # median(|wheel_rps_rl| * tyre_radius_rl / speed_ms) within [0.97, 1.03]
```

- [ ] **Step 4: Run** `uv run pytest tests/test_real_data.py -v` — Expected: PASS. If the wheel ratio fails, stop and report to Francisco (unit assumption wrong) before continuing.
- [ ] **Step 5: Commit** `test: add real sample session and packet fixtures`.

(The body-axis checks live in Task 14, Step 6, because they need `grip`.)

---

### Task 10: Laps — lap ids, distance, lap table

**Files:**
- Create: `src/gt7telemetry/analysis/__init__.py`, `analysis/laps.py`, `tests/helpers/synth.py`, `tests/test_laps.py`

**Interfaces:**
- Consumes: frame DataFrame with `FRAME_COLUMNS`.
- Produces (`gt7telemetry.analysis.laps`):
  - `add_lap_ids(frames: pd.DataFrame) -> pd.DataFrame` — adds `lap_id: int`, a new id each time `lap` changes value (in packet order), so a restart back to lap 1 gets a new id.
  - `add_distance(frames) -> pd.DataFrame` — requires `lap_id`; adds `distance_m` (cumulative 3-D position distance within the lap, from 0) and `lap_time_s` (`t_recv` minus the lap's first `t_recv`).
  - `lap_table(frames, pit_lap_ids: Collection[int] = ()) -> pd.DataFrame` — one row per `lap_id`; columns `lap_id, lap, time_s, length_m, max_speed_ms, mean_brake, valid, suspect`. `time_s` = first `t_recv` of the next lap_id − first `t_recv` of this one (NaN for the last). `valid` iff: next lap_id exists with `lap == this.lap + 1`; `lap >= 1`; no `paused`/`loading` frames; next lap's median `last_lap_ms` over its first 30 frames is ≥ 0 and within ±100 ms of `time_s * 1000`; not in `pit_lap_ids`. `suspect` iff valid and `abs(length_m - median_valid_length) / median_valid_length > 0.02`.
  - `tests/helpers/synth.py`: `stadium_lap(speed_ms=40.0, straight_m=300.0, radius_m=50.0, hz=60, lap=1, t0=0.0, packet_id0=0) -> pd.DataFrame` — a full frame-schema DataFrame of one lap around a stadium (two straights, two 180° arcs) at constant speed, with consistent velocity, quaternion (heading along velocity using the axis constants of Task 14: forward = +z, up = +y), wheel speeds `speed/radius_tyre`, tyre radius 0.33, temps 80 °C, steering proportional to curvature, `on_track=True`; and `session(laps: int, **kw) -> pd.DataFrame` chaining laps with correct `lap`, `last_lap_ms` (−1 on lap 1) and increasing `packet_id`/`t_recv`.

- [ ] **Step 1: Write failing tests**

```python
def test_constant_speed_lap_time_and_length():
    df = add_distance(add_lap_ids(session(3)))
    t = lap_table(df)
    L = 2 * 300 + 2 * math.pi * 50
    assert t.loc[t.lap == 2, "length_m"].item() == pytest.approx(L, rel=0.005)
    assert t.loc[t.lap == 2, "time_s"].item() == pytest.approx(L / 40, abs=0.02)
    assert t.loc[t.lap == 2, "valid"].item() and not t.loc[t.lap == 2, "suspect"].item()

def test_first_last_paused_and_mismatch_are_invalid():   # Review Focus 2
    # lap 1 valid (lap 2's last_lap_ms matches); last lap invalid (no next lap);
    # a lap with one paused frame invalid; a lap whose next last_lap_ms is off by 300 ms invalid;
    # session starting mid-lap (drop first 500 frames) → that partial lap invalid

def test_restart_gets_new_lap_ids():                      # Review Focus 2
    # laps 1,2,3 then 1,2 again → 5 distinct lap_ids, no merging; lap_table has 5 rows

def test_suspect_lap_and_pit_laps():
    # one lap with an extra 30 m detour → suspect; pit_lap_ids={k} → that lap invalid
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): segment laps and compute distance, validity and suspect laps`.

---

### Task 11: Laps — resampling by distance, time delta, corners

**Files:**
- Modify: `src/gt7telemetry/analysis/laps.py`; Test: `tests/test_laps_resample.py`

**Interfaces:**
- Consumes: Task 10 functions.
- Produces:
  - `resample_lap(lap_frames: pd.DataFrame, step_m: float = 1.0) -> pd.DataFrame` — index `distance_m` = `0, step, …, floor(max)`; every numeric column linearly interpolated (bools → interpolated then `>= 0.5`).
  - `time_delta(ref: pd.DataFrame, cmp: pd.DataFrame) -> pd.Series` — both resampled; on the common distance range only; `cmp.lap_time_s - ref.lap_time_s` (positive = comparison slower).
  - `detect_corners(ref: pd.DataFrame) -> pd.DataFrame` — on a resampled lap: heading from `pos_x`, `pos_z`; curvature `dθ/ds` (unwrapped) smoothed by a centred 20 m rolling mean; corner where `|κ| > 0.005 1/m`; segments shorter than 15 m dropped; gaps < 10 m merged; columns `corner` (1-based in lap order), `start_m`, `end_m`, `apex_m` (argmax `|κ|`).

- [ ] **Step 1: Write failing tests**

```python
def test_identical_laps_shifted_half_second_give_half_second_delta():
    ref = resample_lap(lap_of(session(2), 1)); cmp = ref.copy(); cmp["lap_time_s"] += 0.5
    assert time_delta(ref, cmp).between(0.499, 0.501).all()

def test_delta_uses_common_range_only():                 # Review Focus 5
    # cmp truncated to 80 % of ref length → delta index max == cmp max distance, no NaN

def test_stadium_has_two_corners():
    c = detect_corners(resample_lap(lap_of(session(2), 1)))
    assert len(c) == 2
    # each arc is π·50 ≈ 157 m long; start/end within ±15 m of the true arc limits
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): resample laps by distance, compute delta and detect corners`.

---

### Task 12: Tyres — slip and temperature window

**Files:**
- Create: `src/gt7telemetry/analysis/tyres.py`, `tests/test_tyres_slip.py`

**Interfaces:**
- Consumes: `TyreConfig`, `TempWindow` (Task 7).
- Produces (`gt7telemetry.analysis.tyres`):
  - `WHEELS = ("fl", "fr", "rl", "rr")`, `MIN_SLIP_SPEED_MS = 3.0`
  - `add_slip(frames) -> pd.DataFrame` — `slip_<w> = (|wheel_rps_<w>| * tyre_radius_<w> − speed_ms) / speed_ms`; NaN where `speed_ms < 3.0`; no runtime warnings.
  - `classify_slip(frames, cfg: TyreConfig) -> pd.DataFrame` — `lockup_<w> = slip_<w> < cfg.lockup_slip`, `wheelspin_<w> = slip_<w> > cfg.wheelspin_slip` (False where NaN).
  - `add_temp_state(frames, window: TempWindow | None) -> pd.DataFrame` — `temp_state_<w>` ∈ `{"below","in","above"}`, all `None` when `window is None`.
  - `pct_in_window(frames, window: TempWindow | None) -> dict[str, float]` — per wheel, % of travelled distance (`distance_m` increments) in `"in"`; empty dict when `window is None`.

- [ ] **Step 1: Write failing tests**

```python
def test_rolling_wheel_has_zero_slip(): ...           # stadium lap → |slip| < 1e-3 everywhere
def test_locked_wheel_is_lockup():                    # wheel_rps_fl = 0 at 30 m/s → slip_fl == -1, lockup_fl
def test_spinning_wheel_is_wheelspin():               # |ω|·r = 1.3·v → slip 0.3, wheelspin
def test_slow_or_stopped_car_gives_nan_without_warnings():   # Review Focus 4
    # speed 0 and 2.9 → NaN; run under warnings.simplefilter("error")
def test_temp_state_and_pct_in_window():
    # temps 60/80/100 with window (65, 95) → below/in/above; half the distance at 80 → pct 50 for that wheel
def test_unknown_compound_has_no_window(): ...         # window None → states None, pct {}
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): compute per-wheel slip and tyre temperature window state`.

---

### Task 13: Tyres — pit stops, stints, degradation

**Files:**
- Modify: `src/gt7telemetry/analysis/tyres.py`; Test: `tests/test_tyres_stints.py`

**Interfaces:**
- Consumes: `lap_id` (Task 10), `lap_table` output, `Stint` (Task 5).
- Produces:
  - `detect_pit_stops(frames) -> list[int]` — lap_ids where a stop happened: fuel rises by more than 1 % of `fuel_capacity` within 2 s, **or** all four tyre temps drop by ≥ 15 °C within 3 s. Events closer than 30 s collapse into one.
  - `pit_lap_ids(stop_lap_ids: list[int], all_lap_ids: list[int]) -> set[int]` — each stop lap (in-lap) plus the next lap_id (out-lap).
  - `build_stints(stop_lap_ids: list[int], all_lap_ids: list[int], initial_compound: str | None) -> list[Stint]` — stint 1 from the first lap_id to the first stop lap; next stint starts at the following lap_id; first stint compound = `initial_compound`, later ones `None`; `origin="detected"`.
  - `stint_trends(laps: pd.DataFrame, frames: pd.DataFrame, stints: list[Stint]) -> pd.DataFrame` — one row per stint: `stint` (1-based), `compound`, `laps`, `time_slope_s_per_lap`, `temp_slope_c_per_lap_<w>`; slopes from `np.polyfit(deg=1)` over the stint's valid laps excluding its first lap (warm-up), NaN with fewer than 3 such laps; per-lap mean temperatures from `frames`.

- [ ] **Step 1: Write failing tests**

```python
def test_fuel_jump_is_a_pit_stop(): ...         # session(6) with fuel +20 % during lap 3 → [lap_id of lap 3]
def test_temperature_drop_is_a_pit_stop(): ...  # all temps 85 → 40 over 1 s in lap 4 → detected
def test_single_wheel_cooling_is_not_a_stop(): ...
def test_pit_and_out_laps(): assert pit_lap_ids([2], [0, 1, 2, 3, 4]) == {2, 3}
def test_build_stints():
    assert build_stints([2], [0, 1, 2, 3, 4, 5], "RM") == [
        Stint(0, 2, "RM", "detected"), Stint(3, 5, None, "detected")]
def test_degradation_slope():
    # stint of 6 valid laps with times 90.0, 90.0, 90.2, 90.4, 90.6, 90.8 → slope 0.2 (first lap ignored)
    # stint of 3 laps → NaN
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): detect pit stops, build stints and degradation trends`.

---

### Task 14: Grip — body-frame acceleration, sideslip, understeer

**Files:**
- Create: `src/gt7telemetry/analysis/grip.py`, `tests/test_grip_dynamics.py`

**Interfaces:**
- Consumes: frames with `lap_id` (Task 10).
- Produces (`gt7telemetry.analysis.grip`):
  - `G = 9.80665`; body axes `FORWARD = (0, 0, 1)`, `UP = (0, 1, 0)`, `RIGHT = cross(FORWARD, UP)` (pinned by Step 6).
  - `rotate_to_body(vec: np.ndarray, quat: np.ndarray) -> np.ndarray` — `vec (N,3)` world → body using the inverse of unit quaternions `quat (N,4)` ordered `(x, y, z, w)`.
  - `add_body_accel(frames, smooth_frames: int = 9) -> pd.DataFrame` — per `lap_id`: world acceleration = `np.gradient(vel, t_recv)`, centred rolling mean of `smooth_frames`, rotated to body; adds `a_long_g` (· FORWARD / G) and `a_lat_g` (· RIGHT / G).
  - `add_sideslip(frames) -> pd.DataFrame` — `sideslip_deg`: signed angle in the ground plane between the car's forward axis (rotated to world) and the velocity; NaN when `speed_ms < 3`.
  - `add_understeer(frames) -> pd.DataFrame` — `yaw = ang_vel_y`; reference gain `k = median(yaw / (speed_ms * steering))` over frames with `|a_lat_g| < 0.3`, `|steering| > 0.02`, `speed_ms > 3` (computed per session); `understeer_idx = 1 − yaw / (k * speed_ms * steering)` (positive = understeer) where `|steering| > 0.02` and `speed_ms > 3`, else NaN. All NaN when `steering` is null or `k` cannot be estimated.

- [ ] **Step 1: Write failing tests**

```python
def test_identity_and_yaw_rotation():
    # identity quat leaves vectors unchanged; 90° rotation about +y maps world +x to body ±z (pin sign)

def test_circle_lateral_acceleration_is_v2_over_r():
    df = add_body_accel(add_lap_ids(session(1, speed_ms=30.0)))
    arc = df[arc_mask(df)]                          # helper: frames on the arcs, away from transitions
    assert arc.a_lat_g.abs().median() == pytest.approx(30**2 / 50 / G, rel=0.02)
    assert df[straight_mask(df)].a_lat_g.abs().median() < 0.02
    assert arc.a_long_g.abs().median() < 0.02

def test_sideslip_zero_when_aligned_and_ten_when_rotated():
    # stadium lap → |sideslip| < 0.5°; quaternion yawed by +10° extra → sideslip ≈ ±10°

def test_understeer_index():
    # neutral synthetic (yaw = k·v·steer everywhere) → |idx| < 0.02;
    # in high-g frames yaw scaled by 0.7 → idx ≈ 0.3 there

def test_understeer_nan_without_steering_or_speed():   # Review Focus 3 and 4
    # steering None → all NaN; speed 0 frames → NaN; no runtime warnings
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): compute body-frame acceleration, sideslip and understeer index`.
- [ ] **Step 6 (after Task 9): add to `tests/test_real_data.py`** and fix the axis constants until they pass:

```python
def test_body_axes_match_real_data():
    # on the sample session, on-track frames with speed_ms > 20:
    # 1) straights (|steering| < 0.02): median |sideslip_deg| < 2
    # 2) a_lat_g correlates with the path-frame lateral accel (a · cross(v̂, UP) / G) with r > 0.9
```

Commit `test: pin body axis conventions against real data`.

---

### Task 15: Grip — envelope, % of limit, cross-session loading

**Files:**
- Modify: `src/gt7telemetry/analysis/grip.py`; Test: `tests/test_grip_envelope.py`

**Interfaces:**
- Consumes: `add_body_accel` (Task 14), `add_lap_ids`, `add_distance`, `lap_table` (Task 10), `list_sessions`, `read_meta` (Tasks 5–6).
- Produces:
  - `Envelope` (frozen dataclass): `radii_g: np.ndarray` (one per sector), `sessions: int`; property `provisional -> bool` (`sessions < 2`); method `limit_fraction(a_long_g: np.ndarray, a_lat_g: np.ndarray) -> np.ndarray` = magnitude / radius of its sector (NaN if either input NaN).
  - `build_envelope(a_long_g: np.ndarray, a_lat_g: np.ndarray, sessions: int, n_sectors: int = 36, q: float = 0.95) -> Envelope` — sector by `atan2(a_lat, a_long)`; radius = q-quantile of magnitudes; sectors with < 20 points filled by circular linear interpolation from neighbours; NaN inputs dropped.
  - `envelope_points(frames: pd.DataFrame, laps: pd.DataFrame) -> pd.DataFrame` — `a_long_g, a_lat_g` of frames in laps with `valid & ~suspect`, `on_track`, `speed_ms > 3`.
  - `load_envelope(roots: Sequence[Path], car_id: int, track: str, current: tuple[pd.DataFrame, pd.DataFrame]) -> Envelope` — `current` = (frames, laps) of the open session (already computed); other sessions are those under `roots` whose `meta.json` has the same `car_id` and `track`; their frames are read with one DuckDB query (`read_parquet([...])`, columns needed by `add_body_accel`/`lap_table`, plus a `filename` column to split by session); `sessions` = 1 + matching others.

- [ ] **Step 1: Write failing tests**

```python
def test_points_on_circle_give_that_radius():
    th = np.linspace(-np.pi, np.pi, 3600, endpoint=False)
    env = build_envelope(1.2 * np.cos(th), 1.2 * np.sin(th), sessions=2)
    assert np.allclose(env.radii_g, 1.2, atol=1e-6)
    assert env.limit_fraction(np.array([1.2]), np.array([0.0]))[0] == pytest.approx(1.0)
    assert not env.provisional

def test_sparse_sector_is_interpolated(): ...      # one sector with 0 points → finite radius
def test_single_session_is_provisional(tmp_path): ...
def test_load_envelope_uses_matching_sessions_only(tmp_path):
    # 3 written sessions: same car+track (fast laps), same car other track, other car same track
    # → sessions == 2 and radii reflect only the matching one plus current
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): build g-g grip envelope per car and track across sessions`.

---

### Task 16: Analysis pipeline, corner table and integration test

**Files:**
- Create: `src/gt7telemetry/analysis/pipeline.py`, `tests/test_pipeline.py`, `tests/test_integration.py`

**Interfaces:**
- Consumes: everything in Tasks 6, 7, 10–15.
- Produces (`gt7telemetry.analysis.pipeline`):
  - `SessionAnalysis` dataclass: `session_dir: Path, meta: SessionMeta, frames: pd.DataFrame` (time domain, all derived channels), `laps: pd.DataFrame` (lap table + `stint` + `pct_in_window_<w>`), `stints: list[Stint]`, `trends: pd.DataFrame`, `envelope: Envelope`, `resampled: dict[int, pd.DataFrame]` (1 m grid for every valid lap, including `limit_pct` = 100 × `limit_fraction`).
  - `analyse_session(session_dir: Path, roots: Sequence[Path], cfg: TyreConfig) -> SessionAnalysis` — order: load → `add_lap_ids` → `add_distance` → slip/classify → body accel/sideslip/understeer → pit stops → stints (from `meta.stints` if any has `origin == "manual"`, else detected) → `lap_table(pit_lap_ids=...)` → temperature state per stint compound → envelope → resample valid laps.
  - `corner_table(a: SessionAnalysis, ref_lap_id: int, cmp_lap_id: int) -> pd.DataFrame` — corners detected on the reference; per corner: `corner, start_m, end_m, time_lost_s` (delta at `end_m` − delta at `start_m`), `max_limit_pct` (cmp), `lockups`, `wheelspins` (count of rising edges over all wheels, cmp), `peak_understeer` (cmp max).
  - `reference_candidates(a: SessionAnalysis) -> list[int]` — lap_ids with `valid & ~suspect`, fastest first.

- [ ] **Step 1: Write failing tests** — `test_pipeline.py` on a synthetic 4-lap session written with `SessionWriter`: `reference_candidates` excludes a suspect lap (Review Focus 5); `corner_table` returns 2 corners and `time_lost_s` sums to the end-of-lap delta within 0.05 s. `test_integration.py` on `sample_data/`: number of valid laps == `valid_laps`, fastest valid `time_s` within 0.1 s of `best_lap_ms / 1000`, `len(stints) == pit_stops + 1`, every resampled lap has finite `limit_pct` on ≥ 95 % of points.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(analysis): add session analysis pipeline and per-corner table`.

---

### Task 17: App — shell, Lap and Corners pages

**Files:**
- Create: `src/gt7telemetry/app/__init__.py`, `app/main.py`, `app/charts.py`, `app/views/__init__.py`, `app/views/lap.py`, `app/views/corners.py`, `tests/test_app.py`, `tests/test_charts.py`

**Interfaces:**
- Consumes: `analyse_session`, `corner_table`, `reference_candidates` (Task 16), `list_sessions` (Task 6), `load_tyre_config` (Task 7).
- Produces:
  - `main.py`: session roots = `os.environ.get("GT7_SESSIONS_DIRS", "sessions:sample_data")` split on `os.pathsep`; sidebar: `st.selectbox("Session")`, `st.selectbox("Reference lap")` (only `reference_candidates`), `st.multiselect("Compare laps")` (valid laps), `st.selectbox("Stint")`, `st.radio("Page", ["Lap", "Corners", "Map", "Stints"])`. Analysis cached with `st.cache_data` keyed on session path + `meta.json` mtime. No valid laps → `st.info("No valid laps in this session")` and stop.
  - `views/lap.py`: `render(a: SessionAnalysis, ref: int, cmps: list[int]) -> None`; `views/corners.py`: `render(a, ref, cmps) -> None` (table from `corner_table` for the first comparison lap; selecting a row stores `st.session_state["zoom"] = (start_m, end_m)`, which the Lap page uses as x-range).
  - `charts.py` (pure, return `plotly.graph_objects.Figure`): `lap_stack(a, ref, cmps, x_range: tuple[float, float] | None) -> Figure` — shared-x subplots: delta, slip (4 wheels; lock-up/wheelspin markers), `limit_pct`, `understeer_idx`, `sideslip_deg`; when understeer is all NaN its subplot shows the annotation `"understeer unavailable (no steering data)"`.

- [ ] **Step 1: Write failing tests**

```python
def test_lap_stack_has_five_rows_and_handles_missing_steering(): ...   # Review Focus 3
def test_app_lap_and_corners_pages_render(monkeypatch):
    # GT7_SESSIONS_DIRS=sample_data; AppTest.from_file("src/gt7telemetry/app/main.py").run();
    # for page in ("Lap", "Corners"): set radio, run → not at.exception
def test_app_session_without_valid_laps_shows_message(tmp_path, monkeypatch): ...
def test_reference_select_excludes_suspect_laps(...): ...               # Review Focus 5
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(app): add Streamlit shell with Lap and Corners pages`.

---

### Task 18: App — Map and Stints pages, `gt7 app`

**Files:**
- Create: `app/views/map.py`, `app/views/stints.py`; Modify: `app/charts.py`, `app/main.py`, `src/gt7telemetry/cli.py`; Test: `tests/test_app.py`, `tests/test_charts.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 16–17; `write_meta` (Task 5).
- Produces:
  - `charts.track_map(lap: pd.DataFrame, metric: str) -> Figure` — `pos_x` vs `pos_z`, equal aspect, coloured by `metric` ∈ `{"limit_pct", "tyre_temp_fl", …, "slip_fl", …}`.
  - `charts.gg_diagram(lap: pd.DataFrame, env: Envelope) -> Figure` — lap points plus envelope polygon; title suffix `" (provisional)"` when `env.provisional`.
  - `charts.stint_trends(a: SessionAnalysis) -> Figure` — lap time and mean temperature per wheel by lap, coloured by stint.
  - `views/map.py: render(a, ref, cmps)`; `views/stints.py: render(a)` — trends chart, `% in window` table, and an `st.data_editor` over stints (`first_lap_id`, `last_lap_id`, `compound` from the config keys); on "Save" writes `meta.stints` with `origin="manual"` via `write_meta` and clears the cache.
  - CLI `app`: runs `[sys.executable, "-m", "streamlit", "run", <path of app/main.py>]` and returns its exit code.

- [ ] **Step 1: Write failing tests** — chart builders return figures with the expected trace counts; `"(provisional)"` in title for a one-session envelope; AppTest renders `Map` and `Stints` without exception; editing a stint compound and saving writes `origin == "manual"` to a temp copy of the sample session's `meta.json`; `main(["app"])` calls `subprocess.call` with `streamlit run` (monkeypatched).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS; then manually `uv run gt7 app` and open each page on the sample session.
- [ ] **Step 5: Commit** `feat(app): add Map and Stints pages and gt7 app command`.

---

### Task 19: README

**Files:**
- Create: `README.md`, `docs/demo.gif` (recorded by Francisco)

- [ ] **Step 1: Write `README.md`** with these sections, in order: title + one-line pitch ("Tyre-focused telemetry for Gran Turismo 7") + CI badge + GIF; Quick start (`git clone`, `uv sync`, `uv run gt7 app` with the sample session); Recording your own session (PS5 IP, `gt7 record`, track/compound prompts, Ctrl+C); What it shows (the four pages); What can and cannot be measured (no wear, pressure or tyre forces in the packet; grip limit is an empirical envelope from your own laps, provisional with one session; understeer index is relative; temperature windows are approximate and editable in `tyres.toml`); Architecture (the diagram from the spec); How the protocol works (heartbeat, Salsa20, IV/XOR, magic) with credits linking Nenkai/PDTools, Bornhall/gt7telemetry and snipem/gt7dashboard; Design decisions (Parquet instead of a database, distance instead of time, cross-session envelope per car and track); Limitations; Roadmap (phase 2 live view, phase 3 optional LLM coach); License (MIT).
- [ ] **Step 2: Francisco records the GIF** of the app on the sample session → `docs/demo.gif`.
- [ ] **Step 3: Verify** every command in the README works in a fresh clone (`git clone` to a temp dir, `uv sync --locked`, `uv run gt7 app`, `uv run pytest`).
- [ ] **Step 4: Commit** `docs: add README with quick start, protocol notes and credits` (GIF in its own commit).

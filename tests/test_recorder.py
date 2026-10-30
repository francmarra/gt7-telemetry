import json
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq

from gt7telemetry import PARSER_VERSION
from gt7telemetry.capture.frame import FRAME_COLUMNS
from gt7telemetry.capture.udp import CaptureStats
from gt7telemetry.recorder.raw import append_raw, iter_raw
from gt7telemetry.recorder.session import (
    SessionMeta,
    Stint,
    read_meta,
    session_dir_name,
    write_meta,
)
from gt7telemetry.recorder.writer import SessionWriter
from tests.helpers.packets import captured

T0 = 1_791_000_000.0


def feed(writer: SessionWriter, seconds: float, hz: int = 60) -> None:
    for i in range(int(seconds * hz)):
        writer.add(captured(i, T0 + i / hz, lap=1 + i // 600, speed_ms=40.0))


def test_session_dir_name() -> None:
    assert session_dir_name(datetime(2026, 10, 10, 14, 32), 3345) == "2026-10-10_1432_car3345"
    assert session_dir_name(datetime(2026, 10, 10, 14, 32), None) == "2026-10-10_1432_car-unknown"


def test_meta_round_trip_with_stints(tmp_path: Path) -> None:
    meta = SessionMeta(
        car_id=3345, track="spa", compound="RM", started_at="2026-10-10T14:32:00",
        parser_version=PARSER_VERSION, stints=[Stint(1, 5, "RM", "detected")],
    )  # fmt: skip
    write_meta(tmp_path, meta)
    assert read_meta(tmp_path) == meta


def test_raw_round_trip_and_truncated_tail(tmp_path: Path) -> None:
    path = tmp_path / "raw.bin"
    with path.open("wb") as fh:
        for i in range(3):
            append_raw(fh, float(i), bytes([i]) * 344)
    assert [(t, r[0]) for t, r in iter_raw(path)] == [(0.0, 0), (1.0, 1), (2.0, 2)]
    path.write_bytes(path.read_bytes()[:-10])
    assert len(list(iter_raw(path))) == 2


def test_writer_chunks_and_consolidates(tmp_path: Path) -> None:
    w = SessionWriter(tmp_path, track="spa", compound="RM")
    feed(w, 25)
    assert w.path is not None
    assert len(list((w.path / "frames.parts").glob("*.parquet"))) == 2
    assert read_meta(w.path).incomplete is True
    path = w.close(CaptureStats(decoded=1500, lost=0))
    assert path == w.path
    table = pq.read_table(path / "frames.parquet")
    assert table.num_rows == 1500
    assert tuple(table.column_names) == FRAME_COLUMNS
    assert not (path / "frames.parts").exists()
    meta = read_meta(path)
    assert (meta.incomplete, meta.frames, meta.laps, meta.car_id) == (False, 1500, 3, 3345)
    assert (meta.track, meta.compound, meta.heartbeat) == ("spa", "RM", "~")
    assert len(list(iter_raw(path / "raw.bin"))) == 1500


def test_writer_without_raw(tmp_path: Path) -> None:
    w = SessionWriter(tmp_path, track="spa", compound=None, keep_raw=False)
    feed(w, 1)
    path = w.close(CaptureStats())
    assert path is not None and not (path / "raw.bin").exists()


def test_writer_with_no_packets_creates_nothing(tmp_path: Path) -> None:
    assert SessionWriter(tmp_path, track="spa", compound=None).close(CaptureStats()) is None
    assert list(tmp_path.iterdir()) == []


def test_writer_stores_bop(tmp_path: Path) -> None:
    w = SessionWriter(tmp_path, track="spa", compound="RS", bop="M")
    feed(w, 1)
    path = w.close(CaptureStats())
    assert path is not None and read_meta(path).bop == "M"


def test_old_meta_without_bop_reads_none(tmp_path: Path) -> None:
    meta = SessionMeta(car_id=1, track="spa", compound="RM", started_at="x", parser_version=1)
    write_meta(tmp_path, meta)
    data = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    data.pop("bop", None)
    (tmp_path / "meta.json").write_text(json.dumps(data), encoding="utf-8")
    assert read_meta(tmp_path).bop is None


def test_meta_roundtrip_keeps_multipliers(tmp_path: Path) -> None:
    meta = SessionMeta(
        car_id=3345, track="spa", compound="RM", started_at="2026-10-10T14:32:00",
        parser_version=PARSER_VERSION, fuel_mult=1.0, wear_mult=1.0,
    )  # fmt: skip
    write_meta(tmp_path, meta)
    got = read_meta(tmp_path)
    assert (got.fuel_mult, got.wear_mult) == (1.0, 1.0)


def test_old_meta_without_multipliers_reads_as_none(tmp_path: Path) -> None:
    old = {"car_id": 3531, "track": "spa", "compound": "RS", "started_at": "2026-10-27T17:56:03",
           "parser_version": 2, "stints": [], "bop": None}  # fmt: skip
    (tmp_path / "meta.json").write_text(json.dumps(old), encoding="utf-8")
    got = read_meta(tmp_path)
    assert got.fuel_mult is None and got.wear_mult is None

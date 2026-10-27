import json
from pathlib import Path

import pytest

from gt7telemetry import PARSER_VERSION
from gt7telemetry.capture.frame import FRAME_COLUMNS
from gt7telemetry.capture.udp import CaptureStats
from gt7telemetry.recorder.session import read_meta
from gt7telemetry.recorder.writer import SessionWriter
from gt7telemetry.replay.reader import (
    is_live,
    iter_frames,
    iter_raw_frames,
    list_sessions,
    load_frames,
    reparse_session,
)
from tests.helpers import synth
from tests.helpers.packets import captured

T0 = 1_791_000_000.0


def write_session(root: Path, seconds: float, close: bool = True, t0: float = T0) -> Path:
    w = SessionWriter(root, track="spa", compound="RM")
    for i in range(int(seconds * 60)):
        w.add(captured(i, t0 + i / 60, lap=1, speed_ms=float(i % 50)))
    if close:
        w.close(CaptureStats(decoded=int(seconds * 60)))
    assert w.path is not None
    return w.path


def test_load_frames_after_crash_reads_parts(tmp_path: Path) -> None:
    path = write_session(tmp_path, 25, close=False)
    df = load_frames(path)
    assert len(df) == 1200
    assert tuple(df.columns) == FRAME_COLUMNS
    assert df.packet_id.is_monotonic_increasing
    assert read_meta(path).incomplete is True


def test_iter_frames_matches_written(tmp_path: Path) -> None:
    path = write_session(tmp_path, 2)
    frames = list(iter_frames(path))
    assert len(frames) == 120
    assert frames[7].packet_id == 7 and frames[7].speed_ms == 7.0 and frames[7].car_id == 3345


def test_iter_raw_frames_decrypts(tmp_path: Path) -> None:
    path = write_session(tmp_path, 1)
    assert [f.packet_id for f in iter_raw_frames(path)] == list(range(60))


def test_reparse_from_raw(tmp_path: Path) -> None:
    path = write_session(tmp_path, 2)
    meta = json.loads((path / "meta.json").read_text())
    meta["parser_version"] = 0
    (path / "meta.json").write_text(json.dumps(meta))
    (path / "frames.parquet").unlink()
    assert reparse_session(path) == 120
    assert len(load_frames(path)) == 120
    assert read_meta(path).parser_version == PARSER_VERSION


def test_reparse_without_raw_fails(tmp_path: Path) -> None:
    path = write_session(tmp_path, 1)
    (path / "raw.bin").unlink()
    with pytest.raises(FileNotFoundError):
        reparse_session(path)


def test_list_sessions_newest_first(tmp_path: Path) -> None:
    old = write_session(tmp_path, 1, t0=T0)
    new = write_session(tmp_path, 1, t0=T0 + 3600)
    assert list_sessions(tmp_path, tmp_path / "missing") == [new, old]


def test_corrupt_part_is_skipped_and_close_still_merges(tmp_path: Path) -> None:
    w = SessionWriter(tmp_path, track="spa", compound="RM")
    for i in range(int(25 * 60)):
        w.add(captured(i, T0 + i / 60, lap=1))
    assert w.path is not None
    (w.path / "frames.parts" / "part-00099.parquet").write_bytes(b"PAR1 truncated garbage")
    assert len(load_frames(w.path)) == 1200  # crash view: corrupt part ignored
    path = w.close(CaptureStats(decoded=1500))
    assert path is not None and len(load_frames(path)) == 1500


def test_duplicate_frames_across_parts_are_dropped(tmp_path: Path) -> None:
    path = write_session(tmp_path, 25, close=False)
    parts = sorted((path / "frames.parts").glob("*.parquet"))
    (path / "frames.parts" / "part-00003.parquet").write_bytes(parts[0].read_bytes())
    df = load_frames(path)
    assert len(df) == 1200 and df.packet_id.is_unique


def test_old_session_without_rev_alert_columns_loads_with_zero(tmp_path: Path) -> None:
    df = synth.session(1).drop(columns=["rpm_alert_min", "rpm_alert_max"])
    path = synth.write_session(tmp_path, df)
    frames = list(iter_frames(path))
    assert frames and all(f.rpm_alert_min == 0 and f.rpm_alert_max == 0 for f in frames)


def test_old_parts_without_rev_alert_columns_load_with_zero(tmp_path: Path) -> None:
    df = synth.session(1).drop(columns=["rpm_alert_min", "rpm_alert_max"])
    path = synth.write_session(tmp_path, df)
    (path / "frames.parts").mkdir()
    (path / "frames.parquet").rename(path / "frames.parts" / "part-00001.parquet")
    frames = list(iter_frames(path))
    assert len(frames) == len(df)
    assert all(f.rpm_alert_min == 0 and f.rpm_alert_max == 0 for f in frames)


def test_is_live(tmp_path: Path) -> None:
    done = synth.write_session(tmp_path, synth.session(1), name="done")
    assert not is_live(done)
    live = synth.write_session(tmp_path, synth.session(1), name="live")
    (live / "frames.parts").mkdir()
    (live / "frames.parquet").rename(live / "frames.parts" / "part-00001.parquet")
    mtime = (live / "meta.json").stat().st_mtime
    assert is_live(live)
    assert is_live(live, now=mtime + 29)
    assert not is_live(live, now=mtime + 31)  # crashed recording, not live

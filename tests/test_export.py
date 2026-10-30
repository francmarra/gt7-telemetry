import json
from datetime import date
from pathlib import Path

import pytest

from gt7telemetry.analysis.export import build_measurements
from gt7telemetry.analysis.measured import measure_session
from gt7telemetry.cli import main
from tests.helpers.synth import session_with, write_session

TODAY = date(2026, 11, 2)
KEYS = {
    "gt7_id", "track", "compound", "fuel_pct_per_lap", "fuel_pct_per_km",
    "grip_loss_pct_per_lap", "laps", "sessions", "last_date", "parser_version",
}  # fmt: skip
SLOWING = [40.0, 40.0, 39.6, 39.2, 38.8, 38.4, 38.0, 37.6]


def _session(
    root: Path,
    name: str,
    fuel: float,
    compound: str = "RS",
    mult: float | None = 1,
    started_at: str = "2026-11-01T18:00:00",
    speeds: list[float] = SLOWING,
) -> Path:
    return write_session(root, session_with(speeds, fuel), name=name, compound=compound,
                         started_at=started_at, fuel_mult=mult, wear_mult=mult)  # fmt: skip


def test_export_shape(tmp_path: Path) -> None:
    _session(tmp_path, "a", 2.5)
    data, skipped = build_measurements([tmp_path], TODAY)
    assert (data["schema"], data["generated"], data["source"]) == (1, "2026-11-02", "gt7-telemetry")
    assert skipped == []
    [entry] = data["entries"]
    assert set(entry) == KEYS
    assert (entry["gt7_id"], entry["track"], entry["compound"], entry["sessions"]) == (
        3345, "spa", "RS", 1,
    )  # fmt: skip
    assert entry["fuel_pct_per_lap"] == pytest.approx(2.5, abs=0.05)


def test_two_sessions_take_the_median(tmp_path: Path) -> None:
    a = _session(tmp_path, "a", 2.0, started_at="2026-10-30T18:00:00")
    b = _session(tmp_path, "b", 3.0, started_at="2026-11-01T18:00:00")
    [entry] = build_measurements([tmp_path], TODAY)[0]["entries"]
    assert entry["fuel_pct_per_lap"] == pytest.approx(2.5, abs=0.05)
    assert entry["sessions"] == 2 and entry["last_date"] == "2026-11-01"
    one, two = measure_session(a), measure_session(b)
    assert not isinstance(one, str) and not isinstance(two, str)
    assert entry["laps"] == one.laps + two.laps


def test_compounds_are_separate_entries(tmp_path: Path) -> None:
    _session(tmp_path, "a", 2.0, compound="RS")
    _session(tmp_path, "b", 2.0, compound="RM")
    entries = build_measurements([tmp_path], TODAY)[0]["entries"]
    assert [e["compound"] for e in entries] == ["RM", "RS"]


def test_export_skips_old_sessions_without_multipliers(tmp_path: Path) -> None:
    old = _session(tmp_path, "old", 2.0, mult=None)
    data, skipped = build_measurements([tmp_path], TODAY)
    assert data["entries"] == []
    assert [p for p, _ in skipped] == [old] and "multiplier" in skipped[0][1]


def test_grip_median_ignores_missing_values(tmp_path: Path) -> None:
    _session(tmp_path, "short", 2.0, speeds=[40.0] * 6)  # 5 clean laps: fuel ok, grip None
    _session(tmp_path, "long", 2.0)
    [entry] = build_measurements([tmp_path], TODAY)[0]["entries"]
    assert entry["grip_loss_pct_per_lap"] is not None and entry["grip_loss_pct_per_lap"] > 0
    only_short = tmp_path / "only"
    only_short.mkdir()
    _session(only_short, "short", 2.0, speeds=[40.0] * 6)
    [e2] = build_measurements([only_short], TODAY)[0]["entries"]
    assert e2["grip_loss_pct_per_lap"] is None


def test_cli_writes_file(tmp_path: Path) -> None:
    root = tmp_path / "sessions"
    root.mkdir()
    _session(root, "a", 2.5)
    out = tmp_path / "measured.json"
    assert main(["export-measurements", "--sessions-dir", str(root), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["schema"] == 1


def test_cli_fails_when_out_folder_is_missing(tmp_path: Path) -> None:
    out = tmp_path / "nope" / "measured.json"
    assert main(["export-measurements", "--sessions-dir", str(tmp_path), "--out", str(out)]) == 1


def test_cli_refuses_a_missing_sessions_folder(tmp_path: Path) -> None:
    out = tmp_path / "measured.json"
    out.write_text("keep", encoding="utf-8")
    code = main(
        ["export-measurements", "--sessions-dir", str(tmp_path / "nope"), "--out", str(out)]
    )
    assert code == 1 and out.read_text(encoding="utf-8") == "keep"


def test_cli_does_not_empty_a_file_with_entries(tmp_path: Path) -> None:
    out = tmp_path / "measured.json"
    out.write_text(json.dumps({"schema": 1, "entries": [{"gt7_id": 1}]}), encoding="utf-8")
    before = out.read_text(encoding="utf-8")
    args = ["export-measurements", "--sessions-dir", str(tmp_path), "--out", str(out)]
    assert main(args) == 1 and out.read_text(encoding="utf-8") == before
    assert main([*args, "--force"]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["entries"] == []

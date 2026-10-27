from pathlib import Path

import pytest

from gt7telemetry.live.sources import ReplaySource
from tests.helpers.synth import stadium_lap, write_session


def _session(tmp_path: Path) -> Path:
    return write_session(tmp_path, stadium_lap().iloc[:120])


def test_replays_at_original_pace(tmp_path: Path) -> None:
    sleeps: list[float] = []
    src = ReplaySource(_session(tmp_path), loop=False, sleep=sleeps.append)
    frames = list(src)
    assert len(frames) == 120
    assert sum(sleeps) == pytest.approx(119 / 60, abs=0.01)
    assert src.loss_pct == 0.0


def test_loops_until_closed(tmp_path: Path) -> None:
    src = ReplaySource(_session(tmp_path), loop=True, sleep=lambda s: None)
    n = 0
    for _ in src:
        n += 1
        if n == 300:
            src.close()
    assert n == 300

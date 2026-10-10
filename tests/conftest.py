from pathlib import Path

import pytest

from gt7telemetry.analysis.pipeline import SessionAnalysis, analyse_session
from gt7telemetry.config import load_tyre_config
from tests.helpers.synth import session, write_session


@pytest.fixture
def sessions_root(tmp_path: Path) -> Path:
    root = tmp_path / "sessions"
    write_session(root, session(4))
    return root


@pytest.fixture
def analysis(sessions_root: Path) -> SessionAnalysis:
    path = next(sessions_root.iterdir())
    return analyse_session(path, [sessions_root], load_tyre_config())

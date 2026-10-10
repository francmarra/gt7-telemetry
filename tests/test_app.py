from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.helpers.synth import session, write_session

APP = str(Path(__file__).resolve().parents[1] / "src" / "gt7telemetry" / "app" / "main.py")


def run_app(root: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    monkeypatch.setenv("GT7_SESSIONS_DIRS", str(root))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    return at


@pytest.mark.parametrize("page", ["Lap", "Corners", "Map", "Stints"])
def test_pages_render(sessions_root: Path, monkeypatch: pytest.MonkeyPatch, page: str) -> None:
    at = run_app(sessions_root, monkeypatch)
    at.sidebar.radio(key="page").set_value(page).run()
    assert not at.exception, at.exception


def test_no_sessions_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at = run_app(tmp_path / "empty", monkeypatch)
    assert any("No sessions found" in i.value for i in at.info)


def test_session_without_valid_laps_shows_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_session(tmp_path, session(1))
    at = run_app(tmp_path, monkeypatch)
    assert any("No valid laps in this session" in i.value for i in at.info)


def test_reference_select_excludes_suspect_laps(  # Review Focus 5
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    df = session(5)
    df.loc[df.lap == 3, ["pos_x", "pos_z"]] *= 1.03
    write_session(tmp_path, df)
    at = run_app(tmp_path, monkeypatch)
    options = at.sidebar.selectbox(key="ref").options
    assert sorted(o.split(" ·")[0] for o in options) == ["Lap 1", "Lap 2", "Lap 4"]


def test_missing_steering_still_renders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    df = session(4)
    df["steering"] = float("nan")
    write_session(tmp_path, df)
    at = run_app(tmp_path, monkeypatch)
    for page in ("Lap", "Corners", "Map", "Stints"):
        at.sidebar.radio(key="page").set_value(page).run()
        assert not at.exception, at.exception


def test_save_stints_writes_manual_origin(sessions_root: Path) -> None:
    import pandas as pd

    from gt7telemetry.app.views.stints import save_stints
    from gt7telemetry.recorder.session import Stint, read_meta

    path = next(sessions_root.iterdir())
    edited = pd.DataFrame({"first_lap_id": [0, 2], "last_lap_id": [1, 3], "compound": ["RM", "rs"]})
    saved = save_stints(path, edited)
    assert saved == [Stint(0, 1, "RM", "manual"), Stint(2, 3, "RS", "manual")]
    assert read_meta(path).stints == saved

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.pipeline import analyse_session, corner_table, reference_candidates
from gt7telemetry.config import load_tyre_config
from gt7telemetry.recorder.session import Stint, read_meta, write_meta
from tests.helpers.synth import session, track_length, write_session

ARC = np.pi * 50


def five_laps_with_suspect(root: Path) -> Path:
    df = session(5)
    df.loc[df.lap == 3, ["pos_x", "pos_z"]] *= 1.03
    return write_session(root, df)


def test_analyse_session_shapes(tmp_path: Path) -> None:
    a = analyse_session(five_laps_with_suspect(tmp_path), [tmp_path], load_tyre_config())
    assert list(a.laps.valid) == [True, True, True, True, False]
    assert list(a.laps.stint) == [1, 1, 1, 1, 1]
    assert a.stints == [Stint(0, 4, "RM", "detected")]
    assert a.laps.pct_in_window_fl.iloc[0] == pytest.approx(100.0)  # 80 °C in RM [65, 95]
    assert set(a.resampled) == {0, 1, 2, 3}
    r = a.resampled[0]
    for col in ("limit_pct", "slip_fl", "understeer_idx", "sideslip_deg", "a_lat_g"):
        assert col in r.columns
    assert np.nanmax(r.limit_pct) == pytest.approx(100.0, rel=0.1)
    assert a.envelope.provisional


def test_reference_candidates_exclude_suspect_laps(tmp_path: Path) -> None:  # Review Focus 5
    a = analyse_session(five_laps_with_suspect(tmp_path), [tmp_path], load_tyre_config())
    assert sorted(reference_candidates(a)) == [0, 1, 3]


def test_manual_stints_override_detection(tmp_path: Path) -> None:
    path = write_session(tmp_path, session(5))
    meta = read_meta(path)
    meta.stints = [Stint(0, 1, "RM", "manual"), Stint(2, 4, "RS", "manual")]
    write_meta(path, meta)
    a = analyse_session(path, [tmp_path], load_tyre_config())
    assert a.stints == meta.stints
    assert list(a.laps.stint) == [1, 1, 2, 2, 2]
    assert list(a.trends.compound) == ["RM", "RS"]


def test_corner_table_attributes_time_to_corners(tmp_path: Path) -> None:
    a = analyse_session(write_session(tmp_path, session(4)), [tmp_path], load_tyre_config())
    cmp = a.resampled[1]
    d = cmp.index.to_numpy()
    ramp = np.clip((d - 300) / ARC, 0, 1) * 0.3  # lose 0.3 s through corner 1 only
    a.resampled[1] = cmp.assign(lap_time_s=a.resampled[0].lap_time_s.to_numpy()[: len(d)] + ramp)
    t = corner_table(a, ref_lap_id=0, cmp_lap_id=1)
    assert list(t.corner) == [1, 2]
    assert t.time_lost_s.iloc[0] == pytest.approx(0.3, abs=0.03)
    assert t.time_lost_s.iloc[1] == pytest.approx(0.0, abs=0.01)
    for col in ("max_limit_pct", "lockups", "wheelspins", "peak_understeer"):
        assert col in t.columns
    assert (t.lockups == 0).all()


def test_session_without_valid_laps(tmp_path: Path) -> None:
    a = analyse_session(write_session(tmp_path, session(1)), [tmp_path], load_tyre_config())
    assert not a.laps.valid.any() and a.resampled == {} and reference_candidates(a) == []
    assert len(a.frames) == len(session(1))
    assert isinstance(a.laps, pd.DataFrame) and track_length() > 0

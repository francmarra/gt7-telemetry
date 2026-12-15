import pytest

from gt7telemetry.analysis.trackmap import STEP_M, fastest_lap_outline
from tests.helpers.synth import session, track_length


def test_outline_of_fastest_valid_lap() -> None:
    out = fastest_lap_outline([(3474, session(3))])
    assert out is not None and out["car_id"] == 3474
    assert out["lap_s"] == pytest.approx(track_length() / 40, abs=0.05)
    assert out["length_m"] == pytest.approx(track_length(), rel=0.01)
    assert len(out["points"]) == pytest.approx(track_length() / STEP_M, abs=2)
    assert all(len(p) == 3 and p[2] == 144 for p in out["points"])  # 40 m/s = 144 km/h


def test_no_valid_lap_no_outline() -> None:
    assert fastest_lap_outline([(1, session(1))]) is None


def test_mislabeled_session_of_another_track_is_left_out() -> None:
    # Oct 2026: two sessions of a 3.5 km track were saved as "spa" and gave Spa a wrong, faster map
    spa = session(4, straight_m=600.0)
    other = session(3)  # shorter and so faster
    out = fastest_lap_outline([(1, spa), (2, other)])
    assert out is not None and out["car_id"] == 1
    assert out["length_m"] == pytest.approx(track_length(600.0), rel=0.01)
    assert out["laps"] == 3 and out["other_laps"] == 2

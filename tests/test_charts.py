import numpy as np

from gt7telemetry.analysis.grip import Envelope
from gt7telemetry.analysis.pipeline import SessionAnalysis
from gt7telemetry.app.charts import WHEEL_COLORS, gg_diagram, lap_stack, stint_trends, track_map


def test_lap_stack_has_five_rows(analysis: SessionAnalysis) -> None:
    fig = lap_stack(analysis, ref=0, cmps=[1], x_range=None)
    axes = [k for k in fig.layout if k.startswith("yaxis")]
    assert len(axes) == 5
    names = {t.name for t in fig.data}
    assert {"FL", "FR", "RL", "RR"} <= names
    assert {t.line.color for t in fig.data if t.name == "FL"} == {WHEEL_COLORS["fl"]}


def test_lap_stack_zoom_range(analysis: SessionAnalysis) -> None:
    fig = lap_stack(analysis, ref=0, cmps=[], x_range=(100.0, 200.0))
    assert tuple(fig.layout.xaxis.range) == (100.0, 200.0)


def test_lap_stack_handles_missing_steering(analysis: SessionAnalysis) -> None:  # Review Focus 3
    for lap in analysis.resampled.values():
        lap["understeer_idx"] = np.nan
    fig = lap_stack(analysis, ref=0, cmps=[1], x_range=None)
    texts = [a.text for a in fig.layout.annotations]
    assert "understeer unavailable (no steering data)" in texts


def test_track_map_is_coloured_by_metric(analysis: SessionAnalysis) -> None:
    lap = analysis.resampled[0]
    fig = track_map(lap, "limit_pct")
    (trace,) = fig.data
    assert list(trace.x) == list(lap.pos_x) and list(trace.y) == list(lap.pos_z)
    assert list(trace.marker.color) == list(lap.limit_pct)
    assert fig.layout.yaxis.scaleanchor == "x"
    slip = track_map(lap, "slip_fl")
    assert slip.data[0].marker.cmid == 0


def test_gg_diagram_marks_provisional_envelope(analysis: SessionAnalysis) -> None:
    lap = analysis.resampled[0]
    env = Envelope(np.full(36, 1.5), sessions=1)
    fig = gg_diagram(lap, env)
    assert len(fig.data) == 2
    assert "(provisional)" in fig.layout.title.text
    assert "(provisional)" not in gg_diagram(lap, Envelope(np.full(36, 1.5), 3)).layout.title.text
    envelope = fig.data[1]
    assert np.allclose(np.hypot(envelope.x, envelope.y), 1.5)


def test_stint_trends_traces(analysis: SessionAnalysis) -> None:
    fig = stint_trends(analysis)
    assert len(fig.data) == len(analysis.stints) + 4

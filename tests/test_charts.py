import numpy as np

from gt7telemetry.analysis.pipeline import SessionAnalysis
from gt7telemetry.app.charts import WHEEL_COLORS, lap_stack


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

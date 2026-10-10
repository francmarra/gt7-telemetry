"""Plotly figure builders (pure: data in, figure out)."""

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from gt7telemetry.analysis.laps import time_delta
from gt7telemetry.analysis.pipeline import SessionAnalysis
from gt7telemetry.analysis.tyres import WHEELS

# Categorical slots 1-8 of the validated reference palette (fixed order, never cycled).
CATEGORICAL = [
    "#2a78d6", "#eb6834", "#1baf7a", "#eda100",
    "#e87ba4", "#008300", "#6250d6", "#e34948",
]  # fmt: skip
WHEEL_COLORS = dict(zip(WHEELS, CATEGORICAL[:4], strict=True))
UNDERSTEER_UNAVAILABLE = "understeer unavailable (no steering data)"


def lap_label(a: SessionAnalysis, lap_id: int) -> str:
    row = a.laps[a.laps["lap_id"] == lap_id]
    t = float(row["time_s"].to_numpy(dtype=float)[0])
    lap = int(row["lap"].to_numpy(dtype=int)[0])
    time = f"{int(t // 60)}:{t % 60:06.3f}" if np.isfinite(t) else "--"
    return f"Lap {lap} · {time}"


def lap_color(position: int) -> str:
    """Colour of the n-th selected lap (0 = reference); past slot 8 laps share the last."""
    return CATEGORICAL[min(position, len(CATEGORICAL) - 1)]


def lap_stack(
    a: SessionAnalysis, ref: int, cmps: list[int], x_range: tuple[float, float] | None
) -> go.Figure:
    """Shared-distance stack: delta, per-wheel slip, % of grip limit, understeer, sideslip."""
    focus = cmps[0] if cmps else ref
    titles = [
        "Delta to reference (s, + = slower)",
        f"Slip ratio per wheel - {lap_label(a, focus)}",
        "% of grip limit",
        "Understeer index (+ = understeer)",
        "Sideslip (deg)",
    ]
    fig = make_subplots(
        rows=5, cols=1, shared_xaxes=True, subplot_titles=titles, vertical_spacing=0.04
    )
    ref_lap = a.resampled[ref]
    for n, lap_id in enumerate(cmps, start=1):
        d = time_delta(ref_lap, a.resampled[lap_id])
        fig.add_trace(
            go.Scatter(
                x=d.index, y=d, name=lap_label(a, lap_id), legendgroup=str(lap_id),
                line={"color": lap_color(n), "width": 2},
            ),
            row=1, col=1,
        )  # fmt: skip

    focus_lap = a.resampled[focus]
    for w in WHEELS:
        fig.add_trace(
            go.Scatter(
                x=focus_lap.index, y=focus_lap[f"slip_{w}"], name=w.upper(),
                legendgroup="wheels", line={"color": WHEEL_COLORS[w], "width": 2},
            ),
            row=2, col=1,
        )  # fmt: skip
        for kind, symbol in (("lockup", "x"), ("wheelspin", "triangle-up")):
            hit = focus_lap[focus_lap[f"{kind}_{w}"].astype(bool)]
            if hit.empty:
                continue
            fig.add_trace(
                go.Scatter(
                    x=hit.index, y=hit[f"slip_{w}"], mode="markers",
                    name=f"{w.upper()} {kind}", legendgroup="wheels",
                    marker={"color": WHEEL_COLORS[w], "symbol": symbol, "size": 9},
                ),
                row=2, col=1,
            )  # fmt: skip

    understeer_available = False
    for n, lap_id in enumerate([ref, *cmps]):
        lap = a.resampled[lap_id]
        understeer_available |= bool(lap["understeer_idx"].notna().any())
        for row, col in ((3, "limit_pct"), (4, "understeer_idx"), (5, "sideslip_deg")):
            fig.add_trace(
                go.Scatter(
                    x=lap.index, y=lap[col], name=lap_label(a, lap_id),
                    legendgroup=str(lap_id), showlegend=(row == 3 and n == 0),
                    line={"color": lap_color(n), "width": 2},
                ),
                row=row, col=1,
            )  # fmt: skip
    if not understeer_available:
        fig.add_annotation(
            text=UNDERSTEER_UNAVAILABLE, showarrow=False,
            xref="x4 domain", yref="y4 domain", x=0.5, y=0.5,
        )  # fmt: skip

    fig.update_layout(height=1100, hovermode="x unified", margin={"t": 40, "l": 50, "r": 20})
    fig.update_xaxes(title_text="Distance (m)", row=5, col=1)
    if x_range is not None:
        fig.update_xaxes(range=list(x_range))
    return fig

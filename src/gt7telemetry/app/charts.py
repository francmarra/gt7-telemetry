"""Plotly figure builders (pure: data in, figure out)."""

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from gt7telemetry.analysis.grip import Envelope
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
# Sequential: one hue, light -> dark. Diverging: two hues around a neutral grey midpoint.
SEQUENTIAL = [[0.0, "#d6e4f5"], [1.0, "#0f3f80"]]
DIVERGING = [[0.0, "#2a78d6"], [0.5, "#d9d8d4"], [1.0, "#e34948"]]
NEUTRAL = "#8a8984"
MAP_METRICS = {
    "limit_pct": "% of grip limit",
    **{f"tyre_temp_{w}": f"Tyre temperature {w.upper()} (°C)" for w in WHEELS},
    **{f"slip_{w}": f"Slip ratio {w.upper()}" for w in WHEELS},
}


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


def track_map(lap: pd.DataFrame, metric: str) -> go.Figure:
    """Top view of the lap coloured by `metric` (diverging around 0 for slip)."""
    diverging = metric.startswith("slip_")
    marker: dict[str, object] = {
        "color": lap[metric],
        "colorscale": DIVERGING if diverging else SEQUENTIAL,
        "size": 5,
        "colorbar": {"title": {"text": MAP_METRICS.get(metric, metric)}},
    }
    if diverging:
        marker["cmid"] = 0
    fig = go.Figure(
        go.Scatter(
            x=lap["pos_x"], y=lap["pos_z"], mode="markers", marker=marker,
            customdata=lap.index, name=MAP_METRICS.get(metric, metric),
            hovertemplate="%{customdata:.0f} m<br>%{marker.color:.2f}<extra></extra>",
        )
    )  # fmt: skip
    fig.update_yaxes(scaleanchor="x", scaleratio=1, visible=False)
    fig.update_xaxes(visible=False)
    fig.update_layout(height=600, margin={"t": 20, "l": 10, "r": 10, "b": 10})
    return fig


def gg_diagram(lap: pd.DataFrame, env: Envelope) -> go.Figure:
    """Lateral vs longitudinal acceleration of the lap over the grip envelope."""
    n = len(env.radii_g)
    theta = -np.pi + (np.arange(n) + 0.5) * 2 * np.pi / n
    theta = np.append(theta, theta[0])
    radii = np.append(env.radii_g, env.radii_g[0])
    title = "g-g diagram" + (" (provisional)" if env.provisional else "")
    fig = go.Figure(
        [
            go.Scatter(
                x=lap["a_lat_g"], y=lap["a_long_g"], mode="markers", name="This lap",
                marker={"color": CATEGORICAL[0], "size": 4, "opacity": 0.6},
            ),
            go.Scatter(
                x=radii * np.sin(theta), y=radii * np.cos(theta), mode="lines",
                name="Grip envelope", line={"color": NEUTRAL, "width": 2},
            ),
        ]
    )  # fmt: skip
    fig.update_layout(title={"text": title}, height=600, margin={"t": 50, "l": 50, "r": 20})
    fig.update_xaxes(title_text="Lateral (g)")
    fig.update_yaxes(title_text="Longitudinal (g)", scaleanchor="x", scaleratio=1)
    return fig


def stint_trends(a: SessionAnalysis) -> go.Figure:
    """Lap time per stint (top) and mean tyre temperature per wheel (bottom), by lap."""
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08,
        subplot_titles=["Lap time (s), valid laps", "Mean tyre temperature (°C)"],
    )  # fmt: skip
    valid = a.laps[a.laps["valid"]]
    for n in range(1, len(a.stints) + 1):
        laps = valid[valid["stint"] == n]
        compound = a.stints[n - 1].compound or "?"
        fig.add_trace(
            go.Scatter(
                x=laps["lap"], y=laps["time_s"], mode="lines+markers",
                name=f"Stint {n} ({compound})", line={"color": lap_color(n - 1), "width": 2},
                marker={"size": 8},
            ),
            row=1, col=1,
        )  # fmt: skip
    temps = a.frames.groupby("lap")[[f"tyre_temp_{w}" for w in WHEELS]].mean()
    for w in WHEELS:
        fig.add_trace(
            go.Scatter(
                x=temps.index, y=temps[f"tyre_temp_{w}"], mode="lines", name=w.upper(),
                line={"color": WHEEL_COLORS[w], "width": 2},
            ),
            row=2, col=1,
        )  # fmt: skip
    fig.update_xaxes(title_text="Lap", row=2, col=1)
    fig.update_layout(height=650, hovermode="x unified", margin={"t": 40, "l": 50, "r": 20})
    return fig

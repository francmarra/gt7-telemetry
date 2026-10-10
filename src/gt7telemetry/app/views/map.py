"""Map page: the track coloured by a tyre metric, and the lap's g-g diagram."""

import streamlit as st

from gt7telemetry.analysis.pipeline import SessionAnalysis
from gt7telemetry.app.charts import MAP_METRICS, gg_diagram, lap_label, track_map


def render(a: SessionAnalysis, ref: int, cmps: list[int]) -> None:
    lap_id = cmps[0] if cmps else ref
    lap = a.resampled[lap_id]
    metric = st.selectbox(
        "Colour by", list(MAP_METRICS), format_func=MAP_METRICS.__getitem__, key="map_metric"
    )
    st.caption(lap_label(a, lap_id))
    left, right = st.columns(2)
    left.plotly_chart(track_map(lap, metric), width="stretch")
    right.plotly_chart(gg_diagram(lap, a.envelope), width="stretch")
    if a.envelope.provisional:
        right.caption(
            "Provisional: the envelope comes from this session only. "
            "It improves as you record more sessions with this car at this track."
        )

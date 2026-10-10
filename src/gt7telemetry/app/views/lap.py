"""Lap page: everything aligned by distance against the reference lap."""

import streamlit as st

from gt7telemetry.analysis.pipeline import SessionAnalysis
from gt7telemetry.app.charts import lap_stack


def render(a: SessionAnalysis, ref: int, cmps: list[int]) -> None:
    zoom = st.session_state.get("zoom")
    if zoom is not None and st.button("Reset zoom"):
        st.session_state["zoom"] = None
        zoom = None
    st.plotly_chart(lap_stack(a, ref, cmps, zoom), width="stretch")
    st.subheader("Laps")
    st.dataframe(a.laps, hide_index=True)

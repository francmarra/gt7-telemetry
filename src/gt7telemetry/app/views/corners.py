"""Corners page: where the comparison lap lost time, and what the tyres did there."""

import streamlit as st

from gt7telemetry.analysis.pipeline import SessionAnalysis, corner_table
from gt7telemetry.app.charts import lap_label

ZOOM_MARGIN_M = 50.0


def render(a: SessionAnalysis, ref: int, cmps: list[int]) -> None:
    if not cmps:
        st.info("Pick a lap to compare in the sidebar")
        return
    cmp = cmps[0]
    st.caption(
        f"{lap_label(a, cmp)} against {lap_label(a, ref)}. Select a row to zoom the Lap page."
    )
    table = corner_table(a, ref, cmp)
    event = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row")
    rows = list(getattr(getattr(event, "selection", None), "rows", []) or [])
    if rows:
        corner = table.iloc[rows[0]]
        start, end = float(corner["start_m"]), float(corner["end_m"])
        st.session_state["zoom"] = (start - ZOOM_MARGIN_M, end + ZOOM_MARGIN_M)
        st.success(f"Lap page zoomed to corner {int(corner['corner'])}")

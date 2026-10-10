"""Stints page: degradation trends, time in the temperature window, and stint editing."""

from pathlib import Path

import pandas as pd
import streamlit as st

from gt7telemetry.analysis.pipeline import SessionAnalysis
from gt7telemetry.analysis.tyres import WHEELS
from gt7telemetry.app.charts import stint_trends
from gt7telemetry.config import load_tyre_config
from gt7telemetry.recorder.session import Stint, read_meta, write_meta


def save_stints(session_dir: Path, edited: pd.DataFrame) -> list[Stint]:
    """Store the edited stints in meta.json, marked as manual so detection no longer applies."""
    stints = [
        Stint(int(first), int(last), compound.upper() if compound else None, "manual")
        for first, last, compound in zip(
            edited["first_lap_id"].to_numpy(dtype=int),
            edited["last_lap_id"].to_numpy(dtype=int),
            [c if isinstance(c, str) else None for c in edited["compound"]],
            strict=True,
        )
    ]
    meta = read_meta(session_dir)
    meta.stints = stints
    write_meta(session_dir, meta)
    return stints


def render(a: SessionAnalysis, ref: int, cmps: list[int]) -> None:
    st.plotly_chart(stint_trends(a), width="stretch")
    st.subheader("Degradation per stint")
    st.dataframe(a.trends, hide_index=True)
    st.subheader("Distance inside the temperature window (%)")
    cols = ["lap", "stint", "valid", *[f"pct_in_window_{w}" for w in WHEELS]]
    st.dataframe(a.laps[cols], hide_index=True)

    st.subheader("Stints")
    st.caption("Pit stops are detected automatically; fix stints or compounds here if needed.")
    compounds = list(load_tyre_config().windows)
    table = pd.DataFrame(
        [(s.first_lap_id, s.last_lap_id, s.compound) for s in a.stints],
        columns=["first_lap_id", "last_lap_id", "compound"],
    )
    edited = st.data_editor(
        table,
        num_rows="dynamic",
        hide_index=True,
        column_config={"compound": st.column_config.SelectboxColumn(options=compounds)},
        key="stint_editor",
    )
    if st.button("Save stints"):
        save_stints(a.session_dir, edited)
        st.cache_data.clear()
        st.rerun()

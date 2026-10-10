"""Streamlit entry point: `gt7 app` or `streamlit run src/gt7telemetry/app/main.py`."""

import os
from collections.abc import Callable
from pathlib import Path

import streamlit as st

from gt7telemetry.analysis.pipeline import SessionAnalysis, analyse_session, reference_candidates
from gt7telemetry.app.charts import lap_label
from gt7telemetry.app.views import corners, lap, stints
from gt7telemetry.app.views import map as map_view
from gt7telemetry.config import load_tyre_config
from gt7telemetry.replay.reader import list_sessions

PAGES: dict[str, Callable[[SessionAnalysis, int, list[int]], None]] = {
    "Lap": lap.render,
    "Corners": corners.render,
    "Map": map_view.render,
    "Stints": stints.render,
}


def session_roots() -> list[Path]:
    raw = os.environ.get("GT7_SESSIONS_DIRS", os.pathsep.join(["sessions", "sample_data"]))
    return [Path(p) for p in raw.split(os.pathsep) if p]


@st.cache_data(show_spinner="Analysing session...")
def analyse(session: str, meta_mtime: float, roots: tuple[str, ...]) -> SessionAnalysis:
    return analyse_session(Path(session), [Path(r) for r in roots], load_tyre_config())


def main() -> None:
    st.set_page_config(page_title="GT7 Tyre Telemetry", layout="wide")
    st.title("GT7 Tyre Telemetry")
    roots = session_roots()
    sessions = list_sessions(*roots)
    if not sessions:
        st.info("No sessions found. Record one with `gt7 record --ps5 <ip>`.")
        return
    path = st.sidebar.selectbox("Session", sessions, format_func=lambda p: p.name, key="session")
    a = analyse(str(path), (path / "meta.json").stat().st_mtime, tuple(str(r) for r in roots))
    st.sidebar.caption(
        f"car {a.meta.car_id} · {a.meta.track} · {a.meta.compound or 'compound unknown'}"
        + (" · envelope provisional" if a.envelope.provisional else "")
    )
    candidates = reference_candidates(a)
    if not candidates:
        st.info("No valid laps in this session")
        return
    ref = st.sidebar.selectbox(
        "Reference lap", candidates, format_func=lambda i: lap_label(a, i), key="ref"
    )
    stint_options: list[int | None] = [None, *range(1, len(a.stints) + 1)]
    stint = st.sidebar.selectbox(
        "Stint",
        stint_options,
        format_func=lambda s: "All" if s is None else f"Stint {s}",
        key="stint",
    )
    laps = a.laps[a.laps["valid"] & (a.laps["lap_id"] != ref)]
    if stint is not None:
        laps = laps[laps["stint"] == stint]
    options = [int(i) for i in laps.sort_values("time_s")["lap_id"]]
    cmps = st.sidebar.multiselect(
        "Compare laps",
        options,
        default=options[:1],
        format_func=lambda i: lap_label(a, i),
        key="cmps",
    )
    page = st.sidebar.radio("Page", list(PAGES), key="page")
    PAGES[page](a, ref, cmps)


main()

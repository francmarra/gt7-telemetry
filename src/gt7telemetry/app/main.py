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
from gt7telemetry.replay.reader import is_live, list_sessions

PAGES: dict[str, Callable[[SessionAnalysis, int, list[int]], None]] = {
    "Lap": lap.render,
    "Corners": corners.render,
    "Map": map_view.render,
    "Stints": stints.render,
}


def session_roots() -> list[Path]:
    raw = os.environ.get("GT7_SESSIONS_DIRS", os.pathsep.join(["sessions", "sample_data"]))
    return [Path(p) for p in raw.split(os.pathsep) if p]


# a live session gets a new key every chunk: bound the cache or RAM grows with every rerun
@st.cache_data(show_spinner="Analysing session...", max_entries=8)
def analyse(
    session: str, meta_mtime: float, sessions_stamp: float, roots: tuple[str, ...]
) -> SessionAnalysis:
    """Cached per session state; sessions_stamp changes when any session under the roots does,
    which can change this session's grip envelope."""
    return analyse_session(Path(session), [Path(r) for r in roots], load_tyre_config())


def session_label(path: Path) -> str:
    return f"🔴 LIVE · {path.name}" if is_live(path) else path.name


@st.fragment(run_every=5)
def follow(meta: Path, seen_mtime: float) -> None:
    """Rerun the whole app when the live session writes a new chunk (fragments cannot touch
    the sidebar, so the page itself cannot be the fragment)."""
    if meta.stat().st_mtime != seen_mtime:
        st.rerun()


def main() -> None:
    st.set_page_config(page_title="GT7 Tyre Telemetry", layout="wide")
    st.title("GT7 Tyre Telemetry")
    roots = session_roots()
    sessions = list_sessions(*roots)
    if not sessions:
        st.info("No sessions found. Record one with `gt7 record --ps5 <ip>`.")
        return
    path = st.sidebar.selectbox("Session", sessions, format_func=session_label, key="session")
    meta_mtime = (path / "meta.json").stat().st_mtime
    if is_live(path):
        follow(path / "meta.json", meta_mtime)
    stamp = max((p / "meta.json").stat().st_mtime for p in sessions)
    try:
        a = analyse(str(path), meta_mtime, stamp, tuple(str(r) for r in roots))
    except Exception as exc:  # a half-written live chunk or a broken session must not crash the app
        st.error(f"Could not analyse this session: {exc}")
        return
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

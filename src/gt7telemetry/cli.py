"""Command line: gt7 record / gt7 live / gt7 replay / gt7 app."""

import argparse
import errno
import json
import re
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable, Iterable, Iterator
from datetime import date
from pathlib import Path

import numpy as np

from gt7telemetry.analysis.export import build_measurements
from gt7telemetry.analysis.grip import Envelope, load_envelope
from gt7telemetry.analysis.shift import ShiftPoints, learn_shift_points
from gt7telemetry.analysis.trackmap import fastest_lap_outline
from gt7telemetry.capture.frame import TelemetryFrame
from gt7telemetry.capture.udp import BIND_PORT, SEND_PORT, Capture
from gt7telemetry.config import TyreConfig, load_tyre_config
from gt7telemetry.live.keyboard_sim import GRIP_G, KeyboardSim
from gt7telemetry.live.server import LiveServer, PortInUseError
from gt7telemetry.live.sources import ReplaySource
from gt7telemetry.live.state import LiveState
from gt7telemetry.recorder.session import read_meta
from gt7telemetry.recorder.writer import FRAMES_FILE, SessionWriter
from gt7telemetry.replay.reader import list_sessions, load_frames, reparse_session

PROGRESS_SECONDS = 10.0
LIVE_CHUNK_SECONDS = 2.0
PUBLISH_INTERVAL_S = 1 / 30
KEYBOARD_TRACK, KEYBOARD_COMPOUND = "keyboard-sim", "RM"
_ADDR_IN_USE = {errno.EADDRINUSE, 10048}  # 10048 = WSAEADDRINUSE on Windows


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")


def _ask_track() -> str:
    while True:
        track = slugify(input("Track? "))
        if track:
            return track


def _ask_compound(cfg: TyreConfig) -> str:
    choices = "/".join(cfg.windows)
    while True:
        compound = input(f"Tyre compound? [{choices}] ").strip().upper()
        if compound in cfg.windows:
            return compound
        print(f"unknown compound {compound!r}; known: {choices}")


def _ask_mult(label: str) -> float:
    while True:
        answer = input(f"{label} multiplier? (e.g. 1) ").strip().replace(",", ".")
        try:
            value = float(answer)
        except ValueError:
            value = -1.0
        if value >= 0:
            return value
        print(f"not a multiplier: {answer!r}")


def _session_inputs(
    args: argparse.Namespace, parser: argparse.ArgumentParser, cfg: TyreConfig
) -> tuple[str, str, float, float]:
    if args.tyres is not None and args.tyres.upper() not in cfg.windows:
        parser.error(f"unknown compound {args.tyres!r}; known: {'/'.join(cfg.windows)}")
    track = slugify(args.track) if args.track else _ask_track()
    compound = args.tyres.upper() if args.tyres else _ask_compound(cfg)
    fuel = args.fuel_mult if args.fuel_mult is not None else _ask_mult("Fuel")
    wear = args.wear_mult if args.wear_mult is not None else _ask_mult("Tyre wear")
    return track, compound, fuel, wear


def _open_capture(args: argparse.Namespace) -> Capture | None:
    """The UDP capture, or None (message printed) when its port is taken."""
    try:
        return Capture(
            args.ps5, send_port=args.send_port, bind_port=args.bind_port, bind_host=args.bind_host
        )
    except OSError as exc:
        if exc.errno not in _ADDR_IN_USE and getattr(exc, "winerror", None) not in _ADDR_IN_USE:
            raise
        print(PortInUseError(args.bind_port), file=sys.stderr)
        return None


def _record(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    track, compound, fuel_mult, wear_mult = _session_inputs(args, parser, load_tyre_config())
    capture = _open_capture(args)
    if capture is None:
        return 1
    writer = SessionWriter(
        Path(args.sessions_dir),
        track=track,
        compound=compound,
        bop=args.bop,
        fuel_mult=fuel_mult,
        wear_mult=wear_mult,
        keep_raw=not args.no_raw,
    )
    timer = threading.Timer(args.duration, capture.close) if args.duration else None
    if timer is not None:
        timer.start()
    print(f"recording from {args.ps5} ({track}, {compound}); Ctrl+C to stop")
    last_report = time.monotonic()
    try:
        for pkt in capture.packets():
            writer.add(pkt)
            if time.monotonic() - last_report >= PROGRESS_SECONDS:
                last_report = time.monotonic()
                s = capture.stats
                print(f"{s.decoded} frames, {s.loss_pct:.1f}% lost")
    except KeyboardInterrupt:
        pass
    finally:
        if timer is not None:
            timer.cancel()
        capture.close()
        path = writer.close(capture.stats)
    print(f"session saved to {path}" if path else "no packets received, nothing saved")
    return 0


def _history_envelope(roots: list[Path], car_id: int, track: str) -> Envelope | None:
    """Envelope from earlier completed sessions of this car and track, None if there are none."""
    matching = [
        p
        for p in list_sessions(*roots)
        if (p / FRAMES_FILE).exists() and (m := read_meta(p)).car_id == car_id and m.track == track
    ]
    # shortcut: loaded synchronously on the first frame; move to a thread if the stall shows
    return load_envelope(roots, car_id, track, None) if matching else None


def _shift_line(sp: ShiftPoints) -> str:
    if not sp.points:
        return f"shift points: {sp.source} - using the game's alert"
    parts = [
        f"{g}->{g + 1} {round(p) if p is not None else 'game alert'}"
        for g, p in sorted(sp.points.items())
    ]
    return f"shift points ({sp.source}): " + " | ".join(parts)


def _written(capture: Capture, writer: SessionWriter) -> Iterator[TelemetryFrame]:
    for pkt in capture.packets():
        writer.add(pkt)
        yield pkt.frame


def _live(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    cfg = load_tyre_config()
    roots = [Path(args.sessions_dir), Path("sample_data")]
    capture: Capture | None = None
    writer: SessionWriter | None = None
    on_input: Callable[[dict[str, bool]], None] | None = None
    frames: Iterable[TelemetryFrame]
    loss: Callable[[], float]
    if args.ps5:
        track, compound, fuel_mult, wear_mult = _session_inputs(args, parser, cfg)
        bop = args.bop
        capture = _open_capture(args)
        if capture is None:
            return 1
        writer = SessionWriter(
            Path(args.sessions_dir),
            track=track,
            compound=compound,
            bop=args.bop,
            fuel_mult=fuel_mult,
            wear_mult=wear_mult,
            keep_raw=not args.no_raw,
            chunk_seconds=LIVE_CHUNK_SECONDS,
        )
        stats = capture.stats
        source, frames, close = "PS5", _written(capture, writer), capture.close
        loss = lambda: stats.loss_pct  # noqa: E731
    elif args.demo:
        meta = read_meta(Path(args.demo))
        track, compound, bop = meta.track, meta.compound or "", meta.bop
        replay = ReplaySource(Path(args.demo))
        source, frames, close, loss = "DEMO", replay, replay.close, lambda: replay.loss_pct
    else:
        track, compound, bop = KEYBOARD_TRACK, KEYBOARD_COMPOUND, None
        sim = KeyboardSim(start_time=time.time())
        source, frames, close, loss = "KEYBOARD", sim, sim.close, lambda: sim.loss_pct
        on_input = sim.set_keys

    def envelope_for(car_id: int) -> Envelope | None:
        if source == "KEYBOARD":
            return Envelope(radii_g=np.full(36, GRIP_G), sessions=0)
        return _history_envelope(roots, car_id, track)

    def shift_points_for(car_id: int) -> ShiftPoints:
        if source == "KEYBOARD":
            sp = ShiftPoints({}, None, "keyboard simulator")
        else:
            sp = learn_shift_points(roots, car_id, bop)
        print(_shift_line(sp))
        return sp

    state = LiveState(cfg, compound or None, source, envelope_for, shift_points_for)
    server = LiveServer(args.port, on_input=on_input)
    try:
        server.start()
    except PortInUseError as exc:
        print(exc, file=sys.stderr)
        close()
        return 1
    url = server.url + ("?layout=296" if args.layout == "296" else "")
    if not args.no_browser:
        webbrowser.open(url)
    print(f"live dashboard at {url} ({source}); Ctrl+C to stop")
    timer = threading.Timer(args.duration, close) if args.duration else None
    if timer is not None:
        timer.start()
    last_publish = 0.0
    try:
        for frame in frames:
            state.update(frame)
            now = time.monotonic()
            if now - last_publish >= PUBLISH_INTERVAL_S:
                server.publish(state.snapshot(loss()))
                last_publish = now
    except KeyboardInterrupt:
        pass
    finally:
        if timer is not None:
            timer.cancel()
        server.stop()
        close()
        path = writer.close(capture.stats) if writer is not None and capture is not None else None
    if writer is not None:
        print(f"session saved to {path}" if path else "no packets received, nothing saved")
    return 0


def _replay(args: argparse.Namespace) -> int:
    session = Path(args.session)
    if args.reparse:
        print(f"re-parsed {reparse_session(session)} frames")
    m = read_meta(session)
    print(
        f"car {m.car_id} | {m.track} | {m.compound} | {m.frames} frames | "
        f"{m.laps} laps | {m.loss_pct:.1f}% lost{' | INCOMPLETE' if m.incomplete else ''}"
    )
    return 0


def _app() -> int:
    script = Path(__file__).resolve().parent / "app" / "main.py"
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(script)])


def _has_entries(path: Path) -> bool:
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("entries"))
    except (OSError, ValueError, AttributeError):
        return False


def _export_measurements(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if not out.parent.is_dir():
        print(f"folder not found: {out.parent}", file=sys.stderr)
        return 1
    sessions = Path(args.sessions_dir)
    if not sessions.is_dir():
        print(f"sessions folder not found: {sessions}", file=sys.stderr)
        return 1
    data, skipped = build_measurements([sessions], date.today())
    for path, reason in skipped:
        print(f"skipped {path.name}: {reason}", file=sys.stderr)
    if not data["entries"] and _has_entries(out) and not args.force:
        print(
            f"no entries: {out} already has measurements; use --force to empty it", file=sys.stderr
        )
        return 1
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    used = sum(e["sessions"] for e in data["entries"])
    print(f"{len(data['entries'])} entries from {used} sessions")
    return 0


def _export_map(args: argparse.Namespace) -> int:
    out = Path(args.out)
    if not out.parent.is_dir():
        print(f"folder not found: {out.parent}", file=sys.stderr)
        return 1
    sessions = [
        (m.car_id, load_frames(p))
        for p in list_sessions(Path(args.sessions_dir))
        if (p / FRAMES_FILE).exists() and (m := read_meta(p)).track == args.track
    ]
    outline = fastest_lap_outline(sessions)
    if outline is None:
        print(f"no valid lap recorded at {args.track}", file=sys.stderr)
        return 1
    data = {"schema": 1, "track": args.track_id, "source": "gt7-telemetry", **outline}
    out.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(
        f"{args.track}: {len(outline['points'])} points, lap {outline['lap_s']} s, "
        f"{outline['laps']} laps ({len(sessions)} sessions)"
    )
    if outline["other_laps"]:
        print(
            f"warning: {outline['other_laps']} laps of another length left out: "
            f"a session labeled {args.track} may be another track",
            file=sys.stderr,
        )
    return 0


def _add_session_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--track", help="track name (asked if omitted)")
    p.add_argument("--tyres", help="tyre compound, e.g. RM (asked if omitted)")
    p.add_argument("--bop", type=str.upper, choices=["H", "M", "L"], help="BoP version (H/M/L)")
    p.add_argument("--fuel-mult", type=float, help="race fuel multiplier (asked if omitted)")
    p.add_argument("--wear-mult", type=float, help="race tyre wear multiplier (asked if omitted)")
    p.add_argument("--sessions-dir", default="sessions")
    p.add_argument("--no-raw", action="store_true", help="do not keep raw.bin")
    p.add_argument("--duration", type=float, help="stop after this many seconds")
    p.add_argument("--send-port", type=int, default=SEND_PORT, help=argparse.SUPPRESS)
    p.add_argument("--bind-port", type=int, default=BIND_PORT, help=argparse.SUPPRESS)
    p.add_argument("--bind-host", default="0.0.0.0", help=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gt7", description="GT7 tyre-focused telemetry")
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record", help="record a session from the PS5")
    rec.add_argument("--ps5", required=True, help="PS5 IP address")
    _add_session_args(rec)

    live = sub.add_parser("live", help="live dashboard in the browser")
    src = live.add_mutually_exclusive_group(required=True)
    src.add_argument("--ps5", help="PS5 IP address (also records the session)")
    src.add_argument("--demo", metavar="SESSION", help="replay a recorded session as if live")
    src.add_argument("--keyboard", action="store_true", help="drive a toy car with W/A/S/D")
    _add_session_args(live)
    live.add_argument("--port", type=int, default=8765, help="dashboard port")
    live.add_argument("--no-browser", action="store_true", help="do not open the browser")
    live.add_argument(
        "--layout",
        choices=["default", "296"],
        default="default",
        help="dashboard layout (296: Ferrari 296 GT3 style race display)",
    )

    rep = sub.add_parser("replay", help="summarise (and optionally re-parse) a session")
    rep.add_argument("session")
    rep.add_argument("--reparse", action="store_true", help="rebuild frames from raw.bin")

    sub.add_parser("app", help="open the analysis app (Streamlit)")

    exp = sub.add_parser("export-measurements", help="measured fuel and grip -> measured.json")
    exp.add_argument("--sessions-dir", default="sessions")
    exp.add_argument(
        "--out", required=True, help="output file, e.g. ../bop-radar/data/measured.json"
    )
    exp.add_argument(
        "--force", action="store_true", help="write even if it empties a file with entries"
    )
    mp = sub.add_parser("export-map", help="track outline of the fastest lap -> bop-radar map JSON")
    mp.add_argument("--sessions-dir", default="sessions")
    mp.add_argument("--track", required=True, help="track name as recorded, e.g. spa")
    mp.add_argument(
        "--track-id", required=True, help="bop-radar track id, e.g. circuit-de-spa-francorchamps"
    )
    mp.add_argument(
        "--out", required=True, help="output file, e.g. ../bop-radar/site/data/maps/<id>.json"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "record":
        return _record(args, parser)
    if args.command == "live":
        return _live(args, parser)
    if args.command == "app":
        return _app()
    if args.command == "export-measurements":
        return _export_measurements(args)
    if args.command == "export-map":
        return _export_map(args)
    return _replay(args)

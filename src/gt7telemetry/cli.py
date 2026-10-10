"""Command line: gt7 record / gt7 replay / gt7 app."""

import argparse
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from gt7telemetry.capture.udp import BIND_PORT, SEND_PORT, Capture
from gt7telemetry.config import TyreConfig, load_tyre_config
from gt7telemetry.recorder.session import read_meta
from gt7telemetry.recorder.writer import SessionWriter
from gt7telemetry.replay.reader import reparse_session

PROGRESS_SECONDS = 10.0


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


def _record(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    cfg = load_tyre_config()
    if args.tyres is not None and args.tyres.upper() not in cfg.windows:
        parser.error(f"unknown compound {args.tyres!r}; known: {'/'.join(cfg.windows)}")
    track = slugify(args.track) if args.track else _ask_track()
    compound = args.tyres.upper() if args.tyres else _ask_compound(cfg)

    writer = SessionWriter(
        Path(args.sessions_dir), track=track, compound=compound, keep_raw=not args.no_raw
    )
    capture = Capture(
        args.ps5, send_port=args.send_port, bind_port=args.bind_port, bind_host=args.bind_host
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gt7", description="GT7 tyre-focused telemetry")
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record", help="record a session from the PS5")
    rec.add_argument("--ps5", required=True, help="PS5 IP address")
    rec.add_argument("--track", help="track name (asked if omitted)")
    rec.add_argument("--tyres", help="tyre compound, e.g. RM (asked if omitted)")
    rec.add_argument("--sessions-dir", default="sessions")
    rec.add_argument("--no-raw", action="store_true", help="do not keep raw.bin")
    rec.add_argument("--duration", type=float, help="stop after this many seconds")
    rec.add_argument("--send-port", type=int, default=SEND_PORT, help=argparse.SUPPRESS)
    rec.add_argument("--bind-port", type=int, default=BIND_PORT, help=argparse.SUPPRESS)
    rec.add_argument("--bind-host", default="0.0.0.0", help=argparse.SUPPRESS)

    rep = sub.add_parser("replay", help="summarise (and optionally re-parse) a session")
    rep.add_argument("session")
    rep.add_argument("--reparse", action="store_true", help="rebuild frames from raw.bin")

    sub.add_parser("app", help="open the analysis app (Streamlit)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "record":
        return _record(args, parser)
    if args.command == "app":
        return _app()
    return _replay(args)

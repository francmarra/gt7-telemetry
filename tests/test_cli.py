import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

from gt7telemetry.cli import _ask_mult, build_parser, main, slugify
from gt7telemetry.live.server import PortInUseError
from gt7telemetry.recorder.session import read_meta
from tests.helpers.fake_ps5 import FakePS5, free_port
from tests.helpers.packets import build_encrypted_packet
from tests.helpers.synth import accel_run, session, write_session


def _record(tmp_path: Path, *extra: str) -> int:
    ps5_port, my_port = free_port(), free_port()
    pkts = [build_encrypted_packet(packet_id=i, iv1=i, lap=1, car_id=3345) for i in range(120)]
    with FakePS5(ps5_port, pkts):
        return main([
            "record", "--ps5", "127.0.0.1", "--duration", "1",
            "--sessions-dir", str(tmp_path), "--send-port", str(ps5_port),
            "--bind-port", str(my_port), "--bind-host", "127.0.0.1",
            "--fuel-mult", "1", "--wear-mult", "1", *extra,
        ])  # fmt: skip


def test_slugify() -> None:
    assert slugify("Spa-Francorchamps") == "spa-francorchamps"
    assert slugify("  Circuit de la Sarthe 24h ") == "circuit-de-la-sarthe-24h"


def test_record_against_fake_ps5(tmp_path: Path) -> None:
    assert _record(tmp_path, "--track", "Spa", "--tyres", "RM") == 0
    (session,) = list(tmp_path.iterdir())
    meta = read_meta(session)
    assert (meta.track, meta.compound, meta.incomplete) == ("spa", "RM", False)
    assert meta.frames == 120 and meta.car_id == 3345


def test_record_prompts_until_valid_compound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers: Iterator[str] = iter(["", "Spa", "XX", "rs"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert _record(tmp_path) == 0
    meta = read_meta(next(tmp_path.iterdir()))
    assert (meta.track, meta.compound) == ("spa", "RS")


def test_record_rejects_unknown_compound_flag(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["record", "--ps5", "1.2.3.4", "--track", "spa", "--tyres", "XX"])


def test_replay_prints_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _record(tmp_path, "--track", "Spa", "--tyres", "RM")
    capsys.readouterr()
    session = next(tmp_path.iterdir())
    assert main(["replay", str(session)]) == 0
    out = capsys.readouterr().out
    assert "car 3345" in out and "spa" in out and "RM" in out and "120 frames" in out


def test_replay_reparse(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _record(tmp_path, "--track", "Spa", "--tyres", "RM")
    session = next(tmp_path.iterdir())
    assert main(["replay", str(session), "--reparse"]) == 0
    assert "re-parsed 120 frames" in capsys.readouterr().out


def test_app_launches_streamlit(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr("subprocess.call", lambda cmd: calls.append(cmd) or 0)
    assert main(["app"]) == 0
    (cmd,) = calls
    assert cmd[1:4] == ["-m", "streamlit", "run"]
    assert Path(cmd[4]).name == "main.py" and Path(cmd[4]).exists()


class FakeServer:
    instances: list["FakeServer"] = []
    fail = False

    def __init__(self, port: int = 8765, host: str = "127.0.0.1", on_input: object = None) -> None:
        self.port, self.on_input = port, on_input
        self.url = f"http://{host}:{port}/"
        self.published: list[dict[str, object]] = []
        self.stopped = False
        FakeServer.instances.append(self)

    def start(self) -> None:
        if FakeServer.fail:
            raise PortInUseError(self.port)

    def publish(self, snapshot: dict[str, object]) -> None:
        self.published.append(snapshot)

    def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def fake_server(monkeypatch: pytest.MonkeyPatch) -> type[FakeServer]:
    FakeServer.instances, FakeServer.fail = [], False
    monkeypatch.setattr("gt7telemetry.cli.LiveServer", FakeServer)
    return FakeServer


def test_live_parser_sources_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit):
        main(["live", "--ps5", "1.2.3.4", "--keyboard"])
    with pytest.raises(SystemExit):
        main(["live"])


def test_live_ps5_records_and_publishes(tmp_path: Path, fake_server: type[FakeServer]) -> None:
    ps5_port, my_port = free_port(), free_port()
    pkts = [build_encrypted_packet(packet_id=i, iv1=i, lap=1, car_id=3345) for i in range(120)]
    with FakePS5(ps5_port, pkts):
        code = main([
            "live", "--ps5", "127.0.0.1", "--duration", "1", "--no-browser",
            "--track", "spa", "--tyres", "RM", "--sessions-dir", str(tmp_path), "--bop", "H",
            "--fuel-mult", "1", "--wear-mult", "1",
            "--send-port", str(ps5_port), "--bind-port", str(my_port), "--bind-host", "127.0.0.1",
        ])  # fmt: skip
    assert code == 0
    (session,) = list(tmp_path.iterdir())
    assert (session / "frames.parquet").exists() and read_meta(session).frames == 120
    assert read_meta(session).bop == "H"
    (srv,) = fake_server.instances
    assert srv.published and srv.published[-1]["source"] == "PS5" and srv.stopped


def test_live_demo_does_not_record(tmp_path: Path, fake_server: type[FakeServer]) -> None:
    demo = write_session(tmp_path / "src", session(1))
    out = tmp_path / "out"
    assert main(["live", "--demo", str(demo), "--duration", "0.5", "--no-browser",
                 "--sessions-dir", str(out)]) == 0  # fmt: skip
    (srv,) = fake_server.instances
    assert srv.published and srv.published[-1]["source"] == "DEMO"
    assert not out.exists() or not any(out.iterdir())


def test_live_keyboard_does_not_record(tmp_path: Path, fake_server: type[FakeServer]) -> None:
    out = tmp_path / "out"
    assert main(["live", "--keyboard", "--duration", "0.5", "--no-browser",
                 "--sessions-dir", str(out)]) == 0  # fmt: skip
    (srv,) = fake_server.instances
    assert srv.published and srv.published[-1]["source"] == "KEYBOARD"
    assert srv.on_input is not None
    assert not out.exists()


def test_record_port_in_use(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        code = main(["record", "--ps5", "127.0.0.1", "--track", "spa", "--tyres", "RM",
                     "--fuel-mult", "1", "--wear-mult", "1",
                     "--sessions-dir", str(tmp_path), "--bind-port", str(port),
                     "--bind-host", "127.0.0.1"])  # fmt: skip
    err = capsys.readouterr().err
    assert code == 1 and f"port {port} is in use" in err and "Traceback" not in err


def test_live_port_in_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fake_server: type[FakeServer]
) -> None:
    fake_server.fail = True
    assert main(["live", "--keyboard", "--no-browser", "--port", "8765"]) == 1
    assert "port 8765 is in use" in capsys.readouterr().err


def test_record_bop_flag(tmp_path: Path) -> None:
    assert _record(tmp_path, "--track", "spa", "--tyres", "RM", "--bop", "m") == 0
    assert read_meta(next(tmp_path.iterdir())).bop == "M"


def test_bop_flag_rejects_other_values(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["record", "--ps5", "1.2.3.4", "--track", "spa", "--tyres", "RM", "--bop", "X"])


def test_live_prints_shift_points(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fake_server: type[FakeServer]
) -> None:
    from dataclasses import replace as dc_replace

    from gt7telemetry.recorder.session import write_meta
    from tests.test_shift import RATIOS, peaky

    demo = write_session(tmp_path, accel_run(peaky, RATIOS, 8000.0))
    write_meta(demo, dc_replace(read_meta(demo), bop="M"))
    assert main(["live", "--demo", str(demo), "--duration", "1", "--no-browser",
                 "--sessions-dir", str(tmp_path)]) == 0  # fmt: skip
    out = capsys.readouterr().out
    assert "shift points (car 3345, BoP M, 1 sessions):" in out and "1->2 " in out


def test_live_without_history_prints_no_shift_data(
    capsys: pytest.CaptureFixture[str], fake_server: type[FakeServer]
) -> None:
    assert main(["live", "--keyboard", "--duration", "0.3", "--no-browser"]) == 0
    assert "using the game's alert" in capsys.readouterr().out


def test_live_layout_296_url(
    capsys: pytest.CaptureFixture[str], fake_server: type[FakeServer]
) -> None:
    assert main(["live", "--keyboard", "--layout", "296", "--duration", "0.2", "--no-browser"]) == 0
    assert "live dashboard at http://127.0.0.1:8765/?layout=296" in capsys.readouterr().out


def test_record_parser_accepts_multipliers() -> None:
    args = build_parser().parse_args(
        ["record", "--ps5", "1.2.3.4", "--fuel-mult", "1", "--wear-mult", "2"]
    )
    assert (args.fuel_mult, args.wear_mult) == (1.0, 2.0)


def test_ask_mult_retries_until_a_number(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: Iterator[str] = iter(["x", "-1", "1"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert _ask_mult("Fuel") == 1.0


def test_recorded_meta_has_multipliers(tmp_path: Path) -> None:
    assert _record(tmp_path, "--track", "Spa", "--tyres", "RM") == 0
    meta = read_meta(next(tmp_path.iterdir()))
    assert (meta.fuel_mult, meta.wear_mult) == (1.0, 1.0)

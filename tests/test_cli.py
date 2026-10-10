from collections.abc import Iterator
from pathlib import Path

import pytest

from gt7telemetry.cli import main, slugify
from gt7telemetry.recorder.session import read_meta
from tests.helpers.fake_ps5 import FakePS5, free_port
from tests.helpers.packets import build_encrypted_packet


def _record(tmp_path: Path, *extra: str) -> int:
    ps5_port, my_port = free_port(), free_port()
    pkts = [build_encrypted_packet(packet_id=i, iv1=i, lap=1, car_id=3345) for i in range(120)]
    with FakePS5(ps5_port, pkts):
        return main([
            "record", "--ps5", "127.0.0.1", "--duration", "1",
            "--sessions-dir", str(tmp_path), "--send-port", str(ps5_port),
            "--bind-port", str(my_port), "--bind-host", "127.0.0.1", *extra,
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

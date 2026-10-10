from pathlib import Path

import pytest

from gt7telemetry.config import TempWindow, load_tyre_config

OVERRIDE = """
[slip]
lockup = -0.2
wheelspin = 0.1

[windows]
RM = [70, 90]
"""


def test_packaged_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = load_tyre_config()
    assert cfg.windows["RM"] == TempWindow(65, 95)
    assert {"CH", "CM", "CS", "SH", "SM", "SS", "RH", "RM", "RS", "IM", "W"} <= set(cfg.windows)
    assert (cfg.lockup_slip, cfg.wheelspin_slip) == (-0.15, 0.15)


def test_explicit_path_overrides(tmp_path: Path) -> None:
    path = tmp_path / "custom.toml"
    path.write_text(OVERRIDE)
    cfg = load_tyre_config(path)
    assert cfg.windows == {"RM": TempWindow(70, 90)}
    assert (cfg.lockup_slip, cfg.wheelspin_slip) == (-0.2, 0.1)


def test_local_tyres_toml_is_picked_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "tyres.toml").write_text(OVERRIDE)
    monkeypatch.chdir(tmp_path)
    assert load_tyre_config().windows["RM"] == TempWindow(70, 90)

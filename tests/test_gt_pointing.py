import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from groundstation.hardware.mocks import MockRotor, MockSDR


def test_gt_uses_offset_for_commands_and_sky_coordinates_for_results(config, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "gt_cli", Path(__file__).parents[1] / "scripts" / "measure_gt.py"
    )
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    config.mock = False
    config.sdr.driver = "hydrasdr"
    config.rotor.elevation_offset_deg = 25.64
    config.gt.cold_offset_deg = 90
    config.gt.settle_seconds = 0
    rotor = MockRotor(config.rotor)
    rotor.set_position = Mock(wraps=rotor.set_position)
    receiver = MockSDR(config.sdr)
    receiver.mean_power = Mock(side_effect=[2, 1])
    flux = SimpleNamespace(flux_sfu=100, metadata=lambda _: {"test_fixture": True})
    monkeypatch.setattr(cli, "load_config", lambda _: config)
    monkeypatch.setattr(cli, "RotorController", lambda _: rotor)
    monkeypatch.setattr(cli, "SDRReceiver", lambda _: receiver)
    monkeypatch.setattr(cli, "WesisClient", lambda *_: SimpleNamespace(get_flux=lambda *_: flux))
    monkeypatch.setattr(cli, "sun_position", lambda *_: (240, 80))
    monkeypatch.setattr(cli.signal, "signal", lambda *_: None)
    monkeypatch.setattr("sys.argv", ["measure_gt.py", "--repeats", "1", "--seconds", "0.01"])
    cli.main()
    assert [call.args[1] for call in rotor.set_position.call_args_list] == pytest.approx(
        [54.36, 54.36]
    )
    result = json.loads(next((config.storage.root / "gt").glob("*_gt.json")).read_text())
    measurement = result["measurements"][0]
    assert measurement["sun_position"][1] == pytest.approx(80)
    assert measurement["cold_position"][1] == pytest.approx(80)
    assert measurement["sdr"]["driver"] == "hydrasdr"
    assert measurement["antenna_elevation_offset_deg"] == 25.64
    assert rotor.stopped

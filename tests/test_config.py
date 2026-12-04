import pytest

from groundstation.config import Config, load_config


def test_example_loads_and_live_requires_local_config(monkeypatch, tmp_path):
    monkeypatch.delenv("GROUNDSTATION_MOCK", raising=False)
    assert load_config("config/station.example.yaml").rotor.host == "10.42.0.2"
    with pytest.raises(ValueError):
        load_config(tmp_path / "missing.yaml")


def test_mock_is_offline_and_uses_separate_root(monkeypatch, tmp_path):
    monkeypatch.setenv("GROUNDSTATION_MOCK", "1")
    config = load_config(tmp_path / "missing.yaml")
    assert config.mock and config.storage.root.name == "mock"


@pytest.mark.parametrize(
    "settings",
    [
        {"storage": {"work": "../outside"}},
        {"storage": {"gallery": "work/gallery"}},
        {"rotor": {"park_elevation_deg": 0}},
        {"station": {"latitude_deg": float("nan")}},
        {"sdr": {"driver": "unknown"}},
        {"sdr": {"sample_rate_hz": 0}},
        {"tracking_limits": {"stop_elevation_deg": 50}},
        {"rotor": {"clearance_azimuth_min_deg": 220}},
        {"rotor": {"elevation_min_deg": 0, "park_azimuth_deg": 200, "park_elevation_deg": 9}},
    ],
)
def test_invalid_configuration(settings):
    with pytest.raises(ValueError):
        Config(**settings)


def test_hydra_and_offset_defaults_and_legacy_config(tmp_path, monkeypatch):
    monkeypatch.delenv("GROUNDSTATION_MOCK", raising=False)
    path = tmp_path / "station.yaml"
    path.write_text('rotor:\n  host: "10.42.0.2"\nsdr:\n  driver: hydrasdr\n  biastee: true\n')
    config = load_config(path)
    assert config.sdr.driver == "hydrasdr" and config.sdr.biastee
    assert config.rotor.elevation_offset_deg == 0
    assert config.rotor.elevation_min_deg == 50

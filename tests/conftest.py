from datetime import timedelta
from pathlib import Path

import pytest

from groundstation.config import Config
from groundstation.orbit.passes import Pass, utcnow


@pytest.fixture
def config(tmp_path):
    return Config(
        mock=True,
        storage={"root": tmp_path / "data", "safety_margin_bytes": 0},
        # Legacy behavior tests use a calibrated rotor. Offset behavior has dedicated tests.
        rotor={"update_interval_sec": 0.1, "elevation_offset_deg": 0},
        passes={"preposition_seconds": 0},
    )


@pytest.fixture
def tle_text():
    return (Path(__file__).parent / "fixtures" / "metop.tle").read_text()


@pytest.fixture
def quick_pass():
    start = utcnow() + timedelta(seconds=0.1)
    end = start + timedelta(seconds=0.25)
    return Pass("METOP-C", start, end, start + (end - start) / 2, 80, ((start, end),), mock=True)

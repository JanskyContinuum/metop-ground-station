import os
import time
from datetime import timedelta

import httpx
import pytest

from groundstation.orbit.tle import TLEManager, parse_tle


def test_valid_cache_freshness_and_rate_limit(config, tle_text):
    calls = []
    manager = TLEManager(config.tle, config.storage.root, lambda url: calls.append(url) or tle_text)
    assert len(manager.load()) == 2
    assert manager.age_hours() < 0.1
    manager.load()
    manager.load(force=True)
    assert len(calls) == 1
    assert "FORMAT=TLE" in calls[0]


def test_stale_cache_survives_offline_and_invalid_download(config, tle_text):
    manager = TLEManager(config.tle, config.storage.root, lambda _: tle_text)
    manager.load()
    original = manager.path.read_bytes()
    os.utime(manager.path, (time.time() - 100000,) * 2)
    for fail in (
        lambda _: "<html>upstream error</html>",
        lambda _: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    ):
        manager.fetch = fail
        manager.last_attempt = -float("inf")
        assert len(manager.load()) == 2
        assert manager.warning
        assert manager.path.read_bytes() == original


def test_missing_offline_cache_is_recoverable(config):
    manager = TLEManager(
        config.tle,
        config.storage.root,
        lambda _: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    )
    assert manager.load() == {}
    assert "no passes" in manager.warning


def test_bad_checksum_rejected(tle_text):
    with pytest.raises(ValueError):
        parse_tle(tle_text.replace("1 ", "1X", 1))


def test_corrupt_fresh_cache_refreshed(config, tle_text):
    manager = TLEManager(config.tle, config.storage.root, lambda _: tle_text)
    manager.load()
    manager.path.write_text("corrupt")
    manager.last_attempt = -float("inf")
    assert len(manager.load()) == 2
    assert len(parse_tle(manager.path.read_text())) == 2


def test_offline_tle_uses_epoch_age_even_when_file_is_fresh(config, tle_text):
    manager = TLEManager(config.tle, config.storage.root, lambda _: pytest.fail("Internet used"))
    manager.path.parent.mkdir(parents=True)
    manager.path.write_text(tle_text)
    records = manager.load(offline=True)
    latest = max(record.epoch for record in records.values())
    usable, rejected = manager.usable_records(latest + timedelta(hours=1))
    assert len(usable) == 2 and not rejected
    usable, rejected = manager.usable_records(latest + timedelta(hours=25))
    assert not usable and len(rejected) == 2
    assert manager.age_hours() < 1  # Copying the file today cannot rejuvenate its elements.
    usable, rejected = manager.usable_records(latest - timedelta(days=2))
    assert not usable and all("future" in reason for reason in rejected)
    assert all(row["age_hours"] is None for row in manager.status())


def test_configured_offline_mode_never_fetches(config, tle_text):
    config.tle.offline = True
    manager = TLEManager(config.tle, config.storage.root, lambda _: pytest.fail("Internet used"))
    assert manager.load(force=True) == {}
    manager.path.parent.mkdir(parents=True)
    manager.path.write_text(tle_text)
    assert len(manager.load(force=True)) == 2
    assert "offline" in manager.source


def test_import_persists_bom_crlf_and_preserves_automatic_download(config, tle_text):
    calls = []
    manager = TLEManager(config.tle, config.storage.root, lambda url: calls.append(url) or tle_text)
    assert manager.import_text("\ufeff" + tle_text.replace("\n", "\r\n"), ["METOP-C"]) == 2
    assert not calls and not config.tle.offline
    restarted = TLEManager(config.tle, config.storage.root)
    assert len(restarted.load(offline=True)) == 2
    manager.load(force=True)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "invalid", ["", "broken", "x" * (256 * 1024 + 1)], ids=["empty", "broken", "oversized"]
)
def test_import_invalid_preserves_cache(config, tle_text, invalid):
    manager = TLEManager(config.tle, config.storage.root)
    manager.import_text(tle_text, ["METOP-C"])
    original = manager.path.read_bytes()
    with pytest.raises(ValueError):
        manager.import_text(invalid, ["METOP-C"])
    assert manager.path.read_bytes() == original
    assert len(manager.records) == 2


def test_import_unrelated_and_write_failure_preserve_cache(config, tle_text, monkeypatch):
    from pathlib import Path

    manager = TLEManager(config.tle, config.storage.root)
    manager.import_text(tle_text, ["METOP-C"])
    original = manager.path.read_bytes()
    with pytest.raises(ValueError, match="configured satellite"):
        manager.import_text(tle_text, ["UNKNOWN"])

    def fail(*args):
        raise OSError("disk failure")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="disk failure"):
        manager.import_text(tle_text, ["METOP-C"])
    assert manager.path.read_bytes() == original
    assert len(manager.records) == 2
    assert not manager.path.with_suffix(".tmp").exists()

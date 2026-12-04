import importlib.util
import io
import subprocess
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from groundstation.config import Clock
from groundstation.orbit.passes import utcnow
from groundstation.services.clock import TIME_HELPER_COMMAND, StationClock, browser_timestamp
from groundstation.web.app import create_app


class FakeTime:
    def __init__(self):
        self.wall = utcnow().timestamp()
        self.mono = 100.0
        self.ntp = False
        self.calls = []

    def run(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if args == TIME_HELPER_COMMAND:
            self.wall = float(kwargs["input"])
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0, stdout="yes\n" if self.ntp else "no\n")

    def clock(self):
        return StationClock(
            Clock(), wall=lambda: self.wall, monotonic=lambda: self.mono, run=self.run
        )

    def advance(self, seconds):
        self.wall += seconds
        self.mono += seconds


def test_ntp_browser_holdover_expiry_and_clock_steps():
    timer = FakeTime()
    clock = timer.clock()
    with pytest.raises(ValueError, match="blocked"):
        clock.require_trusted()
    timer.ntp = True
    clock.refresh()
    assert clock.snapshot()["source"] == "NTP" and clock.snapshot()["trusted"]
    timer.ntp = False
    timer.advance(31)
    clock.refresh()
    assert "holdover" in clock.snapshot()["reason"]
    timer.advance(12 * 3600)
    assert not clock.snapshot()["trusted"]
    token = clock.challenge()
    seconds = clock.validate_request(timer.wall * 1000, token)
    clock.set_from_browser(seconds)
    assert clock.snapshot()["trusted"] and clock.snapshot()["source"] == "Browser"
    assert timer.calls[-1][0] == TIME_HELPER_COMMAND
    assert "shell" not in timer.calls[-1][1]
    timer.wall -= 60
    assert not clock.snapshot()["trusted"]
    assert "jumped" in clock.snapshot()["reason"]
    assert not timer.clock().snapshot()["trusted"]  # Restart cannot inherit browser trust.


@pytest.mark.parametrize("value", ["nan", "inf", "-1", True, "1; reboot", "999999999999999", None])
def test_browser_time_rejects_malformed_or_extreme_values(value):
    with pytest.raises(ValueError):
        browser_timestamp(value)


def test_browser_challenges_expire_and_cannot_be_replayed():
    timer = FakeTime()
    clock = timer.clock()
    token = clock.challenge()
    clock.validate_request(timer.wall * 1000, token)
    with pytest.raises(ValueError, match="expired"):
        clock.validate_request(timer.wall * 1000, token)
    token = clock.challenge()
    timer.advance(6)
    with pytest.raises(ValueError, match="expired"):
        clock.validate_request(timer.wall * 1000, token)
    assert not timer.calls


@pytest.mark.parametrize("failure", ["denied", "timeout", "wrong readback"])
def test_helper_failures_never_grant_trust(failure):
    timer = FakeTime()
    clock = timer.clock()

    def fail(*args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("helper", 5)
        return SimpleNamespace(returncode=1 if failure == "denied" else 0)

    clock.run = fail
    with pytest.raises(RuntimeError):
        clock.set_from_browser(timer.wall + 300)
    assert not clock.snapshot()["trusted"]


def test_mock_never_changes_host_time():
    clock = StationClock(Clock(), mock=True, run=Mock(side_effect=AssertionError("OS command")))
    clock.refresh()
    assert clock.snapshot()["trusted"]
    with pytest.raises(ValueError, match="Mock"):
        clock.challenge()


def test_helper_only_accepts_bounded_numeric_stdin(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "clock_helper", Path(__file__).parents[1] / "scripts" / "metop-set-time.py"
    )
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    for raw in ["nan", "inf", "-1", "1\n2", "1; id", "9" * 65]:
        with pytest.raises(ValueError):
            helper.parse_timestamp(raw)
    setter = Mock()
    monkeypatch.setattr(helper.time, "CLOCK_REALTIME", 0, raising=False)
    monkeypatch.setattr(helper.time, "clock_settime", setter, raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO("1800000000.125\n"))
    monkeypatch.setattr("sys.argv", ["metop-set-time.py"])
    helper.main()
    setter.assert_called_once_with(0, 1800000000.125)
    monkeypatch.setattr("sys.argv", ["metop-set-time.py", "--anything"])
    with pytest.raises(ValueError, match="arguments"):
        helper.main()
    assert setter.call_count == 1


def test_browser_endpoint_checks_csrf_and_refreshes_offline(config, quick_pass):
    config.mock = False
    app = create_app(config)
    runtime = app.state.runtime
    timer = FakeTime()
    runtime.clock = timer.clock()
    runtime.tle.fetch = Mock(side_effect=AssertionError("No Internet during browser sync"))
    runtime.scheduler.selected[quick_pass.id] = quick_pass
    with TestClient(app) as client:
        token = client.get("/api/time/challenge").json()["challenge"]
        assert (
            client.post(
                "/time/synchronize", data={"unix_ms": timer.wall * 1000, "challenge": token}
            ).status_code
            == 403
        )
        assert not runtime.clock.snapshot()["trusted"]
        data = {"csrf": app.state.csrf, "unix_ms": timer.wall * 1000, "challenge": token}
        response = client.post("/time/synchronize", data=data)
        assert "System time synchronized" in response.text
        assert client.get("/api/time").json()["source"] == "Browser"
        assert not runtime.scheduler.selected
        assert runtime.prediction_error and "TLE" in runtime.prediction_error
        runtime.tle.fetch.assert_not_called()
        assert "expired" in client.post("/time/synchronize", data=data).text


@pytest.mark.parametrize("mode", ["record", "track"])
def test_scheduler_blocks_untrusted_clock_and_rechecks_before_execution(config, quick_pass, mode):
    config.mock = False
    runtime = create_app(config).state.runtime
    timer = FakeTime()
    runtime.clock = timer.clock()
    item = replace(quick_pass, tle_epoch=utcnow().isoformat())
    with pytest.raises(ValueError, match="blocked"):
        runtime.scheduler.schedule(item, mode=mode)
    timer.ntp = True
    runtime.clock.refresh()
    runtime.scheduler.schedule(item, mode=mode)
    runtime.observation.execute = Mock()
    timer.wall += 60
    runtime.scheduler.tick()
    assert runtime.scheduler.state == "BLOCKED"
    runtime.observation.execute.assert_not_called()


def test_cannot_change_clock_during_observation(config, quick_pass):
    config.mock = False
    runtime = create_app(config).state.runtime
    timer = FakeTime()
    runtime.clock = timer.clock()
    runtime.scheduler.active = quick_pass
    token = runtime.clock.challenge()
    with pytest.raises(ValueError, match="active observation"):
        runtime.synchronize_time(timer.wall * 1000, token)
    assert not timer.calls


def test_stale_pinned_tle_is_blocked_even_if_clock_is_good(config, quick_pass):
    config.mock = False
    runtime = create_app(config).state.runtime
    timer = FakeTime()
    timer.ntp = True
    runtime.clock = timer.clock()
    runtime.clock.refresh()
    item = replace(quick_pass, tle_epoch=(utcnow() - timedelta(hours=25)).isoformat())
    with pytest.raises(ValueError, match="TLE epoch"):
        runtime.scheduler.schedule(item, mode="track")


def test_untrusted_time_wakes_active_preposition_wait(config, quick_pass):
    runtime = create_app(config).state.runtime
    timer = FakeTime()
    runtime.clock = timer.clock()
    runtime.scheduler.active = quick_pass
    runtime.monitor_clock()
    assert runtime.scheduler.cancel_event.is_set()
    assert runtime.scheduler.halted
    assert runtime.rotor.stopped


def test_time_status_panel_and_script_are_available_while_untrusted(config):
    config.mock = False
    app = create_app(config)
    client = TestClient(app)
    response = client.get("/hardware")
    assert "Synchronize time with browser" in response.text
    assert "Unverified" in response.text
    status = client.get("/api/time").json()
    assert not status["trusted"] and "utc" in status and "unix_ms" in status
    script = client.get("/static/clock.js")
    assert script.status_code == 200 and "Date.now()" in script.text
    assert "performance.now()" in script.text

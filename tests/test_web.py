from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from groundstation.web.app import create_app


def test_offset_web_change_recalculates_and_rejects_busy_or_invalid(config):
    app = create_app(config)
    runtime = app.state.runtime
    with TestClient(app) as client:
        data = {"csrf": app.state.csrf, "elevation_offset_deg": "25.64"}
        item = runtime.passes[-1]
        runtime.scheduler.schedule(item)
        assert client.post("/antenna/offset", data={"elevation_offset_deg": "1"}).status_code == 403
        assert "windows recalculated" in client.post("/antenna/offset", data=data).text
        assert not runtime.scheduler.selected
        assert runtime.rotor.config.elevation_offset_deg == 25.64
        assert runtime.passes
        data["elevation_offset_deg"] = "-25.64"
        client.post("/antenna/offset", data=data)
        assert config.rotor.elevation_offset_deg == -25.64
        response = client.post("/hardware/position", data={"csrf": app.state.csrf})
        assert "mechanical el 50.00" in response.text and "beam el 24.36" in response.text
        for invalid in ["nan", "inf", "91", "-91", "bad"]:
            data["elevation_offset_deg"] = invalid
            client.post("/antenna/offset", data=data)
            assert config.rotor.elevation_offset_deg == -25.64
        runtime.scheduler.active = item
        data["elevation_offset_deg"] = "0"
        assert "active observation" in client.post("/antenna/offset", data=data).text
        runtime.scheduler.active = None
        with runtime.lock.hold("diagnostic"):
            assert "Hardware busy" in client.post("/antenna/offset", data=data).text


@pytest.mark.parametrize("offset,mechanical", [(0, 60), (25.64, 34.36), (-25.64, 85.64)])
def test_signed_offset_preserves_mechanical_parking(config, offset, mechanical):
    from groundstation.hardware.mocks import MockRotor

    config.rotor.elevation_min_deg = 0
    config.rotor.elevation_offset_deg = offset
    rotor = MockRotor(config.rotor)
    assert rotor.set_sky_position(240, 60)[1] == pytest.approx(mechanical)
    assert rotor.get_sky_position()[1] == pytest.approx(60)
    assert rotor.park()[1] == 50


def test_pages_scheduling_cancellation_and_restart(config):
    app = create_app(config)
    with TestClient(app) as client:
        for path in ["/", "/passes", "/hardware", "/gallery"]:
            response = client.get(path)
            assert response.status_code == 200
            assert "MOCK MODE" in response.text
        item = app.state.runtime.passes[-1]
        data = {"csrf": app.state.csrf}
        assert client.post(f"/passes/{item.id}/schedule", data=data).status_code == 200
        assert client.get("/api/status").json()["selected"] == [item.id]
        assert "conflicts" in client.post(f"/passes/{item.id}/schedule", data=data).text
        client.post(f"/passes/{item.id}/cancel", data=data)
        assert client.get("/api/status").json()["selected"] == []
        client.post(f"/passes/{item.id}/schedule", data=data)
        assert client.post("/hardware/park").status_code == 403
        for action in ["rotor", "position", "jog", "park", "sdr", "satdump", "tle"]:
            assert client.post(f"/hardware/{action}", data=data).status_code == 200
    with TestClient(create_app(config)) as restarted:
        assert restarted.get("/api/status").json()["selected"] == []


def test_web_mock_reception_and_filesystem_gallery(config, quick_pass):
    app = create_app(config)
    with TestClient(app) as client:
        app.state.runtime.scheduler.schedule(quick_pass)
        app.state.runtime.scheduler.tick(quick_pass.aos - timedelta(seconds=1))
        assert client.get("/api/status").json()["state"] == "COMPLETE"
        response = client.get("/gallery")
        assert "SIMULATED" in response.text
        assert not list(config.work_dir.glob("obs-*"))
    with TestClient(create_app(config)) as restarted:
        assert "SIMULATED" in restarted.get("/gallery").text


def test_hardware_unavailable_returns_useful_page(config):
    config.mock = False
    app = create_app(config)
    # Avoid internet; startup must still work without TLE or hardware.
    import httpx

    app.state.runtime.tle.fetch = lambda _: (_ for _ in ()).throw(httpx.ConnectError("offline"))
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        response = client.post("/hardware/rotor", data={"csrf": app.state.csrf})
        assert response.status_code == 200
        assert "rotor.host" in response.text


def test_lifespan_releases_singleton_across_threads(config):
    from concurrent.futures import ThreadPoolExecutor

    from groundstation.services.runtime import Runtime

    runtime = Runtime(config)
    # Separate pools force startup/shutdown onto distinct threads, as ASGI may do.
    with (
        ThreadPoolExecutor(max_workers=1) as startup,
        ThreadPoolExecutor(max_workers=1) as shutdown,
    ):
        startup.submit(runtime.start).result()
        shutdown.submit(runtime.close).result()
    with runtime.instance_lock:
        assert runtime.instance_lock.is_locked


def test_select_tracking_only_and_display_mode(config):
    app = create_app(config)
    with TestClient(app) as client:
        item = app.state.runtime.passes[-1]
        data = {"csrf": app.state.csrf}
        assert "Track only" in client.get("/passes").text
        response = client.post(f"/passes/{item.id}/schedule?mode=track", data=data)
        assert "Tracking only selected (no recording)" in response.text
        assert client.get("/api/status").json()["selected_modes"] == {item.id: "track"}
        assert "Track only" in client.get("/").text
        client.post(f"/passes/{item.id}/cancel", data=data)
        assert not client.get("/api/status").json()["selected_modes"]
        assert client.post(f"/passes/{item.id}/schedule?mode=typo", data=data).status_code == 422


def test_web_tracking_completes_without_receiver_or_gallery_files(config, quick_pass):
    from unittest.mock import Mock

    app = create_app(config)
    with TestClient(app) as client:
        runtime = app.state.runtime
        runtime.observation.receiver_factory = Mock(side_effect=AssertionError("No SDR"))
        runtime.observation.decoder = Mock()
        runtime.passes = [quick_pass]
        client.post(f"/passes/{quick_pass.id}/schedule?mode=track", data={"csrf": app.state.csrf})
        runtime.scheduler.tick(quick_pass.aos - timedelta(seconds=1))
        assert client.get("/api/status").json()["state"] == "COMPLETE"
        runtime.observation.receiver_factory.assert_not_called()
        runtime.observation.decoder.process.assert_not_called()
        assert not list(config.work_dir.iterdir())
        assert not list(config.gallery_dir.iterdir())


def test_receiver_settings_form_and_biastee_are_session_scoped(config):
    original = config.model_copy(deep=True)
    app = create_app(config)
    runtime = app.state.runtime
    runtime.receiver_factory = Mock(side_effect=AssertionError("Settings must not open SDR"))
    with TestClient(app) as client:
        token = {"csrf": app.state.csrf}
        assert "HydraSDR RFOne" in client.get("/hardware").text
        assert client.post("/receiver/settings", data={"driver": "hydrasdr"}).status_code == 403
        response = client.post(
            "/receiver/settings", data={**token, "driver": "hydrasdr", "biastee": "true"}
        )
        assert "HydraSDR RFOne selected" in response.text
        status = client.get("/api/status").json()
        assert status["sdr_driver"] == "hydrasdr" and status["biastee_requested"] is True
        assert "HydraSDR RFOne" in client.get("/").text
        response = client.post("/receiver/settings", data={**token, "driver": "sdrplay"})
        assert "SDRplay RSP1B selected" in response.text
        assert not config.sdr.biastee
        for invalid in [{"driver": "unknown"}, {"driver": "hydrasdr", "biastee": "typo"}]:
            client.post("/receiver/settings", data={**token, **invalid})
            assert config.sdr.driver == "sdrplay" and not config.sdr.biastee
        client.post("/receiver/settings", data={**token, "driver": "hydrasdr", "biastee": "true"})
        runtime.receiver_factory.assert_not_called()
    with TestClient(create_app(original)) as client:
        status = client.get("/api/status").json()
        assert status["sdr_driver"] == "sdrplay" and not status["biastee_requested"]


def test_receiver_settings_cannot_race_observation_or_external_hardware(config, quick_pass):
    from groundstation.hardware.lock import HardwareLock

    app = create_app(config)
    runtime = app.state.runtime
    with TestClient(app) as client:
        data = {"csrf": app.state.csrf, "driver": "hydrasdr", "biastee": "true"}
        runtime.scheduler.active = quick_pass
        assert "active observation" in client.post("/receiver/settings", data=data).text
        runtime.scheduler.active = None
        with HardwareLock(config.storage.root).hold("external G/T"):
            assert "Hardware in use" in client.post("/receiver/settings", data=data).text
        runtime.scheduler.halt()
        assert "Resume" in client.post("/receiver/settings", data=data).text
        assert config.sdr.driver == "sdrplay" and not config.sdr.biastee
        # Turning the requested power off is still permitted while halted.
        data["biastee"] = "false"
        assert "HydraSDR RFOne selected" in client.post("/receiver/settings", data=data).text

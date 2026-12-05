from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from groundstation.orbit.tle import parse_tle
from groundstation.web.app import create_app


def test_import_form_csrf_limits_and_selection_reset(config, tle_text, quick_pass):
    app = create_app(config)
    runtime = app.state.runtime
    client = TestClient(app)
    page = client.get("/passes").text
    assert 'type="file"' in page and 'name="tle_text"' in page
    assert 'http-equiv="refresh"' not in page
    assert client.get("/static/tle-import.js").status_code == 200
    assert client.post("/tle/import", data={"tle_text": tle_text}).status_code == 403
    assert not runtime.tle.path.exists()
    data = {"csrf": app.state.csrf, "tle_text": tle_text}
    runtime.scheduler.selected[quick_pass.id] = quick_pass
    # Weather files exceed the old general 4 KiB form limit.
    data["tle_text"] = "\n" * 5000 + tle_text
    assert "Imported 2 TLE records" in client.post("/tle/import", data=data).text
    assert not runtime.scheduler.selected
    original = runtime.tle.path.read_bytes()
    runtime.scheduler.selected[quick_pass.id] = quick_pass
    data["tle_text"] = "bad data"
    assert "Expected named" in client.post("/tle/import", data=data).text
    assert quick_pass.id in runtime.scheduler.selected
    assert runtime.tle.path.read_bytes() == original
    data["tle_text"] = "x" * (256 * 1024 + 1)
    assert "256 KiB" in client.post("/tle/import", data=data).text
    assert client.post("/tle/import", content=b"x" * (1024 * 1024 + 1)).status_code == 413
    assert client.post("/receiver/settings", content=b"x" * 4097).status_code == 413
    runtime.scheduler.active = quick_pass
    data["tle_text"] = tle_text
    assert "active observation" in client.post("/tle/import", data=data).text
    assert runtime.tle.path.read_bytes() == original


@pytest.mark.parametrize("trusted,age_hours", [(False, 1), (True, 1), (True, 25)])
def test_offline_import_checks_clock_and_epochs(config, tle_text, monkeypatch, trusted, age_hours):
    config.mock = False
    runtime = create_app(config).state.runtime
    runtime.clock.snapshot = Mock(return_value={"trusted": trusted})
    runtime.tle.fetch = Mock(side_effect=AssertionError("Import must not access Internet"))
    latest = max(record.epoch for record in parse_tle(tle_text).values())
    monkeypatch.setattr(
        "groundstation.services.runtime.utcnow", lambda: latest + timedelta(hours=age_hours)
    )
    predict = Mock(return_value=[])
    monkeypatch.setattr("groundstation.services.runtime.predict", predict)
    assert "Imported 2" in runtime.import_tle(tle_text)
    runtime.tle.fetch.assert_not_called()
    assert not config.tle.offline
    if not trusted:
        predict.assert_not_called()
        assert "clock" in runtime.prediction_error
    else:
        records = predict.call_args.args[1]
        assert len(records) == (2 if age_hours == 1 else 0)
        if age_hours == 25:
            assert "old" in runtime.prediction_error

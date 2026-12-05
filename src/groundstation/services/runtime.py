import logging
import threading
import time
from datetime import datetime

from filelock import FileLock

from groundstation.config import SDR, Rotor
from groundstation.hardware.lock import HardwareLock
from groundstation.hardware.mocks import MockRotor, MockSatDump, MockSDR
from groundstation.hardware.rotor import RotorController
from groundstation.hardware.sdr import SDRReceiver
from groundstation.orbit.passes import mock_passes, predict, utcnow
from groundstation.orbit.tle import TLEManager
from groundstation.services.cleanup import cleanup_failed, recover_interrupted
from groundstation.services.clock import StationClock
from groundstation.services.diagnostics import Diagnostics
from groundstation.services.observation import Observation
from groundstation.services.satdump import SatDump
from groundstation.services.scheduler import Scheduler

log = logging.getLogger(__name__)


class Runtime:
    def __init__(self, config):
        self.config = config
        config.work_dir.mkdir(parents=True, exist_ok=True)
        config.gallery_dir.mkdir(parents=True, exist_ok=True)
        # ASGI startup and shutdown may execute in different thread-pool workers.
        self.instance_lock = FileLock(
            config.storage.root.resolve() / "application.lock", timeout=0, thread_local=False
        )
        self.lock = HardwareLock(config.storage.root.resolve())
        self.rotor = MockRotor(config.rotor) if config.mock else RotorController(config.rotor)
        self.receiver_factory = MockSDR if config.mock else SDRReceiver
        self.decoder = MockSatDump() if config.mock else SatDump(config.satdump)
        self.stop_event = threading.Event()
        self.diagnostics = Diagnostics(
            config, self.rotor, self.receiver_factory, self.decoder, self.lock, self.stop_event
        )
        self.tle = TLEManager(config.tle, config.storage.root)
        self.clock = StationClock(config.clock, mock=config.mock)
        self.observation = Observation(
            config, self.rotor, self.receiver_factory, self.decoder, self.lock
        )
        self.scheduler = Scheduler(
            self.observation,
            5 if config.mock else config.passes.preposition_seconds,
            readiness_check=self.check_ready,
        )
        self.observation.preflight = self.check_ready
        self.observation.time_check = self.clock.require_trusted
        self.passes = []
        self.prediction_error = None
        self.refresh_lock = threading.Lock()
        self.maintenance = None

    def check_ready(self, item):
        self.clock.require_trusted()
        if self.config.mock:
            return
        try:
            epoch = datetime.fromisoformat(item.tle_epoch)
            if epoch.tzinfo is None:
                raise ValueError("Missing TLE timezone")
            self.tle.validate_epoch(epoch, utcnow())
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Tracking blocked: {item.satellite}: {exc}") from exc

    def synchronize_time(self, value, challenge):
        with self.lock.hold("time synchronization"):
            with self.refresh_lock:
                with self.scheduler.mutex:
                    if self.scheduler.active:
                        raise ValueError("Stop the active observation before synchronizing time")
                    seconds = self.clock.validate_request(value, challenge)
                    self.scheduler.selected.clear()
                    self.passes = []
                    self.scheduler.state = "IDLE"
                    self.scheduler.error = None
                    self.prediction_error = "Time changed; predictions require refresh"
                    self.clock.set_from_browser(seconds)
        # Do not require Internet to complete a browser synchronization.
        self.refresh(local_only=True)
        return "System time synchronized with browser; selections cleared and local TLE rechecked"

    def import_tle(self, text):
        with self.lock.hold("TLE import"):
            with self.refresh_lock:
                with self.scheduler.mutex:
                    if self.scheduler.active:
                        raise ValueError(
                            "Wait for the active observation to finish before importing TLE"
                        )
                    count = self.tle.import_text(text, self.config.passes.satellites)
                    self.scheduler.selected.clear()
                    self.passes = []
                    self.scheduler.state = "IDLE"
                    self.scheduler.error = None
        self.refresh(local_only=True)
        return (
            f"Imported {count} TLE records; queued passes cleared. "
            "Local predictions refreshed. Check epoch ages and clock status before selecting passes."
        )

    def monitor_clock(self):
        self.clock.refresh()
        if not self.clock.snapshot()["trusted"]:
            status = self.scheduler.snapshot()
            if status["active"] and not status["halted"]:
                # Wake preposition waits too, not only the next tracking iteration.
                try:
                    self.scheduler.stop()
                except Exception:
                    log.exception("Clock became untrusted and rotor STOP failed")

    def configure_offset(self, value):
        with self.lock.hold("antenna offset"):
            with self.refresh_lock:
                with self.scheduler.mutex:
                    if self.scheduler.active:
                        raise ValueError("Wait for the active observation to finish")
                    candidate = Rotor.model_validate(
                        {
                            **self.config.rotor.model_dump(),
                            "elevation_offset_deg": value,
                        }
                    )
                    self.config.rotor = candidate
                    self.rotor.config = candidate
                    self.scheduler.selected.clear()
                    self.passes = []
                    self.scheduler.state = "IDLE"
                    self.diagnostics.status["rotor"] = "Offset changed; read position again"
        self.refresh(local_only=True)
        return (
            "Antenna offset updated for this session; selections cleared and windows recalculated"
        )

    def configure_receiver(self, driver, biastee):
        # Serialize with acquisition, diagnostics and the external G/T process.
        with self.lock.hold("receiver settings"):
            with self.scheduler.mutex:
                if self.scheduler.active:
                    raise ValueError("Wait for the active observation to finish")
                candidate = SDR.model_validate(
                    {
                        **self.config.sdr.model_dump(),
                        "driver": driver,
                        "biastee": biastee,
                    }
                )
                if self.scheduler.halted and candidate.biastee:
                    raise ValueError("Resume the station before enabling Bias-T")
                self.config.sdr = candidate
                self.diagnostics.status["sdr"] = "Settings changed; not probed yet"
                return (
                    f"{candidate.label} selected. Bias-T {'ON' if biastee else 'OFF'} during SDR use. "
                    "Saved for this application session; no hardware was opened."
                )

    def refresh(self, force=False, local_only=False):
        with self.refresh_lock:
            if self.config.mock:
                # Preserve demo identities while available; make fresh ones when all have expired.
                if not any(p.los > utcnow() for p in self.passes):
                    self.passes = mock_passes()
                return
            try:
                trusted = self.clock.snapshot()["trusted"]
                self.tle.load(force=force, offline=local_only or not trusted)
                if not trusted:
                    self.passes = []
                    self.prediction_error = (
                        "Verify the system clock before predicting or tracking passes"
                    )
                    return
                records, rejected = self.tle.usable_records(utcnow())
                self.passes = predict(self.config, records)
                missing = [
                    name for name in self.config.passes.satellites if name.upper() not in records
                ]
                messages = (
                    [f"No usable TLE for {', '.join(missing)}"] if missing else []
                ) + rejected
                self.prediction_error = "; ".join(messages) or None
            except Exception as exc:
                self.passes = []
                self.prediction_error = str(exc)
                log.exception("Pass prediction failed")

    def start(self):
        self.instance_lock.acquire()
        try:
            self.clock.refresh(force=True)
            recover_interrupted(self.config.work_dir)
            self.refresh()
            self.scheduler.start()

            def maintain():
                last = 0
                while not self.stop_event.wait(1):
                    self.monitor_clock()
                    if time.monotonic() - last >= 60:
                        self.refresh()
                        if self.clock.snapshot()["trusted"]:
                            cleanup_failed(
                                self.config.work_dir, self.config.storage.failed_raw_retention_hours
                            )
                        last = time.monotonic()

            self.maintenance = threading.Thread(target=maintain, name="cache-maintenance")
            self.maintenance.start()
        except Exception:
            self.instance_lock.release()
            raise

    def close(self):
        self.stop_event.set()
        self.scheduler.close()
        if self.maintenance:
            self.maintenance.join()
        self.instance_lock.release()

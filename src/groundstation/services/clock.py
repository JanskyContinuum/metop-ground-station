"""Clock trust is separate from network connectivity and never survives a reboot."""

import math
import secrets
import subprocess
import threading
import time
from datetime import UTC, datetime

# Fixed, administrator-installed command. No client-controlled command or path.
TIME_HELPER_COMMAND = (
    "/usr/bin/sudo",
    "-n",
    "/usr/bin/python3",
    "-I",
    "/usr/local/libexec/metop-set-time.py",
)
MIN_UNIX_SECONDS = 1577836800  # 2020-01-01
MAX_UNIX_SECONDS = 4102444800  # 2100-01-01


def browser_timestamp(value):
    try:
        if isinstance(value, bool):
            raise ValueError
        seconds = float(value) / 1000
        if not math.isfinite(seconds) or not MIN_UNIX_SECONDS <= seconds < MAX_UNIX_SECONDS:
            raise ValueError
        return seconds
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid browser timestamp (expected a date within 2020–2099)") from exc


class StationClock:
    def __init__(self, config, mock=False, wall=None, monotonic=None, run=None):
        self.config, self.mock = config, mock
        self.wall, self.monotonic = wall or time.time, monotonic or time.monotonic
        self.run = run or subprocess.run
        self.lock = threading.RLock()
        self.last_wall, self.last_mono = self.wall(), self.monotonic()
        self.trusted_at = None
        self.source = None
        self.last_sync_utc = None
        self.reason = "System clock has not been verified; synchronize with the browser or NTP"
        self.ntp_synchronized = False
        self.last_probe = -float("inf")
        self.challenges = {}
        self.revision = 0

    def _observe(self):
        wall, mono = self.wall(), self.monotonic()
        delta = (wall - self.last_wall) - (mono - self.last_mono)
        self.last_wall, self.last_mono = wall, mono
        if abs(delta) > self.config.jump_tolerance_seconds:
            self.invalidate("System clock jumped; synchronization must be verified again")
        if not MIN_UNIX_SECONDS <= wall < MAX_UNIX_SECONDS:
            self.invalidate("System clock date is outside the supported range")
        return wall, mono

    def invalidate(self, reason):
        with self.lock:
            self.trusted_at = None
            self.revision += 1
            self.ntp_synchronized = False
            self.reason = reason

    def refresh(self, force=False):
        if self.mock:
            return
        with self.lock:
            self._observe()
            now = self.monotonic()
            if not force and now - self.last_probe < 30:
                return
            self.last_probe = now
            revision = self.revision
        try:
            result = self.run(
                ["/usr/bin/timedatectl", "show", "--property=NTPSynchronized", "--value"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            synchronized = result.returncode == 0 and result.stdout.strip() == "yes"
        except (OSError, subprocess.SubprocessError):
            synchronized = False
        with self.lock:
            wall, mono = self._observe()
            if self.revision != revision:
                return  # A browser update or clock jump invalidated this probe.
            self.ntp_synchronized = synchronized
            if synchronized and MIN_UNIX_SECONDS <= wall < MAX_UNIX_SECONDS:
                self.trusted_at, self.source = mono, "NTP"
                self.last_sync_utc = datetime.fromtimestamp(wall, UTC).isoformat()

    def snapshot(self):
        with self.lock:
            wall, mono = self._observe()
            age = None if self.trusted_at is None else max(0, mono - self.trusted_at)
            trusted = age is not None and age <= self.config.trust_hours * 3600
            if age is not None and not trusted:
                self.reason = "Clock verification expired; synchronize again before tracking"
            if trusted:
                reason = (
                    "Operator browser clock accepted; accuracy depends on the operator computer"
                    if self.source == "Browser"
                    else "System reports NTP synchronization"
                    if self.ntp_synchronized
                    else "Offline holdover from previously verified NTP time"
                )
            else:
                reason = self.reason
            try:
                utc = datetime.fromtimestamp(wall, UTC).isoformat()
            except (OSError, ValueError, OverflowError):
                utc = "System date outside representable range"
            return dict(
                unix_ms=round(wall * 1000),
                utc=utc,
                trusted=trusted or self.mock,
                source="Simulation" if self.mock else self.source,
                reason="Clock gate bypassed for simulated hardware only" if self.mock else reason,
                ntp_synchronized=self.ntp_synchronized,
                verified_age_seconds=age,
                last_sync_utc=self.last_sync_utc,
                simulated=self.mock,
            )

    def require_trusted(self):
        status = self.snapshot()
        if not status["trusted"]:
            raise ValueError(f"Tracking blocked: {status['reason']}")

    def challenge(self):
        if self.mock:
            raise ValueError("Mock mode cannot change the system clock")
        with self.lock:
            now = self.monotonic()
            self.challenges = {
                key: issued for key, issued in self.challenges.items() if now - issued < 5
            }
            if len(self.challenges) >= 64:
                self.challenges.pop(next(iter(self.challenges)))
            token = secrets.token_urlsafe(24)
            self.challenges[token] = now
            return token

    def validate_request(self, value, token):
        if self.mock:
            raise ValueError("Mock mode cannot change the system clock")
        seconds = browser_timestamp(value)
        with self.lock:
            issued = self.challenges.pop(token, None)
            if issued is None or not 0 <= self.monotonic() - issued <= 5:
                raise ValueError("Time synchronization request expired; try again")
        return seconds

    def set_from_browser(self, seconds):
        # Called only after a fresh request and exclusive hardware access are checked.
        with self.lock:
            self.invalidate("Time update in progress or failed; synchronize again")
            started = self.monotonic()
            try:
                result = self.run(
                    TIME_HELPER_COMMAND,
                    input=f"{seconds:.6f}\n",
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if result.returncode:
                    raise RuntimeError(
                        "Privileged clock helper failed; check the administrator setup"
                    )
                elapsed = self.monotonic() - started
                if abs(self.wall() - (seconds + elapsed)) > self.config.jump_tolerance_seconds:
                    raise RuntimeError("System clock readback does not match the browser timestamp")
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError(
                    "Clock helper unavailable; administrator setup is required"
                ) from exc
            self.last_wall, self.last_mono = self.wall(), self.monotonic()
            self.trusted_at, self.source = self.last_mono, "Browser"
            self.last_sync_utc = datetime.fromtimestamp(self.last_wall, UTC).isoformat()
            self.last_probe = self.last_mono

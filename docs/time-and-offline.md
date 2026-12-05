# Offline clock and orbital data

Accurate station time is required for orbital prediction and antenna tracking.
The web panel displays the Raspberry Pi UTC clock, its verification source and
status. It polls the station every five seconds; the displayed time advances
between samples using the browser's monotonic clock.

## Clock trust and tracking

The application reads `NTPSynchronized` using the system's machine-readable
`timedatectl show` interface. It does not enable, disable or configure NTP or
NetworkManager. A verified clock can continue in offline holdover for up to
`clock.trust_hours` (12 hours by default). A browser synchronization establishes
the same bounded holdover, explicitly labelled as operator-browser time.

Verification expires, and an unexpected wall-clock step relative to monotonic
time invalidates it. The default step tolerance is two seconds. A new process
starts unverified until the OS reports NTP synchronization or the operator
synchronizes from a browser. Verification is not inferred merely from a plausible
year, an existing TLE file, or an active network interface.

Unverified time prevents real pass prediction, selection, and execution in both
Track only and Track and record. The scheduler rechecks time and the selected
pass's TLE epoch immediately before execution. Tracking also checks clock trust;
the monitor cancels an active observation when time becomes untrusted, waking
preposition waits and requesting rotor STOP. Mock mode bypasses this gate only
for simulated equipment and cannot set the host clock.

## Synchronize time with browser

The operator checks the computer's date/time, then clicks **Synchronize time
with browser**. This sends a UNIX timestamp independent of the browser's time
zone. The action requires the existing CSRF token and a single-use challenge
valid for five seconds. The browser refuses a challenge exchange taking more
than two seconds. This is a local-network time transfer, not a precision timing
protocol or an independent verification of the operator computer's clock.

Synchronization is refused while hardware or an observation is active. It clears
queued passes, sets system time through the helper below, checks the resulting
clock, and recomputes predictions from local TLE without requiring Internet.
Errors or missing privileges leave tracking blocked. Time changes affect the
entire Pi, including timestamps in other applications. As with other station
controls, access to the trusted local web panel grants operator access; CSRF
protection is not user authentication.

The helper changes CLOCK_REALTIME only. It does not configure the network, NTP,
time zone, RTC, services, rotor, or receiver. Reboot persistence is not assumed.

## Administrator setup on KNPA

The application continues to run as `knpa`, never as root. The privileged helper
is a small standard-library-only Python script that accepts one finite UNIX
seconds value on stdin, restricted to 2020–2099. It accepts no extra arguments,
paths, commands, or environment configuration. Python isolated mode (`-I`)
excludes the checkout and user-controlled Python import paths.

An administrator performs this once on KNPA, after reviewing
`scripts/metop-set-time.py` and `config/metop-clock.sudoers`. These commands are
installation instructions; they have not been executed on the Raspberry Pi by
this development session.

```bash
cd /home/knpa/metop-ground-station
sudo install -d -o root -g root -m 0755 /usr/local/libexec
sudo install -o root -g root -m 0755 scripts/metop-set-time.py /usr/local/libexec/metop-set-time.py
sudo visudo -cf config/metop-clock.sudoers
sudo install -o root -g root -m 0440 config/metop-clock.sudoers /etc/sudoers.d/metop-clock
sudo visudo -c
namei -l /usr/local/libexec/metop-set-time.py
```

Proceed with installing the sudoers fragment only if `visudo -cf` succeeds.
The helper and all parent directories must be root-owned and not writable by
`knpa`, its groups, or other unprivileged users. Do not symlink the installed
helper to the checkout. The fragment grants only this exact command to `knpa`:

```text
/usr/bin/python3 -I /usr/local/libexec/metop-set-time.py
```

It grants no general `sudo python`, `sudo date`, shell access, wildcard arguments,
or SETENV permission. The application invokes it through `sudo -n`, so missing
permission produces an error instead of waiting for a terminal password.
An administrator can inspect the effective rule with `sudo -l -U knpa`.
Updates to the helper require copying the reviewed version into the root-owned
location again. The application must never own that installed file.

## Local TLE in offline operation

The cache is `<storage.root>/tle/weather.tle` (normally `data/tle/weather.tle`).
It contains named three-line records: satellite name, line 1 and line 2. A local
copy can be imported directly from **Passes → Import local TLE**. Choose the
weather file saved on the operator computer, review its contents, then click
**Import TLE and recalculate**. Alternatively, paste the text and submit the same
form. File selection requires JavaScript; pasting also works without it. Neither
method requires SSH, SCP or Internet access on KNPA. UTF-8 files (including BOM
and Windows line endings) up to 256 KiB are accepted.

The entire text is validated for structure, satellite identifiers, orbital fields
and checksums, and must contain at least one configured satellite. Invalid input
or a failed write preserves the previous cache and queued passes. Successful
import atomically replaces the persistent cache, clears queued selections, and
recalculates predictions locally. Import is refused during active observations
or hardware operations. The Passes page no longer reloads automatically, so file
contents and pasted text remain available for editing; use **Reload predictions
and status** when needed.

Structurally valid old TLE can be stored, but age checks still exclude expired
records from prediction and tracking. Import is also available before clock
verification; synchronize time before evaluating ages or selecting passes.

With `tle.offline: true`, no downloads are attempted, even by the refresh button.
With the default `false`, the application refreshes when needed and falls back
to the validated local cache after network errors. A failed download never
replaces a valid cache. Clock synchronization itself always refreshes from the
local cache first. Import does not enable offline mode or disable automatic
CelesTrak downloads. **Refresh from CelesTrak** requests an online refresh
(subject to the existing retry interval and clock verification). Automatic
refresh resumes when the cache needs updating and connectivity is available.

The Passes page shows the data source, each orbital epoch, its age, and rejection
reason. Age is calculated from the TLE epoch against verified station time,
not from the file modification date. Copying an old file does not make it fresh.
The default maximum age is `tle.max_age_hours: 24`; epochs more than
`tle.future_tolerance_hours: 6` hours ahead are also rejected. Invalid, stale or
missing records cannot start a real observation. A queued pass retains its
original TLE and is checked again at execution; refresh and reselect it if its
elements have expired.

## Validation boundary

Automated tests replace the system clock and privileged subprocess with fakes.
They do not change the developer computer's clock. Installation of the sudoers
rule, actual NTP reporting, browser-to-Pi latency and clock readback must still
be verified on KNPA. The existing Wi-Fi, Ethernet and MD-02 configuration is
untouched.

References: [systemd timedatectl](https://www.freedesktop.org/software/systemd/man/latest/timedatectl.html)
and [Python clock_settime](https://docs.python.org/3/library/time.html#time.clock_settime).

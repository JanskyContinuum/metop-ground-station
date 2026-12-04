# Receiver integration

The station supports one active receiver at a time: SDRplay RSP1B through
`driver=sdrplay`, or HydraSDR RFOne through `driver=hydrasdr`. Selection is explicit;
an unavailable receiver is an error, not a reason to use another attached device.
Both acquisition paths feed CS16 recordings into the same local SatDump workflow.

## Native dependencies

Installing the Python package does not install these native components:

- RSP1B: SDRplay API, SoapySDR, and SoapySDRPlay3 with RSP1B support.
- HydraSDR RFOne: libhydrasdr from hydrasdr-host, SoapySDR, and SoapyHydraSDR.
- The SoapySDR Python binding must match the Python used on KNPA (reported as 3.13).

The official [SoapyHydraSDR documentation](https://github.com/hydrasdr/SoapyHydraSDR)
identifies the `hydrasdr` selector and supports CS16 and a global `biastee` setting.
The [SoapySDRPlay3 implementation](https://github.com/pothosware/SoapySDRPlay3/blob/master/Settings.cpp)
exposes `biasT_ctrl`. The application discovers channel and global scopes and
also accepts the older `biastee` spelling for SDRplay. Unknown settings are not
silently ignored.

## Selection and power control

The Hardware page offers a receiver selector and an Enable Bias-T checkbox.
Apply changes while hardware is idle; active tracking, acquisition, diagnostics,
or a separate G/T process prevent changes through the shared lock. After changing
receivers, use Probe SDR to check the selected hardware. This probe opens the
receiver and applies the requested Bias-T state.

Selection and Bias-T are session settings. They apply to upcoming operations,
including queued recordings. Restarting restores `sdr.driver` and `sdr.biastee`
from station.yaml; separate scripts also read YAML rather than the running web
session. Other SDR settings (sample rate, gain, AGC and frequency) remain those
from YAML, so they must suit the selected device.

On open, the application checks CS16 support, locates the Bias-T setting, requests
OFF, configures acquisition, and applies the requested ON/OFF state. Each Bias-T
write is checked through the driver's readback. On close, including after a
recording error or cancellation, it requests OFF again. Cleanup failures are
reported. Process termination, USB disconnection, or a driver failure cannot
provide a physical power-state guarantee. No persistent idle power supply is
implemented, and Track only never opens the SDR.

The UI reports the requested state, not measured voltage. Bias-T supplies DC
through the RF connector and must match the installed feed/LNA arrangement.
Before physically swapping devices, finish acquisition, ensure external power
sources are off as required by the RF chain, and disconnect the receiver.

## On-station checks

The hardware-independent tests exercise both selectors, driver-specific setting
keys and scopes, readback failures, cleanup, and recording metadata. Actual
HydraSDR/RSP1B operation and Bias-T voltage have not been tested here. Station
acceptance includes native-driver discovery, a short capture, supported gain and
sample rate, Bias-T ON/OFF behavior, and sustained recording without data loss.

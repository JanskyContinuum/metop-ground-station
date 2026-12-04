# Station network

This records the operator's December 2026 configuration. Wi-Fi and SSH
communication between the two Raspberry Pis have been confirmed by the operator.
Persistence after a reboot and a complete live application run remain unverified.
The application does not modify NetworkManager, UART, MD-02 or rotctld settings.

## Topology

```text
Laptop -- laboratory Ethernet or MetOp-Station Wi-Fi --> KNPA
                                                        |-- eth0: DHCP / PoE
                                                        |-- wlan0: 10.42.0.1/24
                                                        |-- USB: RSP1B or HydraSDR
                                                        |
                                                  Wi-Fi / TCP 4533
                                                        |
                                                  rotor: 10.42.0.2
                                                        |-- rotctld
                                                        |-- UART
                                                        `-- MD-02 / SPX-02
```

## Central computer: KNPA

| Setting | Operator-reported value |
| --- | --- |
| Hostname / account | `KNPA` / `knpa` |
| OS / network manager | Debian 13 Trixie / NetworkManager |
| AP profile / SSID | `MetOp-AP` / `MetOp-Station` |
| WLAN address | `10.42.0.1/24` |
| Radio / security | 2.4 GHz, channel 1, WPA2-PSK/CCMP |
| IPv4 mode / DHCP pool | `shared` / `10.42.0.10–10.42.0.254` |
| AP startup | Configured to autoconnect at boot; reboot verification pending |
| Ethernet | Independent DHCP connection to the laboratory network |

## Rotor computer

| Setting | Operator-reported value |
| --- | --- |
| Board | Raspberry Pi Zero W Rev 1.1 |
| Hostname / account | `rotor` / `pi` |
| Connection profile / SSID | `MetOp-Rotor` / `MetOp-Station` |
| Static address | `10.42.0.2/24` (outside the AP DHCP pool) |
| Gateway / DNS | `10.42.0.1` |
| Autoconnect / priority | Enabled / 100 |
| BCM43430/1 firmware | `7.45.98.125` (Infineon) |
| Rotor service | `rotctld`, TCP 4533 |

The original `rotor_do_anteny` profile for `Kolo Naukowe Projektowania Anten`
is retained with priority 0. Existing rotctld, UART and MD-02 settings were
preserved during the network work.

## Application access and deployment

On the station Wi-Fi, the panel is at `http://10.42.0.1:8000` while the application
is running. The application connects to `10.42.0.2:4533` for rotor control.
The laptop can also access KNPA using its laboratory Ethernet address.

The repository is cloned at `/home/knpa/metop-ground-station` on branch
`refactor/web-ground-station`. The operator reports Python 3.13 in `.venv`,
installed Python dependencies, and a local `config/station.yaml` containing the
rotor address. Native SDR drivers, live application operation, and reboot
persistence require separate verification. Installing Python dependencies alone
does not install SoapySDR or either receiver's native libraries.

SSH access on the station network uses `knpa@10.42.0.1` and `pi@10.42.0.2`.
The web application does not use SSH to record or control hardware. Credentials
are intentionally absent from this document.

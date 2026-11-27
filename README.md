# GPSDO Monitor

GPSDO Monitor is a touchscreen dashboard for the HP 58503A GPS-disciplined oscillator. Run it on a Raspberry Pi or Windows to monitor GPS lock and receiver timing, review satellite and oscillator history, and send SCPI commands. One Python process manages the RS-232 connection and serves the dashboard to the touchscreen and other browsers.

[User manual (PDF)](docs/GPSDO-Monitor-Manual.pdf) · [Read online](docs/operator-manual.md) · [Windows setup](#windows) · [Raspberry Pi setup](#raspberry-pi) · [LAN browser access](#remote-access) · [Developer handoff](#developer-handoff)

![GPSDO Monitor Status tab with GPS lock, relative EFC, 1 PPS time interval, satellite signal strength, and Sky View](docs/images/status-demo.png)

*The Status tab in demo mode, showing simulated receiver telemetry.*

## Dashboard

| Screen | What it shows |
| --- | --- |
| **Status** | GPS lock, receiver UTC and diagnostics, Sky View, 24-hour relative EFC history, and one-hour charts for zero-centered 1 PPS time interval and satellite signal strength on the same 0–255 scale as the live bars |
| **Report** | The original receiver status report with its line breaks and columns |
| **Time** | Receiver and Internet UTC, rollover-adjusted calendars when confirmed, a serial GPS − Internet estimate, GPS week, MJD, TAI, and the raw HP T2 timecode |
| **Map** | Recent satellite tracks, upcoming GPS passes, and a heat map of recorded antenna signal strength |
| **Graphs** | Telemetry, holdover and GPS outage timelines, per-PRN signal strength, NTP history, and CSV exports |
| **Controls** | Serial connection settings, GPSCON command presets, custom SCPI commands, and receiver replies |

The full **Relative EFC** graph shows at least three decimal places on its vertical scale, with extra digits for narrow ranges when needed.

The 1920 × 1200 fullscreen layout fits each tab without vertical page scrolling. Swipe or tap to change screens, use the built-in keyboard for commands, and page through long tables and replies. Dashboard assets and the world map are bundled for offline use. [Natural Earth land geometry](https://www.naturalearthdata.com/about/terms-of-use/)

The Windows demo provides simulated receiver telemetry and sample histories, so you can explore the dashboard before connecting an instrument.

## Windows

Use Python 3.10 or newer. In PowerShell, from the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m gpscon_pi --demo
```

Open [the local dashboard](http://127.0.0.1:8765/). Demo mode uses synthetic instrument data and its own history. These Windows commands bind to the loopback address, so you can dismiss a Windows Firewall prompt for Python.

For the live receiver, stop the demo server with **Ctrl+C**, click **Stop** in Windows GPSCON to release COM1, then start:

```powershell
.\.venv\Scripts\python.exe -m gpscon_pi --port COM1
```

The HP serial defaults are **9600 baud, 8 data bits, no parity, 1 stop bit, no flow control**. Click **Disconnect** in the new dashboard or terminate the server before restarting GPSCON. Omit `--port` to start the monitor disconnected and choose the port in Controls.

## Raspberry Pi

### Installed hardware

- **Board** — Raspberry Pi 5.
- **Display and case** — CX101PI-C touchscreen monitor with an integrated Raspberry Pi case. The kiosk runs at 1920 × 1200.
- **Receiver serial adapter** — LZDICITARU USB-to-DB25 RS-232 adapter purchased from Amazon. It appears as `/dev/ttyUSB0` on the Pi, and the monitor service uses its persistent `/dev/serial/by-id/` path.

### Transfer and first launch

Use Raspberry Pi OS (64-bit) with Desktop. Connect the video cable and the touchscreen's USB data cable if it has one. In display settings, select 1920 × 1200 if the screen offers it and set desktop scale to 100%. Use 100% browser zoom for the fullscreen layout. [Raspberry Pi kiosk guide](https://www.raspberrypi.com/tutorials/how-to-use-a-raspberry-pi-in-kiosk-mode/) · [Raspberry Pi display configuration](https://www.raspberrypi.com/documentation/computers/configuration.html)

For a first install, copy the transfer archive and its `.sha256` file to your home directory on the Pi. Substitute the actual archive name if it differs. The archive extracts to `~/gpscon-pi`, the path used by the included service.

```sh
cd ~
archive=gpscon-pi-2026-11-26.tar.gz
sha256sum -c "$archive.sha256"
tar -xzf "$archive"
```

The archive contains source, offline dashboard assets, tests and deployment files. The Pi creates its own virtual environment and history database. Windows telemetry and HP diagnostic log backups stay in their original locations. To bring existing telemetry over later, stop the Windows monitor before copying its history database and place the copy at `~/.gpscon-pi/history.sqlite3` on the Pi before starting the service there.

If you already have the repository source, place it at `~/gpscon-pi` and continue with dependency installation.

Install dependencies and start a demo before connecting the instrument:

```sh
cd ~/gpscon-pi
sudo apt update
sudo apt install python3-venv chromium curl
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m gpscon_pi --demo --no-history --no-network-time
```

Open [the local dashboard](http://127.0.0.1:8765/) on the Pi. Check that taps and swipes work and that the six tabs fit fullscreen. Run `sh ~/gpscon-pi/deploy/start-kiosk.sh` from a second terminal in the desktop session to try the kiosk. Use **Alt+F4** to close Chromium and **Ctrl+C** in the first terminal to stop the demo.

### Connect the 58503A

Connect the 58503A's rear DB-25 with a USB-to-**RS-232** adapter. The receiver is wired as DTE, so a DTE USB adapter needs a null-modem connection. Reuse the working crossover wiring if applicable. The RS-232 connection uses a different electrical interface from the Pi's GPIO UART. [HP operating and programming guide](https://docs.ampnuts.ru/eevblog.docs/HP_Agilent_Keysight/HP%2058503A%2C%2059551A%20Operating%20%26%20Programming%20%26%20Supplemental%20Note%20%26%20Guide.pdf)

With the adapter plugged in, look for its persistent device name:

```sh
ls -l /dev/serial/by-id/
```

Use the adapter's actual path under `/dev/serial/by-id/` where available. An adapter without a by-ID entry can use `/dev/ttyUSB0` or the node assigned by Linux. If the device is owned by `dialout` and access is denied, run `sudo usermod -aG dialout "$USER"` and sign out and back in. To test the serial link before enabling startup:

```sh
.venv/bin/python -m gpscon_pi --port /dev/serial/by-id/REPLACE_WITH_ADAPTER
```

### Start at login

Stop the manual server first. Run `mkdir -p ~/.config` and create `~/.config/gpscon-pi.env` with that same path:

```ini
GPSCON_SERIAL_PORT=/dev/serial/by-id/REPLACE_WITH_ADAPTER
GPSCON_BIND=127.0.0.1
```

Install the user service:

```sh
mkdir -p ~/.config/systemd/user
chmod 600 ~/.config/gpscon-pi.env
cp ~/gpscon-pi/deploy/gpscon-pi.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gpscon-pi.service
```

Check that the dashboard responds with `curl -fsS http://127.0.0.1:8765/api/state`. For the touchscreen session, run `mkdir -p ~/.config/labwc` and add this line to the end of `~/.config/labwc/autostart`, preserving any existing entries:

```sh
sh "$HOME/gpscon-pi/deploy/start-kiosk.sh" &
```

For unattended startup, enable desktop auto-login in Raspberry Pi OS and adjust screen blanking in the desktop display settings. The launcher runs a dedicated Chromium profile in incognito mode so it can open without prompting to unlock the desktop keyring. If the dashboard fails to start, check `journalctl --user -u gpscon-pi.service` and run the kiosk launcher from a desktop terminal to see its startup messages.

### Remote access

#### Browse on the same network

From a phone, tablet, or computer on the same trusted LAN, open `http://<pi-hostname>.local:8765/`. For a Pi named `gps`, use [gps.local:8765](http://gps.local:8765/). If its hostname does not resolve, run `hostname -I` on the Pi and use its LAN IPv4 address with port `8765`.

The installed Pi's LAN browser sessions are read-only. The touchscreen kiosk opens `http://127.0.0.1:8765/` on the Pi, where **Controls** can change the serial connection and send SCPI commands. On the installed Pi, `~/.config/gpscon-pi.env` stores `GPSCON_BIND=0.0.0.0`, so LAN access persists after a restart or reboot. To enable it on another Pi, set that value in the same file and run `systemctl --user restart gpscon-pi.service`. Leave `GPSCON_CONTROL_TOKEN` unset for read-only LAN sessions. Installations that need direct LAN controls can set it in the same file and enter the token on **Controls**.

#### Access from outside the LAN

Use a trusted VPN that can reach the Pi and open the dashboard using the Pi's VPN IPv4 address or a private LAN address routed through the VPN. Direct browser access still follows the LAN permissions above. Keep the dashboard's plain HTTP port 8765 off the public Internet.

If your computer can reach the Pi over SSH, for example through the VPN, run the following with the Pi username and reachable SSH address. The local port 8767 leaves port 8765 available for a Windows monitor.

```sh
ssh -N -L 127.0.0.1:8767:127.0.0.1:8765 user@PI_SSH_ADDRESS
```

With the tunnel running, open [127.0.0.1:8767](http://127.0.0.1:8767/) on your computer. The Pi sees the tunneled browser as local, so the tunnel gives the same instrument controls as the touchscreen. To allow access only on the Pi and through this tunnel, set `GPSCON_BIND=127.0.0.1` in the service environment file and restart the service. Press **Ctrl+C** in the SSH terminal to close the tunnel.

## Receiver behavior

- Automatic monitoring uses read-only SCPI queries. The command screen asks for confirmation for settings changes, actions, and queries that consume stored state such as `:SYST:ERR?`. Some legacy presets apply to other firmware or models. The receiver response is shown so you can see what the connected unit supports.
- The monitor retries a failed serial connection with increasing delays, including when the startup identification query receives only an error prompt. **Disconnect** releases the port and stops retries. Use `--retry-seconds 0` to disable retries.
- Status shows the number of seconds since the last complete receiver report beside the sample timestamp. The receiver UTC clock advances from the last valid status report. It shows **Last Sample** when the link is offline, a status poll fails, or no complete status report arrives within the polling interval plus the serial timeout and two seconds for the browser refresh. Other serial readings do not reset this timer.
- The Report tab shows the date from the receiver. On the unit tested, firmware `3704-A` returned April 8, 2007 on November 22, 2026, exactly 1,024 weeks behind. Status and Time label the adjusted calendar when Internet UTC confirms the rollover. History uses the host clock for timestamps. [GPS week number rollover](https://www.gps.gov/news/gps-week-number-rollover)
- Internet UTC comes from `time.nist.gov` using UDP port 123, polled every 64 seconds. Use `--ntp-server HOST` for a different server. Use `--no-network-time` to turn off NTP, the serial T2 comparison, and automatic GPS pass requests. **Load Predictions** on the Map tab can still request orbital data. The GPS − Internet comparison uses the nominal timing of the HP serial T2 message and includes the documented timecode window in its uncertainty. It accounts for a confirmed GPS week rollover. Measuring the physical 1 PPS output would require a separate hardware timestamp input. [NIST Internet Time Service](https://www.nist.gov/pml/time-and-frequency-division/time-distribution/internet-time-service-its) · [HP serial timecode reference driver](https://docs.ntpsec.org/latest/driver_hpgps.html)
- Signal history uses the 58503A's `SS` reading in relative receiver units. The receiver does not report calibrated C/N₀ in its status response. History reuses previously recorded satellite snapshots when they contain `SS`. [HP 58503A operating and programming guide](https://docs.ampnuts.ru/eevblog.docs/HP_Agilent_Keysight/HP%2058503A%2C%2059551A%20Operating%20%26%20Programming%20%26%20Supplemental%20Note%20%26%20Guide.pdf) · [Motorola VP signal-strength field](https://synergy-gps.com/wp-content/uploads/2018/11/vpcommands.pdf)
- The holdover timeline uses successive status polls. It times GPS lock and stabilization separately from the observed start of holdover. Stabilization is the first locked sample that reports FFOM 0. The GPS Outages filter shows loss and restoration of the usable GPS 1 PPS reference with elapsed time when both ends were observed. When the monitor can match a holdover transition to a diagnostic log entry, it reads and shows the HP reason. At capacity the HP log stops recording new entries, and the dashboard shows a notice while timing continues. Graphs show an example incident in demo mode.
- The antenna heat map uses historical observations in 10° azimuth by 5° elevation bins. Choose a range or PRN and tap a cell to inspect its median SS and count. Empty cells have no recorded observations.
- The world map projects GPS azimuth and elevation from the receiver location onto a nominal GPS orbit to estimate each satellite's ground track. Its dashed 0° horizon and solid receiver elevation-mask outline show where a satellite at that nominal altitude can come into view. Actual tracking also depends on local obstructions. The two maps share the same recorded observations, path range controls and relative SS colors. [GPS space segment](https://www.gps.gov/space-segment)
- **Map** loads a 24-hour forecast when it has a receiver position and automatic requests are enabled. The world map marks the next satellite's predicted ground position at the elevation-mask crossing and counts down to the predicted time. In **Upcoming GPS Passes**, choose a forecast range and select a pass to overlay its track on both plots. Actual tracking also depends on local obstructions and signal conditions. The server caches CelesTrak's operational GPS TLEs and checks for a new download at most once every two hours. [CelesTrak orbital data formats](https://celestrak.org/NORAD/documentation/gp-data-formats.php)
- NTP History shows the configured server's estimate of NTP minus the host clock, measured round-trip delay and estimated uncertainty at sample time. The monitor records successful samples independently of receiver polling. The Time Scales panel uses a confirmed receiver date or a labeled Internet UTC sample. Update the bundled leap-second table in `gpscon_pi/time_scales.py` when IERS publishes a new edition. [IERS leap-second table](https://hpiers.obspm.fr/iers/bul/bulc/Leap_Second.dat)
- Live and simulated graph and satellite history are stored locally in `~/.gpscon-pi/history.sqlite3`. The orbital element cache, `gps-ops-tle.json`, lives alongside it. Use `--history PATH` to choose another database file, `--retention-days DAYS` to adjust retention, or `--no-history` to keep history and the orbital cache in memory for the session. Run `python -m gpscon_pi --help` for the available options.

## Developer handoff

### Windows-to-Pi workflow

The Windows project is the source of truth for the application, dashboard, and deployment files. The verified Pi kiosk baseline is the local Windows release `dist/gpscon-pi-2026-11-26.tar.gz`. The `dist/` folder holds local transfer packages. A GitHub checkout can be deployed using the source instructions above.

1. Make changes in the Windows project. For a Pi-specific issue, use the Pi to reproduce it or inspect logs and settings, then make the source or deployment fix on Windows. Document any manual Pi setup change here before applying it.
2. Test the change on Windows using the isolated demo and the relevant checks below. Check UI changes at 1920 × 1200. For behavior that depends on Linux, the touchscreen, or the live receiver, also verify it on the Pi after deployment.
3. Deploy the tested files to `~/gpscon-pi` over SSH using the Pi's hostname or address. Keep the Pi's virtual environment and recorded history, and apply any documented changes to its local configuration. Verify the deployed version matches the Windows source, then check the affected behavior on the Pi. For startup changes, verify that the service and fullscreen dashboard launch after a reboot.

### Run and test a change

From the project folder on Windows, use the virtual environment from [Windows](#windows). The demo listens on port 8766 and provides simulated 58503A telemetry and seeded history in an in-memory database, without opening a serial port. Use it as the Windows test source for the dashboard and controls. The live receiver, USB serial connection, and physical touchscreen are checked on the Pi.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m gpscon_pi --demo --no-history --no-network-time --http-port 8766
```

Open [the demo dashboard](http://127.0.0.1:8766/). On the Pi, use `.venv/bin/python` in place of the Windows executable. Remove `--no-network-time` to exercise NTP and automatic GPS pass requests in the demo. The serial comparison uses a live receiver T2 response. In the offline demo, **Load Predictions** still requests CelesTrak elements.

Run these checks from the project folder. The tests use simulated inputs and require neither a receiver nor Internet access. Node.js is only needed for the JavaScript test command.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --test tests/test_ground_tracks.cjs tests/test_history_plots.cjs
```

For a UI change, open the affected screen from its URL hash, such as `/#map`. Check for vertical overflow at 1920 × 1200, including with populated tables and long command replies. Also check the narrow layout. Verify both tap and swipe navigation when changing screen controls or layout. The demo includes historical satellite readings and a simulated outage, holdover, relock, and stabilization.

### Find the code for a change

| Area | Start here |
| --- | --- |
| Startup and deployment | [`gpscon_pi/__main__.py`](gpscon_pi/__main__.py) wires together the monitor, history, NTP, pass predictor, and HTTP server. [`deploy/`](deploy/) contains the Pi service and kiosk launcher. |
| SCPI and serial communication | [`protocol.py`](gpscon_pi/protocol.py) defines polls, parsers, telemetry definitions, and command presets. [`monitor.py`](gpscon_pi/monitor.py) queues polls and operator commands on a single worker. [`transport.py`](gpscon_pi/transport.py) handles serial framing, prompts, and timeouts. [`demo.py`](gpscon_pi/demo.py) supplies simulated readings and commands. |
| HTTP, SQLite, and CSV | [`web.py`](gpscon_pi/web.py) serves static files and API routes. [`history.py`](gpscon_pi/history.py) records, aggregates, exports, and prunes local history. `/api/state` carries `connection`, `latest`, `field_times`, and `poll_errors`. `/api/commands` supplies command and graph metric definitions. |
| Holdover and GPS outages | [`recovery.py`](gpscon_pi/recovery.py) turns status polls into events and associates HP log reasons. [`history-panels.js`](gpscon_pi/static/history-panels.js) renders event tables, graph markers, and the antenna history panel. |
| Receiver and Internet time | [`network_time.py`](gpscon_pi/network_time.py) samples NTP. [`time_comparison.py`](gpscon_pi/time_comparison.py) validates the GPS week rollover and estimates the serial T2 offset. [`time_scales.py`](gpscon_pi/time_scales.py) converts verified UTC and holds the dated IERS leap-second table. |
| Satellites and maps | [`heatmap.py`](gpscon_pi/heatmap.py) aggregates raw signal readings. [`passes.py`](gpscon_pi/passes.py) caches GPS TLEs and computes SGP4 forecasts for `/api/passes` using the receiver position locally. [`plots.js`](gpscon_pi/static/plots.js), [`ground-tracks.js`](gpscon_pi/static/ground-tracks.js), and [`passes.js`](gpscon_pi/static/passes.js) draw plots and handle pass selection. |
| Dashboard | [`static/index.html`](gpscon_pi/static/index.html) defines the swipeable screens. [`app.js`](gpscon_pi/static/app.js) manages screen state, API requests, and rendering. [`style.css`](gpscon_pi/static/style.css) holds shared styles, and [`kiosk.css`](gpscon_pi/static/kiosk.css) sets the fullscreen layout alongside the tab-specific `kiosk-*` files. The dashboard uses plain JavaScript and CSS with no frontend build step. Load script dependencies before `app.js` in `index.html`. |

For a new telemetry field, start with the parser in `protocol.py` and add a matching demo value. Add a `METRICS` entry when the field belongs in recorded graphs or CSV exports. Check the existing API shape and handle missing readings and older SQLite rows before updating the display.

### Preserve these behaviors

- All serial reads and writes go through the monitor worker. Automatic polls use read-only SCPI commands. Keep HP prompt and echo handling in the transport layer. Use demo mode for automated work and release COM1 before opening it in a different program.
- Keep the original receiver report and raw T2 frame intact. Display rollover corrections only on derived time views. Store chart timestamps as host Unix seconds and calculate elapsed receiver events with a monotonic clock.
- Log an outage when the receiver's GPS 1 PPS reference becomes unusable. Track the oscillator's holdover and recovery separately. Stabilization requires both GPS lock and FFOM 0. Leave durations unknown across missed observations. Associate HP reasons only when the entry timestamp fits the observed transition.
- The HP diagnostic log stops appending at 222 entries. If asked to clear it, first verify a saved archive against the receiver, then use the count-guarded `:DIAG:LOG:CLE <verified-count>` and read back entry 1 to confirm `Log cleared`. A serial prompt alone is insufficient confirmation.
- Keep receiver and demo history separate. NTP history belongs to the host and is grouped by NTP server. Preserve the six stable tracking slots, the relative SS scale, and the shared **Recent** track range on the Map tab. Keep nominal observed ground tracks and TLE-based forecasts visually distinct.

## License

GPSDO Monitor is released under the [Zero-Clause BSD license (0BSD)](LICENSE). You may use, copy, modify, and redistribute the software for any purpose without an attribution requirement. The world map uses [Natural Earth land geometry](https://www.naturalearthdata.com/about/terms-of-use/).

[Original GPSCON feature reference](https://www.realhamradio.com/gpscon-info.htm)

# GPSDO Monitor

Operator manual for the HP 58503A GPS-disciplined oscillator.

Monitor timing, oscillator behavior, satellite reception, and GPS outages from a Windows browser or a Raspberry Pi touchscreen. One monitor process connects to the receiver over RS-232 and serves the same dashboard to the touchscreen and other authorized browsers.

![Receiver Status in the 1920 × 1200 dashboard using simulated receiver data](images/status-demo.png)

## Startup and first connection

### Try the Windows simulator

Open PowerShell in the project folder, where `requirements.txt` lives. Use Python 3.10 or newer. The simulator supplies receiver readings and seeded history without opening a serial port.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m gpscon_pi --demo --no-history `
  --no-network-time --http-port 8766
```

Open [the Windows demo dashboard](http://127.0.0.1:8766/) and look for **Simulation**. Use **Ctrl+C** in PowerShell to stop the test. This command uses in-memory history and turns off automatic Internet time and pass requests.

### Connect a live receiver

The default serial settings are **9600 baud, 8 data bits, no parity, 1 stop bit, and no flow control**. On Windows, release COM1 in GPSCON before starting `python -m gpscon_pi --port COM1` with the project's virtual environment. Only one application can own the port.

On the Pi, connect the 58503A's rear DB25 connector through a USB-to-RS-232 adapter. Use a compatible crossover or null-modem connection with a DTE adapter. Choose the adapter's `/dev/serial/by-id/` entry when available. Linux may also show the same adapter as `/dev/ttyUSB0`.

> The verified setup uses a Raspberry Pi 5, a CX101PI-C touchscreen and integrated case, and an LZDICITARU USB-to-DB25 adapter purchased from Amazon. The dashboard receives telemetry over serial, including the receiver's internal 1 PPS time interval.

### Start on Raspberry Pi OS Desktop

Copy the project to `~/gpscon-pi`. For a transfer archive, verify its SHA-256 checksum before extracting. Open a terminal and run the commands below. For a demo, replace `--port /dev/ttyUSB0` with `--demo --no-history --no-network-time`.

```sh
cd ~/gpscon-pi
sudo apt update
sudo apt install python3-venv chromium curl
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m gpscon_pi --port /dev/ttyUSB0
```

Open [the local dashboard](http://127.0.0.1:8765/). Wait for **Connected**, then check **Report** for a current instrument status report.

## Run the touchscreen kiosk

### Start at desktop login

Set the display to **1920 × 1200**, with **100%** display scaling and Chromium zoom. Connect the touch data cable if required and enable desktop auto-login for unattended startup.

Stop the manual monitor before enabling the service. Create `~/.config/gpscon-pi.env` with the receiver path. Replace `/dev/ttyUSB0` with its persistent `/dev/serial/by-id/` path when available.

```ini
GPSCON_SERIAL_PORT=/dev/ttyUSB0
GPSCON_BIND=127.0.0.1
```

```sh
mkdir -p ~/.config/systemd/user
chmod 600 ~/.config/gpscon-pi.env
cp ~/gpscon-pi/deploy/gpscon-pi.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gpscon-pi.service
```

Add `sh "$HOME/gpscon-pi/deploy/start-kiosk.sh" &` to `~/.config/labwc/autostart`, keeping existing entries. The installed Pi runs the same script through `~/.config/autostart/gpscon-pi-kiosk.desktop`. Use one entry. The launcher waits for the monitor before opening Chromium fullscreen.

### Navigate and exit

- Tap a top tab or swipe left or right across the main dashboard. Tables, commands, and long replies provide their own scrolling or page buttons.
- Tap **Keyboard** beside an entry field to type on the touchscreen. Press **Alt+F4** to close the kiosk browser if a keyboard is connected. The monitor continues as a separate service.

### View from a phone, tablet, or computer

On the same home network, open `http://<pi-hostname>.local:8765/`, such as [gps.local:8765](http://gps.local:8765/) for a Pi named `gps`. If the name does not resolve, run `hostname -I` on the Pi and use its LAN IPv4 address with port `8765`. LAN browsers have **read-only** access. The kiosk uses `127.0.0.1:8765` for instrument controls.

To enable this on another Pi, set `GPSCON_BIND=0.0.0.0` in `~/.config/gpscon-pi.env` and run `systemctl --user restart gpscon-pi.service`. Leave `GPSCON_CONTROL_TOKEN` unset for read-only LAN access.

### Access from outside the home network

Connect to your home VPN first, then use the Pi's LAN address. An SSH tunnel also works when you can already reach the Pi over SSH. Open [the tunnel dashboard](http://127.0.0.1:8767/) on your computer. The tunnel connects through the Pi's loopback interface and grants local instrument controls.

```sh
ssh -N -L 127.0.0.1:8767:127.0.0.1:8765 user@PI_SSH_ADDRESS
```

## Status and Report

### Check lock, timing, and freshness

- **10 MHz Reference** shows GPS lock, the receiver's discipline and holdover state, and whether the receiver reports valid outputs. The front panel icon summarizes reported power, lock, holdover, and alarm indications.
- **Receiver UTC** shows the latest received UTC clock and calendar. The display advances from a valid receiver report and labels an adjusted calendar when rollover is confirmed. The sample age beside the clock is the elapsed time since a full receiver report arrived.
- **Last Sample** marks a receiver report that is stale, unsuccessful, or offline. Watch the sample age for several polls and use **Controls > Poll now** if you need a fresh status request.

### Interpret the measurements

- **Relative EFC** is the receiver's electronic frequency control value in percent. The inline chart spans 24 hours. **Absolute EFC** is the current DAC count.
- **1 PPS Time Interval** is the receiver's internal time-interval reading in nanoseconds. The one-hour chart uses equal range above and below a highlighted zero line.
- **Predicted Holdover Uncertainty** is the receiver's reported estimate for holdover. Time and frequency figures of merit are receiver indicators. The recovery timeline uses frequency figure of merit 0 as part of its stabilization rule.
- **Receiver Diagnostics** shows health indications and available settings such as output validity, elevation mask, and antenna delay. The panel's **OK** indicator reflects the reported health state.

### Read satellite reception

The count beside **Satellites** shows tracked and visible satellites. The HP 58503A display reserves six stable tracking slots, with each PRN below its bar. The live bars and **Signal Strength History** share the 0-255 scale. SS is the receiver's relative signal-strength reading. A missing slot or gap indicates missing data for that interval.

**Sky View** shows current satellite directions and recent tracks. The strength colors run from blue for lower SS to red for higher SS. Dashed markers identify visible satellites that are currently untracked. Tap **Open Map** for the world view, forecast, and antenna heat map.

### Inspect the instrument's text report

Open **Report** for the receiver's status response with its original text, alignment, and date. The display highlights recognized status terms and timestamps the sample. Use this view to inspect receiver messages or compare the original calendar with the adjusted date on **Status** and **Time**.

> A new installation fills the history as it records telemetry. The 24-hour EFC window can contain older empty time until a full day has been collected.

## Time and time scales

### Compare Receiver UTC and Internet UTC

- **Receiver UTC** follows the HP 58503A's serial status report. A label identifies a rollover-adjusted date when the software can confirm it using Internet UTC.
- **Internet UTC** estimates time from the latest accepted NTP sample. The default host is `time.nist.gov` on UDP port 123, with a 64-second polling interval. The panel reports sample age, network delay, and estimated uncertainty when available.
- **GPS - Internet** estimates receiver time minus Internet UTC from the receiver's serial T2 timecode. A positive estimate places the receiver ahead in the comparison. Read the displayed uncertainty with the offset. The estimate includes the serial timecode window and the NTP sample uncertainty, and can be much less precise than the HP's internal nanosecond timing interval.

> The GPS comparison requires a fresh NTP sample, a connected receiver with valid lock and GPS reference, and usable receiver UTC timecode. The simulator is suitable for layout and telemetry tests. Use the Pi and live 58503A to verify the comparison.

### Understand the date adjustment

Older receivers can report a calendar shifted by 1,024 GPS weeks. When the app confirms that offset against Internet UTC, **Status** and **Time** label the adjusted date. **Report** preserves the original receiver date, and the **Receiver T2 Timecode** panel shows the original serial frame. A **Date Discrepancy** label indicates a gap that the app has yet to confirm for display correction.

### Read Time Scales and timing diagnostics

**Time Scales** shows the time source, UTC, GPS Time, TAI, GPS and TAI offsets from UTC, Modified Julian Date, full and 10-bit GPS week, and GPS time of week. Its source label distinguishes a validated receiver sample from an Internet UTC estimate. The panel identifies an expired leap-second table when relevant.

**Receiver T2 Timecode** displays the original frame, tagged pulse calendar, receiver time mode and zone, validity flags, and timing figures of merit. **Timing Diagnostics** shows receiver-reported timing and reference indicators. Open **NTP History** to graph the Internet server's offset from the host clock separately from the GPS comparison.

### Technical references

- [NIST Internet Time Service](https://www.nist.gov/pml/time-and-frequency-division/time-distribution/internet-time-service-its)
- [HP 58503A serial timecode driver notes](https://docs.ntpsec.org/latest/driver_hpgps.html)
- [GPS week number rollover](https://www.gps.gov/news/gps-week-number-rollover)
- [IERS leap-second table](https://hpiers.obspm.fr/iers/bul/bulc/Leap_Second.dat)

## Maps and satellites

![Map screen with observed tracks, Sky Plot, and antenna heat map using simulated receiver data](images/map-demo.png)

### Follow observed satellite tracks

**Receiver Position** marks the receiver and estimates satellite ground tracks from observed directions. **Sky Plot** shows the horizon at the outer circle and the zenith at the center. The path controls apply to both views. **Recent** shows the past hour, and **All** uses available history.

The dashed **0° horizon** and solid **elevation mask** on the world map are estimated visibility boundaries for a nominal GPS orbit. The mask comes from the receiver, typically 10° on this installation. Antenna obstructions and local signal conditions affect actual reception.

### Plan upcoming passes

**Upcoming GPS Passes** uses the receiver position and current or cached GPS orbital elements. Use **Load Predictions** when automatic prediction is unavailable. Select a pass to overlay its predicted path on both plots. The world map shows the next PRN and a countdown to crossing the configured elevation mask when a forecast is available.

### Check antenna coverage

Choose a history period or PRN in **Antenna Heat Map**. Tap a cell or enter its azimuth and elevation to see median relative SS and sample count. Compare cells with similar counts. **Satellite Details** lists the current PRNs, angles, and SS.

## Graphs and outage history

### Select a measurement and range

Open **Graphs**. In kiosk mode, select **Plot** to show charts. Choose measurements and a range from **5 Minutes** through **7 Days**. Time labels are UTC. The table reports the latest reading, minimum, maximum, mean, sample standard deviation, trend per hour, and sample count for available series.

- The **Relative EFC** vertical scale shows at least three decimal places. A narrower range can use extra digits to keep adjacent grid labels distinct.
- Use **TI Low-Pass** to show a filtered time-interval trace. Set **Filter Coefficient** to adjust smoothing. **TI Max (ns)** sets a symmetric display limit when entered.
- Use **Satellite Signal Strength** and the PRN selector to inspect one satellite's reception over time.
- Use **NTP History** to graph NTP minus the host clock, round-trip delay, and estimated uncertainty. It uses successful NTP polls recorded by that host.
- Use **Export CSV** to save the selected history and time range. Export the file before making changes that would remove local history.

### Investigate a GPS outage or holdover

Select **Holdover and Recovery**. Choose **GPS Outages** to show loss and restoration of a usable GPS 1 PPS reference. **All Events** also shows holdover, recovery, GPS lock, stabilization, and interruptions in monitoring. Event markers are shown on applicable measurement graphs.

The table lists the observed outage duration, time to regain lock, and time to stabilize where both endpoints are known. Stabilization means the first locked poll with frequency figure of merit 0. The monitor uses successive receiver polls, so events between samples are observed with the resolution of those polls. A monitoring interruption can leave an interval unknown.

When a matching HP diagnostic log entry is available, the table displays its reported reason. In kiosk mode, use **Newer** and **Older** to page through events and open a **Status Snapshot** where available to inspect the underlying receiver report.

> The HP diagnostic log holds up to 222 entries and stops adding entries at capacity. The software can continue timing outages. Save and verify the receiver log before clearing it. Keep the archive with the maintenance record for that receiver.

## Controls and SCPI

![Controls screen in the Windows simulator showing a read-only identity query and response](images/controls-demo.png)

### Manage the connection

Use **Scan** to refresh serial port choices, enter the port or persistent Linux path, choose **9600**, and tap **Connect**. **Poll now** requests a fresh receiver status check. **Disconnect** releases the serial port and stops retries. Select **Simulated receiver** when practicing operations on a disconnected test dashboard.

### Send a diagnostic query

1. Select **Instrument identification** in **Command preset**, or enter `*IDN?` in **Command**.
2. Turn on **Wait for a response** and tap **Send command**. Look for the HP 58503A model and firmware in **Command log**.
3. Use **Entry**, **Newer**, and **Older** to select a reply. On the kiosk, use **Previous page** and **Next page** to read long replies. Select **Include polling errors** when diagnosing failed automatic queries.

The monitor uses read-only queries for automatic polling. Manual commands that change settings, trigger actions, or consume stored state require confirmation. Check the exact command and receiver model before confirming. For commands that change settings, verify the resulting value with a subsequent read-back query.

## Troubleshooting and data

### Restore the receiver connection

- Check that the adapter appears in **Controls > Scan**, the port uses 9600 baud, and the cables match the serial interface. Only one application can own the port.
- On the Pi, check the adapter under `/dev/serial/by-id/` and verify the service user can read and write the device. If it belongs to `dialout` and access is denied, add that user to the group and sign out and back in before retrying.
- The monitor retries a missing link or a startup query that returns only an error prompt. Check **Command log** with polling errors enabled and run `*IDN?` after reconnecting to confirm the model.

### Restore Internet time or predictions

- After a restart, allow the network and DNS to come up and the next NTP poll to complete. If **Internet UTC** still shows **Source Unavailable**, check the displayed error, DNS resolution, and access to the configured time host on UDP port 123.
- If Internet UTC is available and **GPS - Internet** is unavailable, check receiver lock, GPS reference validity, and the T2 timecode details on **Time**.
- If passes are missing, verify the receiver has a position and the Pi can reach [CelesTrak](https://celestrak.org/). Use **Load Predictions** to request a forecast when needed.

### Check kiosk startup

On the Pi, check that the user service is active and the dashboard answers locally. Verify desktop auto-login and the desktop autostart entry if the service is running and Chromium did not open.

```sh
systemctl --user status gpscon-pi.service
journalctl --user -u gpscon-pi.service -b
curl -fsS http://127.0.0.1:8765/api/state
```

Run `sh ~/gpscon-pi/deploy/start-kiosk.sh` from a desktop terminal to see its startup messages. The launcher opens a dedicated Chromium profile to avoid an unlock-keyring prompt.

### Preserve history and update the software

The default database is `~/.gpscon-pi/history.sqlite3`. The orbital cache lives in the same folder. Use **Export CSV** for portable measurements. Stop the monitor before copying its database to another installation, and keep the copy before starting the service with the transferred data.

Make application and deployment edits in the Windows project, test with the simulator, then transfer verified files to the Pi. Keep the Pi's runtime history and local settings while replacing application files. Check the affected behavior on the Pi with the live receiver or touchscreen.

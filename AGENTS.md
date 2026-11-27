# Working on GPSDO Monitor

Read the [README developer handoff](README.md#developer-handoff) before changing this project. It maps features to source files, lists verification commands, and documents the HP 58503A conventions that affect the implementation.

- Use this Windows project as the source of truth. Make and test project changes here first, then deploy the tested files to `gps.local` and verify the Pi.
- Investigate Pi-specific issues on the Pi as needed. Make the reproducible fix in the Windows project first, including changes to `deploy/` and setup instructions, then apply it on the Pi and verify it with the actual hardware or desktop session.
- Run the app from the project root with `python -m gpscon_pi`. Use the isolated demo command in the README for Windows development. It supplies simulated 58503A telemetry without opening a serial port.
- Keep hardware I/O in `Monitor` and `SerialTransport`. Exercise command changes with the demo or a fake transport. Use the live receiver for hardware verification when the task calls for it.
- Follow existing API fields and storage conventions when extending a feature. Check missing telemetry, older SQLite history, and the demo path. Keep read-only telemetry separate from commands that change receiver state.
- Test through the dashboard route that users open. It serves both the Windows browser and the Raspberry Pi touchscreen. Keep static assets and script loading usable without a frontend build.
- Update the README when changing setup, deployment, or user-facing behavior. Local backups, telemetry databases, and orbital caches are runtime data.

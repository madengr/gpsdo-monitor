#!/bin/sh
set -eu

url="${GPSCON_KIOSK_URL:-http://127.0.0.1:8765/}"
runtime="${XDG_CACHE_HOME:-$HOME/.cache}/gpscon-pi"

if command -v chromium >/dev/null 2>&1; then
    browser=chromium
elif command -v chromium-browser >/dev/null 2>&1; then
    browser=chromium-browser
else
    printf '%s\n' 'Chromium is required. Install the chromium package.' >&2
    exit 1
fi

if ! command -v curl >/dev/null 2>&1; then
    printf '%s\n' 'Install curl so the kiosk can wait for the dashboard.' >&2
    exit 1
fi

attempt=1
until curl --fail --silent --max-time 2 "$url" >/dev/null; do
    if [ "$attempt" -ge 30 ]; then
        printf 'Dashboard did not respond at %s. Check gpscon-pi.service.\n' "$url" >&2
        exit 1
    fi
    attempt=$((attempt + 1))
    sleep 1
done

# Desktop auto-login can leave the system keyring locked. Run the dedicated
# kiosk profile in incognito mode without asking to unlock the keyring.
exec "$browser" --kiosk --incognito --password-store=basic --no-first-run --no-default-browser-check \
    --user-data-dir="$runtime/chromium" "$url"

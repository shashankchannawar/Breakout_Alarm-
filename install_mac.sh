#!/bin/bash
# One-time install of Zoom Room Alarm for this Mac user. No admin rights needed.
#   Install:  bash install_mac.sh
#   Remove:   bash install_mac.sh --uninstall
set -u
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/Library/Application Support/ZoomRoomAlarm"
LABEL="com.zoomroomalarm.agent"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

if [ "${1:-}" = "--uninstall" ]; then
  launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null
  rm -f "$PLIST"
  rm -rf "$DEST"
  echo "Zoom Room Alarm removed."
  exit 0
fi

PY=""
for c in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    PY="$(command -v "$c")"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.9 or newer is needed. Install it from https://www.python.org/downloads/macos/ and run: bash install_mac.sh"
  exit 1
fi
echo "Zoom Room Alarm: installing to $DEST"
echo "Using Python: $PY"

mkdir -p "$DEST" "$HOME/Library/LaunchAgents"
cp "$SRC/zoom_room_alarm.py" "$DEST/zoom_room_alarm.py"
if [ ! -x "$DEST/.venv/bin/python" ]; then
  echo "Creating a private Python environment..."
  "$PY" -m venv "$DEST/.venv" || { echo "Could not create the Python environment."; exit 1; }
fi
echo "Installing libraries (sounddevice, numpy, pyobjc, pystray, pillow)..."
"$DEST/.venv/bin/python" -m pip install -q --disable-pip-version-check --upgrade sounddevice numpy pyobjc-framework-Quartz pyobjc-framework-Cocoa pystray pillow \
  || { echo "Could not install the sound libraries. Check the internet connection and run again."; exit 1; }

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DEST/.venv/bin/python</string>
    <string>$DEST/zoom_room_alarm.py</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict>
</plist>
EOF

launchctl bootout "$DOMAIN" "$PLIST" 2>/dev/null
launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null || launchctl load "$PLIST"

echo
"$DEST/.venv/bin/python" "$DEST/zoom_room_alarm.py" --status
echo
echo "Playing a 3-second test alarm on the built-in speakers..."
"$DEST/.venv/bin/python" "$DEST/zoom_room_alarm.py" --test
cat <<MSG

Done. Zoom Room Alarm is running and will start by itself at every login.

One more step on a Mac: macOS only lets Python read Zoom's window title with the
Screen Recording permission (it does not record anything).
  1. Open System Settings > Privacy & Security > Screen & System Audio Recording.
  2. Turn on "Python" (add it with + if it is not in the list).
  3. Restart the alarm:  launchctl kickstart -k $DOMAIN/$LABEL
Check it with:  "$DEST/.venv/bin/python" "$DEST/zoom_room_alarm.py" --status

Want alerts on your phone too (free ntfy app)? Run:
  "$DEST/.venv/bin/python" "$DEST/zoom_room_alarm.py" --phone-setup
MSG

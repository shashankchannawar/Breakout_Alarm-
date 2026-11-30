# Breakout Alarm

Rings a fast, loud alarm on your laptop's **built-in speakers** (not headphones)
when someone moves you to another Zoom room while you are away from the laptop.

- Rings within about half a second of Zoom moving you.
- Only rings if you haven't touched the keyboard or mouse for 30 seconds, so moving yourself never sets it off.
- Stops as soon as you touch the keyboard or mouse, or after 90 seconds.
- Reads the room name from Zoom's window title. Nothing is sent anywhere.

## Install on Windows (one time)

1. On this page click **Code > Download ZIP**, then right-click the zip > **Extract All**.
2. Open the extracted folder and double-click **`Install on Windows.cmd`**.
   If Windows says "Windows protected your PC", click **More info > Run anyway**.
3. Wait about a minute. It installs Python if needed, then plays a 3-second beep on the
   laptop speakers. That's it: it now starts by itself at every login.

## Install on Mac (one time)

1. Click **Code > Download ZIP** and double-click the zip to unzip it.
2. Open **Terminal**, type `bash ` (with a space), drag `install_mac.sh` into the Terminal window, and press Enter.
3. You'll hear a 3-second beep. Then allow **Screen Recording** for Python (the installer prints the steps).
   macOS needs this to let Python read Zoom's window title; nothing is recorded.

Mac notes: the Mac version hasn't been tested yet. With wired headphones in a Mac's headphone
jack, macOS switches the speakers off, so the alarm can't ring on them (Bluetooth headphones and
AirPods are fine).

## Turn it on and off

A small bell icon sits in the Windows notification area (the ^ arrow next to the clock) or the Mac
menu bar. Green means on, grey with a red line means off.

- **Left-click** (Windows): switch the alarm on or off.
- **Right-click** (Mac: click): menu with **Alarm on**, **Ring laptop speakers**, **Phone alerts**,
  **Test alarm**, **Send test to phone**, **Open log** and **Close Breakout Alarm**.

Your choice is remembered. Closing it stops it until the next login (or `Start alarm.cmd`).
Tip: on Windows, drag the bell from the ^ area onto the taskbar to keep it visible.

## Alerts on your phone (optional)

The laptop can also push an urgent alert to your phone the moment you're moved
("Zoom moved you out of Breakout Room 1"), then a quieter one with the room you landed in.
It uses the free [ntfy](https://ntfy.sh) app; no account needed.

1. Install **ntfy** on your phone (Play Store or App Store).
2. Windows: double-click **`Phone setup.cmd`** in `%LOCALAPPDATA%\ZoomRoomAlarm`.
   Mac: run `~/Library/Application\ Support/ZoomRoomAlarm/.venv/bin/python ~/Library/Application\ Support/ZoomRoomAlarm/zoom_room_alarm.py --phone-setup`.
3. It shows a private topic name. In the ntfy app tap **+**, enter that topic, subscribe, and press Enter
   on the laptop to get a test alert.

Phone alerts need the laptop to be on and online. They go through ntfy's public server, so keep the
topic private. To send "a Zoom room" instead of room names, set `"include_room_names": false` in
`config.json` (next to the log). Turn phone alerts off with `--phone-off`.

## After installing

Windows files are in `%LOCALAPPDATA%\ZoomRoomAlarm`:

| File | What it does |
|---|---|
| `Test alarm.cmd` | beep for 3 seconds |
| `Stop alarm.cmd` | stop until next login |
| `Start alarm.cmd` | start again |
| `Phone setup.cmd` | set up alerts on your phone |
| `Uninstall.cmd` | remove it completely |
| `zoom_room_alarm.log` | what it saw and did |

Mac files are in `~/Library/Application Support/ZoomRoomAlarm`. Remove it with `bash install_mac.sh --uninstall`.

Settings (wait time, volume, max ring time) are at the top of `zoom_room_alarm.py`.

If it stops working after a Zoom update, run `python zoom_room_alarm.py --titles` while someone
moves you, and open an issue with the output.

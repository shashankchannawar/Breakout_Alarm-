"""Zoom Room Alarm.

Rings a fast alarm on the laptop's built-in speakers (never headphones or other
devices) when Zoom moves you to another room while you are away from the
keyboard. Works on Windows and macOS.

Zoom shows the room you are in in its meeting window title, for example
"Zoom Meeting - Breakout Room 1". When that window closes or changes
and nobody has touched the keyboard or mouse for IDLE_SECONDS, the alarm rings
straight away and keeps ringing until someone touches the keyboard or mouse.

    python zoom_room_alarm.py            watch in the background (what the installer sets up)
    python zoom_room_alarm.py --status   show speakers, current room and idle time
    python zoom_room_alarm.py --test     ring for 3 seconds
    python zoom_room_alarm.py --titles   print Zoom window titles as they change (troubleshooting)

Phone alerts (optional): the alarm can also push an alert to your phone through
the free ntfy app (https://ntfy.sh). Set it up once with
    python zoom_room_alarm.py --phone-setup
Other phone commands: --phone-test, --phone-off.
"""
import argparse
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import warnings
from logging.handlers import RotatingFileHandler

warnings.filterwarnings("ignore", category=UserWarning, module="pycaw")  # harmless device-property warnings

import numpy as np
import sounddevice as sd

# ---- settings you can change ------------------------------------------------
IDLE_SECONDS = 30       # ring only if no keyboard/mouse input for this long
ALARM_MAX_SECONDS = 90  # stop ringing after this, even if nobody comes back
ALARM_VOLUME = 1.0      # speaker volume while ringing (0.0 to 1.0); put back afterwards
POLL_SECONDS = 0.25     # how often to look at Zoom
STABLE_POLLS = 2        # a change must last this many looks (0.5 s) to count; ignores flickers
COOLDOWN_SECONDS = 15   # ignore further changes this long after an alarm
# Phone alert options live in config.json next to the log (see --phone-setup):
#   "ntfy_topic": your private topic, "ntfy_server": default https://ntfy.sh,
#   "include_room_names": true/false (false sends "a Zoom room" instead of the name)
# -----------------------------------------------------------------------------

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
if IS_WIN:
    APP_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "ZoomRoomAlarm")
else:
    APP_DIR = os.path.expanduser("~/Library/Application Support/ZoomRoomAlarm")

MEETING_PREFIXES = ("Zoom Meeting", "Zoom Webinar")
log = logging.getLogger("zoom_room_alarm")
STOP_RINGING = threading.Event()  # set by the tray menu to silence a ringing alarm


# ---- Windows: Zoom window and idle time -------------------------------------
if IS_WIN:
    import ctypes
    import ctypes.wintypes as wt

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _ENUM_PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    _MEETING_CLASS = "ConfMultiTabContentWndClass"

    def _process_name(pid):
        handle = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        buf = ctypes.create_unicode_buffer(260)
        size = wt.DWORD(260)
        _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        _kernel32.CloseHandle(handle)
        return buf.value.rsplit("\\", 1)[-1].lower()

    def _title(hwnd):
        length = _user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value

    def _is_zoom(hwnd):
        pid = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return _process_name(pid.value) == "zoom.exe"

    def current_room():
        """Title of Zoom's meeting window, or None when there is no meeting window."""
        found = {True: None, False: None}

        def callback(hwnd, _):
            cls = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, cls, 256)
            if cls.value == _MEETING_CLASS:
                title = _title(hwnd)
                if title.startswith(MEETING_PREFIXES) and _is_zoom(hwnd):
                    visible = bool(_user32.IsWindowVisible(hwnd))
                    if found[visible] is None:
                        found[visible] = title
            return True

        _user32.EnumWindows(_ENUM_PROC(callback), 0)
        return found[True] or found[False]  # the window is hidden while you share your screen

    def zoom_titles():
        titles = set()

        def callback(hwnd, _):
            if _user32.IsWindowVisible(hwnd) and _user32.GetWindowTextLengthW(hwnd) and _is_zoom(hwnd):
                titles.add(_title(hwnd))
            return True

        _user32.EnumWindows(_ENUM_PROC(callback), 0)
        return sorted(titles)

    class _LastInputInfo(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

    def idle_seconds():
        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(_LastInputInfo)
        _user32.GetLastInputInfo(ctypes.byref(info))
        return ((_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0

    def can_read_titles():
        return True

    def ask_title_permission():
        pass


# ---- macOS: Zoom window and idle time ---------------------------------------
elif IS_MAC:
    import Quartz

    def _zoom_windows():
        infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
        for info in infos:
            if info.get(Quartz.kCGWindowOwnerName) == "zoom.us":
                title = str(info.get(Quartz.kCGWindowName) or "")
                if title:
                    yield bool(info.get(Quartz.kCGWindowIsOnscreen)), title

    def current_room():
        titles = sorted({t for _, t in _zoom_windows() if t.startswith(MEETING_PREFIXES)})
        return titles[0] if titles else None

    def zoom_titles():
        return sorted({t for on_screen, t in _zoom_windows() if on_screen or t.startswith(MEETING_PREFIXES)})

    def idle_seconds():
        return float(Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType))

    def can_read_titles():
        """Reading other apps' window titles needs the Screen Recording permission."""
        try:
            return bool(Quartz.CGPreflightScreenCaptureAccess())
        except AttributeError:
            return True

    def ask_title_permission():
        try:
            Quartz.CGRequestScreenCaptureAccess()
        except AttributeError:
            pass

else:
    sys.exit("Zoom Room Alarm works on Windows and macOS only.")


# ---- built-in speakers --------------------------------------------------------
_NOT_BUILT_IN = ("headphone", "headset", "earphone", "airpods", "bluetooth", "hands-free",
                 "hdmi", "display", "usb")
_API_RANK = {"Windows WASAPI": 0, "Core Audio": 0, "Windows DirectSound": 1, "MME": 2}


def speaker_outputs():
    """Built-in speaker outputs, best first, as (index, device) pairs."""
    hostapis = sd.query_hostapis()
    found = []
    for index, dev in enumerate(sd.query_devices()):
        if dev["max_output_channels"] < 1:
            continue
        name = dev["name"].lower()
        if "speaker" not in name and "built-in output" not in name:
            continue
        api = hostapis[dev["hostapi"]]["name"]
        if api not in _API_RANK:  # skip raw driver endpoints (WDM-KS)
            continue
        combined = any(word in name for word in _NOT_BUILT_IN)  # e.g. "Speakers/Headphones": last resort
        found.append(((combined, _API_RANK[api]), index, dev))
    return [(index, dev) for _, index, dev in sorted(found, key=lambda f: f[0])]


class _SpeakersLoud:
    """Turns the chosen speakers up and unmuted while ringing, then puts them back."""

    def __init__(self, device_name):
        self.name = device_name
        self.restore = None

    def __enter__(self):
        try:
            if IS_WIN:
                self._windows()
            elif IS_MAC:
                self._mac()
        except Exception as exc:
            log.warning("could not turn the speakers up: %s", exc)
        return self

    def __exit__(self, *exc):
        if self.restore:
            try:
                self.restore()
            except Exception:
                pass

    def _windows(self):
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        enumerator = AudioUtilities.GetDeviceEnumerator()
        devices = AudioUtilities.GetAllDevices()
        prefix = self.name.split(" (")[0].lower()
        for exact in (True, False):
            for d in devices:
                friendly = d.FriendlyName or ""
                if (friendly == self.name) if exact else friendly.lower().startswith(prefix):
                    try:
                        iface = enumerator.GetDevice(d.id).Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                    except Exception:
                        continue
                    vol = cast(iface, POINTER(IAudioEndpointVolume))
                    level, muted = vol.GetMasterVolumeLevelScalar(), vol.GetMute()
                    vol.SetMute(0, None)
                    vol.SetMasterVolumeLevelScalar(float(ALARM_VOLUME), None)

                    def restore():
                        vol.SetMasterVolumeLevelScalar(float(level), None)
                        vol.SetMute(int(muted), None)

                    self.restore = restore
                    return

    def _mac(self):
        # macOS can only set the volume of the current output; do it when that is the speakers.
        if sd.query_devices(kind="output")["name"] != self.name:
            return
        settings = subprocess.run(["osascript", "-e", "get volume settings"],
                                  capture_output=True, text=True).stdout
        level = re.search(r"output volume:(\d+)", settings)
        muted = "output muted:true" in settings
        subprocess.run(["osascript", "-e", "set volume without output muted"])
        subprocess.run(["osascript", "-e", f"set volume output volume {int(ALARM_VOLUME * 100)}"])

        def restore():
            if level:
                subprocess.run(["osascript", "-e", f"set volume output volume {level.group(1)}"])
            if muted:
                subprocess.run(["osascript", "-e", "set volume with output muted"])

        self.restore = restore


def _alarm_chunk(rate, channels):
    """About one second of fast, high, continuous beeping."""
    n = int(rate * 0.09)
    t = np.arange(n) / rate
    fade = np.minimum(1.0, np.minimum(t, t[::-1]) * 400)  # 2.5 ms edges, no clicks

    def tone(freq):
        return np.tanh(3 * np.sin(2 * np.pi * freq * t)) / np.tanh(3) * fade  # slightly squared: louder

    gap = np.zeros(int(rate * 0.03))
    cycle = np.concatenate([tone(2400), gap, tone(1800), gap])  # 0.24 s
    mono = np.tile(cycle, 4) * 0.95
    return np.repeat(mono[:, None], channels, axis=1).astype(np.float32)


def ring(max_seconds=ALARM_MAX_SECONDS, stop_on_input=True):
    try:  # pick up devices plugged in or out since the script started
        sd._terminate()
        sd._initialize()
    except Exception:
        pass
    outputs = speaker_outputs()
    if not outputs:
        log.error("built-in speakers not available, so no alarm played "
                  "(on a Mac, wired headphones switch the speakers off)")
        return False
    STOP_RINGING.clear()
    started = time.time()
    for index, dev in outputs:
        rate = int(dev["default_samplerate"])
        channels = min(2, dev["max_output_channels"])
        chunk = _alarm_chunk(rate, channels)
        try:
            with _SpeakersLoud(dev["name"]), sd.OutputStream(
                    device=index, samplerate=rate, channels=channels, dtype="float32", latency="low") as stream:
                log.info("ringing on %s", dev["name"])
                while time.time() - started < max_seconds:
                    stream.write(chunk)
                    if STOP_RINGING.is_set():
                        log.info("alarm switched off; stopped ringing")
                        break
                    if stop_on_input and idle_seconds() < (time.time() - started) - 0.3:
                        log.info("keyboard or mouse touched; alarm stopped")
                        break
            return True
        except Exception as exc:
            log.warning("could not play on %s: %s", dev["name"], exc)
    return False


# ---- phone alerts (ntfy) ------------------------------------------------------
CONFIG_PATH = os.path.join(APP_DIR, "config.json")


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(config):
    os.makedirs(APP_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


def send_phone(title, message, priority="urgent", tags="rotating_light"):
    """Push an alert to the phone. Title must be plain ASCII (HTTP header)."""
    config = load_config()
    topic = config.get("ntfy_topic")
    if not topic:
        return False
    server = config.get("ntfy_server", "https://ntfy.sh").rstrip("/")
    request = urllib.request.Request(
        f"{server}/{topic}", data=message.encode("utf-8"), method="POST",
        headers={"Title": title, "Priority": priority, "Tags": tags})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            ok = response.status == 200
        log.info("phone alert sent: %s", title)
        return ok
    except Exception as exc:
        log.warning("phone alert failed: %s", exc)
        return False


def send_phone_soon(*args, **kwargs):
    threading.Thread(target=send_phone, args=args, kwargs=kwargs, daemon=True).start()


def room_label(title):
    if not load_config().get("include_room_names", True):
        return "a Zoom room"
    if title and " - " in title:
        return title.split(" - ", 1)[1]
    return "the main session"


def phone_setup():
    config = load_config()
    if not config.get("ntfy_topic"):
        config["ntfy_topic"] = "breakout-alarm-" + secrets.token_urlsafe(12).replace("-", "x").replace("_", "y")
        config.setdefault("ntfy_server", "https://ntfy.sh")
        config.setdefault("include_room_names", True)
        save_config(config)
    topic = config["ntfy_topic"]
    print("Phone alerts, one-time setup:")
    print("  1. Install the free 'ntfy' app on your phone (Play Store or App Store).")
    print("  2. In the app tap +, enter this topic exactly, and subscribe:")
    print(f"       {topic}")
    print("  3. Optional: in the app, set this topic to a loud sound / allow it to override Do Not Disturb.")
    print("Keep the topic private: anyone who knows it can see your alerts.")
    if sys.stdin is not None and sys.stdin.isatty():
        input("Press Enter once you have subscribed, to send a test alert... ")
    sent = send_phone("Breakout Alarm test", "Phone alerts work. You'll get one like this when Zoom moves you while you're away.")
    print("Test alert sent." if sent else "Could not send the test alert; check the internet connection.")


# ---- main loop --------------------------------------------------------------
def watch():
    if not can_read_titles():
        log.warning("cannot read Zoom's window title yet; asking for the Screen Recording permission")
        ask_title_permission()
    room = current_room()
    log.info("started; current room: %r", room)
    pending, seen = None, 0
    alarm = {"thread": None, "end": 0.0}
    awaiting_destination_since = None  # after a move alert, report the room you land in

    def ring_and_mark():
        try:
            ring_in_thread()
        finally:
            alarm["end"] = time.time()

    while True:
        time.sleep(POLL_SECONDS)
        now = current_room()
        if now == room:
            pending, seen = None, 0
            continue
        if now != pending:
            pending, seen = now, 1
        else:
            seen += 1
        if seen < STABLE_POLLS:
            continue
        log.info("room change: %r -> %r", room, now)
        old, room, pending, seen = room, now, None, 0
        config = load_config()
        phone_on = config.get("phone_enabled", True) and bool(config.get("ntfy_topic"))

        if now is not None and awaiting_destination_since and time.time() - awaiting_destination_since < 90:
            if phone_on:
                send_phone_soon("Arrived in a new Zoom room", f"You're now in {room_label(now)}.",
                                priority="default", tags="door")
            awaiting_destination_since = None
        if old is None:  # joining a meeting, or arriving after a move we already handled
            continue
        ringing = alarm["thread"] is not None and alarm["thread"].is_alive()
        if ringing or time.time() - alarm["end"] < COOLDOWN_SECONDS:
            continue
        if not config.get("alarm_enabled", True):
            log.info("moved, but the alarm is switched off")
            continue
        idle = idle_seconds()
        if idle < IDLE_SECONDS:
            log.info("changed while you were at the laptop (idle %.0fs): no alarm", idle)
            continue
        log.info("moved while away (idle %.0fs): alerting", idle)
        if config.get("speaker_enabled", True):
            alarm["thread"] = threading.Thread(target=ring_and_mark, daemon=True)
            alarm["thread"].start()
        else:
            alarm["end"] = time.time()
        if phone_on:
            if now is None:
                send_phone_soon("Zoom moved you", f"You were moved out of {room_label(old)}. Go back to your laptop.")
                awaiting_destination_since = time.time()
            else:
                send_phone_soon("Zoom moved you", f"You were moved from {room_label(old)} to {room_label(now)}.")


def ring_in_thread(**kwargs):
    """ring() for a background thread; the Windows speaker volume control needs COM there."""
    com = None
    if IS_WIN:
        import comtypes
        comtypes.CoInitialize()
        com = comtypes
    try:
        ring(**kwargs)
    finally:
        if com:
            com.CoUninitialize()


# ---- tray icon (Windows notification area / Mac menu bar) --------------------
def _bell_icon(on):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(46, 160, 67, 255) if on else (130, 130, 130, 255))
    white = (255, 255, 255, 255)
    d.pieslice((16, 12, 48, 44), 180, 360, fill=white)        # bell dome
    d.rectangle((16, 28, 48, 42), fill=white)                 # bell body
    d.polygon([(11, 46), (53, 46), (48, 40), (16, 40)], fill=white)  # rim
    d.ellipse((27, 46, 37, 54), fill=white)                   # clapper
    if not on:
        d.line((14, 14, 50, 50), fill=(210, 40, 40, 255), width=6)
    return img


def run_tray():
    try:
        import pystray
    except Exception as exc:
        log.warning("tray icon not available (%s); running without it", exc)
        watch()
        return

    def is_on(key):
        return bool(load_config().get(key, True))

    def has_phone():
        return bool(load_config().get("ntfy_topic"))

    def refresh(icon):
        on = is_on("alarm_enabled")
        icon.icon = _bell_icon(on)
        icon.title = "Breakout Alarm: on" if on else "Breakout Alarm: off"
        icon.update_menu()

    def toggle(key):
        def action(icon, item):
            config = load_config()
            config[key] = not config.get(key, True)
            save_config(config)
            log.info("%s switched %s from the tray", key, "on" if config[key] else "off")
            if key == "alarm_enabled" and not config[key]:
                STOP_RINGING.set()
            refresh(icon)
        return action

    def test_alarm(icon, item):
        threading.Thread(target=ring_in_thread, kwargs={"max_seconds": 3, "stop_on_input": False},
                         daemon=True).start()

    def test_phone(icon, item):
        threading.Thread(target=send_phone, args=("Breakout Alarm test", "Phone alerts work."), daemon=True).start()

    def open_log(icon, item):
        path = os.path.join(APP_DIR, "zoom_room_alarm.log")
        if IS_WIN:
            os.startfile(path)
        else:
            subprocess.run(["open", path])

    def quit_app(icon, item):
        log.info("closed from the tray")
        STOP_RINGING.set()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(lambda item: "Breakout Alarm is ON" if is_on("alarm_enabled") else "Breakout Alarm is OFF",
                         None, enabled=False),
        pystray.MenuItem("Alarm on", toggle("alarm_enabled"), checked=lambda item: is_on("alarm_enabled"),
                         default=True),
        pystray.MenuItem("Ring laptop speakers", toggle("speaker_enabled"),
                         checked=lambda item: is_on("speaker_enabled")),
        pystray.MenuItem("Phone alerts", toggle("phone_enabled"),
                         checked=lambda item: is_on("phone_enabled") and has_phone(),
                         enabled=lambda item: has_phone()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Test alarm (3 seconds)", test_alarm),
        pystray.MenuItem("Send test to phone", test_phone, enabled=lambda item: has_phone()),
        pystray.MenuItem("Open log", open_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Close Breakout Alarm", quit_app),
    )
    on = is_on("alarm_enabled")
    icon = pystray.Icon("BreakoutAlarm", _bell_icon(on), "Breakout Alarm: on" if on else "Breakout Alarm: off", menu)

    if IS_MAC:  # menu-bar only, no Dock icon
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().setActivationPolicy_(1)
        except Exception:
            pass

    def setup(icon):
        icon.visible = True
        threading.Thread(target=watch, daemon=True).start()

    icon.run(setup=setup)


def _single_instance():
    """Returns a handle to keep, or None if another copy is already watching."""
    if IS_WIN:
        handle = _kernel32.CreateMutexW(None, False, "Local\\ZoomRoomAlarm")
        return None if _kernel32.GetLastError() == 183 else handle  # 183 = already exists
    import fcntl
    lock = open(os.path.join(APP_DIR, ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return lock


def show_titles(seconds=120):
    print("Showing Zoom window titles for 2 minutes. Get someone to move you now (Ctrl+C to stop).")
    previous = None
    end = time.time() + seconds
    while time.time() < end:
        titles = zoom_titles()
        if titles != previous:
            print(time.strftime("%H:%M:%S"), titles)
            previous = titles
        time.sleep(POLL_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--status", action="store_true", help="show speakers, current room and idle time")
    parser.add_argument("--test", action="store_true", help="ring for 3 seconds")
    parser.add_argument("--titles", action="store_true", help="print Zoom window titles as they change")
    parser.add_argument("--phone-setup", action="store_true", help="set up alerts on your phone (ntfy app)")
    parser.add_argument("--phone-test", action="store_true", help="send a test alert to your phone")
    parser.add_argument("--phone-off", action="store_true", help="stop sending alerts to your phone")
    parser.add_argument("--no-tray", action="store_true", help="watch without the tray icon")
    args = parser.parse_args()

    os.makedirs(APP_DIR, exist_ok=True)
    handlers = [RotatingFileHandler(os.path.join(APP_DIR, "zoom_room_alarm.log"),
                                    maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", handlers=handlers)

    if args.status:
        outputs = speaker_outputs()
        print("speakers:", outputs[0][1]["name"] if outputs else "NOT FOUND")
        print("can read Zoom window title:", "yes" if can_read_titles() else "NO - allow Screen Recording for Python")
        print("zoom room:", current_room())
        print(f"idle: {idle_seconds():.0f}s")
        config = load_config()
        topic = config.get("ntfy_topic")
        print("alarm:", "on" if config.get("alarm_enabled", True) else "OFF (switch it on from the tray icon)")
        print("laptop speakers:", "on" if config.get("speaker_enabled", True) else "off")
        if not topic:
            print("phone alerts: not set up (run --phone-setup)")
        else:
            print("phone alerts:", "on" if config.get("phone_enabled", True) else "off", f"(ntfy topic {topic})")
        return
    if args.phone_setup:
        phone_setup()
        return
    if args.phone_test:
        print("Test alert sent." if send_phone("Breakout Alarm test", "Phone alerts work.")
              else "Not sent: run --phone-setup first, or check the internet connection.")
        return
    if args.phone_off:
        config = load_config()
        config.pop("ntfy_topic", None)
        save_config(config)
        print("Phone alerts turned off.")
        return
    if args.test:
        log.info("test alarm")
        ring(max_seconds=3, stop_on_input=False)
        return
    if args.titles:
        show_titles()
        return

    keep = _single_instance()
    if keep is None:
        return
    if args.no_tray:
        watch()
    else:
        run_tray()


if __name__ == "__main__":
    main()

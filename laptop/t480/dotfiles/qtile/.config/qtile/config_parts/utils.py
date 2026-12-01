import contextlib
import ctypes
import os
import re
import subprocess

import psutil
from libqtile import qtile
from libqtile.lazy import lazy

from .constants import BRIGHTNESS_DEVICE, WHITE

FLOAT_CENTER_RULES = {
    "mpv": (500, 280),
    "Nitrogen": (1000, 560),
}

pinned_windows = set()
_last_volume_before_mute = None
_float_states = {}
_last_minimized_by_group = {}


def run_cmd(cmd):
    try:
        return subprocess.check_output(
            cmd,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except Exception:
        return None


_x11 = ctypes.CDLL("libX11.so.6")
_x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
_x11.XOpenDisplay.restype = ctypes.c_void_p
_x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
_x11.XCloseDisplay.restype = ctypes.c_int
_x11.XkbGetState.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
_x11.XkbGetState.restype = ctypes.c_int


class _XkbState(ctypes.Structure):
    _fields_ = [
        ("group", ctypes.c_ubyte),
        ("locked_group", ctypes.c_ubyte),
        ("base_group", ctypes.c_ushort),
        ("latched_group", ctypes.c_ushort),
        ("mods", ctypes.c_ubyte),
        ("base_mods", ctypes.c_ubyte),
        ("latched_mods", ctypes.c_ubyte),
        ("locked_mods", ctypes.c_ubyte),
        ("compat_state", ctypes.c_ubyte),
        ("grab_mods", ctypes.c_ubyte),
        ("compat_grab_mods", ctypes.c_ubyte),
        ("lookup_mods", ctypes.c_ubyte),
        ("compat_lookup_mods", ctypes.c_ubyte),
        ("ptr_buttons", ctypes.c_ushort),
    ]


def keyboard_layout():
    display = _x11.XOpenDisplay(None)
    if not display:
        return "  ?"
    try:
        state = _XkbState()
        if _x11.XkbGetState(display, 0x0100, ctypes.byref(state)) == 0:
            return f"   {('us', 'ru')[state.group % 2]}"
    finally:
        _x11.XCloseDisplay(display)
    return "  ?"


def forget_window_state(wid):
    pinned_windows.discard(wid)
    _float_states.pop(wid, None)
    for group_name, stored_wid in list(_last_minimized_by_group.items()):
        if stored_wid == wid:
            _last_minimized_by_group.pop(group_name, None)


def cpu_load_percent():
    return f"  {int(psutil.cpu_percent())}%"


def mem_usage():
    return f"  {psutil.virtual_memory().percent:.0f}%"


def uparch_status():
    output = run_cmd([os.path.expanduser("~/.config/qtile/uparch.sh")])
    return output if output is not None else "!"


def tor_status():
    output = run_cmd([os.path.expanduser("~/.config/qtile/status.sh"), "tor"])
    if not output:
        return "tor: error"
    return re.sub(r"%\{.*?\}", "", output).strip()


def bluetooth_status():
    output = run_cmd(
        [
            os.path.expanduser("~/.config/qtile/rofi-bluetooth.sh"),
            "--status",
        ]
    )
    if output is None:
        return "bt: err"
    return re.sub(r"%\{.*?\}", "", output).strip()


def volume_status():
    output = run_cmd(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    if not output:
        return "  ?%"
    match = re.search(r"(\d+)%", output)
    if not match:
        return "  ?%"
    volume = int(match.group(1))
    if volume == 0:
        icon = "  "
    elif volume < 50:
        icon = "  "
    else:
        icon = "  "
    return f"{icon}  {volume}%"


def volume_up_capped(_qtile, step=5, max_percent=250):
    try:
        output = subprocess.check_output(
            ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        match = re.search(r"(\d+)%", output)
        if not match:
            return
        volume = int(match.group(1))
        new_volume = min(volume + step, max_percent)
        subprocess.check_call(
            ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{new_volume}%"],
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def toggle_mute_restore_volume(_qtile):
    global _last_volume_before_mute
    try:
        mute_output = subprocess.check_output(
            ["pactl", "get-sink-mute", "@DEFAULT_SINK@"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        is_muted = "yes" in mute_output.lower()

        if is_muted:
            subprocess.check_call(
                ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
                stderr=subprocess.DEVNULL,
            )
            if _last_volume_before_mute is not None:
                subprocess.check_call(
                    [
                        "pactl",
                        "set-sink-volume",
                        "@DEFAULT_SINK@",
                        f"{_last_volume_before_mute}%",
                    ],
                    stderr=subprocess.DEVNULL,
                )
        else:
            output = subprocess.check_output(
                ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                stderr=subprocess.DEVNULL,
                text=True,
            )
            match = re.search(r"(\d+)%", output)
            if match:
                _last_volume_before_mute = int(match.group(1))
            subprocess.check_call(
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "0%"],
                stderr=subprocess.DEVNULL,
            )
            subprocess.check_call(
                ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"],
                stderr=subprocess.DEVNULL,
            )
    except Exception:
        pass


def _brightness_sysfs(device):
    base = "/sys/class/backlight"
    if device:
        path = os.path.join(base, device)
        if os.path.isdir(path):
            return path
    try:
        entries = [d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))]
    except Exception:
        return None
    return os.path.join(base, entries[0]) if entries else None


def brightness_level():
    try:
        cmd = ["brightnessctl", "-m"]
        if BRIGHTNESS_DEVICE:
            cmd = ["brightnessctl", "-d", BRIGHTNESS_DEVICE, "-m"]
        output = subprocess.check_output(
            cmd,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        line = output.splitlines()[0]
        parts = line.split(",")
        if len(parts) >= 5:
            percent = parts[4].strip()
            if percent.endswith("%"):
                return f" {percent}"
        if len(parts) >= 4:
            current = int(parts[2])
            max_value = int(parts[3])
            if max_value > 0:
                percent = round(current / max_value * 100)
                return f" {percent}%"
    except Exception:
        pass

    try:
        sysfs_path = _brightness_sysfs(BRIGHTNESS_DEVICE)
        if not sysfs_path:
            return "  ?"
        with open(os.path.join(sysfs_path, "brightness")) as f:
            current = int(f.read().strip())
        with open(os.path.join(sysfs_path, "max_brightness")) as f:
            max_value = int(f.read().strip())
        if max_value > 0:
            percent = round(current / max_value * 100)
            return f"  {percent}%"
    except Exception:
        return "  ?"
    return "  ?"


def battery_status():
    try:
        with open("/sys/class/power_supply/BAT0/capacity") as f:
            percent = int(f.read().strip())
        with open("/sys/class/power_supply/BAT0/status") as f:
            status = f.read().strip()

        icons = ("󰁺", "󰁻", "󰁼", "󰁽", "󰁾", "󰁿", "󰂀", "󰂁", "󰂂", "󰂃")
        icon = "󰂎" if status == "Charging" else icons[min(percent // 10, 9)]
        text = f"{icon} {percent}%"
        return (
            f'<span foreground="{WHITE}">{text}</span>'
            if status in {"Charging", "Full"}
            else text
        )
    except Exception:
        return "  ?%"


def cpu_temp():
    try:
        temps = psutil.sensors_temperatures() or {}
        readings = []

        # CPU representative value (package temp).
        core_entries = temps.get("coretemp", [])
        package_temp = None
        for entry in core_entries:
            if "package" in (entry.label or "").lower() and entry.current > 0:
                package_temp = entry.current
                break
        if package_temp is None:
            core_values = [e.current for e in core_entries if e.current > 0]
            if core_values:
                package_temp = sum(core_values) / len(core_values)
        if package_temp is not None:
            readings.append(package_temp)

        # Additional laptop sensors: one representative value per source.
        for sensor_name, entries in temps.items():
            name = sensor_name.lower()
            if name in {"coretemp", "thinkpad", "acpitz"}:
                continue

            value = None
            if name.startswith("nvme"):
                for entry in entries:
                    if (entry.label or "").lower() == "composite" and entry.current > 0:
                        value = entry.current
                        break
            if value is None:
                for entry in entries:
                    if entry.current > 0:
                        value = entry.current
                        break
            if value is not None:
                readings.append(value)

        if not readings:
            # Fallback for machines where only ThinkPad/ACPI sensors are exposed.
            for source in ("thinkpad", "acpitz"):
                for entry in temps.get(source, []):
                    if entry.current > 0:
                        readings.append(entry.current)
                        break

        if readings:
            return f"\uf2c7 {round(sum(readings) / len(readings))}°C"
    except Exception:
        pass

    # Last-resort fallback when sensor backends are unavailable.
    zone_readings = []
    for zone_path in (
        "/sys/class/thermal/thermal_zone0/temp",
        "/sys/class/thermal/thermal_zone1/temp",
        "/sys/class/thermal/thermal_zone2/temp",
        "/sys/class/thermal/thermal_zone3/temp",
    ):
        try:
            with open(zone_path) as f:
                value = int(f.read().strip())
            if value > 0:
                zone_readings.append(value / 1000)
        except Exception:
            continue

    if zone_readings:
        return f"\uf2c7 {round(sum(zone_readings) / len(zone_readings))}°C"

    return "\uf2c7 --°C"


def safe_kill(qtile):
    if qtile.current_window is not None:
        qtile.current_window.kill()


def _window_wid(win):
    if getattr(win, "window", None) is not None:
        return win.window.wid
    return getattr(win, "wid", None)


def _is_minimized(win):
    return bool(getattr(win, "minimized", False))


def _restore_window(group, win):
    if win and _is_minimized(win):
        win.toggle_minimize()
    if win:
        with contextlib.suppress(Exception):
            group.focus(win, True)


def toggle_minimize_single(qtile):
    group = qtile.current_group
    if not group:
        return

    current = qtile.current_window
    if current and _is_minimized(current):
        wid = _window_wid(current)
        if wid is not None:
            _last_minimized_by_group[group.name] = wid
        _restore_window(group, current)
        return

    minimized_windows = [w for w in group.windows if _is_minimized(w)]

    tracked = None
    tracked_wid = _last_minimized_by_group.get(group.name)
    if tracked_wid is not None:
        for w in minimized_windows:
            if _window_wid(w) == tracked_wid:
                tracked = w
                break
        if tracked is None:
            _last_minimized_by_group.pop(group.name, None)

    if minimized_windows:
        win = tracked or minimized_windows[-1]
        _restore_window(group, win)
        for other in minimized_windows:
            if other is win:
                continue
            with contextlib.suppress(Exception):
                other.toggle_minimize()
        return

    if current:
        current.toggle_minimize()
        wid = _window_wid(current)
        if wid is not None:
            _last_minimized_by_group[group.name] = wid


def pin_floating_to_current_group(qtile):
    win = qtile.current_window
    if not win or not win.floating:
        return

    wid = win.window.wid
    current_group = qtile.current_group

    if wid in pinned_windows:
        pinned_windows.remove(wid)
    else:
        win.togroup(current_group.name, switch_group=False)
        pinned_windows.add(wid)


def center_float_window(client, width, height):
    screen = client.qtile.current_screen
    x = int((screen.width - width) / 2)
    y = int((screen.height - height) / 2)
    client.set_position_floating(x, y)
    client.set_size_floating(width, height)


def reset_and_center(client, width, height):
    client.set_size_floating(width, height)
    center_float_window(client, width, height)


def center_float_window_if_match(client):
    wm_class = client.window.get_wm_class()
    if not wm_class:
        return

    for cls, (w, h) in FLOAT_CENTER_RULES.items():
        if cls in wm_class:
            client.floating = True
            qtile.call_later(0.01, lambda c=client, w=w, h=h: reset_and_center(c, w, h))
            break


def custom_toggle_floating(qtile):
    win = qtile.current_window
    if not win:
        return

    wid = None
    if getattr(win, "window", None) is not None:
        wid = win.window.wid

    if win.floating:
        try:
            if wid is not None:
                _float_states[wid] = (win.get_position(), win.get_size())
        except Exception:
            pass
        win.toggle_floating()
        return

    win.toggle_floating()
    if not win.floating:
        return

    restored = False
    if wid is not None and wid in _float_states:
        (x, y), (w, h) = _float_states[wid]
        try:
            win.set_position_floating(x, y)
            win.set_size_floating(w, h)
            restored = True
        except Exception:
            pass

    if not restored:
        center_float_window_if_match(win)


@lazy.function
def drag_floating_only(qtile, x, y):
    win = qtile.current_window
    if win and win.floating:
        win.set_position_floating(x, y)


@lazy.function
def drag_start_if_floating(qtile):
    win = qtile.current_window
    if win and win.floating:
        return win.get_position()
    return (0, 0)

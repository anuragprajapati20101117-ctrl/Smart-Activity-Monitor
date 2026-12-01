import ctypes
from ctypes import wintypes
import json
import os
import sys
import queue
import random
import time
import csv
import shutil
import zipfile
import calendar as calendar_module
from datetime import date, datetime, timedelta
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

try:
    import pystray
    from PIL import Image, ImageDraw, ImageOps, ImageTk
except ImportError as error:
    raise SystemExit(
        'Smart Activity Monitor needs pystray and Pillow. Install them with:\n'
        'py -m pip install pystray pillow\n\n'
        f'Missing package: {error}'
    )

# ============================================================
# SMART ACTIVITY MONITOR V4.0 COMPLETE EDITION
# Windows 10/11 | Python 3 | Tkinter
#
# Features:
# - Foreground application tracking
# - Per-application time limits
# - Persistent daily usage history
# - Ask-before-monitoring on Windows sign-in
# - Enable/disable Windows startup
# - Start/stop controls
# - System tray background mode
# - Tray menu: show, start, stop, exit
# - Per-application three-dot quick settings
# - Independent per-app messages, MP4 videos, and video toggles
# - V4 idle-aware tracking, focus mode restrictions and break reminders
# - Weekly/monthly analytics, CSV export, ZIP backup and restore
#
# Windows startup means user sign-in, not before the login screen.
# ============================================================

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LIMITS_FILE = os.path.join(APP_DIR, "monitor_settings.json")
USAGE_FILE = os.path.join(APP_DIR, "monitor_usage.json")
ALERTS_FILE = os.path.join(APP_DIR, "monitor_alerts.json")
CALENDAR_FILE = os.path.join(APP_DIR, "monitor_calendar.json")
V4_SETTINGS_FILE = os.path.join(APP_DIR, "monitor_v4_settings.json")
BACKGROUND_FILE = os.path.join(APP_DIR, "monitor_background.json")

STARTUP_FOLDER = os.path.join(
    os.environ.get("APPDATA", ""),
    r"Microsoft\Windows\Start Menu\Programs\Startup"
)
SHORTCUT_PATH = os.path.join(
    STARTUP_FOLDER, "Smart Activity Monitor.lnk"
)

SUGGESTED_MESSAGES = [
    "Time to refocus on what matters! 🎯",
    "A little progress now makes a big difference later. 🚀",
    "Remember your goals and use your time wisely!",
    "You have reached the time limit for this application.",
    "Consider taking a short break before continuing. ☕",
    "Stay balanced: make time for learning, rest and fun!"
]

def load_alert_settings():
    data = read_json(ALERTS_FILE, {})
    if not isinstance(data, dict):
        data = {}
    messages = data.get("custom_messages", [])
    if not isinstance(messages, list):
        messages = []
    messages = [str(item).strip() for item in messages if str(item).strip()]
    video_paths = data.get("video_paths", [])
    if not isinstance(video_paths, list):
        video_paths = []
    legacy_path = str(data.get("video_path", "")).strip()
    if legacy_path and legacy_path not in video_paths:
        video_paths.append(legacy_path)
    video_paths = [str(path) for path in video_paths if str(path).strip()]
    app_messages = data.get("app_messages", {})
    if not isinstance(app_messages, dict):
        app_messages = {}
    app_messages = {
        str(app).strip().lower(): str(message).strip()
        for app, message in app_messages.items()
        if str(app).strip() and str(message).strip()
    }
    app_video_paths = data.get("app_video_paths", {})
    if not isinstance(app_video_paths, dict):
        app_video_paths = {}
    app_video_paths = {
        str(app).strip().lower(): [str(p) for p in paths if str(p).strip()]
        for app, paths in app_video_paths.items()
        if str(app).strip() and isinstance(paths, list)
    }
    app_video_enabled = data.get("app_video_enabled", {})
    if not isinstance(app_video_enabled, dict):
        app_video_enabled = {}
    app_video_enabled = {
        str(app).strip().lower(): bool(enabled)
        for app, enabled in app_video_enabled.items() if str(app).strip()
    }
    return {
        "custom_messages": messages,
        "app_messages": app_messages,
        "video_enabled": bool(data.get("video_enabled", False)),
        "video_paths": video_paths,
        "app_video_paths": app_video_paths,
        "app_video_enabled": app_video_enabled
    }


# Windows API
if os.name != "nt":
    raise RuntimeError("Smart Activity Monitor requires Windows.")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

kernel32.OpenProcess.argtypes = [
    wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD,
    wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
WM_CLOSE = 0x0010


def get_idle_seconds():
    """Return Windows input idle time in seconds; fail open if unavailable."""
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    tick = ctypes.windll.kernel32.GetTickCount()
    return max(0, (tick - info.dwTime) & 0xFFFFFFFF) / 1000.0


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def write_json(path, data):
    """Write JSON safely so an interrupted save is less likely to corrupt it."""
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4)
    os.replace(temp_path, path)


def load_limits():
    raw = read_json(LIMITS_FILE, {})
    if not isinstance(raw, dict):
        return {}

    result = {}
    for app, seconds in raw.items():
        try:
            seconds = int(seconds)
            if seconds > 0:
                result[str(app).lower()] = seconds
        except (ValueError, TypeError):
            continue
    return result


def save_limits():
    write_json(LIMITS_FILE, limits)


def load_scheduled_limits():
    data = read_json(CALENDAR_FILE, {})
    if not isinstance(data, dict):
        return {}
    result = {}
    for day, app_map in data.items():
        if not isinstance(app_map, dict):
            continue
        clean = {}
        for app, seconds in app_map.items():
            try:
                seconds = int(seconds)
                if seconds > 0:
                    clean[str(app).lower()] = seconds
            except (ValueError, TypeError):
                continue
        if clean:
            result[str(day)] = clean
    return result


def save_scheduled_limits():
    write_json(CALENDAR_FILE, scheduled_limits)


def effective_limit(app, day=None):
    day_key = (day or date.today()).isoformat()
    return scheduled_limits.get(day_key, {}).get(app, limits.get(app))


def load_usage_for_date(day):
    history = read_json(USAGE_FILE, {})
    daily = history.get(day.isoformat(), {}) if isinstance(history, dict) else {}
    if not isinstance(daily, dict):
        return {}
    result = {}
    for app, seconds in daily.items():
        try:
            result[str(app).lower()] = max(0.0, float(seconds))
        except (ValueError, TypeError):
            continue
    return result


def load_today_usage():
    data = read_json(USAGE_FILE, {})
    today = date.today().isoformat()
    daily = data.get(today, {}) if isinstance(data, dict) else {}

    if not isinstance(daily, dict):
        return {}

    result = {}
    for app, seconds in daily.items():
        try:
            result[str(app).lower()] = max(0.0, float(seconds))
        except (ValueError, TypeError):
            continue
    return result


def save_usage():
    data = read_json(USAGE_FILE, {})
    if not isinstance(data, dict):
        data = {}

    data[date.today().isoformat()] = {
        app: round(seconds, 1) for app, seconds in usage.items()
    }

    # Keep the most recent 30 days to prevent unlimited file growth.
    for old_day in sorted(data)[:-30]:
        del data[old_day]

    write_json(USAGE_FILE, data)


limits = load_limits()
scheduled_limits = load_scheduled_limits()
usage = load_today_usage()
alerted = set()
running = False
last_check = time.monotonic()
monitor_job = None
tray_icon = None
app_exiting = False
tray_commands = queue.Queue()
alert_settings = load_alert_settings()
alert_window = None

# V4 preferences are stored separately to preserve every V3 settings file.
def load_v4_settings():
    data = read_json(V4_SETTINGS_FILE, {})
    if not isinstance(data, dict):
        data = {}
    def bounded_int(key, default, maximum):
        try:
            return max(0, min(maximum, int(data.get(key, default) or 0)))
        except (TypeError, ValueError):
            return default
    raw_blocked = data.get("blocked_apps", [])
    if not isinstance(raw_blocked, list):
        raw_blocked = []
    blocked = set()
    for item in raw_blocked:
        name = str(item).strip().lower()
        if name:
            blocked.add(name if name.endswith(".exe") else name + ".exe")
    return {
        "idle_threshold": bounded_int("idle_threshold", 60, 3600),
        "break_interval": bounded_int("break_interval", 60, 480),
        "focus_mode": bool(data.get("focus_mode", False)),
        "blocked_apps": sorted(blocked),
        "close_blocked_apps": bool(data.get("close_blocked_apps", False)),
    }

v4_settings = load_v4_settings()
last_break_tick = time.monotonic()
block_prompted = set()


def get_active_app():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "Unknown"

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return "Unknown"

    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
    )
    if not handle:
        return "Unknown"

    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buffer))
        success = kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        )
        if success:
            return os.path.basename(buffer.value).lower()
        return "Unknown"
    finally:
        kernel32.CloseHandle(handle)


def format_time(seconds):
    seconds = int(seconds)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hours:02}:{minutes:02}:{secs:02}"


def save_alert_settings():
    write_json(ALERTS_FILE, alert_settings)


def play_alert_video(app):
    """Play an app-specific video; fall back to the legacy global video setting."""
    app = app.lower()
    app_paths = alert_settings.get("app_video_paths", {}).get(app, [])
    app_enabled = alert_settings.get("app_video_enabled", {}).get(app, False)

    if app_enabled and app_paths:
        video_paths = [p for p in app_paths if os.path.isfile(p)]
    else:
        video_paths = []
        # Preserve V2.2.2 global video behavior for applications not yet configured.
        if not alert_settings.get("app_video_paths", {}).get(app):
            video_paths = [
                p for p in alert_settings.get("video_paths", [])
                if os.path.isfile(p)
            ] if alert_settings.get("video_enabled") else []

    if not video_paths:
        return
    try:
        os.startfile(random.choice(video_paths))
    except OSError as error:
        messagebox.showerror("Could not open video", str(error))


def show_limit_alert(app):
    """Show a chosen message and optionally launch its popup MP4 video."""
    app_message = alert_settings.get("app_messages", {}).get(app.lower())
    available = alert_settings.get("custom_messages", []) or SUGGESTED_MESSAGES
    message = app_message or (random.choice(available) if available else (
        f"You have reached your time limit for {app}."
    ))
    messagebox.showwarning("Time limit reached", f"{app}:\n\n{message}")
    play_alert_video(app)


def refresh_message_list(listbox):
    listbox.delete(0, tk.END)
    for message in alert_settings.get("custom_messages", []):
        listbox.insert(tk.END, message)


def add_custom_message(entry, listbox):
    message = entry.get().strip()
    if not message:
        messagebox.showwarning("Empty message", "Type a message first.")
        return
    if message not in alert_settings["custom_messages"]:
        alert_settings["custom_messages"].append(message)
        save_alert_settings()
        refresh_message_list(listbox)
    entry.delete(0, tk.END)


def add_suggested_message(suggestion_list, custom_list):
    selection = suggestion_list.curselection()
    if not selection:
        messagebox.showinfo("Choose a suggestion", "Select a suggested message first.")
        return
    message = SUGGESTED_MESSAGES[selection[0]]
    if message not in alert_settings["custom_messages"]:
        alert_settings["custom_messages"].append(message)
        save_alert_settings()
        refresh_message_list(custom_list)


def delete_custom_message(listbox):
    selection = listbox.curselection()
    if not selection:
        messagebox.showinfo("Choose a message", "Select a custom message to delete.")
        return
    del alert_settings["custom_messages"][selection[0]]
    save_alert_settings()
    refresh_message_list(listbox)


def refresh_video_list(listbox):
    listbox.delete(0, tk.END)
    for path in alert_settings.get("video_paths", []):
        listbox.insert(tk.END, os.path.basename(path))

def add_alert_videos(listbox, enabled_var=None):
    paths = filedialog.askopenfilenames(
        title="Add MP4 alert videos",
        filetypes=[("MP4 video", "*.mp4"), ("All files", "*.*")]
    )
    if paths:
        for path in paths:
            if path not in alert_settings["video_paths"]:
                alert_settings["video_paths"].append(path)
        # Adding a video must not silently enable or disable playback.
        save_alert_settings()
        refresh_video_list(listbox)

def remove_alert_video(listbox):
    selection = listbox.curselection()
    if not selection:
        messagebox.showinfo("Choose a video", "Select a video to remove.")
        return
    del alert_settings["video_paths"][selection[0]]
    save_alert_settings()
    refresh_video_list(listbox)

def test_alert_video(listbox):
    selection = listbox.curselection()
    if not selection:
        messagebox.showinfo("Choose a video", "Select a video to test.")
        return
    path = alert_settings["video_paths"][selection[0]]
    if not os.path.isfile(path):
        messagebox.showwarning("Video not found", "This file no longer exists. Remove it and add it again.")
        return
    try:
        os.startfile(path)
    except OSError as error:
        messagebox.showerror("Could not open video", str(error))

def save_video_options(enabled_var):
    alert_settings["video_enabled"] = bool(enabled_var.get())
    save_alert_settings()


def add_or_update_app_message(app_entry, message_entry, app_listbox):
    app = app_entry.get().strip().lower()
    message = message_entry.get().strip()
    if not app or not message:
        messagebox.showwarning("Missing information", "Enter an application name and its custom message.")
        return
    if not app.endswith(".exe"):
        app += ".exe"
    alert_settings.setdefault("app_messages", {})[app] = message
    save_alert_settings()
    refresh_app_message_list(app_listbox)
    app_entry.delete(0, tk.END)
    message_entry.delete(0, tk.END)
    messagebox.showinfo("Application message saved", f"A custom alert message has been saved for {app}.")


def refresh_app_message_list(listbox):
    listbox.delete(0, tk.END)
    for app, message in sorted(alert_settings.get("app_messages", {}).items()):
        listbox.insert(tk.END, f"{app}  —  {message}")


def delete_app_message(listbox):
    selection = listbox.curselection()
    if not selection:
        messagebox.showinfo("Choose an application", "Select an application message to delete.")
        return
    app = sorted(alert_settings.get("app_messages", {}).items())[selection[0]][0]
    del alert_settings["app_messages"][app]
    save_alert_settings()
    refresh_app_message_list(listbox)


def show_alert_settings():
    global alert_window
    if alert_window is not None and alert_window.winfo_exists():
        alert_window.deiconify()
        alert_window.lift()
        return

    alert_window = tk.Toplevel(root)
    alert_window.title("Custom Messages & Video Alerts")
    alert_window.geometry("900x820")
    alert_window.minsize(700, 600)
    alert_window.configure(bg="#eef2f7")

    tk.Label(
        alert_window, text="CUSTOM MESSAGES & VIDEO ALERTS",
        font=("Arial", 16, "bold"), bg="#172554", fg="white", pady=14
    ).pack(fill="x")

    # Scrollable area keeps the lower MP4 controls accessible on laptop screens.
    outer = tk.Frame(alert_window, bg="#eef2f7")
    outer.pack(fill="both", expand=True)
    canvas = tk.Canvas(outer, bg="#eef2f7", highlightthickness=0)
    scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview, style="Theme.Vertical.TScrollbar")
    canvas.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)

    body = tk.Frame(canvas, bg="#eef2f7", padx=16, pady=12)
    body_window = canvas.create_window((0, 0), window=body, anchor="nw")

    def update_scroll_region(event=None):
        canvas.configure(scrollregion=canvas.bbox("all"))
        canvas.itemconfigure(body_window, width=canvas.winfo_width())

    body.bind("<Configure>", update_scroll_region)
    canvas.bind("<Configure>", update_scroll_region)

    def scroll_with_mouse(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    canvas.bind_all("<MouseWheel>", scroll_with_mouse)

    def close_alert_window():
        try:
            canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        alert_window.destroy()

    alert_window.protocol("WM_DELETE_WINDOW", close_alert_window)

    tk.Label(body, text="Your general custom messages", font=("Arial", 11, "bold"),
             bg="#eef2f7").pack(anchor="w")
    custom_list = tk.Listbox(body, height=5, font=("Arial", 10),
                             activestyle="dotbox", exportselection=False)
    custom_list.pack(fill="x", pady=(5, 8))
    refresh_message_list(custom_list)

    entry_row = tk.Frame(body, bg="#eef2f7")
    entry_row.pack(fill="x")
    message_entry = tk.Entry(entry_row, font=("Arial", 10))
    message_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
    tk.Button(entry_row, text="ADD MESSAGE", bg="#2563eb", fg="white",
              command=lambda: add_custom_message(message_entry, custom_list)).pack(side="left")
    tk.Button(body, text="DELETE SELECTED MESSAGE", bg="#64748b", fg="white",
              command=lambda: delete_custom_message(custom_list)).pack(anchor="e", pady=(7, 12))

    tk.Label(body, text="Suggested messages", font=("Arial", 11, "bold"),
             bg="#eef2f7").pack(anchor="w")
    suggestion_list = tk.Listbox(body, height=5, font=("Arial", 10),
                                 activestyle="dotbox", exportselection=False)
    for suggestion in SUGGESTED_MESSAGES:
        suggestion_list.insert(tk.END, suggestion)
    suggestion_list.pack(fill="x", pady=(5, 6))
    tk.Button(body, text="ADD SELECTED SUGGESTION TO MY MESSAGES",
              bg="#0f766e", fg="white",
              command=lambda: add_suggested_message(suggestion_list, custom_list)
              ).pack(anchor="e", pady=(0, 14))

    app_box = tk.LabelFrame(body, text="Custom message for each application",
                            bg="#eef2f7", padx=10, pady=10, font=("Arial", 10, "bold"))
    app_box.pack(fill="x", pady=(0, 12))

    tk.Label(app_box, text="Application name (example: chrome.exe)",
             bg="#eef2f7").pack(anchor="w")
    app_message_entry = tk.Entry(app_box, font=("Arial", 10))
    app_message_entry.pack(fill="x", pady=(4, 8))
    known_apps = sorted(set(usage) | set(limits))
    if known_apps:
        tk.Label(app_box, text="Currently tracked: " + ", ".join(known_apps),
                 bg="#eef2f7", fg="#64748b", wraplength=760, justify="left"
                 ).pack(anchor="w", pady=(0, 6))

    tk.Label(app_box, text="Message for this application", bg="#eef2f7").pack(anchor="w")
    app_text_entry = tk.Entry(app_box, font=("Arial", 10))
    app_text_entry.pack(fill="x", pady=(4, 8))
    app_message_list = tk.Listbox(app_box, height=5, font=("Arial", 9),
                                  activestyle="dotbox", exportselection=False)
    app_message_list.pack(fill="x", pady=(2, 7))
    refresh_app_message_list(app_message_list)

    app_button_row = tk.Frame(app_box, bg="#eef2f7")
    app_button_row.pack(fill="x")
    tk.Button(app_button_row, text="SAVE / UPDATE APPLICATION MESSAGE",
              bg="#2563eb", fg="white",
              command=lambda: add_or_update_app_message(
                  app_message_entry, app_text_entry, app_message_list
              )).pack(side="left")
    tk.Button(app_button_row, text="DELETE SELECTED", bg="#64748b", fg="white",
              command=lambda: delete_app_message(app_message_list)).pack(side="right")
    tk.Label(app_box,
             text="This message takes priority when that application reaches its time limit.",
             bg="#eef2f7", fg="#475569", wraplength=760, justify="left"
             ).pack(anchor="w", pady=(8, 0))

    video_box = tk.LabelFrame(body, text="Popup MP4 video alert", bg="#eef2f7",
                              padx=10, pady=10, font=("Arial", 10, "bold"))
    video_box.pack(fill="x", pady=4)
    video_status_label = tk.Label(
        video_box, text="", font=("Arial", 10, "bold"), bg="#eef2f7"
    )
    video_status_label.pack(anchor="w", pady=(2, 8))

    def update_video_toggle_display():
        enabled = bool(alert_settings.get("video_enabled", False))
        if enabled:
            video_status_label.config(
                text="VIDEO ALERTS: ON",
                fg="#15803d"
            )
            enable_video_button.config(state="disabled")
            disable_video_button.config(state="normal")
        else:
            video_status_label.config(
                text="VIDEO ALERTS: OFF",
                fg="#b91c1c"
            )
            enable_video_button.config(state="normal")
            disable_video_button.config(state="disabled")

    def set_video_alerts(enabled):
        alert_settings["video_enabled"] = bool(enabled)
        save_alert_settings()
        update_video_toggle_display()

    video_toggle_row = tk.Frame(video_box, bg="#eef2f7")
    video_toggle_row.pack(fill="x", pady=(0, 8))
    enable_video_button = tk.Button(
        video_toggle_row, text="ENABLE VIDEO ALERTS",
        bg="#16a34a", fg="white",
        command=lambda: set_video_alerts(True)
    )
    enable_video_button.pack(side="left", padx=(0, 8))
    disable_video_button = tk.Button(
        video_toggle_row, text="DISABLE VIDEO ALERTS",
        bg="#dc2626", fg="white",
        command=lambda: set_video_alerts(False)
    )
    disable_video_button.pack(side="left")
    update_video_toggle_display()

    video_list = tk.Listbox(video_box, height=5, font=("Arial", 9),
                            activestyle="dotbox", exportselection=False)
    video_list.pack(fill="x", pady=(6, 6))
    refresh_video_list(video_list)
    video_buttons = tk.Frame(video_box, bg="#eef2f7")
    video_buttons.pack(fill="x")
    tk.Button(video_buttons, text="ADD MP4 FILES", bg="#2563eb", fg="white",
              command=lambda: add_alert_videos(video_list, None)
              ).pack(side="left", padx=(0, 6))
    tk.Button(video_buttons, text="REMOVE SELECTED",
              command=lambda: remove_alert_video(video_list)).pack(side="left", padx=6)
    tk.Button(video_buttons, text="TEST SELECTED", bg="#2563eb", fg="white",
              command=lambda: test_alert_video(video_list)).pack(side="right")

    tk.Label(body,
             text="General custom messages are used when no application-specific message exists. "
                  "If no general messages are saved, suggested messages are used. "
                  "MP4 videos open separately using your Windows default video player.",
             bg="#eef2f7", fg="#475569", wraplength=800, justify="left"
             ).pack(anchor="w", pady=(10, 12))

    register_themed_window(alert_window)


def normalize_app_name(app):
    app = str(app).strip().lower()
    return app if app.endswith(".exe") else app + ".exe"


def open_application_settings(app):
    """Open settings dedicated to one monitored executable."""
    app = normalize_app_name(app)
    win = tk.Toplevel(root)
    win.title(f"{app} — Application Settings")
    win.geometry("620x690")
    win.minsize(540, 580)
    win.configure(bg="#eef2f7")
    win.transient(root)

    tk.Label(
        win, text=app, font=("Arial", 16, "bold"),
        bg="#172554", fg="white", pady=13
    ).pack(fill="x")

    body = tk.Frame(win, bg="#eef2f7", padx=16, pady=12)
    body.pack(fill="both", expand=True)

    # Application time limit
    limit_box = tk.LabelFrame(body, text="Time limit", bg="#eef2f7",
                              padx=10, pady=9, font=("Arial", 10, "bold"))
    limit_box.pack(fill="x", pady=(0, 10))
    tk.Label(limit_box, text="Set the daily limit (hours : minutes : seconds):",
             bg="#eef2f7").pack(anchor="w")
    time_row = tk.Frame(limit_box, bg="#eef2f7")
    time_row.pack(anchor="w", pady=5)
    current_limit = limits.get(app, 0)
    current_h, rem = divmod(int(current_limit), 3600)
    current_m, current_s = divmod(rem, 60)
    hour_entry = tk.Entry(time_row, width=5, justify="center")
    minute_entry = tk.Entry(time_row, width=5, justify="center")
    second_entry = tk.Entry(time_row, width=5, justify="center")
    for widget, value in ((hour_entry, current_h), (minute_entry, current_m),
                          (second_entry, current_s)):
        widget.insert(0, str(value))
        widget.pack(side="left", padx=3)
    for label in ("hours", "minutes", "seconds"):
        tk.Label(time_row, text=label, bg="#eef2f7").pack(side="left", padx=(0, 8))

    def save_app_limit():
        try:
            hours = int(hour_entry.get() or 0)
            minutes = int(minute_entry.get() or 0)
            seconds = int(second_entry.get() or 0)
            total_seconds = hours * 3600 + minutes * 60 + seconds
            if min(hours, minutes, seconds) < 0 or minutes > 59 or seconds > 59 or total_seconds <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid time limit",
                                 "Use hours >= 0 and minutes/seconds from 0 to 59. Total must be greater than zero.", parent=win)
            return
        limits[app] = total_seconds
        alerted.discard(app)
        save_limits()
        update_dashboard()
        messagebox.showinfo("Saved", f"Time limit saved for {app}: {format_time(total_seconds)}.", parent=win)

    tk.Button(limit_box, text="SAVE TIME LIMIT", command=save_app_limit,
              bg="#2563eb", fg="white").pack(anchor="e")

    # Application-specific message
    msg_box = tk.LabelFrame(body, text="Custom message", bg="#eef2f7",
                            padx=10, pady=9, font=("Arial", 10, "bold"))
    msg_box.pack(fill="x", pady=(0, 10))
    tk.Label(msg_box, text="Message shown when this app reaches its limit:",
             bg="#eef2f7").pack(anchor="w")
    msg_entry = tk.Entry(msg_box, font=("Arial", 10))
    msg_entry.pack(fill="x", pady=5)
    msg_entry.insert(0, alert_settings.get("app_messages", {}).get(app, ""))

    def save_app_message():
        message = msg_entry.get().strip()
        if message:
            alert_settings.setdefault("app_messages", {})[app] = message
        else:
            alert_settings.setdefault("app_messages", {}).pop(app, None)
        save_alert_settings()
        messagebox.showinfo("Saved", f"Message settings saved for {app}.", parent=win)

    tk.Button(msg_box, text="SAVE MESSAGE", command=save_app_message,
              bg="#2563eb", fg="white").pack(anchor="e")

    # Application-specific video controls
    video_box = tk.LabelFrame(body, text="Video alert for this application",
                              bg="#eef2f7", padx=10, pady=9,
                              font=("Arial", 10, "bold"))
    video_box.pack(fill="both", expand=True)

    app_video_paths = alert_settings.setdefault("app_video_paths", {}).setdefault(app, [])
    app_video_enabled = alert_settings.setdefault("app_video_enabled", {})
    status = tk.Label(video_box, text="", bg="#eef2f7",
                      font=("Arial", 10, "bold"))
    status.pack(anchor="w", pady=(0, 5))

    def update_status():
        enabled = app_video_enabled.get(app, False)
        status.config(text=f"VIDEO ALERT: {'ON' if enabled else 'OFF'}",
                      fg="#15803d" if enabled else "#b91c1c")
        on_button.config(state="disabled" if enabled else "normal")
        off_button.config(state="normal" if enabled else "disabled")

    def set_app_video(enabled):
        app_video_enabled[app] = bool(enabled)
        save_alert_settings()
        update_status()

    toggle_row = tk.Frame(video_box, bg="#eef2f7")
    toggle_row.pack(fill="x", pady=(0, 6))
    on_button = tk.Button(toggle_row, text="ENABLE", bg="#16a34a", fg="white",
                          command=lambda: set_app_video(True))
    on_button.pack(side="left", padx=(0, 6))
    off_button = tk.Button(toggle_row, text="DISABLE", bg="#dc2626", fg="white",
                           command=lambda: set_app_video(False))
    off_button.pack(side="left")
    update_status()

    video_list = tk.Listbox(video_box, height=5, exportselection=False)
    video_list.pack(fill="both", expand=True, pady=5)

    def refresh_app_videos():
        video_list.delete(0, tk.END)
        for path in app_video_paths:
            video_list.insert(tk.END, os.path.basename(path))

    def add_app_videos():
        paths = filedialog.askopenfilenames(
            parent=win, title=f"Add MP4 videos for {app}",
            filetypes=[("MP4 video", "*.mp4"), ("All files", "*.*")]
        )
        for path in paths:
            if path not in app_video_paths:
                app_video_paths.append(path)
        save_alert_settings()
        refresh_app_videos()

    def remove_app_video():
        selection = video_list.curselection()
        if not selection:
            messagebox.showinfo("Select a video", "Choose a video to remove.", parent=win)
            return
        del app_video_paths[selection[0]]
        save_alert_settings()
        refresh_app_videos()

    def test_app_video():
        selection = video_list.curselection()
        if not selection:
            messagebox.showinfo("Select a video", "Choose a video to test.", parent=win)
            return
        path = app_video_paths[selection[0]]
        if not os.path.isfile(path):
            messagebox.showwarning("Video not found", "This video file no longer exists.", parent=win)
            return
        try:
            os.startfile(path)
        except OSError as error:
            messagebox.showerror("Could not open video", str(error), parent=win)

    refresh_app_videos()
    video_buttons = tk.Frame(video_box, bg="#eef2f7")
    video_buttons.pack(fill="x", pady=(4, 0))
    tk.Button(video_buttons, text="ADD MP4", command=add_app_videos,
              bg="#2563eb", fg="white").pack(side="left", padx=(0, 5))
    tk.Button(video_buttons, text="REMOVE", command=remove_app_video).pack(side="left")
    tk.Button(video_buttons, text="TEST SELECTED", command=test_app_video,
              bg="#0f766e", fg="white").pack(side="right")

    register_themed_window(win)


def show_app_menu(event):
    """Show the three-dot menu for the application row under the pointer."""
    row_id = tree.identify_row(event.y)
    column = tree.identify_column(event.x)
    if not row_id:
        return
    values = tree.item(row_id, "values")
    if not values:
        return
    app = values[0]
    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Configure Custom Message",
                     command=lambda: open_application_settings(app))
    menu.add_command(label="Configure Video Alert",
                     command=lambda: open_application_settings(app))
    menu.add_separator()
    menu.add_command(label="Change Time Limit",
                     command=lambda: open_application_settings(app))
    menu.add_command(label="Application Settings",
                     command=lambda: open_application_settings(app))
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()


def update_dashboard():
    for item in tree.get_children():
        tree.delete(item)

    apps = (set(usage) | set(limits) | set(alert_settings.get("app_messages", {}))
            | set(alert_settings.get("app_video_paths", {}))
            | set(scheduled_limits.get(date.today().isoformat(), {})))
    for app in sorted(apps):
        limit = effective_limit(app)
        remaining = max(0, int(limit - usage.get(app, 0))) if limit is not None else None
        tree.insert(
            "",
            tk.END,
            values=(
                app,
                format_time(usage.get(app, 0)),
                format_time(limit) if limit is not None else "Not set",
                format_time(remaining) if remaining is not None else "—",
                "⋮"
            )
        )

    total = sum(usage.values())
    total_label.config(text=f"Today's tracked usage: {format_time(total)}")
    try:
        refresh_visual_overview()
    except (NameError, tk.TclError):
        pass



def open_calendar_window():
    """Calendar for daily usage history and date-specific application limits."""
    win = tk.Toplevel(root)
    win.title("Usage Calendar & Scheduled Limits")
    win.geometry("850x700")
    win.minsize(760, 620)
    win.configure(bg="#eef2f7")
    selected_day = [date.today()]
    shown_month = [date.today().replace(day=1)]

    header = tk.Frame(win, bg="#172554")
    header.pack(fill="x")
    tk.Label(header, text="USAGE CALENDAR & SCHEDULED LIMITS",
             font=("Arial", 16, "bold"), bg="#172554", fg="white", pady=13).pack()

    content = tk.Frame(win, bg="#eef2f7", padx=14, pady=12)
    content.pack(fill="both", expand=True)
    left = tk.LabelFrame(content, text="Calendar", bg="#eef2f7", padx=8, pady=8)
    left.pack(side="left", fill="both", expand=True, padx=(0, 10))
    right = tk.Frame(content, bg="#eef2f7")
    right.pack(side="left", fill="both", expand=True)

    month_bar = tk.Frame(left, bg="#eef2f7")
    month_bar.pack(fill="x")
    month_title = tk.Label(month_bar, text="", font=("Arial", 13, "bold"), bg="#eef2f7")
    month_title.pack(side="left", expand=True)
    day_grid = tk.Frame(left, bg="#eef2f7")
    day_grid.pack(fill="both", expand=True, pady=8)

    selected_label = tk.Label(right, text="", font=("Arial", 12, "bold"), bg="#eef2f7")
    selected_label.pack(anchor="w", pady=(0, 6))
    history_box = tk.LabelFrame(right, text="Usage on selected date", bg="#eef2f7", padx=8, pady=8)
    history_box.pack(fill="both", expand=True, pady=(0, 10))
    history_list = tk.Listbox(history_box, height=8, font=("Consolas", 9), exportselection=False)
    history_list.pack(fill="both", expand=True)
    tk.Label(history_box, text="Usage history is retained for the most recent 30 days.",
             bg="#eef2f7", fg="#64748b", wraplength=330, justify="left").pack(anchor="w", pady=(5, 0))

    schedule_box = tk.LabelFrame(right, text="Schedule a limit for this date", bg="#eef2f7", padx=8, pady=8)
    schedule_box.pack(fill="x")
    tk.Label(schedule_box, text="Application executable (example: chrome.exe)", bg="#eef2f7").pack(anchor="w")
    schedule_app = tk.Entry(schedule_box)
    schedule_app.pack(fill="x", pady=(3, 7))
    tk.Label(schedule_box, text="Time limit: hours : minutes : seconds", bg="#eef2f7").pack(anchor="w")
    schedule_row = tk.Frame(schedule_box, bg="#eef2f7")
    schedule_row.pack(anchor="w", pady=5)
    sh = tk.Entry(schedule_row, width=5, justify="center")
    sm = tk.Entry(schedule_row, width=5, justify="center")
    ss = tk.Entry(schedule_row, width=5, justify="center")
    for entry, label in ((sh, "hours"), (sm, "min"), (ss, "sec")):
        entry.pack(side="left", padx=(0, 3))
        tk.Label(schedule_row, text=label, bg="#eef2f7").pack(side="left", padx=(0, 8))

    scheduled_list = tk.Listbox(schedule_box, height=5, font=("Consolas", 9), exportselection=False)
    scheduled_list.pack(fill="x", pady=5)

    def refresh_selected_date():
        day = selected_day[0]
        selected_label.config(text=day.strftime("%A, %d %B %Y"))
        history_list.delete(0, tk.END)
        day_usage = load_usage_for_date(day)
        if day_usage:
            for app, seconds_used in sorted(day_usage.items()):
                history_list.insert(tk.END, f"{app[:22]:22} {format_time(seconds_used)}")
        else:
            history_list.insert(tk.END, "No recorded usage for this date.")
        scheduled_list.delete(0, tk.END)
        day_schedules = scheduled_limits.get(day.isoformat(), {})
        if day_schedules:
            for app, seconds_limit in sorted(day_schedules.items()):
                scheduled_list.insert(tk.END, f"{app} — {format_time(seconds_limit)}")
        else:
            scheduled_list.insert(tk.END, "No date-specific limits scheduled.")

    def choose_day(day):
        selected_day[0] = day
        refresh_calendar()
        refresh_selected_date()

    def shift_month(delta):
        current = shown_month[0]
        index = current.year * 12 + current.month - 1 + delta
        year, month0 = divmod(index, 12)
        shown_month[0] = date(year, month0 + 1, 1)
        refresh_calendar()

    tk.Button(month_bar, text="‹", width=3, command=lambda: shift_month(-1)).pack(side="left")
    tk.Button(month_bar, text="›", width=3, command=lambda: shift_month(1)).pack(side="right")

    def refresh_calendar():
        for child in day_grid.winfo_children():
            child.destroy()
        month = shown_month[0]
        month_title.config(text=month.strftime("%B %Y"))
        for col, name in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")):
            tk.Label(day_grid, text=name, bg="#dbeafe", font=("Arial", 9, "bold"),
                     width=5, pady=5).grid(row=0, column=col, sticky="nsew", padx=1, pady=1)
        weeks = calendar_module.monthcalendar(month.year, month.month)
        for row, week in enumerate(weeks, start=1):
            for col, number in enumerate(week):
                if not number:
                    tk.Label(day_grid, text="", bg="#eef2f7", width=5, pady=7).grid(
                        row=row, column=col, sticky="nsew", padx=1, pady=1)
                    continue
                day = date(month.year, month.month, number)
                is_selected = day == selected_day[0]
                has_schedule = bool(scheduled_limits.get(day.isoformat()))
                label = str(number) + (" •" if has_schedule else "")
                bg = "#2563eb" if is_selected else ("#dcfce7" if day == date.today() else "white")
                fg = "white" if is_selected else "#172554"
                tk.Button(day_grid, text=label, width=5, pady=6, bg=bg, fg=fg,
                          relief="flat", command=lambda d=day: choose_day(d)).grid(
                              row=row, column=col, sticky="nsew", padx=1, pady=1)
        for col in range(7):
            day_grid.grid_columnconfigure(col, weight=1)
        # Calendar cells are recreated on month changes; keep them themed too.
        apply_window_theme(win)

    def save_schedule():
        app = normalize_app_name(schedule_app.get())
        if not schedule_app.get().strip():
            messagebox.showwarning("Missing application", "Enter an application name.", parent=win)
            return
        try:
            hours, minutes, seconds = int(sh.get() or 0), int(sm.get() or 0), int(ss.get() or 0)
            total = hours * 3600 + minutes * 60 + seconds
            if min(hours, minutes, seconds) < 0 or minutes > 59 or seconds > 59 or total <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid time", "Use hours >= 0 and minutes/seconds from 0 to 59; total must be positive.", parent=win)
            return
        day_key = selected_day[0].isoformat()
        scheduled_limits.setdefault(day_key, {})[app] = total
        save_scheduled_limits()
        if selected_day[0] == date.today():
            alerted.discard(app)
            update_dashboard()
        refresh_calendar()
        refresh_selected_date()
        messagebox.showinfo("Schedule saved", f"{format_time(total)} scheduled for {app} on {day_key}.", parent=win)

    def remove_schedule():
        selection = scheduled_list.curselection()
        if not selection:
            messagebox.showinfo("Select a schedule", "Select a scheduled limit to remove.", parent=win)
            return
        day_key = selected_day[0].isoformat()
        items = sorted(scheduled_limits.get(day_key, {}).items())
        app = items[selection[0]][0]
        del scheduled_limits[day_key][app]
        if not scheduled_limits[day_key]:
            del scheduled_limits[day_key]
        save_scheduled_limits()
        if selected_day[0] == date.today():
            update_dashboard()
        refresh_calendar()
        refresh_selected_date()

    buttons = tk.Frame(schedule_box, bg="#eef2f7")
    buttons.pack(fill="x", pady=(3, 0))
    tk.Button(buttons, text="SAVE DATE LIMIT", command=save_schedule,
              bg="#2563eb", fg="white").pack(side="left")
    tk.Button(buttons, text="REMOVE SELECTED", command=remove_schedule,
              bg="#64748b", fg="white").pack(side="right")

    refresh_calendar()
    refresh_selected_date()
    register_themed_window(win)


def update_startup_button():
    if startup_enabled():
        theme_colors = THEMES.get(current_theme_name, THEMES["Modern Ivory"])
        startup_button.config(
            text="Disable Windows Startup", bg=theme_colors["danger"], fg="white"
        )
        startup_status.config(text="Windows startup: ENABLED", fg=theme_colors["success"])
    else:
        theme_colors = THEMES.get(current_theme_name, THEMES["Modern Ivory"])
        startup_button.config(
            text="Enable Windows Startup", bg=theme_colors["accent"], fg=theme_colors["text"]
        )
        startup_status.config(text="Windows startup: DISABLED", fg=theme_colors["muted"])


def startup_enabled():
    return os.path.exists(SHORTCUT_PATH)


def enable_startup():
    try:
        os.makedirs(STARTUP_FOLDER, exist_ok=True)
        from win32com.client import Dispatch

        # Use pythonw.exe when available so startup does not open a console.
        python_exe = sys.executable
        pythonw_exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if os.path.exists(pythonw_exe):
            python_exe = pythonw_exe

        shell = Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(SHORTCUT_PATH)
        shortcut.TargetPath = python_exe
        shortcut.Arguments = f'"{os.path.abspath(__file__)}" --startup'
        shortcut.WorkingDirectory = APP_DIR
        shortcut.Description = "Smart Activity Monitor"
        shortcut.save()

        update_startup_button()
        messagebox.showinfo(
            "Startup enabled",
            "Smart Activity Monitor will launch when you sign in to Windows "
            "and ask whether you want to start monitoring."
        )
    except ImportError:
        messagebox.showerror(
            "Missing package",
            "Windows shortcut support needs pywin32.\n\n"
            "Open Command Prompt and run:\n"
            "py -m pip install pywin32"
        )
    except Exception as error:
        messagebox.showerror("Startup error", str(error))


def disable_startup():
    try:
        if os.path.exists(SHORTCUT_PATH):
            os.remove(SHORTCUT_PATH)
        update_startup_button()
        messagebox.showinfo(
            "Startup disabled",
            "The program will no longer launch automatically when you sign in."
        )
    except OSError as error:
        messagebox.showerror("Startup error", str(error))


def toggle_startup():
    if startup_enabled():
        disable_startup()
    else:
        enable_startup()


def add_limit():
    app = app_entry.get().strip().lower()
    if not app:
        messagebox.showwarning("Missing application", "Enter an application name.")
        return
    if not app.endswith(".exe"):
        app += ".exe"
    try:
        hours = int(hour_entry_main.get() or 0)
        minutes = int(minute_entry_main.get() or 0)
        seconds = int(second_entry_main.get() or 0)
        total_seconds = hours * 3600 + minutes * 60 + seconds
        if min(hours, minutes, seconds) < 0 or minutes > 59 or seconds > 59 or total_seconds <= 0:
            raise ValueError
    except ValueError:
        messagebox.showerror("Invalid time limit",
                             "Enter hours >= 0 and minutes/seconds from 0 to 59. Total must be greater than zero.")
        return

    limits[app] = total_seconds
    alerted.discard(app)
    save_limits()
    app_entry.delete(0, tk.END)
    hour_entry_main.delete(0, tk.END)
    minute_entry_main.delete(0, tk.END)
    second_entry_main.delete(0, tk.END)
    update_dashboard()


def remove_selected_limit():
    selection = tree.selection()
    if not selection:
        messagebox.showinfo(
            "Select an application",
            "Select an application in the dashboard first."
        )
        return

    values = tree.item(selection[0], "values")
    app = values[0]
    if app in limits:
        del limits[app]
        alerted.discard(app)
        save_limits()
        update_dashboard()
    else:
        messagebox.showinfo(
            "No limit set", f"No time limit is set for {app}."
        )


def monitor():
    global last_check, monitor_job, last_break_tick

    monitor_job = None
    if not running:
        return

    now = time.monotonic()
    elapsed = min(max(now - last_check, 0), 3)
    last_check = now
    idle_seconds = get_idle_seconds() if v4_settings.get("idle_threshold", 0) else 0
    app = get_active_app()
    is_idle = bool(v4_settings.get("idle_threshold", 0) and idle_seconds >= v4_settings["idle_threshold"])

    # Do not count idle time, this monitor, or failed process lookups.
    if not is_idle and app.lower() not in ("unknown", "python.exe", "pythonw.exe"):
        blocked = set(v4_settings.get("blocked_apps", []))
        if v4_settings.get("focus_mode") and app.lower() in blocked:
            if app.lower() not in block_prompted:
                block_prompted.add(app.lower())
                close_it = False
                if v4_settings.get("close_blocked_apps"):
                    close_it = messagebox.askyesno("Focus mode", f"{app} is on your focus-mode block list.\n\nWould you like Windows to close this window? Save your work first.")
                else:
                    messagebox.showwarning("Focus mode", f"{app} is on your focus-mode block list.")
                if close_it:
                    hwnd = user32.GetForegroundWindow()
                    if hwnd:
                        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            # Do not accrue usage for an app marked as restricted.
        else:
            usage[app.lower()] = usage.get(app.lower(), 0.0) + elapsed
            if (effective_limit(app.lower()) is not None
                    and usage[app.lower()] >= effective_limit(app.lower())
                    and app.lower() not in alerted):
                alerted.add(app.lower())
                show_limit_alert(app.lower())

        interval = int(v4_settings.get("break_interval", 0))
        if interval and now - last_break_tick >= interval * 60:
            last_break_tick = now
            messagebox.showinfo("Break reminder", "You've been active for a while. Consider taking a short break, stretching and resting your eyes.")
    elif is_idle:
        last_break_tick = now

    active_text = "Idle" if is_idle else app
    active_label.config(text=f"Active application: {active_text}")
    update_dashboard()
    save_usage()
    monitor_job = root.after(1000, monitor)


def start_monitoring():
    global running, last_check

    if running:
        return

    running = True
    last_check = time.monotonic()
    status_label.config(text="MONITORING: ON", fg="green")
    monitor()


def stop_monitoring():
    global running, monitor_job

    running = False
    if monitor_job is not None:
        try:
            root.after_cancel(monitor_job)
        except tk.TclError:
            pass
        monitor_job = None

    save_usage()
    status_label.config(text="MONITORING: OFF", fg="red")
    active_label.config(text="Active application: Monitoring stopped")


def reset_usage():
    if messagebox.askyesno(
        "Reset today's statistics",
        "Are you sure you want to reset today's tracked usage?"
    ):
        usage.clear()
        alerted.clear()
        save_usage()
        update_dashboard()
        messagebox.showinfo(
            "Reset complete", "Today's usage statistics have been reset."
        )


def ask_start_monitoring():
    answer = messagebox.askyesno(
        "Smart Activity Monitor",
        "Windows has started.\n\n"
        "Would you like to start monitoring now?"
    )
    if answer:
        start_monitoring()
    else:
        status_label.config(
            text="MONITORING: OFF (waiting for your choice)", fg="#b45309"
        )


def hide_to_tray():
    """Hide the dashboard but keep the monitor running in the system tray."""
    save_usage()
    root.withdraw()


def show_dashboard(icon=None, item=None):
    """Queue a dashboard request from the tray thread."""
    tray_commands.put("show")


def tray_start(icon=None, item=None):
    """Queue Start; Tkinter work is handled by the main GUI thread."""
    tray_commands.put("start")


def tray_stop(icon=None, item=None):
    """Queue Stop; Tkinter work is handled by the main GUI thread."""
    tray_commands.put("stop")


def exit_app(icon=None, item=None):
    """Queue a full exit request from the tray thread."""
    tray_commands.put("exit")


def process_tray_commands():
    """Run tray requests safely on Tkinter's main thread."""
    while True:
        try:
            command = tray_commands.get_nowait()
        except queue.Empty:
            break

        if command == "show":
            _show_dashboard()
        elif command == "start":
            start_monitoring()
        elif command == "stop":
            stop_monitoring()
        elif command == "exit":
            _exit_app()
            return

    if not app_exiting:
        root.after(100, process_tray_commands)


def _show_dashboard():
    root.deiconify()
    root.lift()
    try:
        root.focus_force()
    except tk.TclError:
        pass


def _exit_app():
    global app_exiting
    if app_exiting:
        return
    app_exiting = True
    stop_monitoring()
    if tray_icon is not None:
        try:
            tray_icon.stop()
        except Exception:
            pass
    root.destroy()


def create_tray_image():
    """Create a simple blue monitor icon without needing an external image."""
    image = Image.new("RGB", (64, 64), (23, 37, 84))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((9, 9, 55, 43), radius=5, fill=(219, 234, 254))
    draw.rectangle((14, 14, 50, 37), fill=(37, 99, 235))
    draw.rectangle((28, 44, 36, 51), fill=(219, 234, 254))
    draw.rounded_rectangle((20, 51, 44, 56), radius=2, fill=(219, 234, 254))
    return image


def start_tray():
    global tray_icon
    menu = pystray.Menu(
        pystray.MenuItem("Open Dashboard", show_dashboard, default=True),
        pystray.MenuItem("Start Monitoring", tray_start),
        pystray.MenuItem("Stop Monitoring", tray_stop),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Exit Smart Activity Monitor", exit_app)
    )
    tray_icon = pystray.Icon(
        "SmartActivityMonitor",
        create_tray_image(),
        "Smart Activity Monitor",
        menu
    )
    tray_icon.run_detached()



class RoundedButton(tk.Canvas):
    """A compact, theme-aware rounded button drawn on a Canvas."""
    def __init__(self, master, text, command=None, role="button", **kwargs):
        self.label = text
        self.command = command
        self.role = role
        self.base_bg = kwargs.pop("bg", "#E8EDE7")
        self.base_fg = kwargs.pop("fg", "#244C3A")
        self.active_bg = kwargs.pop("activebackground", "#D9E8DC")
        self.font = kwargs.pop("font", ("Segoe UI", 9, "bold"))
        self.padx = kwargs.pop("padx", 16)
        self.pady = kwargs.pop("pady", 10)
        self.radius = kwargs.pop("radius", 14)
        self.hover = False
        super().__init__(master, height=kwargs.pop("height", 42),
                         highlightthickness=0, bd=0, bg=master.cget("bg"),
                         cursor="hand2", **kwargs)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._invoke)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._draw()

    def _rounded_rect(self, x1, y1, x2, y2, r, fill):
        r = max(2, min(r, (x2-x1)//2, (y2-y1)//2))
        points = [x1+r,y1, x2-r,y1, x2,y1, x2,y1+r,
                  x2,y2-r, x2,y2, x2-r,y2, x1+r,y2,
                  x1,y2, x1,y2-r, x1,y1+r, x1,y1]
        self.create_polygon(points, smooth=True, splinesteps=24, fill=fill, outline="")

    def _draw(self):
        if not self.winfo_exists(): return
        self.delete("all")
        w = max(self.winfo_width(), 80)
        h = max(self.winfo_height(), 36)
        fill = self.active_bg if self.hover else self.base_bg
        self._rounded_rect(1, 1, w-1, h-1, self.radius, fill)
        self.create_text(w/2, h/2, text=self.label, fill=self.base_fg,
                         font=self.font, width=max(40, w-self.padx*2),
                         justify="center")

    def _invoke(self, _event=None):
        if callable(self.command): self.command()

    def _enter(self, _event=None):
        self.hover = True; self._draw()

    def _leave(self, _event=None):
        self.hover = False; self._draw()

    def set_palette(self, bg, fg, active):
        self.base_bg, self.base_fg, self.active_bg = bg, fg, active
        try:
            tk.Canvas.configure(self, bg=self.master.cget("bg"))
        except tk.TclError:
            pass
        self._draw()

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict): kw.update(cnf)
        bg = kw.pop("bg", kw.pop("background", None))
        fg = kw.pop("fg", kw.pop("foreground", None))
        active = kw.pop("activebackground", None)
        kw.pop("activeforeground", None)  # Canvas has no activeforeground option.
        if bg is not None: self.base_bg = bg
        if fg is not None: self.base_fg = fg
        if active is not None: self.active_bg = active
        if "text" in kw: self.label = kw.pop("text")
        if "command" in kw: self.command = kw.pop("command")
        if kw:
            return super().configure(**kw)
        self._draw()

    config = configure


# -------------------- Main window: V3.0 themed dashboard --------------------

THEME_FILE = os.path.join(APP_DIR, "monitor_theme.json")

def load_theme_name():
    data = read_json(THEME_FILE, {})
    if isinstance(data, dict):
        saved = data.get("theme")
        # Migrate existing V3.0 theme names without losing the user's preference.
        aliases = {
            "Calm Cream": "Modern Ivory",
            "Futuristic": "Midnight",
            "Modern Ivory": "Modern Ivory",
            "Soft Sunrise": "Soft Sunrise",
            "Glacier Blue": "Glacier Blue",
            "Midnight": "Midnight"
        }
        if saved in aliases:
            return aliases[saved]
    return "Modern Ivory"


def save_theme_name(name):
    write_json(THEME_FILE, {"theme": name})


THEMES = {
    "Soft Sunrise": {
        "bg": "#F4F0E6", "card": "#FFFDF7", "header": "#F8EBC7",
        "text": "#272A2D", "muted": "#7B7C79", "border": "#E8DFC9",
        "accent": "#E9C94E", "button": "#F5EBD1", "button_text": "#343434",
        "soft_button": "#F5EBD1", "danger": "#B85C50", "success": "#D9B83D",
        "entry": "#FFFEFA", "tree_bg": "#FFFDF7", "tree_alt": "#F8F4E9",
        "tree_selected": "#F6E6A8", "tree_selected_text": "#343434",
        "progress": "#E9C94E", "glow": "#F6E6A8"
    },
    "Glacier Blue": {
        "bg": "#EAF5F6", "card": "#F9FEFE", "header": "#D8F1F3",
        "text": "#202B32", "muted": "#71838A", "border": "#D2E7E9",
        "accent": "#54CFE2", "button": "#E0F3F5", "button_text": "#20343B",
        "soft_button": "#D7EEF1", "danger": "#C45F61", "success": "#35B9CB",
        "entry": "#FFFFFF", "tree_bg": "#F9FEFE", "tree_alt": "#EDF8F9",
        "tree_selected": "#CDEFF3", "tree_selected_text": "#20343B",
        "progress": "#54CFE2", "glow": "#BDEBF0"
    },
    "Modern Ivory": {
        "bg": "#F5F3EB", "card": "#FFFFFF", "header": "#E9EEE7",
        "text": "#343B35", "muted": "#78847A", "border": "#DCE3D9",
        "accent": "#244C3A", "button": "#E8EDE7", "button_text": "#244C3A",
        "soft_button": "#D9E8DC", "danger": "#B85C50", "success": "#477A5B",
        "entry": "#FBFCFA", "tree_bg": "#FFFFFF", "tree_alt": "#F4F7F2",
        "tree_selected": "#D9E8DC", "tree_selected_text": "#244C3A",
        "progress": "#477A5B", "glow": "#D9E8DC"
    },
    "Midnight": {
        "bg": "#111A18", "card": "#1B2924", "header": "#20352C",
        "text": "#EDF4EF", "muted": "#91A69A", "border": "#30463B",
        "accent": "#65C995", "button": "#294237", "button_text": "#EDF4EF",
        "soft_button": "#294237", "danger": "#E47770", "success": "#65C995",
        "entry": "#14211C", "tree_bg": "#1B2924", "tree_alt": "#22332B",
        "tree_selected": "#355C48", "tree_selected_text": "#FFFFFF",
        "progress": "#65C995", "glow": "#477A5B"
    }
}

current_theme_name = load_theme_name()
if current_theme_name not in THEMES:
    current_theme_name = "Modern Ivory"
theme_widgets = {"background": [], "card": [], "header": [], "header_text": [],
                 "header_muted": [], "label": [], "muted": [], "button": [],
                 "primary": [], "danger": [], "success": [], "entry": []}


def remember(widget, role):
    theme_widgets.setdefault(role, []).append(widget)
    return widget



# Secondary-window theme registry. All Toplevel windows share the active palette.
themed_windows = []


def register_themed_window(window):
    """Register and immediately theme a secondary window and its descendants."""
    if window not in themed_windows:
        themed_windows.append(window)
    apply_window_theme(window)
    return window


def _theme_widget_tree(widget):
    """Apply the active palette by Tk widget type without changing widget behavior."""
    palette_now = THEMES[current_theme_name]
    try:
        if not widget.winfo_exists():
            return
        kind = widget.winfo_class()
        try:
            old_bg = str(widget.cget("bg")).lower()
        except (tk.TclError, TypeError):
            old_bg = ""

        if kind in ("Toplevel", "Frame", "Canvas"):
            if kind == "Canvas" and not isinstance(widget, RoundedButton):
                widget.configure(
                    bg=palette_now["bg"], highlightbackground=palette_now["border"]
                )
            else:
                mapped = {
                    "#172554": palette_now["header"],
                    "#10182b": palette_now["header"],
                    "#eef2f7": palette_now["bg"],
                }
                widget.configure(bg=mapped.get(old_bg, palette_now["bg"]))
        elif kind == "LabelFrame":
            widget.configure(
                bg=palette_now["card"], fg=palette_now["text"],
                highlightbackground=palette_now["border"]
            )
        elif kind == "Label":
            if old_bg in ("#172554", "#10182b"):
                bg = palette_now["header"]
            elif old_bg in ("#dbeafe", "#e9e1cc"):
                bg = palette_now["header"]
            elif old_bg in ("#eef2f7", "#f3efdf", "#ffffff", "white"):
                try:
                    parent_kind = widget.master.winfo_class()
                    parent_bg = str(widget.master.cget("bg")).lower()
                except (tk.TclError, AttributeError):
                    parent_kind, parent_bg = "", ""
                if parent_kind == "LabelFrame":
                    bg = palette_now["card"]
                elif parent_bg in ("#172554", "#10182b", palette_now["header"].lower()):
                    bg = palette_now["header"]
                elif parent_bg in ("#ffffff", "#fffcf4", "#121b30", palette_now["card"].lower()):
                    bg = palette_now["card"]
                else:
                    bg = palette_now["bg"]
            else:
                try:
                    parent_bg = str(widget.master.cget("bg")).lower()
                except (tk.TclError, AttributeError):
                    parent_bg = ""
                bg = palette_now["header"] if parent_bg in ("#172554", "#10182b") else (
                    palette_now["card"] if parent_bg in ("#ffffff", "#fffcf4", "#121b30", palette_now["card"].lower())
                    else palette_now["bg"]
                )
            try:
                old_fg = str(widget.cget("fg")).lower()
            except tk.TclError:
                old_fg = ""
            fg = palette_now["muted"] if old_fg in (
                "#64748b", "#475569", "#8ea6c8", "#777363"
            ) else palette_now["text"]
            widget.configure(bg=bg, fg=fg)
        elif kind == "Button":
            old = old_bg
            if old in ("#2563eb", "#0f766e", "#e9c95e"):
                bg, fg = palette_now["accent"], (
                    "#FFFFFF" if current_theme_name == "Midnight" else "#FFFFFF"
                )
            elif old in ("#16a34a", "#15803d", "#477a5b"):
                bg, fg = palette_now["success"], "#FFFFFF"
            elif old in ("#dc2626", "#b91c1c", "#a94f46"):
                bg, fg = palette_now["danger"], "#FFFFFF"
            elif old in ("#64748b", "#e9e1cc", "#1b2942"):
                bg, fg = palette_now["soft_button"], palette_now["text"]
            elif old in ("#2563eb",):
                bg, fg = palette_now["accent"], "#FFFFFF"
            else:
                bg, fg = palette_now["button"], palette_now["button_text"]
            widget.configure(
                bg=bg, fg=fg, activebackground=palette_now["glow"],
                activeforeground=palette_now["text"],
                highlightbackground=palette_now["border"],
                relief="flat", bd=0, cursor="hand2"
            )
        elif kind == "Entry":
            widget.configure(
                bg=palette_now["entry"], fg=palette_now["text"],
                insertbackground=palette_now["text"],
                highlightbackground=palette_now["border"],
                highlightcolor=palette_now["accent"],
                relief="flat", bd=0
            )
        elif kind == "Listbox":
            widget.configure(
                bg=palette_now["entry"], fg=palette_now["text"],
                selectbackground=palette_now["tree_selected"],
                selectforeground=palette_now["tree_selected_text"],
                highlightbackground=palette_now["border"],
                relief="flat", bd=0
            )
        elif kind == "Menu":
            widget.configure(
                bg=palette_now["card"], fg=palette_now["text"],
                activebackground=palette_now["accent"],
                activeforeground=palette_now["text"],
                selectcolor=palette_now["accent"]
            )
    except tk.TclError:
        pass

    try:
        children = widget.winfo_children()
    except tk.TclError:
        children = []
    for child in children:
        _theme_widget_tree(child)


def apply_window_theme(window):
    """Repaint a complete secondary window using the currently selected theme."""
    try:
        if window.winfo_exists():
            window.configure(bg=THEMES[current_theme_name]["bg"])
            _theme_widget_tree(window)
    except tk.TclError:
        pass


def apply_theme(name=None, persist=True):
    global current_theme_name
    if name in THEMES:
        current_theme_name = name
    palette = THEMES[current_theme_name]

    for widget in theme_widgets.get("background", []):
        try: widget.configure(bg=palette["bg"])
        except tk.TclError: pass
    for widget in theme_widgets.get("card", []):
        try:
            widget.configure(bg=dashboard_glass_color(palette["card"]), fg=palette["text"],
                             highlightbackground=palette["border"])
        except tk.TclError:
            try: widget.configure(bg=palette["card"])
            except tk.TclError: pass
    for widget in theme_widgets.get("header", []):
        try: widget.configure(bg=palette["header"])
        except tk.TclError: pass
    for widget in theme_widgets.get("header_text", []):
        try: widget.configure(bg=palette["header"], fg=palette["text"])
        except tk.TclError: pass
    for widget in theme_widgets.get("header_muted", []):
        try: widget.configure(bg=palette["header"], fg=palette["muted"])
        except tk.TclError: pass
    for widget in theme_widgets.get("label", []):
        try: widget.configure(bg=dashboard_glass_color(palette["card"]), fg=palette["text"])
        except tk.TclError: pass
    for widget in theme_widgets.get("muted", []):
        try: widget.configure(bg=dashboard_glass_color(palette["card"]), fg=palette["muted"])
        except tk.TclError: pass
    for widget in theme_widgets.get("button", []):
        try:
            if isinstance(widget, RoundedButton):
                widget.set_palette(palette["button"], palette["button_text"], palette["glow"])
            else:
                widget.configure(bg=palette["button"], fg=palette["button_text"],
                                 activebackground=palette["accent"],
                                 activeforeground=palette["text"])
        except tk.TclError: pass
    for widget in theme_widgets.get("primary", []):
        try:
            if isinstance(widget, RoundedButton):
                widget.set_palette(palette["accent"], palette["text"], palette["glow"])
            else:
                widget.configure(bg=palette["accent"], fg=palette["text"],
                                 activebackground=palette["glow"],
                                 activeforeground=palette["text"])
        except tk.TclError: pass
    for widget in theme_widgets.get("danger", []):
        try:
            if isinstance(widget, RoundedButton):
                widget.set_palette(palette["danger"], "#FFFFFF", palette["glow"])
            else:
                widget.configure(bg=palette["danger"], fg="#FFFFFF",
                                 activebackground=palette["glow"])
        except tk.TclError: pass
    for widget in theme_widgets.get("success", []):
        try:
            if isinstance(widget, RoundedButton):
                widget.set_palette(palette["success"], "#FFFFFF", palette["glow"])
            else:
                widget.configure(bg=palette["success"], fg="#FFFFFF",
                                 activebackground=palette["glow"])
        except tk.TclError: pass
    for widget in theme_widgets.get("entry", []):
        try: widget.configure(bg=palette["entry"], fg=palette["text"],
                              insertbackground=palette["text"],
                              highlightbackground=palette["border"],
                              highlightcolor=palette["accent"])
        except tk.TclError: pass

    root.configure(bg=palette["bg"])
    try:
        render_dashboard_background()
    except (NameError, tk.TclError):
        pass
    # Repaint every open secondary window, including dialogs already on screen.
    alive_windows = []
    for themed_window in themed_windows:
        try:
            if themed_window.winfo_exists():
                apply_window_theme(themed_window)
                alive_windows.append(themed_window)
        except tk.TclError:
            pass
    themed_windows[:] = alive_windows

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("Monitor.Treeview", background=palette["tree_bg"],
                    foreground=palette["text"], fieldbackground=palette["tree_bg"],
                    rowheight=31, borderwidth=0, font=("Segoe UI", 10))
    style.configure("Monitor.Treeview.Heading", background=palette["header"],
                    foreground=palette["text"], relief="flat",
                    font=("Segoe UI", 9, "bold"), padding=(8, 8))
    style.map("Monitor.Treeview", background=[("selected", palette["tree_selected"])],
              foreground=[("selected", palette["tree_selected_text"])])
    style.configure("Theme.TCombobox", fieldbackground=palette["entry"],
                    background=palette["card"], foreground=palette["text"],
                    arrowcolor=palette["text"], padding=5)
    style.map("Theme.TCombobox",
              fieldbackground=[("readonly", palette["entry"])],
              foreground=[("readonly", palette["text"])],
              selectbackground=[("readonly", palette["tree_selected"])],
              selectforeground=[("readonly", palette["tree_selected_text"])])
    style.configure("Theme.Vertical.TScrollbar",
                    background=palette["card"], troughcolor=palette["bg"],
                    arrowcolor=palette["muted"], bordercolor=palette["border"])
    style.configure("Theme.Horizontal.TScrollbar",
                    background=palette["card"], troughcolor=palette["bg"],
                    arrowcolor=palette["muted"], bordercolor=palette["border"])
    try:
        theme_choice.configure(style="Theme.TCombobox")
        theme_choice.set(current_theme_name)
    except (NameError, tk.TclError):
        pass
    try:
        tree.tag_configure("even", background=palette["tree_bg"])
        tree.tag_configure("odd", background=palette["tree_alt"])
    except (NameError, tk.TclError):
        pass
    if persist:
        save_theme_name(current_theme_name)


def on_theme_selected(event=None):
    apply_theme(theme_choice.get())



# -------------------- V4: analytics, focus tools, backup --------------------
def save_v4_settings():
    write_json(V4_SETTINGS_FILE, v4_settings)


def open_v4_settings():
    win = tk.Toplevel(root)
    win.title("V4 Focus & Monitoring Settings")
    win.geometry("620x590")
    win.minsize(540, 500)
    win.transient(root)
    body = tk.Frame(win, padx=18, pady=16)
    body.pack(fill="both", expand=True)
    tk.Label(body, text="FOCUS, IDLE DETECTION & APP BLOCKING",
             font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(0, 12))

    tk.Label(body, text="Idle threshold (seconds; 0 disables idle detection)").pack(anchor="w")
    idle_entry = tk.Entry(body)
    idle_entry.insert(0, str(v4_settings["idle_threshold"]))
    idle_entry.pack(fill="x", pady=(3, 10))
    tk.Label(body, text="Break reminder interval (minutes; 0 disables reminders)").pack(anchor="w")
    break_entry = tk.Entry(body)
    break_entry.insert(0, str(v4_settings["break_interval"]))
    break_entry.pack(fill="x", pady=(3, 10))

    focus_var = tk.BooleanVar(value=v4_settings["focus_mode"])
    tk.Checkbutton(body, text="Enable focus mode app restrictions", variable=focus_var).pack(anchor="w", pady=4)
    tk.Label(body, text="Blocked applications (comma-separated executable names)").pack(anchor="w")
    blocked_entry = tk.Entry(body)
    blocked_entry.insert(0, ", ".join(v4_settings["blocked_apps"]))
    blocked_entry.pack(fill="x", pady=(3, 8))
    close_var = tk.BooleanVar(value=v4_settings["close_blocked_apps"])
    tk.Checkbutton(body, text="After warning, offer to close the blocked app window", variable=close_var).pack(anchor="w", pady=4)
    tk.Label(body, text=("Safety note: restrictions are advisory. Closing uses the normal Windows window-close "
                         "message (not forced process termination); save your work first."),
             wraplength=550, justify="left", fg="#64748b").pack(anchor="w", pady=(8, 14))

    def save():
        try:
            idle = int(idle_entry.get().strip() or 0)
            interval = int(break_entry.get().strip() or 0)
            if not 0 <= idle <= 3600 or not 0 <= interval <= 480:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid settings", "Idle must be 0–3600 seconds and break interval 0–480 minutes.", parent=win)
            return
        v4_settings.update({
            "idle_threshold": idle,
            "break_interval": interval,
            "focus_mode": bool(focus_var.get()),
            "blocked_apps": sorted({normalize_app_name(x) for x in blocked_entry.get().split(",") if x.strip()}),
            "close_blocked_apps": bool(close_var.get()),
        })
        block_prompted.clear()
        save_v4_settings()
        messagebox.showinfo("Saved", "V4 focus and monitoring settings saved.", parent=win)
        win.destroy()
    tk.Button(body, text="SAVE SETTINGS", command=save, padx=14, pady=8).pack(anchor="e")
    register_themed_window(win)


def open_analytics_window():
    win = tk.Toplevel(root)
    win.title("Usage Analytics & Reports")
    win.geometry("850x650")
    win.minsize(700, 540)
    win.transient(root)
    body = tk.Frame(win, padx=16, pady=14)
    body.pack(fill="both", expand=True)
    tk.Label(body, text="USAGE ANALYTICS", font=("Segoe UI", 15, "bold")).pack(anchor="w")
    period = tk.StringVar(value="7 days")
    bar = tk.Frame(body)
    bar.pack(fill="x", pady=10)
    tk.Label(bar, text="Report period:").pack(side="left")
    choice = ttk.Combobox(bar, textvariable=period, values=("7 days", "30 days"), state="readonly", width=12)
    choice.pack(side="left", padx=8)
    summary = tk.Label(body, text="", font=("Segoe UI", 10, "bold"))
    summary.pack(anchor="w", pady=(0, 8))
    chart = tk.Canvas(body, height=330, highlightthickness=0)
    chart.pack(fill="both", expand=True)
    detail = tk.Text(body, height=7, wrap="none", font=("Consolas", 9))
    detail.pack(fill="x", pady=(8, 10))

    def draw(event=None):
        days = 7 if period.get() == "7 days" else 30
        today = date.today()
        points = []
        for offset in range(days - 1, -1, -1):
            day = today - timedelta(days=offset)
            vals = load_usage_for_date(day)
            points.append((day, sum(vals.values()), vals))
        total = sum(x[1] for x in points)
        average = total / days if days else 0
        summary.config(text=f"Total: {format_time(total)}     Daily average: {format_time(average)}     Days: {days}")
        chart.delete("all")
        w = max(chart.winfo_width(), 400)
        h = max(chart.winfo_height(), 250)
        left, right, top, bottom = 48, 16, 18, 42
        maxv = max([x[1] for x in points] + [60])
        chart.create_line(left, top, left, h-bottom, fill="#87948b")
        chart.create_line(left, h-bottom, w-right, h-bottom, fill="#87948b")
        slot = (w-left-right) / max(1, days)
        for i, (day, seconds, _) in enumerate(points):
            bh = (h-top-bottom) * seconds / maxv
            x0 = left + i*slot + max(1, slot*0.16)
            x1 = left + (i+1)*slot - max(1, slot*0.16)
            chart.create_rectangle(x0, h-bottom-bh, x1, h-bottom, fill="#3b8060", outline="")
            if days == 7 or i % 5 == 0 or i == days-1:
                chart.create_text((x0+x1)/2, h-bottom+14, text=day.strftime("%d %b"), fill="#64748b", font=("Segoe UI", 8))
        detail.delete("1.0", tk.END)
        detail.insert(tk.END, "DATE         TOTAL        TOP APPLICATIONS\n")
        detail.insert(tk.END, "-"*72 + "\n")
        for day, seconds, vals in points:
            top_apps = ", ".join(f"{a} ({format_time(v)})" for a,v in sorted(vals.items(), key=lambda z:z[1], reverse=True)[:3]) or "—"
            detail.insert(tk.END, f"{day.isoformat()}  {format_time(seconds)}  {top_apps}\n")
    choice.bind("<<ComboboxSelected>>", draw)
    chart.bind("<Configure>", draw)
    draw()
    register_themed_window(win)


def export_usage_csv():
    path = filedialog.asksaveasfilename(parent=root, title="Export usage report", defaultextension=".csv",
                                        filetypes=[("CSV report", "*.csv")], initialfile="smart_activity_usage.csv")
    if not path:
        return
    history = read_json(USAGE_FILE, {})
    try:
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["Date", "Application", "Usage seconds", "Usage HH:MM:SS"])
            for day, apps in sorted(history.items()):
                if isinstance(apps, dict):
                    for app, seconds in sorted(apps.items()):
                        writer.writerow([day, app, round(float(seconds), 1), format_time(seconds)])
        messagebox.showinfo("Export complete", f"Usage report exported to:\n{path}")
    except (OSError, ValueError) as error:
        messagebox.showerror("Export failed", str(error))


def backup_data():
    path = filedialog.asksaveasfilename(parent=root, title="Create settings and history backup",
        defaultextension=".zip", filetypes=[("ZIP backup", "*.zip")],
        initialfile=f"SmartActivityMonitor_backup_{date.today().isoformat()}.zip")
    if not path:
        return
    files = [LIMITS_FILE, USAGE_FILE, ALERTS_FILE, CALENDAR_FILE, THEME_FILE, V4_SETTINGS_FILE]
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in files:
                if os.path.isfile(item):
                    archive.write(item, os.path.basename(item))
        messagebox.showinfo("Backup created", f"Backup saved to:\n{path}")
    except OSError as error:
        messagebox.showerror("Backup failed", str(error))


def restore_data_backup():
    path = filedialog.askopenfilename(parent=root, title="Restore Smart Activity Monitor backup",
        filetypes=[("ZIP backup", "*.zip")])
    if not path:
        return
    allowed = {os.path.basename(x): x for x in [LIMITS_FILE, USAGE_FILE, ALERTS_FILE, CALENDAR_FILE, THEME_FILE, V4_SETTINGS_FILE]}
    if not messagebox.askyesno("Confirm restore", "Restore settings and history from this backup? Current matching files will be replaced."):
        return
    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = archive.namelist()
            if not names or any(name not in allowed for name in names):
                raise ValueError("The archive contains unexpected files and was not restored.")
            for name in names:
                # Validate JSON before replacing the live settings file.
                payload = archive.read(name)
                json.loads(payload.decode("utf-8"))
                target = allowed[name]
                temp = target + ".restore.tmp"
                with open(temp, "wb") as f:
                    f.write(payload)
                os.replace(temp, target)
        messagebox.showinfo("Restore complete", "Backup restored. Restart the application to reload all settings and history.")
    except (OSError, ValueError, zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as error:
        messagebox.showerror("Restore failed", str(error))


def backup_restore_menu():
    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Create backup ZIP", command=backup_data)
    menu.add_command(label="Restore from backup ZIP", command=restore_data_backup)
    try:
        menu.tk_popup(backup_button.winfo_rootx(), backup_button.winfo_rooty() + backup_button.winfo_height())
    finally:
        menu.grab_release()



# -------------------- Image backgrounds & theme appearance --------------------
BUILTIN_BACKGROUNDS = ["Aurora", "Ocean", "Sunset", "Midnight Geometry", "Soft Minimal"]

def load_background_settings():
    data = read_json(BACKGROUND_FILE, {})
    if not isinstance(data, dict):
        data = {}
    preset = data.get("preset", "Aurora")
    if preset not in BUILTIN_BACKGROUNDS:
        preset = "Aurora"
    try:
        opacity = max(0, min(85, int(data.get("overlay", 32))))
    except (TypeError, ValueError):
        opacity = 32
    path = str(data.get("image_path", ""))
    if path and not os.path.isfile(path):
        path = ""
    try:
        panel_opacity = max(20, min(100, int(data.get("panel_opacity", 72))))
    except (TypeError, ValueError):
        panel_opacity = 72
    return {"preset": preset, "image_path": path, "overlay": opacity, "panel_opacity": panel_opacity, "enabled": bool(data.get("enabled", True))}

background_settings = load_background_settings()
background_photo = None
background_canvas = None
background_image_item = None


def save_background_settings():
    write_json(BACKGROUND_FILE, background_settings)


def dashboard_glass_color(base_color):
    """Blend dashboard cards with the selected wallpaper to simulate glass."""
    try:
        opacity = max(20, min(100, int(background_settings.get("panel_opacity", 72)))) / 100.0
        path = background_settings.get("image_path", "")
        if path and os.path.isfile(path):
            sample = Image.open(path).convert("RGB")
        else:
            sample = create_builtin_background(background_settings.get("preset", "Aurora"), (96, 64))
        sample.thumbnail((32, 32))
        pixels = list(sample.getdata())
        wallpaper = tuple(sum(px[i] for px in pixels) // max(1, len(pixels)) for i in range(3))
        base = tuple(int(base_color[i:i+2], 16) for i in (1, 3, 5))
        mixed = tuple(int(wallpaper[i] * (1-opacity) + base[i] * opacity) for i in range(3))
        return "#%02X%02X%02X" % mixed
    except Exception:
        return base_color


def apply_dashboard_opacity():
    palette_now = THEMES[current_theme_name]
    glass = dashboard_glass_color(palette_now["card"])
    for role in ("card", "label", "muted"):
        for widget in theme_widgets.get(role, []):
            try:
                widget.configure(bg=glass)
            except tk.TclError:
                pass


def create_builtin_background(name, size):
    """Create attractive built-in wallpapers locally; no downloads required."""
    width, height = max(640, size[0]), max(420, size[1])
    palettes = {
        "Aurora": ((7, 20, 38), (25, 92, 91), (104, 74, 143)),
        "Ocean": ((4, 35, 62), (13, 111, 133), (70, 166, 164)),
        "Sunset": ((53, 35, 75), (180, 91, 91), (244, 174, 113)),
        "Midnight Geometry": ((10, 18, 42), (29, 55, 92), (68, 91, 133)),
        "Soft Minimal": ((210, 221, 216), (172, 197, 190), (224, 205, 183)),
    }
    top, middle, bottom = palettes.get(name, palettes["Aurora"])
    image = Image.new("RGB", (width, height))
    pix = image.load()
    for y in range(height):
        t = y / max(1, height - 1)
        if t < 0.58:
            q = t / 0.58
            a, b = top, middle
        else:
            q = (t - 0.58) / 0.42
            a, b = middle, bottom
        color = tuple(int(a[i] * (1-q) + b[i] * q) for i in range(3))
        for x in range(width):
            pix[x, y] = color
    draw = ImageDraw.Draw(image, "RGBA")
    if name == "Aurora":
        for i, color in enumerate(((78, 220, 177, 35), (114, 142, 255, 30), (205, 118, 220, 25))):
            x = int(width * (0.25 + i * 0.25))
            draw.ellipse((x-width*.34, height*.12+i*25, x+width*.34, height*.95), fill=color)
    elif name == "Ocean":
        for i in range(9):
            y = int(height * (0.48 + i * .065))
            draw.arc((-width*.2, y-45, width*1.2, y+65), 0, 180, fill=(190, 235, 235, 32), width=3)
    elif name == "Sunset":
        x, y, r = int(width*.76), int(height*.32), int(min(width,height)*.17)
        draw.ellipse((x-r, y-r, x+r, y+r), fill=(255, 221, 168, 85))
        for i in range(6):
            y = int(height*.72 + i*height*.045)
            draw.line((0, y, width, y-20), fill=(255, 225, 195, 24), width=3)
    elif name == "Midnight Geometry":
        for i in range(13):
            x = int(width * (i/12))
            draw.line((x, 0, width-x*.35, height), fill=(150, 185, 235, 22), width=2)
        for r in range(90, int(max(width,height)*.8), 110):
            draw.ellipse((width*.68-r, height*.45-r, width*.68+r, height*.45+r), outline=(130, 170, 230, 25), width=2)
    else:
        draw.ellipse((width*.68, -height*.18, width*1.12, height*.38), fill=(255,255,255,45))
        draw.ellipse((-width*.18, height*.62, width*.3, height*1.18), fill=(255,255,255,30))
    return image


def render_dashboard_background():
    global background_photo
    if background_canvas is None or not background_canvas.winfo_exists():
        return
    width = max(1, background_canvas.winfo_width())
    height = max(1, background_canvas.winfo_height())
    try:
        path = background_settings.get("image_path", "")
        if path and os.path.isfile(path):
            source = Image.open(path).convert("RGB")
        else:
            source = create_builtin_background(background_settings.get("preset", "Aurora"), (width, height))
        resampling = getattr(Image, "Resampling", Image).LANCZOS
        image = ImageOps.fit(source, (width, height), method=resampling)
        if background_settings.get("enabled", True):
            tint = THEMES[current_theme_name]["bg"]
            tint_rgb = tuple(int(tint[i:i+2], 16) for i in (1, 3, 5))
            overlay = Image.new("RGB", image.size, tint_rgb)
            image = Image.blend(image, overlay, background_settings.get("overlay", 32) / 100)
        else:
            image = Image.new("RGB", image.size, THEMES[current_theme_name]["bg"])
        background_photo = ImageTk.PhotoImage(image)
        background_canvas.itemconfigure(background_image_item, image=background_photo)
        background_canvas.tag_lower(background_image_item)
    except Exception as error:
        print(f"Background image could not be rendered: {error}")
        background_canvas.configure(bg=THEMES[current_theme_name]["bg"])


def choose_background_image():
    path = filedialog.askopenfilename(
        parent=root, title="Choose dashboard background image",
        filetypes=[("Image files", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")]
    )
    if path:
        background_settings["image_path"] = path
        background_settings["enabled"] = True
        save_background_settings()
        render_dashboard_background()


def open_background_settings():
    win = tk.Toplevel(root)
    win.title("Background Images & Theme")
    win.geometry("470x390")
    win.resizable(False, False)
    win.configure(bg=THEMES[current_theme_name]["bg"])
    palette_now = THEMES[current_theme_name]
    body = tk.Frame(win, bg=palette_now["bg"], padx=22, pady=18)
    body.pack(fill="both", expand=True)
    tk.Label(body, text="DASHBOARD BACKGROUND", font=("Segoe UI", 13, "bold"),
             bg=palette_now["bg"], fg=palette_now["text"]).pack(anchor="w")
    tk.Label(body, text="Choose a built-in wallpaper or use your own photo.",
             bg=palette_now["bg"], fg=palette_now["muted"]).pack(anchor="w", pady=(3, 14))
    tk.Label(body, text="Built-in background", bg=palette_now["bg"], fg=palette_now["text"]).pack(anchor="w")
    preset_var = tk.StringVar(value=background_settings["preset"])
    preset_box = ttk.Combobox(body, textvariable=preset_var, values=BUILTIN_BACKGROUNDS,
                              state="readonly", style="Theme.TCombobox")
    preset_box.pack(fill="x", pady=(4, 10))
    tk.Button(body, text="Choose my own image…", command=choose_background_image,
              bg=palette_now["button"], fg=palette_now["button_text"], relief="flat", padx=10, pady=7).pack(anchor="w")
    image_status = tk.Label(body, text=(os.path.basename(background_settings["image_path"]) or "Using built-in wallpaper"),
                            bg=palette_now["bg"], fg=palette_now["muted"])
    image_status.pack(anchor="w", pady=(5, 13))
    tk.Label(body, text="Dashboard panel transparency (20–100%)",
             bg=palette_now["bg"], fg=palette_now["text"]).pack(anchor="w", pady=(0, 2))
    panel_opacity_var = tk.IntVar(value=background_settings.get("panel_opacity", 72))
    panel_value = tk.Label(body, text=f"{panel_opacity_var.get()}% solid",
                           bg=palette_now["bg"], fg=palette_now["muted"])
    panel_value.pack(anchor="e")
    def preview_panel_opacity(value):
        background_settings["panel_opacity"] = int(float(value))
        panel_value.configure(text=f"{int(float(value))}% solid")
        apply_dashboard_opacity()
        save_background_settings()
    tk.Scale(body, from_=20, to=100, orient="horizontal", variable=panel_opacity_var,
             command=preview_panel_opacity, bg=palette_now["bg"], fg=palette_now["text"],
             highlightthickness=0, troughcolor=palette_now["border"],
             activebackground=palette_now["accent"]).pack(fill="x", pady=(0, 8))
    tk.Label(body, text="Theme colour overlay (keeps text readable)",
             bg=palette_now["bg"], fg=palette_now["text"]).pack(anchor="w")
    opacity_var = tk.IntVar(value=background_settings["overlay"])
    opacity_scale = tk.Scale(body, from_=0, to=85, orient="horizontal", variable=opacity_var,
                             bg=palette_now["bg"], fg=palette_now["text"], highlightthickness=0,
                             troughcolor=palette_now["border"], activebackground=palette_now["accent"])
    opacity_scale.pack(fill="x")
    enabled_var = tk.BooleanVar(value=background_settings["enabled"])
    tk.Checkbutton(body, text="Show background image", variable=enabled_var,
                   bg=palette_now["bg"], fg=palette_now["text"], activebackground=palette_now["bg"],
                   selectcolor=palette_now["card"]).pack(anchor="w", pady=(2, 10))

    def apply_and_close():
        background_settings.update({"preset": preset_var.get(), "overlay": int(opacity_var.get()),
                                    "panel_opacity": int(panel_opacity_var.get()),
                                    "enabled": bool(enabled_var.get())})
        save_background_settings()
        render_dashboard_background()
        win.destroy()

    def reset_background():
        background_settings.update({"preset": "Aurora", "image_path": "", "overlay": 32, "panel_opacity": 72, "enabled": True})
        save_background_settings()
        render_dashboard_background()
        win.destroy()

    actions = tk.Frame(body, bg=palette_now["bg"])
    actions.pack(fill="x", pady=(8, 0))
    tk.Button(actions, text="Reset", command=reset_background, bg=palette_now["button"],
              fg=palette_now["button_text"], relief="flat", padx=12, pady=7).pack(side="left")
    tk.Button(actions, text="Apply", command=apply_and_close, bg=palette_now["accent"],
              fg="#FFFFFF", relief="flat", padx=18, pady=7).pack(side="right")
    register_themed_window(win)


root = tk.Tk()
root.title("Smart Activity Monitor V4.2 — Background & Theme Edition")
root.geometry("1280x900")
root.minsize(1040, 760)
root.configure(bg=THEMES[current_theme_name]["bg"])
root.option_add("*Font", ("Segoe UI", 10))

palette = THEMES[current_theme_name]

# Header
header = remember(tk.Frame(root, bg=palette["header"], height=82), "header")
header.pack(fill="x", padx=18, pady=(16, 10))
header.pack_propagate(False)
brand_area = remember(tk.Frame(header, bg=palette["header"]), "header")
brand_area.pack(side="left", padx=22, pady=12)
remember(tk.Label(brand_area, text="SMART ACTIVITY MONITOR",
                  font=("Segoe UI", 19, "bold"), bg=palette["header"],
                  fg=palette["text"]), "header_text").pack(anchor="w")
remember(tk.Label(brand_area, text="A calmer way to understand your screen time  •  V4 Complete Edition",
                  font=("Segoe UI", 9), bg=palette["header"],
                  fg=palette["muted"]), "header_muted").pack(anchor="w", pady=(2, 0))

appearance_area = remember(tk.Frame(header, bg=palette["header"]), "header")
appearance_area.pack(side="right", padx=22)
remember(tk.Label(appearance_area, text="APPEARANCE", font=("Segoe UI", 8, "bold"),
                  bg=palette["header"], fg=palette["muted"]), "header_muted").pack(anchor="w")
theme_choice = ttk.Combobox(appearance_area, values=list(THEMES),
                            state="readonly", width=17, style="Theme.TCombobox")
theme_choice.set(current_theme_name)
theme_choice.pack(pady=(4, 0))
theme_choice.bind("<<ComboboxSelected>>", on_theme_selected)
tk.Button(appearance_area, text="Background…", command=open_background_settings,
           bg=palette["button"], fg=palette["button_text"], relief="flat",
           font=("Segoe UI", 8), padx=8, pady=4, cursor="hand2").pack(pady=(5, 0))

# Scrollable main content area: keeps every dashboard tool reachable on smaller screens.
content_shell = tk.Frame(root, bg=palette["bg"])
content_shell.pack(fill="both", expand=True)

content_canvas = tk.Canvas(
    content_shell, bg=palette["bg"], highlightthickness=0, bd=0,
    yscrollincrement=24
)
background_canvas = content_canvas
background_image_item = content_canvas.create_image(0, 0, anchor="nw")
content_canvas.bind("<Configure>", lambda event: (content_canvas.itemconfigure(main_window, width=event.width) if "main_window" in globals() else None, render_dashboard_background()))
content_scrollbar = ttk.Scrollbar(
    content_shell, orient="vertical", command=content_canvas.yview
)
content_canvas.configure(yscrollcommand=content_scrollbar.set)
content_canvas.pack(side="left", fill="both", expand=True)
content_scrollbar.pack(side="right", fill="y")

main = remember(tk.Frame(content_canvas, bg=palette["bg"], padx=18), "background")
main_window = content_canvas.create_window((18, 0), window=main, anchor="nw")

def _update_main_scroll_region(_event=None):
    content_canvas.configure(scrollregion=content_canvas.bbox("all"))

def _fit_main_width(event):
    content_canvas.itemconfigure(main_window, width=max(1, event.width - 36))
    render_dashboard_background()

main.bind("<Configure>", _update_main_scroll_region)
content_canvas.bind("<Configure>", _fit_main_width)

def _main_mousewheel(event):
    # Windows uses delta multiples of 120; keep a small fallback for precision touchpads.
    if event.delta:
        step = int(-event.delta / 120)
        if step == 0:
            step = -1 if event.delta > 0 else 1
        content_canvas.yview_scroll(step, "units")

def _bind_main_mousewheel(_event=None):
    content_canvas.bind_all("<MouseWheel>", _main_mousewheel)

def _unbind_main_mousewheel(_event=None):
    content_canvas.unbind_all("<MouseWheel>")

content_canvas.bind("<Enter>", _bind_main_mousewheel)
content_canvas.bind("<Leave>", _unbind_main_mousewheel)

# Icon-led navigation chips for the major dashboard areas.
nav_bar = tk.Frame(main, bg=palette["bg"])
nav_bar.pack(fill="x", pady=(0, 12))

# Summary cards
summary_row = tk.Frame(main, bg=palette["bg"])
summary_row.pack(fill="x", pady=(0, 12))


def make_summary_card(parent, title, value, subtitle=""):
    card = remember(tk.Frame(parent, bg=palette["card"], padx=16, pady=12,
                             highlightthickness=1, highlightbackground=palette["border"]), "card")
    card.pack(side="left", fill="both", expand=True, padx=(0, 10))
    remember(tk.Label(card, text=title.upper(), font=("Segoe UI", 8, "bold"),
                      bg=palette["card"], fg=palette["muted"]), "muted").pack(anchor="w")
    value_label = remember(tk.Label(card, text=value, font=("Segoe UI", 19, "bold"),
                                    bg=palette["card"], fg=palette["text"]), "label")
    value_label.pack(anchor="w", pady=(5, 0))
    if subtitle:
        remember(tk.Label(card, text=subtitle, font=("Segoe UI", 8),
                          bg=palette["card"], fg=palette["muted"]), "muted").pack(anchor="w", pady=(2, 0))
    return card, value_label


total_card, total_value = make_summary_card(summary_row, "Today's tracked usage", "00:00:00", "Across monitored applications")
active_card, active_value = make_summary_card(summary_row, "Active application", "None", "Foreground window")
status_card, status_value = make_summary_card(summary_row, "Monitoring status", "OFF", "Monitoring is currently stopped")
# Keep the original callback-facing labels, now embedded in summary cards.
total_label = total_value
active_label = active_value
status_label = status_value


# Visual overview: weekly activity bars + daily focus goal (inspired by the supplied layouts).
overview_card = remember(tk.Frame(main, bg=palette["card"], padx=16, pady=11,
                                  highlightthickness=1, highlightbackground=palette["border"]), "card")
overview_card.pack(fill="x", pady=(0, 12))
overview_head = tk.Frame(overview_card, bg=palette["card"])
overview_head.pack(fill="x")
remember(tk.Label(overview_head, text="WEEKLY ACTIVITY", font=("Segoe UI", 9, "bold"),
                  bg=palette["card"], fg=palette["muted"]), "muted").pack(side="left")
goal_caption = remember(tk.Label(overview_head, text="Daily focus goal · 4 hours",
                                 bg=palette["card"], fg=palette["muted"],
                                 font=("Segoe UI", 8)), "muted")
goal_caption.pack(side="right")
overview_body = tk.Frame(overview_card, bg=palette["card"])
overview_body.pack(fill="x", pady=(6, 0))
weekly_canvas = tk.Canvas(overview_body, height=88, bg=palette["card"], highlightthickness=0)
weekly_canvas.pack(side="left", fill="both", expand=True)
goal_canvas = tk.Canvas(overview_body, width=110, height=88, bg=palette["card"], highlightthickness=0)
goal_canvas.pack(side="right", padx=(10, 0))

def refresh_visual_overview():
    if not root.winfo_exists(): return
    p = THEMES[current_theme_name]
    weekly_canvas.delete("all"); goal_canvas.delete("all")
    width = max(weekly_canvas.winfo_width(), 420)
    daily_totals = []
    for offset in range(6, -1, -1):
        day = date.today() - timedelta(days=offset)
        day_data = load_usage_for_date(day)
        if day == date.today(): day_data = usage
        daily_totals.append((day.strftime("%a"), sum(day_data.values())))
    max_total = max([v for _, v in daily_totals] + [3600])
    slot = width / 7
    for i, (day_name, seconds) in enumerate(daily_totals):
        bar_h = max(3, 48 * seconds / max_total)
        x = i * slot + slot/2
        weekly_canvas.create_line(x, 55-bar_h, x, 55, fill=p["accent"], width=9, capstyle=tk.ROUND)
        weekly_canvas.create_text(x, 73, text=day_name, fill=p["muted"], font=("Segoe UI", 8))
    # The goal is a visual reference, not a hard limit.
    total = sum(usage.values())
    goal_seconds = 4 * 3600
    fraction = min(1.0, total / goal_seconds)
    goal_canvas.create_arc(23, 8, 85, 70, start=90, extent=-359, style="arc",
                           outline=p["border"], width=7)
    goal_canvas.create_arc(23, 8, 85, 70, start=90, extent=-359*fraction, style="arc",
                           outline=p["accent"], width=7)
    goal_canvas.create_text(54, 35, text=f"{int(fraction*100)}%", fill=p["text"],
                            font=("Segoe UI", 13, "bold"))
    goal_canvas.create_text(54, 53, text="of goal", fill=p["muted"], font=("Segoe UI", 7))


# Controls
control_row = tk.Frame(main, bg=palette["bg"])
control_row.pack(fill="x", pady=(0, 12))
start_button = remember(RoundedButton(control_row, text="▶  START MONITORING",
                                  command=start_monitoring, height=42,
                                  font=("Segoe UI", 9, "bold")), "success")
start_button.pack(side="left", padx=(0, 8))
stop_button = remember(RoundedButton(control_row, text="■  STOP MONITORING",
                                 command=stop_monitoring, height=42,
                                 font=("Segoe UI", 9, "bold")), "danger")
stop_button.pack(side="left", padx=(0, 8))
reset_button = remember(RoundedButton(control_row, text="↺  RESET TODAY",
                                  command=reset_usage, height=42,
                                  font=("Segoe UI", 9, "bold")), "button")
reset_button.pack(side="left")

# Two-column workspace
workspace = tk.Frame(main, bg=palette["bg"])
workspace.pack(fill="both", expand=True)
left_column = tk.Frame(workspace, bg=palette["bg"], width=350)
left_column.pack(side="left", fill="y", padx=(0, 12))
left_column.pack_propagate(False)
right_column = tk.Frame(workspace, bg=palette["bg"])
right_column.pack(side="left", fill="both", expand=True)

# Quick setup card
settings = remember(tk.LabelFrame(left_column, text="  APPLICATION TIME LIMITS  ",
                                  bg=palette["card"], fg=palette["text"],
                                  padx=14, pady=13, font=("Segoe UI", 9, "bold"),
                                  highlightthickness=1, highlightbackground=palette["border"],
                                  bd=0, labelanchor="nw"), "card")
settings.pack(fill="x", pady=(0, 12))
remember(tk.Label(settings, text="Application executable", bg=palette["card"],
                  fg=palette["muted"], font=("Segoe UI", 9)), "muted").pack(anchor="w")
app_entry = remember(tk.Entry(settings, font=("Segoe UI", 10), relief="flat",
                              highlightthickness=1, width=28), "entry")
app_entry.pack(fill="x", pady=(4, 10), ipady=6)
remember(tk.Label(settings, text="Daily limit  ·  hours : minutes : seconds",
                  bg=palette["card"], fg=palette["muted"],
                  font=("Segoe UI", 9)), "muted").pack(anchor="w")
time_inputs = tk.Frame(settings, bg=palette["card"])
time_inputs.pack(anchor="w", pady=(5, 10))
hour_entry_main = remember(tk.Entry(time_inputs, width=5, justify="center",
                                    relief="flat", highlightthickness=1), "entry")
minute_entry_main = remember(tk.Entry(time_inputs, width=5, justify="center",
                                      relief="flat", highlightthickness=1), "entry")
second_entry_main = remember(tk.Entry(time_inputs, width=5, justify="center",
                                      relief="flat", highlightthickness=1), "entry")
for entry, label in ((hour_entry_main, "h"), (minute_entry_main, "m"), (second_entry_main, "s")):
    entry.pack(side="left", ipady=5)
    remember(tk.Label(time_inputs, text=label, bg=palette["card"],
                      fg=palette["muted"]), "muted").pack(side="left", padx=(3, 10))
add_limit_button = remember(RoundedButton(settings, text="＋  ADD / UPDATE LIMIT",
                                      command=add_limit, height=40,
                                      font=("Segoe UI", 9, "bold")), "primary")
add_limit_button.pack(fill="x")

# Tools and startup card
tools_card = remember(tk.LabelFrame(left_column, text="  TOOLS & PREFERENCES  ",
                                    bg=palette["card"], fg=palette["text"],
                                    padx=14, pady=12, font=("Segoe UI", 9, "bold"),
                                    highlightthickness=1, highlightbackground=palette["border"],
                                    bd=0, labelanchor="nw"), "card")
tools_card.pack(fill="x", pady=(0, 12))
tools_viewport = tk.Frame(tools_card, bg=palette["card"])
tools_viewport.pack(fill="x")
tools_canvas = tk.Canvas(tools_viewport, height=292, bg=palette["card"], highlightthickness=0, bd=0)
tools_scrollbar = ttk.Scrollbar(tools_viewport, orient="vertical", command=tools_canvas.yview)
tools_canvas.configure(yscrollcommand=tools_scrollbar.set)
tools_canvas.pack(side="left", fill="both", expand=True)
tools_scrollbar.pack(side="right", fill="y")
tools_inner = tk.Frame(tools_canvas, bg=palette["card"])
tools_inner_window = tools_canvas.create_window((0, 0), window=tools_inner, anchor="nw")
tools_inner.bind("<Configure>", lambda _e: tools_canvas.configure(scrollregion=tools_canvas.bbox("all")))
tools_canvas.bind("<Configure>", lambda e: tools_canvas.itemconfigure(tools_inner_window, width=e.width))
def _tools_wheel(event):
    tools_canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")
tools_canvas.bind("<Enter>", lambda _e: tools_canvas.bind_all("<MouseWheel>", _tools_wheel))
tools_canvas.bind("<Leave>", lambda _e: tools_canvas.unbind_all("<MouseWheel>"))
alerts_button = remember(RoundedButton(tools_inner, text="✉  MESSAGES & VIDEO ALERTS", command=show_alert_settings, height=38), "button")
alerts_button.pack(fill="x", pady=(0, 7))
calendar_button = remember(RoundedButton(tools_inner, text="▦  USAGE CALENDAR & SCHEDULES", command=open_calendar_window, height=38), "button")
calendar_button.pack(fill="x", pady=(0, 7))
analytics_button = remember(RoundedButton(tools_inner, text="▥  USAGE ANALYTICS & REPORTS", command=open_analytics_window, height=38), "button")
analytics_button.pack(fill="x", pady=(0, 7))
focus_button = remember(RoundedButton(tools_inner, text="◉  FOCUS & IDLE SETTINGS", command=open_v4_settings, height=38), "button")
focus_button.pack(fill="x", pady=(0, 7))
export_button = remember(RoundedButton(tools_inner, text="⇩  EXPORT USAGE TO CSV", command=export_usage_csv, height=38), "button")
export_button.pack(fill="x", pady=(0, 7))
backup_button = remember(RoundedButton(tools_inner, text="▣  BACKUP / RESTORE DATA", command=lambda: backup_restore_menu(), height=38), "button")
backup_button.pack(fill="x", pady=(0, 12))
startup_button = remember(RoundedButton(tools_inner, text="⚙  Enable Windows Startup", command=toggle_startup, height=38), "primary")
startup_button.pack(fill="x")
startup_status = remember(tk.Label(tools_inner, text="", bg=palette["card"],
                                   fg=palette["muted"], font=("Segoe UI", 8, "bold")), "muted")
startup_status.pack(anchor="w", pady=(7, 0))

# Application usage card
dashboard = remember(tk.LabelFrame(right_column, text="  TODAY'S APPLICATION USAGE  ",
                                   bg=palette["card"], fg=palette["text"],
                                   padx=12, pady=12, font=("Segoe UI", 9, "bold"),
                                   highlightthickness=1, highlightbackground=palette["border"],
                                   bd=0, labelanchor="nw"), "card")
dashboard.pack(fill="both", expand=True)
columns = ("application", "usage", "limit", "remaining", "actions")
tree = ttk.Treeview(dashboard, columns=columns, show="headings", height=13,
                    style="Monitor.Treeview")
tree.heading("application", text="APPLICATION")
tree.heading("usage", text="TODAY'S USAGE")
tree.heading("limit", text="TIME LIMIT")
tree.heading("remaining", text="REMAINING")
tree.heading("actions", text="MORE")
tree.column("application", width=210, minwidth=150)
tree.column("usage", width=115, anchor="center")
tree.column("limit", width=115, anchor="center")
tree.column("remaining", width=115, anchor="center")
tree.column("actions", width=58, anchor="center", stretch=False)
tree.pack(fill="both", expand=True)
tree.bind("<Button-1>", lambda event: show_app_menu(event)
          if tree.identify_column(event.x) == "#5" else None)
remove_button = remember(RoundedButton(dashboard, text="REMOVE SELECTED TIME LIMIT",
                                   command=remove_selected_limit, height=38), "button")
remove_button.pack(anchor="e", pady=(10, 0))

# Add a compact hint at the bottom
footer = remember(tk.Label(main, text="Tip: use the three-dot menu beside an application to configure its limit, message and video alert.",
                           bg=palette["bg"], fg=palette["muted"],
                           font=("Segoe UI", 8)), "muted")
footer.pack(anchor="w", pady=(8, 5))

def jump_to_section(widget):
    try:
        root.update_idletasks()
        y = max(0, widget.winfo_rooty() - main.winfo_rooty())
        content_canvas.yview_moveto(y / max(1, main.winfo_height()))
    except tk.TclError:
        pass

def add_nav_chip(label, icon, target):
    chip = RoundedButton(nav_bar, text=f"{icon}  {label}",
                         command=lambda: jump_to_section(target), height=38,
                         radius=18, padx=12, bg=palette["card"], fg=palette["text"],
                         activebackground=palette["glow"],
                         font=("Segoe UI", 9, "bold"))
    chip.pack(side="left", padx=(0, 8))

add_nav_chip("Dashboard", "⌂", summary_row)
add_nav_chip("Statistics", "▥", overview_card)
add_nav_chip("Settings", "⚙", settings)
add_nav_chip("Tools", "☷", tools_card)
add_nav_chip("App usage", "▤", dashboard)


# Apply stored theme to all dashboard components and initialize status.
apply_theme(current_theme_name, persist=False)
render_dashboard_background()
update_dashboard()
update_startup_button()
root.protocol("WM_DELETE_WINDOW", hide_to_tray)
start_tray()
root.after(100, process_tray_commands)
root.after(250, refresh_visual_overview)

def schedule_overview_refresh():
    refresh_visual_overview()
    root.after(60000, schedule_overview_refresh)

root.after(60000, schedule_overview_refresh)

# When launched by the Windows Startup shortcut, ask first.
# A normal manual launch preserves the previous auto-start behaviour.
if "--startup" in sys.argv:
    root.after(900, ask_start_monitoring)
else:
    root.after(900, start_monitoring)

root.mainloop()

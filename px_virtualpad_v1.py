"""
PX VirtualPad v1
===============
Turns generic gamepads into a virtual DualShock 4, a virtual Xbox 360 pad,
or keyboard + mouse input (via ViGEmBus / SendInput).

 - Up to 4 players (tabs). Each player picks its own physical controller.
 - Each physical controller has its own saved profile (mapping + deadzone).
 - Per-player Enable/Disable of the emulation.
 - Export / import of named layouts, PS4 / Xbox 360 styles, keyboard+mouse editor,
   and optional hiding of the real controller (HidHide) while the virtual one is on.
 - Analog sticks: live axis monitor, one-click auto-detect, or manual axis choice.
 - Dead zone (0-100 %) for EVERY stick direction (up / down / left / right), with a live drift meter.
 - Per direction: Soft start on/off, and a Sync / Priority lock that cancels the opposite direction
   (kills one-sided stick drift). Soft start on/off also for the L2 / R2 triggers.
 - L2 / R2: optional dead zone (press point 0-100 %, off by default, 50 % when switched on).
 - Vibration: the game's rumble is passed to the real controller (heavy + light motor, strength, swap, tests).

Needs: ViGEmBus driver, and  pip install pygame vgamepad
"""
import bisect
import colorsys
import ctypes
import json
import math
import queue
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from ctypes import wintypes
from functools import lru_cache

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
# make SDL talk to PlayStation / Xbox pads directly so the rumble motors can be driven
for _h in ("SDL_JOYSTICK_HIDAPI", "SDL_JOYSTICK_HIDAPI_PS4", "SDL_JOYSTICK_HIDAPI_PS4_RUMBLE",
           "SDL_JOYSTICK_HIDAPI_PS5", "SDL_JOYSTICK_HIDAPI_PS5_RUMBLE", "SDL_JOYSTICK_HIDAPI_XBOX"):
    os.environ.setdefault(_h, "1")

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pygame

try:
    import winreg
except ImportError:
    winreg = None
try:
    from PIL import Image, ImageDraw, ImageTk
    PIL_OK = True
except Exception:
    PIL_OK = False
try:
    import pystray
    TRAY_OK = True
except Exception:
    TRAY_OK = False

try:
    import vgamepad as vg
    VG_ERR = None
except Exception as e:  # pragma: no cover
    vg = None
    VG_ERR = str(e)

SLOTS = 4
DEFAULT_W, DEFAULT_H = 1160, 835                  # window size when the program starts
_BASE = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
APP_VERSION = "1"
# Where the program looks for new versions (GitHub "latest release" of this project; its Setup.exe file is
# downloaded and started by "Download & install").  To use another place put the address of your GitHub "latest release" API here, e.g.
#   "https://api.github.com/repos/YOUR_NAME/YOUR_REPO/releases/latest"
# (uses its "tag_name" and "html_url").  Any address that returns JSON like
#   {"version": "30", "url": "https://where-to-download"}
# also works.  Leave it empty and the update check says that no update address is set.
UPDATE_URL = "https://api.github.com/repos/GAMETUBE663/PX_VirtualPad/releases/latest"
UPDATE_EVERY = {"Day": 86400, "Week": 7 * 86400, "Month": 30 * 86400, "Year": 365 * 86400}
DONATE_VODAFONE = "01015232581"
DONATE_AIRTM = "https://airtm.me/gametube"
CFG = os.path.join(_BASE, "px_virtualpad_config.json")
_OLD_CFG = os.path.join(_BASE, "ps_emulator_config.json")
if os.path.exists(_OLD_CFG) and not os.path.exists(CFG):        # keep the settings of the pre-release builds
    try:
        shutil.copy2(_OLD_CFG, CFG)
    except Exception:
        pass

ROLES_L = ["Presses the movement keys", "Moves the mouse", "Does nothing"]
ROLES_R = ["Moves the mouse", "Does nothing"]
SETTINGS_DEFAULT = {"fx": True, "pause_bg": True, "tray_close": True, "theme_mode": "dark", "theme_accent": "default",
                    "always_admin": False, "tray_always": False, "tray_notify": True,
                    "tray_tip_done": False, "always_enable": True,
                    "upd_auto": True, "upd_every": "Week", "upd_last": 0}
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
FACE = {"triangle": "#2ecc9a", "circle": "#ff4d5e", "cross": "#4d8dff", "square": "#ff7ad9"}

LABELS = {
    "cross": "Cross (X)", "circle": "Circle (O)", "square": "Square", "triangle": "Triangle",
    "l1": "L1", "r1": "R1", "l2": "L2", "r2": "R2",
    "share": "Share", "options": "Options", "ps": "PS button", "touchpad": "Touchpad",
    "l3": "L3 (click left stick)", "r3": "R3 (click right stick)",
    "up": "D-Pad Up", "down": "D-Pad Down", "left": "D-Pad Left", "right": "D-Pad Right",
}
DIGITAL = list(LABELS)
DIRLABELS = {}
for _s, _n in (("l", "LEFT"), ("r", "RIGHT")):
    for _d, _t in (("u", "UP"), ("d", "DOWN"), ("l", "LEFT"), ("r", "RIGHT")):
        DIRLABELS[_s + _d] = f"{_n} stick pushed {_t}"
STICK_KEYS = ("lx", "ly", "rx", "ry")
HAT_DIRS = {"Up": (0, 1), "Down": (0, -1), "Left": (-1, 0), "Right": (1, 0)}
DZ_MAX, DZ_DEFAULT = 1.0, 0.08      # dead zone per stick direction: 0 .. 100 % of the travel
TH_DEFAULT = 0.6                    # 'Override at': push needed to break a direction lock
PAIRS = (("x", ("l", "r")), ("y", ("d", "u")))      # opposite directions of one axis
LOCK_RED = "#ff4d5e"
SOFT_KEYS = list(DIRLABELS) + ["l2", "r2"]       # everything that has a Soft start switch
TTH_DEFAULT = 0.5                                # trigger press point (where L2 / R2 count as pressed)
RUMBLE_TESTS = {                                 # (seconds, heavy motor, light motor) steps
    "heavy": [(0.9, 1.0, 0.0)],
    "light": [(0.9, 0.0, 1.0)],
    "both": [(0.9, 1.0, 1.0)],
    "pulse": [(0.2, 1.0, 0.0), (0.2, 0.0, 1.0)] * 4,
    "ramp": [(0.15, i / 10, i / 10) for i in range(1, 11)],
}


def default_rum():
    return {"on": True, "heavy": 1.0, "light": 1.0, "swap": False}


@lru_cache(maxsize=256)
def hx(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def rgbhex(t):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in t)


def mix(a, b, t):
    """Blend hex colour a towards b by t (0..1)."""
    ra, rb = hx(a), hx(b)
    return rgbhex([x + (y - x) * t for x, y in zip(ra, rb)])


# ------------------------------------------------------------ themes (dark / light  x  accent colour)
# accent: (name, dark accent, light accent, dark 2nd, light 2nd, dark pressed, light pressed, header, orbs)
ACCENTS = {
    "default": ("Default", "#4cc9f0", "#0b8fb8", "#8b5cf6", "#6d3fe0", "#5b6cff", "#4456e8", "#3a1fa8",
                ("#6d4cf0", "#2b8fd6", "#8b5cf6", "#4cc9f0")),
    "red":     ("Red", "#ff4d5e", "#d62839", "#ff8a5c", "#d9541e", "#e5412d", "#c4302b", "#7a1220",
                ("#e5412d", "#ff8a5c", "#ff4d5e", "#ffb08a")),
    "green":   ("Green", "#2ee59d", "#0f9d68", "#7ddb4f", "#4a9e1c", "#17a06a", "#12875a", "#0f6b46",
                ("#17a06a", "#7ddb4f", "#2ee59d", "#a6f06a")),
    "blue":    ("Blue", "#4d8dff", "#1f66e5", "#38bdf8", "#0b8bc4", "#3b6cf0", "#2f5fd6", "#1646a8",
                ("#2f5fd6", "#38bdf8", "#4d8dff", "#7fd0ff")),
    "gold":    ("Gold", "#f2c230", "#b88400", "#ffb703", "#c47f00", "#d9a21b", "#c18f0f", "#7a5a0c",
                ("#d9a21b", "#ffb703", "#f2c230", "#ffe08a")),
    "purple":  ("Purple", "#b388ff", "#7b43d6", "#8b5cf6", "#6d3fe0", "#7c4dff", "#6a3fe0", "#4a2a9a",
                ("#7c4dff", "#b388ff", "#8b5cf6", "#d1b3ff")),
    "pink":    ("Pink", "#ff7ad9", "#d6329f", "#c06cff", "#a43dd1", "#e04bb8", "#cc2e9c", "#8a2a6a",
                ("#e04bb8", "#c06cff", "#ff7ad9", "#ffb3ea")),
}


def _read_theme_setting():
    try:
        with open(CFG, encoding="utf-8") as f:
            st = json.load(f).get("settings", {})
    except Exception:
        st = {}
    mode = "light" if st.get("theme_mode") == "light" else "dark"
    acc = st.get("theme_accent", "default")
    return mode, (acc if acc in ACCENTS else "default")


def _read_setting(key, default=False):
    try:
        with open(CFG, encoding="utf-8") as f:
            return json.load(f).get("settings", {}).get(key, default)
    except Exception:
        return default


def make_palette(mode, accent):
    nm, a_d, a_l, v_d, v_l, p_d, p_l, head, orbs = ACCENTS[accent]
    light = mode == "light"
    tint = 0.0 if accent == "default" else 0.07
    t = lambda c, k=1.0: mix(c, a_d, tint * k)
    P = dict(LIGHT=light)
    # the controller drawing is always dark, in both modes
    P.update(PBTN=t("#222845"), POUT=t("#3b4468"), PFG="#eef1fa", PDIM="#8b93ab", PWELL=t("#090b14"), PSPOT=t("#131830"))
    if not light:
        P.update(BG=t("#07080f", .6), PANEL=t("#0f1220"), BODY=t("#181c2e"), BTN=t("#222845"), OUT=t("#3b4468"),
                 FG="#eef1fa", DIM="#8b93ab", SPOT=t("#131830"), SPOT_HI=t("#192040"), WELL=t("#090b14"),
                 BORDER=t("#262d45"), TABSEL=t("#1a1f38"), HOV=t("#343c68"),
                 SHADOW=(t("#090b13", .6), t("#07080f", .6), t("#05060b", .6)),
                 ACC=a_d, VIOLET=v_d, PRESSED=p_d, GREEN="#2ee59d", PENDING="#ffb703", GREEN_DIM="#17704c",
                 ON_ACC="#04202e", ON_GREEN="#06210f", PEAK="#ffffff", HEAD=head, ORBS=orbs)
    else:
        L = lambda c: mix(c, a_l, 0.05 if accent != "default" else 0.0)
        P.update(BG=L("#eef1f7"), PANEL=L("#ffffff"), BODY=L("#e4e8f2"), BTN=L("#d6dcec"), OUT=L("#a9b2cb"),
                 FG="#161a2b", DIM="#5a637e", SPOT=L("#e3e8f3"), SPOT_HI="#ffffff", WELL=L("#cdd4e6"),
                 BORDER=L("#c6cde1"), TABSEL="#ffffff", HOV=L("#c3cbe3"),
                 SHADOW=(L("#d6dbe8"), L("#cdd3e3"), L("#c3cadc")),
                 ACC=a_l, VIOLET=v_l, PRESSED=p_l, GREEN="#12a56b", PENDING="#d98a00", GREEN_DIM="#7fd9b5",
                 ON_ACC="#ffffff", ON_GREEN="#ffffff", PEAK="#161a2b", HEAD=mix(a_l, "#ffffff", .72),
                 ORBS=tuple(mix(c, "#ffffff", .35) for c in orbs))
    return P


THEME_MODE, THEME_ACCENT = _read_theme_setting()
globals().update(make_palette(THEME_MODE, THEME_ACCENT))


@lru_cache(maxsize=None)
def _icon_master():
    """PX VirtualPad icon: a game pad over the letters PX, on a violet-blue-cyan tile."""
    S, k = 512, 2.0
    g = Image.new("RGB", (2, 2))
    g.putpixel((0, 0), (88, 28, 180)); g.putpixel((1, 0), (37, 99, 235))
    g.putpixel((0, 1), (30, 27, 100)); g.putpixel((1, 1), (6, 182, 212))
    bg = g.resize((S, S), Image.BILINEAR)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((8, 8, S - 8, S - 8), radius=112, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(img)
    W, D = (248, 250, 252, 255), (49, 46, 129, 255)
    sc, y0 = 0.80, 22

    def R(*c):                                  # pad drawing: scaled down and moved to the top of the tile
        return [(128 + (v - 128) * sc) * k if i % 2 == 0 else (y0 + (v - 74) * sc) * k for i, v in enumerate(c)]
    d.rounded_rectangle(R(62, 74, 108, 96), radius=11 * sc * k, fill=W)
    d.rounded_rectangle(R(148, 74, 194, 96), radius=11 * sc * k, fill=W)
    d.rounded_rectangle(R(40, 90, 216, 170), radius=38 * sc * k, fill=W)
    d.ellipse(R(32, 112, 100, 210), fill=W)
    d.ellipse(R(156, 112, 224, 210), fill=W)
    d.rounded_rectangle(R(68, 127, 100, 137), radius=3 * sc * k, fill=D)
    d.rounded_rectangle(R(79, 116, 89, 148), radius=3 * sc * k, fill=D)
    for cx, cy in ((172, 120), (190, 134), (172, 148), (154, 134)):
        d.ellipse(R(cx - 6, cy - 6, cx + 6, cy + 6), fill=D)
    for cx in (112, 144):
        d.ellipse(R(cx - 11, 150, cx + 11, 172), fill=D)
    # letters P X, drawn from shapes so no font is needed
    top, bot, wd = 160 * k, 226 * k, 15 * k
    x0 = 72 * k
    d.rounded_rectangle((x0, top, x0 + wd, bot), radius=wd / 2, fill=W)                       # P stem
    d.rounded_rectangle((x0, top, x0 + 46 * k, top + 44 * k), radius=22 * k, outline=W, width=int(wd))   # P bowl
    x1 = 138 * k
    for (ax, ay, bx, by) in ((x1, top, x1 + 48 * k, bot), (x1 + 48 * k, top, x1, bot)):       # X
        d.line((ax, ay, bx, by), fill=W, width=int(wd))
        for ex, ey in ((ax, ay), (bx, by)):
            d.ellipse((ex - wd / 2, ey - wd / 2, ex + wd / 2, ey + wd / 2), fill=W)
    return img


def make_icon(size=64):
    return _icon_master().resize((size, size), Image.LANCZOS)


def make_refresh_icon(color, size=20, tilt=28):
    """Refresh arrow (clockwise) drawn smooth and turned `tilt` degrees to the right."""
    S = 8
    N = size * S
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c, r, w = N / 2, N * 0.30, max(2, int(N * 0.11))
    d.arc((c - r, c - r, c + r, c + r), 35, 320, fill=color, width=w)
    th = math.radians(320)
    ex, ey = c + r * math.cos(th), c + r * math.sin(th)
    tx, ty, nx, ny = -math.sin(th), math.cos(th), math.cos(th), math.sin(th)
    ln, wd = N * 0.22, N * 0.17
    d.polygon([(ex + tx * ln, ey + ty * ln), (ex + nx * wd, ey + ny * wd), (ex - nx * wd, ey - ny * wd)], fill=color)
    return img.rotate(-tilt, resample=Image.BICUBIC).resize((size, size), Image.LANCZOS)


_TRAY_IMGS = {}


def make_tray_icon(active):
    """Tray icon: the normal icon, plus a green dot while any player is emulating."""
    if active not in _TRAY_IMGS:
        img = make_icon(64).convert("RGBA")
        if active:
            d = ImageDraw.Draw(img)
            d.ellipse((31, 31, 63, 63), fill=(15, 23, 42, 255))
            d.ellipse((36, 36, 58, 58), fill=(34, 197, 94, 255))
        _TRAY_IMGS[active] = img
    return _TRAY_IMGS[active]


def autostart_cmd():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    py = sys.executable
    if py.lower().endswith("python.exe") and os.path.exists(py[:-10] + "pythonw.exe"):
        py = py[:-10] + "pythonw.exe"
    return f'"{py}" "{os.path.abspath(__file__)}" --tray'


def autostart_get():
    if not winreg:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "PXVirtualPad")
        return True
    except OSError:
        return False


def autostart_set(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "PXVirtualPad", 0, winreg.REG_SZ, autostart_cmd())
        else:
            try:
                winreg.DeleteValue(k, "PXVirtualPad")
            except FileNotFoundError:
                pass
        try:
            winreg.DeleteValue(k, "PSEmulator")             # entry of the pre-release builds
        except FileNotFoundError:
            pass


class Tray:
    """System-tray icon with live status and quick commands. Menu clicks are queued and handled by the app."""

    def __init__(self, app):
        self.app, self.icon, self.q = app, None, queue.Queue()

    def _put(self, *cmd):
        return lambda: self.q.put(cmd)

    def title(self):
        parts = []
        for s in self.app.slots:
            if s.out:
                parts.append(f"P{s.n + 1} emulating")
            elif s.js:
                parts.append(f"P{s.n + 1} connected")
        return "PX VirtualPad - " + (", ".join(parts) if parts else "no controller")

    def start(self):
        if self.icon or not (PIL_OK and TRAY_OK):
            return
        app, M, SEP = self.app, pystray.MenuItem, pystray.Menu.SEPARATOR
        items = []
        for s in app.slots:
            items.append(M(
                lambda item, s=s: f"Player {s.n + 1}: {'Disable' if s.out else 'Enable'} emulation",
                self._toggler(s.n), visible=lambda item, s=s: bool(s.js)))
        items.append(M("No controller connected", lambda: None, enabled=False,
                       visible=lambda item: not any(s.js for s in app.slots)))
        items += [SEP,
                  M("Refresh controllers", self._put("refresh")),
                  M("Show hidden controllers", self._put("unhide")),
                  M("Visual effects", self._put("fx"), checked=lambda item: bool(app.fx)),
                  SEP,
                  M("Settings", self._put("settings")),
                  M("Show window", self._put("show"), default=True),
                  M("Exit", self._put("exit"))]
        self.icon = pystray.Icon("PXVirtualPad", make_tray_icon(any(s.out for s in app.slots)),
                                 self.title(), pystray.Menu(*items))
        self.icon.run_detached()

    def _toggler(self, n):
        return lambda icon, item: self.q.put(("toggle", n))

    def refresh(self):
        """Update the icon (green dot), the tooltip and the menu texts."""
        if not self.icon:
            return
        try:
            self.icon.icon = make_tray_icon(any(s.out for s in self.app.slots))
            self.icon.title = self.title()
            self.icon.update_menu()
        except Exception:
            pass

    def notify(self, msg, title="PX VirtualPad"):
        if self.icon:
            try:
                self.icon.notify(msg, title)
            except Exception:
                pass

    def stop(self):
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass
            self.icon = None


def default_map():
    return {
        "square": ["button", 0], "cross": ["button", 1], "circle": ["button", 2],
        "triangle": ["button", 3], "l1": ["button", 4], "r1": ["button", 5],
        "l2": ["button", 6], "r2": ["button", 7], "share": ["button", 8],
        "options": ["button", 9], "l3": ["button", 10], "r3": ["button", 11],
        "ps": ["button", 12], "touchpad": ["button", 13],
        "up": ["hat", 0, [0, 1]], "down": ["hat", 0, [0, -1]],
        "left": ["hat", 0, [-1, 0]], "right": ["hat", 0, [1, 0]],
        "lx": ["axis", 0, 1], "ly": ["axis", 1, -1],
        "rx": ["axis", 2, 1], "ry": ["axis", 3, -1],
    }


_SS = {"share": "SELECT", "options": "START"}
STYLES = {
    "ds4": {"name": "PlayStation 4  (DualShock 4)", "out": "ds4", "xb": False, "text": {}, "hide": []},
    "x360": {"name": "Xbox 360", "out": "x360", "xb": True, "text": {}, "hide": ["touchpad"]},
    "kbm": {"name": "Keyboard + Mouse", "out": "kbm", "xb": False, "text": {}, "hide": []},
}
MODES = [(k, v["name"]) for k, v in STYLES.items()]
HH_PATHS = [r"C:\Program Files\Nefarius Software Solutions\HidHide\x64\HidHideCLI.exe",
            r"C:\Program Files\Nefarius Software Solutions\HidHide\HidHideCLI.exe"]
FACE_XB = {"cross": "#3fbf4f", "circle": "#e5412d", "square": "#2d7be5", "triangle": "#f2c230"}
XB_TEXT = {"cross": "A", "circle": "B", "square": "X", "triangle": "Y", "l1": "LB", "r1": "RB",
           "l2": "LT", "r2": "RT", "share": "BACK", "options": "START", "ps": "XBOX"}

KBM_ORDER = ["ls_up", "ls_down", "ls_left", "ls_right"] + DIGITAL
KBM_LABELS = dict(LABELS)
KBM_LABELS.update({"ls_up": "Left stick UP", "ls_down": "Left stick DOWN",
                   "ls_left": "Left stick LEFT", "ls_right": "Left stick RIGHT"})

VK = {c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz"}
VK.update({c: ord(c) for c in "0123456789"})
VK.update({"space": 0x20, "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "shift": 0x10, "ctrl": 0x11,
           "alt": 0x12, "backspace": 0x08, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28})
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
VK.update({"caps": 0x14, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
           "pageup": 0x21, "pagedown": 0x22})
VK.update({f"num{i}": 0x60 + i for i in range(10)})
VK.update({"num*": 0x6A, "num+": 0x6B, "num-": 0x6D, "num.": 0x6E, "num/": 0x6F})
VK.update({";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
           "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE})
VK_NAMES = {v: k for k, v in VK.items()}
EXT_KEYS = {"left", "up", "right", "down", "insert", "delete", "home", "end", "pageup", "pagedown", "num/"}
MOUSE_FLAGS = {"mouse_left": (0x2, 0x4), "mouse_right": (0x8, 0x10), "mouse_middle": (0x20, 0x40),
               "mouse_x1": (0x80, 0x100), "mouse_x2": (0x80, 0x100)}
XDATA = {"mouse_x1": 1, "mouse_x2": 2}
KEY_NAMES = (["(none)"] + sorted(VK, key=lambda n: (len(n) > 1, n)) +
             list(MOUSE_FLAGS) + ["scroll_up", "scroll_down"])


def default_kbm():
    return {
        "keys": {"ls_up": "w", "ls_down": "s", "ls_left": "a", "ls_right": "d",
                 "cross": "space", "circle": "e", "square": "r", "triangle": "f",
                 "l1": "q", "r1": "c", "l2": "mouse_right", "r2": "mouse_left",
                 "share": "tab", "options": "esc", "ps": "(none)", "touchpad": "(none)",
                 "l3": "shift", "r3": "mouse_middle",
                 "up": "up", "down": "down", "left": "left", "right": "right"},
        "sens": 1.0, "left_keys": True, "right_mouse": True, "mouse_stick": "r",
        "sens_x": 1.0, "sens_y": 1.0, "accel": 1.5, "invert_y": False, "key_th": 0.35,
        "mouse_dz": 0.0, "smooth": 0.0,
    }


_SK = {"mouse_left": "LMB", "mouse_right": "RMB", "mouse_middle": "MMB", "mouse_x1": "M4", "mouse_x2": "M5",
       "scroll_up": "Wheel▲", "scroll_down": "Wheel▼", "left": "←", "right": "→", "up": "↑", "down": "↓",
       "backspace": "Bksp", "pageup": "PgUp", "pagedown": "PgDn", "(none)": "—"}


def short_key(n):
    """Short text for a key / mouse action, to print inside a control."""
    if n in _SK:
        return _SK[n]
    return n.upper() if len(n) <= 2 else n.capitalize()


_ARR = {"ls_up": "up", "ls_down": "down", "ls_left": "left", "ls_right": "right"}
KBM_PRESETS = {
    "Shooter / action  (WASD + mouse look)": ({}, {"mouse_stick": "r", "left_keys": True}),
    "Racing  (steer A D, gas W, brake S)": (
        {"ls_up": "(none)", "ls_down": "(none)", "r2": "w", "l2": "s", "cross": "space", "circle": "c",
         "square": "x", "triangle": "r", "l1": "q", "r1": "e"},
        {"mouse_stick": "none", "left_keys": True}),
    "Platformer / 2D  (arrows + Z X C V)": (
        {**_ARR, "cross": "z", "circle": "x", "square": "c", "triangle": "v", "l1": "a", "r1": "s",
         "l2": "q", "r2": "w", "share": "tab", "options": "enter", "l3": "(none)", "r3": "(none)"},
        {"mouse_stick": "none", "left_keys": True}),
    "Fighting  (arrows + J K L I)": (
        {**_ARR, "square": "j", "triangle": "i", "circle": "l", "cross": "k", "l1": "u", "r1": "o",
         "l2": "h", "r2": ";", "share": "tab", "options": "enter", "l3": "(none)", "r3": "(none)"},
        {"mouse_stick": "none", "left_keys": True}),
    "Menus / emulators  (arrows + Enter)": (
        {**_ARR, "cross": "enter", "circle": "backspace", "square": "space", "triangle": "tab",
         "l1": "pageup", "r1": "pagedown", "share": "tab", "options": "esc", "l3": "(none)", "r3": "(none)"},
        {"mouse_stick": "none", "left_keys": True}),
}


def kbm_preset(name):
    over, opts = KBM_PRESETS[name]
    keys = default_kbm()["keys"]
    keys.update(over)
    return keys, opts


# ---- how each pad is drawn (canvas is 760 x 430)
LAYOUTS = {
    "ds4": dict(
        fam="ds4", acc="#4d8dff", edge="#0b0e1b", hi="#2b3358", rim="#3b4670", dim=PDIM,
        pts=[(170, 105), (590, 105), (640, 150), (675, 260), (690, 340), (670, 400), (610, 415), (570, 380),
             (530, 330), (230, 330), (190, 380), (150, 415), (90, 400), (70, 340), (85, 260), (120, 150)],
        sh=(160, 490, 110), dpad=(200, 190), face=(560, 190), sticks=((295, 265), (465, 265)),
        ps=(380, 256), psr=16, pssz=10, sel=(292, 146), start=(468, 146)),
    "x360": dict(
        fam="xb", acc="#7ddb4f", edge="#0f131a", hi="#363f4f", rim="#4b556b", dim=PDIM,
        pts=[(190, 108), (570, 108), (630, 125), (665, 190), (695, 290), (712, 365), (685, 408), (635, 408),
             (595, 368), (565, 330), (520, 318), (240, 318), (195, 330), (165, 368), (125, 408), (75, 408),
             (48, 365), (65, 290), (95, 190), (130, 125)],
        sh=(150, 470, 140), dpad=(292, 262), face=(560, 172), sticks=((212, 172), (462, 262)),
        ps=(380, 150), psr=21, pssz=8, sel=(322, 178), start=(438, 178)),
}
LAYOUT_OF = {"ds4": "ds4", "kbm": "ds4", "x360": "x360"}


# ---- Windows SendInput (keyboard / mouse output)
class _KI(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MI(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _IU(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _IU)]


def send_key(name, down):
    u32 = ctypes.windll.user32
    flags = 0x0008 | (0 if down else 0x0002) | (0x0001 if name in EXT_KEYS else 0)   # scancode based
    i = _INPUT(1, _IU(ki=_KI(0, u32.MapVirtualKeyW(VK[name], 0), flags, 0, 0)))
    u32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i))


def send_mouse(flags, dx=0, dy=0, data=0):
    i = _INPUT(0, _IU(mi=_MI(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(i))


# ---- outputs
class PadOutput:
    """Virtual DualShock 4 or Xbox 360 controller (ViGEmBus)."""

    def __init__(self, kind):
        self.kind = kind
        self.pad = vg.VDS4Gamepad() if kind == "ds4" else vg.VX360Gamepad()
        self.rumble = (0.0, 0.0)              # what the game asks of the motors: (heavy, light), 0..1

        def notify(client, target, large, small, *_):      # called by ViGEm on its own thread
            self.rumble = (large / 255.0, small / 255.0)
        self._notify = notify                 # keep a reference so it is not garbage collected
        try:
            self.pad.register_notification(callback_function=notify)
        except Exception:
            pass

    def close(self):
        try:
            self.pad.unregister_notification()
        except Exception:
            pass
        self.rumble = (0.0, 0.0)
        self.pad = None

    def update(self, pressed, amt, s):
        (self._ds4 if self.kind == "ds4" else self._x360)(pressed, amt, s)

    def _ds4(self, pressed, amt, s):
        p = self.pad
        B, S, D = vg.DS4_BUTTONS, vg.DS4_SPECIAL_BUTTONS, vg.DS4_DPAD_DIRECTIONS
        buttons = {
            "cross": B.DS4_BUTTON_CROSS, "circle": B.DS4_BUTTON_CIRCLE,
            "square": B.DS4_BUTTON_SQUARE, "triangle": B.DS4_BUTTON_TRIANGLE,
            "l1": B.DS4_BUTTON_SHOULDER_LEFT, "r1": B.DS4_BUTTON_SHOULDER_RIGHT,
            "share": B.DS4_BUTTON_SHARE, "options": B.DS4_BUTTON_OPTIONS,
            "l3": B.DS4_BUTTON_THUMB_LEFT, "r3": B.DS4_BUTTON_THUMB_RIGHT,
        }
        dirs = {
            (0, 1): D.DS4_BUTTON_DPAD_NORTH, (1, 1): D.DS4_BUTTON_DPAD_NORTHEAST,
            (1, 0): D.DS4_BUTTON_DPAD_EAST, (1, -1): D.DS4_BUTTON_DPAD_SOUTHEAST,
            (0, -1): D.DS4_BUTTON_DPAD_SOUTH, (-1, -1): D.DS4_BUTTON_DPAD_SOUTHWEST,
            (-1, 0): D.DS4_BUTTON_DPAD_WEST, (-1, 1): D.DS4_BUTTON_DPAD_NORTHWEST,
            (0, 0): D.DS4_BUTTON_DPAD_NONE,
        }
        p.reset()
        for k, b in buttons.items():
            if pressed[k]:
                p.press_button(b)
        if pressed["ps"]:
            p.press_special_button(S.DS4_SPECIAL_BUTTON_PS)
        if pressed["touchpad"]:
            p.press_special_button(S.DS4_SPECIAL_BUTTON_TOUCHPAD)
        p.left_trigger(value=int(amt["l2"] * 255))
        p.right_trigger(value=int(amt["r2"] * 255))
        if pressed["l2"]:
            p.press_button(B.DS4_BUTTON_TRIGGER_LEFT)
        if pressed["r2"]:
            p.press_button(B.DS4_BUTTON_TRIGGER_RIGHT)
        dx = int(pressed["right"]) - int(pressed["left"])
        dy = int(pressed["up"]) - int(pressed["down"])
        p.directional_pad(direction=dirs[(dx, dy)])

        def to255(v, invert=False):
            return int(clamp(((-v if invert else v) + 1) * 127.5, 0, 255))

        p.left_joystick(x_value=to255(s["lx"]), y_value=to255(s["ly"], True))
        p.right_joystick(x_value=to255(s["rx"]), y_value=to255(s["ry"], True))
        p.update()

    def _x360(self, pressed, amt, s):
        p, X = self.pad, vg.XUSB_BUTTON
        buttons = {
            "cross": X.XUSB_GAMEPAD_A, "circle": X.XUSB_GAMEPAD_B,
            "square": X.XUSB_GAMEPAD_X, "triangle": X.XUSB_GAMEPAD_Y,
            "l1": X.XUSB_GAMEPAD_LEFT_SHOULDER, "r1": X.XUSB_GAMEPAD_RIGHT_SHOULDER,
            "share": X.XUSB_GAMEPAD_BACK, "options": X.XUSB_GAMEPAD_START,
            "l3": X.XUSB_GAMEPAD_LEFT_THUMB, "r3": X.XUSB_GAMEPAD_RIGHT_THUMB,
            "ps": X.XUSB_GAMEPAD_GUIDE,
            "up": X.XUSB_GAMEPAD_DPAD_UP, "down": X.XUSB_GAMEPAD_DPAD_DOWN,
            "left": X.XUSB_GAMEPAD_DPAD_LEFT, "right": X.XUSB_GAMEPAD_DPAD_RIGHT,
        }
        p.reset()
        for k, b in buttons.items():
            if pressed[k]:
                p.press_button(b)
        p.left_trigger(value=int(amt["l2"] * 255))
        p.right_trigger(value=int(amt["r2"] * 255))
        p.left_joystick(x_value=int(s["lx"] * 32767), y_value=int(s["ly"] * 32767))
        p.right_joystick(x_value=int(s["rx"] * 32767), y_value=int(s["ry"] * 32767))
        p.update()


class KbmOutput:
    """Keyboard + mouse through Windows SendInput."""
    kind = "kbm"

    def __init__(self, slot):
        self.slot, self.held = slot, set()
        self.rx = self.ry = 0.0
        self.sx = self.sy = 0.0
        self.t = self.scroll_t = time.time()

    def _press(self, name, down):
        if name in MOUSE_FLAGS:
            send_mouse(MOUSE_FLAGS[name][0 if down else 1], data=XDATA.get(name, 0))
        elif name in VK:
            send_key(name, down)

    def close(self):
        for n in self.held:
            self._press(n, False)
        self.held = set()

    def update(self, pressed, amt, s):
        cfg = self.slot.kbm
        keys = cfg["keys"]
        want = {keys.get(k, "(none)") for k in DIGITAL if pressed.get(k)}
        ms = cfg.get("mouse_stick") or ("r" if cfg.get("right_mouse", True) else "none")
        th = cfg.get("key_th", 0.35)
        if cfg.get("left_keys", True) and ms != "l":
            for k, on in (("ls_up", s["ly"] > th), ("ls_down", s["ly"] < -th),
                          ("ls_left", s["lx"] < -th), ("ls_right", s["lx"] > th)):
                if on:
                    want.add(keys.get(k, "(none)"))
        want.discard("(none)")
        scrolls = {w for w in want if w.startswith("scroll_")}
        want -= scrolls
        for n in want - self.held:
            self._press(n, True)
        for n in self.held - want:
            self._press(n, False)
        self.held = want

        now = time.time()
        if scrolls and now - self.scroll_t > 0.08:
            self.scroll_t = now
            send_mouse(0x0800, data=120 if "scroll_up" in scrolls else -120)
        dt, self.t = min(now - self.t, 0.05), now
        if ms in ("l", "r"):
            sx = cfg.get("sens_x", cfg.get("sens", 1.0))
            sy = cfg.get("sens_y", cfg.get("sens", 1.0))
            ex = cfg.get("accel", 1.5)
            curve = lambda v: (abs(v) ** ex) * (1 if v > 0 else -1)
            vx, vy = s[ms + "x"], s[ms + "y"]
            mdz = cfg.get("mouse_dz", 0.0)
            if mdz and math.hypot(vx, vy) < mdz:
                vx = vy = 0.0
            sm = cfg.get("smooth", 0.0)
            if sm:
                self.sx += (vx - self.sx) * (1 - sm)
                self.sy += (vy - self.sy) * (1 - sm)
                vx, vy = self.sx, self.sy
            self.rx += curve(vx) * 1100 * sx * dt
            self.ry += (1 if cfg.get("invert_y") else -1) * curve(vy) * 1100 * sy * dt
            ix, iy = int(self.rx), int(self.ry)
            self.rx, self.ry = self.rx - ix, self.ry - iy
            if ix or iy:
                send_mouse(0x0001, ix, iy)


OUTPUT_INFO_OLD = (
    "Only two kinds of virtual gamepad can be created on Windows with this kind of tool (ViGEmBus):\n\n"
    "  - DualShock 4: games show PlayStation buttons. Use it for any PlayStation-style game.\n"
    "  - Xbox 360: works as Xbox 360 / Xbox One / Xbox Series in every game (they all use XInput).\n\n"
    "PS5 (DualSense), PS3, PS2 and PS1 controllers can't be emulated: no driver exists for them, "
    "and PC games don't read them.\n\n"
    "Keyboard + Mouse works in any game: the right stick moves the mouse and every control can press a key.")


OUTPUT_INFO = (
    "On Windows a game can only see two kinds of virtual gamepad (ViGEmBus):\n\n"
    "  - DualShock 4  (PlayStation)\n  - Xbox 360 / XInput  (also what Xbox One / Series games use)\n\n"
    "The game itself will see a DualShock 4 (PlayStation) or an Xbox pad: no driver exists that makes "
    "Windows show a real PS5 pad.\n\n"
    "Keyboard + Mouse works in any game: a stick can move the mouse and every control can press a key.\n\n"
    "Tick 'Hide the real controller' to make games see ONLY the virtual pad (needs the free HidHide driver "
    "and Administrator rights).")


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch(verb="open"):
    """Start a fresh copy of this program. verb="runas" asks Windows for Administrator rights.
    Returns True if the new copy was started (False if it failed or the user pressed No on the Windows prompt)."""
    args = list(sys.argv[1:])
    if not getattr(sys, "frozen", False):
        args.insert(0, os.path.abspath(__file__))
    params = " ".join('"%s"' % a for a in args)
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    os.environ.pop("_MEIPASS2", None)
    try:
        return ctypes.windll.shell32.ShellExecuteW(None, verb, sys.executable, params, None, 1) > 32
    except Exception:
        return False


def app_exe():
    return sys.executable


def vid_pid(js):
    try:
        g = js.get_guid()
        return int(g[10:12] + g[8:10], 16), int(g[18:20] + g[16:18], 16)
    except Exception:
        return None


class Hider:
    """Hides the physical pad from every other program (HidHide) while the virtual one is on."""

    def __init__(self, app):
        self.app, self.owned, self.exe = app, {}, None
        for p in HH_PATHS + [shutil.which("HidHideCLI") or ""]:
            if p and os.path.exists(p):
                self.exe = p
                break

    @property
    def ok(self):
        return self.exe is not None

    def run(self, *args):
        r = subprocess.run([self.exe, *args], capture_output=True, text=True, timeout=25,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "HidHideCLI failed").strip())
        return r.stdout

    def find(self, vid, pid):
        out = self.run("--dev-gaming")
        starts = [i for i in (out.find("["), out.find("{")) if i >= 0]
        data = json.JSONDecoder().raw_decode(out[min(starts):])[0]
        found, pat = [], re.compile(f"VID_{vid:04X}&PID_{pid:04X}", re.I)

        def walk(o):
            if isinstance(o, dict):
                path = o.get("deviceInstancePath")
                if path and pat.search(path):
                    found.append(path)
                    if o.get("baseContainerDeviceInstancePath"):
                        found.append(o["baseContainerDeviceInstancePath"])
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(data)
        return list(dict.fromkeys(found))

    def _store(self):
        self.app.cfg["hidden"] = sorted({p for v in self.owned.values() for p in v})
        self.app.save()

    def hide(self, owner, js):
        if not self.ok:
            raise RuntimeError("HidHide is not installed.\nDownload it from\n"
                               "https://github.com/nefarius/HidHide/releases\ninstall it, reboot, and try again.")
        if not is_admin():
            raise RuntimeError("Hiding needs Administrator rights.\nUse the 'Restart as Administrator' button.")
        ids = vid_pid(js)
        if not ids:
            raise RuntimeError("Could not read this controller's VID/PID.")
        paths = self.find(*ids)
        if not paths:
            raise RuntimeError("HidHide does not list this controller as a gaming device.")
        args = ["--app-reg", app_exe()]
        for p in paths:
            args += ["--dev-hide", p]
        self.run(*args, "--cloak-on")
        self.owned[owner] = paths
        self._store()

    def release(self, owner):
        paths = self.owned.pop(owner, None)
        if not paths:
            return
        keep = {p for v in self.owned.values() for p in v}
        args = [x for p in paths if p not in keep for x in ("--dev-unhide", p)]
        try:
            if args:
                self.run(*args)
        except Exception:
            pass
        self._store()

    def restore_all(self):
        paths = set(self.app.cfg.get("hidden", [])) | {p for v in self.owned.values() for p in v}
        if paths and self.ok:
            try:
                self.run(*[x for p in sorted(paths) for x in ("--dev-unhide", p)])
            except Exception:
                return False
        self.owned.clear()
        self.app.cfg["hidden"] = []
        self.app.save()
        return True


# ------------------------------------------------------------ reading the pad
def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def is_pressed(js, rest, m):
    if not m:
        return False
    try:
        if m[0] == "button":
            return bool(js.get_button(m[1]))
        if m[0] == "hat":
            h = js.get_hat(m[1])
            x, y = m[2]
            return h != (0, 0) and (x == 0 or h[0] == x) and (y == 0 or h[1] == y)
        if m[0] == "axis":
            return (js.get_axis(m[1]) - rest[m[1]]) * m[2] > 0.5
    except Exception:
        pass
    return False


def trigger_amount(js, rest, m):
    if not m:
        return 0.0
    try:
        if m[0] == "axis":
            span = abs(float(m[2]) - rest[m[1]])
            if span < 0.2:
                return 0.0
            return clamp((js.get_axis(m[1]) - rest[m[1]]) * m[2] / span, 0.0, 1.0)
    except Exception:
        return 0.0
    return 1.0 if is_pressed(js, rest, m) else 0.0


def axis_norm(js, rest, m, dz):
    """-1..1 (positive = right / up) with deadzone."""
    if not m or m[0] != "axis":
        return 0.0
    try:
        v = clamp((js.get_axis(m[1]) - rest[m[1]]) * m[2], -1.0, 1.0)
    except Exception:
        return 0.0
    if abs(v) < dz:
        return 0.0
    return (abs(v) - dz) / (1 - dz) * (1 if v > 0 else -1)


def dir_raw(js, rest, m):
    """0..1 push of one stick direction BEFORE any dead zone (this is what drift looks like)."""
    if not m:
        return 0.0
    if m[0] == "axis":
        try:
            return clamp((js.get_axis(m[1]) - rest[m[1]]) * m[2], 0.0, 1.0)
        except Exception:
            return 0.0
    return 1.0 if is_pressed(js, rest, m) else 0.0


def dz_apply(v, dz, soft=True):
    """Dead zone of one stick direction.
    soft = True : the output ramps up from 0 at the edge of the dead zone (gentle start, like a real pad).
    soft = False: digital, like a keyboard key: outside the dead zone the direction is instantly 100 %."""
    if v < dz:
        return 0.0
    if not soft:
        return 1.0
    return clamp((v - dz) / max(1.0 - dz, 1e-3), 0.0, 1.0)


def dir_amount(js, rest, m, dz, soft=True):
    """0..1 for one stick direction (axis half, button or hat) after its own dead zone."""
    v = dir_raw(js, rest, m)
    return dz_apply(v, dz, soft) if (m and m[0] == "axis") else v


def default_prio():
    return {side + ax: {"sync": True, "pri": "", "th": TH_DEFAULT} for side in "lr" for ax, _ in PAIRS}


class Chip(tk.Label):
    """Small clickable on/off tag: an icon and a name."""

    def __init__(self, parent, text, command, col=None, on=True):
        col = col or ACC
        super().__init__(parent, text=text, padx=8, pady=3, cursor="hand2", font=("Segoe UI Symbol", 8, "bold"))
        self.col, self.on = col, on
        self.bind("<Button-1>", lambda e: command())
        self.paint()

    def set(self, on, text=None):
        self.on = on
        if text:
            self.config(text=text)
        self.paint()

    def paint(self):
        if self.on:
            self.config(bg=mix(BODY, self.col, .30), fg=self.col)
        else:
            self.config(bg=BODY, fg=DIM)


class DzBar:
    """Live bar for ONE stick direction, with a draggable dead-zone marker.

    amber  = the stick is pushed but still inside the dead zone  (drift that gets ignored)
    green  = movement beyond the dead zone                       (really sent to the game)
    white  = peak push of the last few seconds                   (how far the drift reaches)
    violet = the dead-zone marker: drag it, mouse wheel = fine step, double-click = reset
    red    = this direction is being cancelled by the priority lock (dashed line = 'Override at' level)
    """
    W, H, HOLD = 260, 22, 4.0

    def __init__(self, parent, on_change, default=DZ_DEFAULT):
        self.on_change, self.default = on_change, default
        self.dz, self.raw, self.peak, self.peak_t, self.cache = default, 0.0, 0.0, 0.0, None
        self.th, self.locked = None, False
        c = self.cv = tk.Canvas(parent, width=self.W, height=self.H, bg=BODY, highlightthickness=0,
                                cursor="sb_h_double_arrow")
        self.zone = c.create_rectangle(0, 0, 0, self.H, fill=mix(BODY, PENDING, .18), outline="")
        for i in range(1, 10):                                  # a tick every 10 %
            x = self.W * i / 10
            c.create_line(x, self.H - (8 if i == 5 else 5), x, self.H, fill=OUT)
        self.dead = c.create_rectangle(0, 0, 0, 0, fill=PENDING, outline="")
        self.act = c.create_rectangle(0, 0, 0, 0, fill=GREEN, outline="")
        self.pk = c.create_line(0, 0, 0, 0, fill=PEAK, width=2, state="hidden")
        self.thl = c.create_line(0, 0, 0, 0, fill=LOCK_RED, width=1, dash=(3, 2), state="hidden")
        self.hd = c.create_rectangle(0, 0, 0, 0, fill=VIOLET, outline="#d9ccff")
        self.lk = c.create_text(self.W - 6, self.H / 2, text="CANCELLED", anchor="e", fill="#ffd0d5",
                                font=("Segoe UI", 7, "bold"), state="hidden")
        for ev in ("<Button-1>", "<B1-Motion>"):
            c.bind(ev, self.drag)
        c.bind("<MouseWheel>", self.wheel)
        c.bind("<Double-Button-1>", lambda e: self.put(self.default))
        self.draw()

    def x(self, v):
        return min(self.W, max(0.0, v / DZ_MAX * self.W))

    def drag(self, e):
        self.put(e.x / self.W * DZ_MAX)

    def wheel(self, e):
        self.put(self.dz + (0.005 if e.delta > 0 else -0.005))

    def put(self, v):
        v = clamp(round(v * 200) / 200, 0.0, DZ_MAX)           # steps of 0.5 %
        if v != self.dz:
            self.set_dz(v)
            self.on_change(v)

    def set_dz(self, v):
        self.dz, self.cache = v, None
        self.draw()

    def set_th(self, th):
        if th != self.th:
            self.th, self.cache = th, None
            self.draw()

    def set_locked(self, on):
        if on != self.locked:
            self.locked, self.cache = on, None
            self.draw()

    def update(self, raw, now):
        self.raw = raw
        if raw >= self.peak or now - self.peak_t > self.HOLD:
            self.peak, self.peak_t = raw, now
        self.draw()

    def draw(self):
        xd, xr, xp = self.x(self.dz), self.x(self.raw), self.x(self.peak)
        key = (round(xd), round(xr), round(xp))
        if key == self.cache:
            return
        self.cache = key
        c, H = self.cv, self.H
        c.coords(self.zone, 0, 0, xd, H)
        c.itemconfigure(self.zone, fill=mix(BODY, LOCK_RED, .22) if self.locked else mix(BODY, PENDING, .18))
        c.coords(self.dead, 0, 5, min(xr, xd), H - 5)
        c.coords(self.act, xd, 5, max(xr, xd), H - 5)
        c.itemconfigure(self.act, fill=LOCK_RED if self.locked else GREEN)
        c.coords(self.pk, xp, 2, xp, H - 2)
        c.itemconfigure(self.pk, state="normal" if self.peak > 0.004 else "hidden")
        if self.th:
            xt = self.x(self.th)
            c.coords(self.thl, xt, 0, xt, H)
        c.itemconfigure(self.thl, state="normal" if self.th else "hidden")
        c.coords(self.hd, xd - 3, 0, xd + 3, H)
        c.itemconfigure(self.lk, state="normal" if self.locked else "hidden")


def detect(js, rest, single_hat=True):
    """First active control: button / hat / strongest axis."""
    for i in range(js.get_numbuttons()):
        if js.get_button(i):
            return ["button", i]
    for h in range(js.get_numhats()):
        v = js.get_hat(h)
        if v != (0, 0) and (not single_hat or v[0] == 0 or v[1] == 0):
            return ["hat", h, list(v)]
    best = None
    for i in range(js.get_numaxes()):
        d = js.get_axis(i) - rest[i]
        if abs(d) > 0.6 and (best is None or abs(d) > abs(best[0])):
            best = (d, i)
    return ["axis", best[1], 1 if best[0] > 0 else -1] if best else None


# ------------------------------------------------------------ analog dialog
class StickDialog:
    ROW = 22

    def __init__(self, slot):
        self.slot = slot
        n = max(slot.js.get_numaxes(), 1)
        t = self.top = tk.Toplevel(slot.app.root)
        t.title(f"Analog sticks - Player {slot.n + 1}")
        t.configure(bg=BG)
        t.resizable(False, False)
        t.protocol("WM_DELETE_WINDOW", self.close)

        tk.Label(t, bg=BG, fg=DIM, wraplength=540, justify="left",
                 text="Move a stick and watch which Axis bars move. Use Auto-detect, or pick the axes by hand. "
                      "Tip: on PS2-style pads press the ANALOG button first (LED on).").pack(padx=14, pady=(12, 6))

        h = max(self.ROW * n + 12, 96)
        self.cv = tk.Canvas(t, width=560, height=h, bg=PANEL, highlightthickness=0)
        self.cv.pack(padx=14)
        self.bars = []
        for i in range(n):
            y = 8 + i * self.ROW
            self.cv.create_text(10, y + 9, text=f"Axis {i}", anchor="w", fill=FG, font=("Segoe UI", 9))
            self.cv.create_rectangle(70, y + 3, 330, y + 15, fill=BODY, outline="")
            self.cv.create_line(200, y + 1, 200, y + 17, fill=OUT)
            bar = self.cv.create_rectangle(200, y + 3, 200, y + 15, fill=ACC, outline="")
            txt = self.cv.create_text(338, y + 9, text="", anchor="w", fill=DIM, font=("Consolas", 9))
            self.bars.append((bar, txt, y))
        self.mini = {}
        for side, cx in (("l", 430), ("r", 515)):
            self.cv.create_oval(cx - 32, 14, cx + 32, 78, fill=BODY, outline=OUT, width=2)
            dot = self.cv.create_oval(cx - 7, 46 - 7, cx + 7, 46 + 7, fill=ACC, outline="")
            self.cv.create_text(cx, 88, text=side.upper() + " stick", fill=DIM, font=("Segoe UI", 8))
            self.mini[side] = (dot, cx)

        g = tk.Frame(t, bg=BG)
        g.pack(padx=14, pady=(10, 4))
        self.cb, self.inv = {}, {}
        rows = (("lx", "Left stick X  (right = +)"), ("ly", "Left stick Y  (up = +)"),
                ("rx", "Right stick X (right = +)"), ("ry", "Right stick Y (up = +)"))
        for r, (k, text) in enumerate(rows):
            tk.Label(g, text=text, bg=BG, fg=FG, width=26, anchor="w").grid(row=r, column=0, pady=3)
            cb = ttk.Combobox(g, state="readonly", width=9, values=["none"] + [f"Axis {i}" for i in range(n)])
            cb.grid(row=r, column=1, padx=8)
            cb.bind("<<ComboboxSelected>>", lambda e: self.manual())
            v = tk.BooleanVar()
            ttk.Checkbutton(g, text="Invert", variable=v, style="T.TCheckbutton", command=self.manual).grid(row=r, column=2)
            self.cb[k], self.inv[k] = cb, v

        row = tk.Frame(t, bg=BG)
        row.pack(pady=6)
        ttk.Button(row, text="Auto-detect LEFT stick", style="T.TButton",
                   command=lambda: slot.auto_start("l")).pack(side="left", padx=4)
        ttk.Button(row, text="Auto-detect RIGHT stick", style="T.TButton",
                   command=lambda: slot.auto_start("r")).pack(side="left", padx=4)

        dz = tk.Frame(t, bg=BG)
        dz.pack(pady=2)
        tk.Label(dz, text="Deadzone (all directions)", bg=BG, fg=FG).pack(side="left", padx=6)
        self.dzv = tk.DoubleVar(value=sum(slot.dzs.values()) / len(slot.dzs) * 100)
        ttk.Scale(dz, from_=0, to=100, length=220, variable=self.dzv, command=self.on_dz).pack(side="left")

        self.msg = tk.Label(t, bg=BG, fg=PENDING, font=("Segoe UI", 10, "bold"), wraplength=540)
        self.msg.pack(padx=14, pady=(8, 12))
        self.sync()

    def sync(self):
        m = self.slot.map
        for k in STICK_KEYS:
            e = m.get(k)
            if e and e[0] == "axis" and e[1] < len(self.bars):
                self.cb[k].current(e[1] + 1)
                self.inv[k].set((e[2] == -1) if k[1] == "x" else (e[2] == 1))
            else:
                self.cb[k].current(0)
                self.inv[k].set(False)

    def manual(self):
        for k in STICK_KEYS:
            i = self.cb[k].current()
            if i <= 0:
                self.slot.map[k] = None
            else:
                inv = self.inv[k].get()
                sign = (-1 if inv else 1) if k[1] == "x" else (1 if inv else -1)
                self.slot.map[k] = ["axis", i - 1, sign]
        self.slot.save()

    def on_dz(self, v):
        self.slot.set_all_dz(float(v) / 100)

    def refresh(self):
        js = self.slot.js
        for i, (bar, txt, y) in enumerate(self.bars):
            try:
                v = js.get_axis(i)
            except Exception:
                continue
            x = 200 + v * 130
            self.cv.coords(bar, min(200, x), y + 3, max(200, x), y + 15)
            self.cv.itemconfig(txt, text=f"{v:+.2f}")
        for side, (dot, cx) in self.mini.items():
            nx = self.slot.sticks.get(side + "x", 0)
            ny = self.slot.sticks.get(side + "y", 0)
            px, py = cx + nx * 25, 46 - ny * 25
            self.cv.coords(dot, px - 7, py - 7, px + 7, py + 7)

    def close(self):
        self.slot.dlg = None
        self.top.destroy()


class KbmDialog:
    GROUPS = (
        ("MOVEMENT  (left stick)", ["ls_up", "ls_down", "ls_left", "ls_right"], 0),
        ("D-PAD", ["up", "down", "left", "right"], 0),
        ("SYSTEM", ["share", "options", "ps", "touchpad"], 0),
        ("FACE BUTTONS", ["cross", "circle", "square", "triangle"], 1),
        ("SHOULDERS & TRIGGERS", ["l1", "r1", "l2", "r2"], 1),
        ("STICK CLICKS", ["l3", "r3"], 1),
    )

    def __init__(self, slot):
        self.slot, self.rec = slot, None
        kbm = slot.kbm
        t = self.top = tk.Toplevel(slot.app.root)
        t.title(f"Keyboard + Mouse - Player {slot.n + 1}")
        t.configure(bg=BG)
        t.resizable(False, False)
        t.protocol("WM_DELETE_WINDOW", self.close)
        t.bind("<KeyPress>", self.on_key)
        tk.Label(t, bg=BG, fg=DIM, wraplength=640, justify="left",
                 text="Pick a key from a list, or press Record and then press the key on your keyboard. "
                      "Mouse buttons and scroll are in the lists. If a game ignores it, run this program "
                      "as Administrator.").pack(padx=14, pady=(12, 0))
        pr = tk.Frame(t, bg=BG)
        pr.pack(fill="x", padx=22, pady=(10, 0))
        tk.Label(pr, text="PRESET", bg=BG, fg=VIOLET, font=("Segoe UI", 9, "bold")).pack(side="left")
        self.pre = ttk.Combobox(pr, state="readonly", width=42, values=list(KBM_PRESETS))
        self.pre.set("Choose a ready-made layout...")
        self.pre.pack(side="left", padx=8)
        self.pre.bind("<<ComboboxSelected>>", lambda e: self.preset(self.pre.get()))
        cols = tk.Frame(t, bg=BG)
        cols.pack(padx=14)
        colf = []
        for _ in range(2):
            f = tk.Frame(cols, bg=BG)
            f.pack(side="left", anchor="n", padx=8)
            colf.append(f)
        self.cb, self.btn = {}, {}
        for title, keys, c in self.GROUPS:
            tk.Label(colf[c], text=title, bg=BG, fg=ACC, font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(10, 2))
            g = tk.Frame(colf[c], bg=PANEL)
            g.pack(fill="x")
            for r, k in enumerate(keys):
                tk.Label(g, text=KBM_LABELS[k], bg=PANEL, fg=FG, width=20, anchor="w").grid(
                    row=r, column=0, padx=(8, 0), pady=3)
                cb = ttk.Combobox(g, state="readonly", width=12, values=KEY_NAMES, height=16)
                cb.set(kbm["keys"].get(k, "(none)"))
                cb.grid(row=r, column=1, padx=6)
                cb.bind("<<ComboboxSelected>>", lambda e, k=k, cb=cb: self.set_key(k, cb.get()))
                b = ttk.Button(g, text="Record", style="S.TButton", command=lambda k=k: self.record(k))
                b.grid(row=r, column=2, padx=(0, 8))
                self.cb[k], self.btn[k] = cb, b

        tk.Label(t, text="MOUSE  &  STICKS", bg=BG, fg=ACC, font=("Segoe UI", 9, "bold")).pack(
            anchor="w", padx=22, pady=(12, 2))
        m = tk.Frame(t, bg=BG)
        m.pack(fill="x", padx=22)
        tk.Label(m, text="Stick that moves the mouse", bg=BG, fg=FG, anchor="w").grid(row=0, column=0, sticky="w", pady=3)
        names = {"r": "Right stick", "l": "Left stick", "none": "None"}
        self.ms = ttk.Combobox(m, state="readonly", width=14, values=list(names.values()))
        cur = kbm.get("mouse_stick") or ("r" if kbm.get("right_mouse", True) else "none")
        self.ms.set(names.get(cur, "Right stick"))
        self.ms.grid(row=0, column=1, sticky="w", padx=8)
        self.ms.bind("<<ComboboxSelected>>", lambda e: self.set_opt(
            "mouse_stick", {v: k for k, v in names.items()}[self.ms.get()]))
        for r, (text, key, lo, hi, d) in enumerate((
                ("Mouse speed  X", "sens_x", 0.2, 4.0, 1.0), ("Mouse speed  Y", "sens_y", 0.2, 4.0, 1.0),
                ("Acceleration curve  (1 = linear)", "accel", 1.0, 3.0, 1.5),
                ("Stick-as-keys sensitivity", "key_th", 0.1, 0.9, 0.35),
                ("Mouse dead zone", "mouse_dz", 0.0, 0.6, 0.0),
                ("Mouse smoothing  (0 = instant)", "smooth", 0.0, 0.9, 0.0)), 1):
            self.slider(m, r, text, key, lo, hi, d)
        self.v_inv = tk.BooleanVar(value=kbm.get("invert_y", False))
        self.v_keys = tk.BooleanVar(value=kbm.get("left_keys", True))
        ttk.Checkbutton(m, text="Invert mouse Y", variable=self.v_inv, style="T.TCheckbutton",
                        command=lambda: self.set_opt("invert_y", self.v_inv.get())).grid(row=7, column=0, sticky="w", pady=3)
        ttk.Checkbutton(m, text="Left stick presses the movement keys", variable=self.v_keys,
                        style="T.TCheckbutton",
                        command=lambda: self.set_opt("left_keys", self.v_keys.get())).grid(
            row=7, column=1, columnspan=2, sticky="w", padx=8)
        ttk.Button(t, text="Reset keys to default", style="T.TButton", command=self.reset).pack(pady=(10, 12))

    def slider(self, parent, r, text, key, lo, hi, default):
        tk.Label(parent, text=text, bg=BG, fg=FG, anchor="w").grid(row=r, column=0, sticky="w", pady=3)
        v = tk.DoubleVar(value=self.slot.kbm.get(key, default))
        lab = tk.Label(parent, text=f"{v.get():.2f}", bg=BG, fg=DIM, width=5)

        def cmd(_x=None):
            val = round(float(v.get()), 2)
            lab.config(text=f"{val:.2f}")
            self.set_opt(key, val)
        ttk.Scale(parent, from_=lo, to=hi, length=240, variable=v, command=cmd).grid(row=r, column=1, padx=8)
        lab.grid(row=r, column=2)

    def set_opt(self, key, val):
        self.slot.kbm[key] = val
        self.slot.save()
        if key in ("mouse_stick", "left_keys"):
            self.slot.kbm_changed()

    def set_key(self, k, v):
        self.slot.kbm["keys"][k] = v
        self.slot.kbm_changed()

    def record(self, k):
        again = self.rec == k
        self.stop_rec()
        if not again:
            self.rec = k
            self.btn[k].config(text="Press a key...")
            self.top.focus_force()

    def stop_rec(self):
        if self.rec:
            self.btn[self.rec].config(text="Record")
            self.rec = None

    def on_key(self, e):
        if not self.rec:
            return None
        name = VK_NAMES.get(e.keycode)
        if name:
            self.cb[self.rec].set(name)
            self.set_key(self.rec, name)
        self.stop_rec()
        return "break"

    def preset(self, name):
        keys, opts = kbm_preset(name)
        self.slot.kbm["keys"] = keys
        self.slot.kbm.update(opts)
        self.slot.kbm_changed()
        self.close()
        self.slot.open_kbm()

    def reset(self):
        self.slot.kbm.clear()
        self.slot.kbm.update(default_kbm())
        self.slot.kbm_changed()
        self.close()
        self.slot.open_kbm()

    def close(self):
        self.slot.kdlg = None
        self.top.destroy()


class RumbleDialog:
    def __init__(self, slot):
        self.slot = slot
        t = self.top = tk.Toplevel(slot.app.root)
        t.title(f"Vibration - Player {slot.n + 1}")
        t.configure(bg=BG)
        t.resizable(False, False)
        t.protocol("WM_DELETE_WINDOW", self.close)
        cfg = slot.rum
        tk.Label(t, text="Vibration", bg=BG, fg=FG, font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=18, pady=(14, 2))
        tk.Label(t, bg=BG, fg=DIM, wraplength=520, justify="left",
                 text="When a game vibrates the virtual pad, your real controller vibrates too. A controller has two "
                      "motors: the HEAVY one (left, deep rumble) and the LIGHT one (right, fine buzz). Set how strong "
                      "each one is, or swap them.").pack(anchor="w", padx=18, pady=(0, 6))
        self.v_on = tk.BooleanVar(value=cfg["on"])
        ttk.Checkbutton(t, text="Send the game's vibration to this controller", variable=self.v_on,
                        style="T.TCheckbutton", command=self.changed).pack(anchor="w", padx=18, pady=3)
        g = tk.Frame(t, bg=BG)
        g.pack(anchor="w", padx=18, pady=4)
        self.sl = {}
        for r, (k, text) in enumerate((("heavy", "Heavy motor  (left)"), ("light", "Light motor  (right)"))):
            tk.Label(g, text=text, bg=BG, fg=FG, width=20, anchor="w").grid(row=r, column=0, pady=4)
            v = tk.DoubleVar(value=cfg[k] * 100)
            ttk.Scale(g, from_=0, to=100, length=240, variable=v,
                      command=lambda x, k=k: self.on_strength(k, x)).grid(row=r, column=1, padx=8)
            lab = tk.Label(g, text=f"{cfg[k] * 100:.0f}%", bg=BG, fg=VIOLET, width=6, anchor="w",
                           font=("Segoe UI", 9, "bold"))
            lab.grid(row=r, column=2)
            self.sl[k] = lab
        self.v_swap = tk.BooleanVar(value=cfg["swap"])
        ttk.Checkbutton(t, text="Swap the two motors", variable=self.v_swap, style="T.TCheckbutton",
                        command=self.changed).pack(anchor="w", padx=18, pady=3)

        self.cv = tk.Canvas(t, width=500, height=96, bg=PANEL, highlightthickness=0)
        self.cv.pack(padx=18, pady=(8, 4))
        self.bars = {}
        for i, (src, n, text) in enumerate((("game", 0, "From the game  -  heavy"), ("game", 1, "From the game  -  light"),
                                            ("pad", 0, "To your controller  -  heavy"),
                                            ("pad", 1, "To your controller  -  light"))):
            y = 8 + i * 22
            self.cv.create_text(10, y + 7, text=text, anchor="w", fill=FG, font=("Segoe UI", 8))
            self.cv.create_rectangle(190, y, 490, y + 14, fill=BODY, outline="")
            self.bars[(src, n)] = (self.cv.create_rectangle(190, y, 190, y + 14, fill=ACC if src == "game" else GREEN,
                                                            outline=""), y)

        tk.Label(t, text="TEST   (acts like a game sending vibration)", bg=BG, fg=VIOLET,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(8, 2))
        row = tk.Frame(t, bg=BG)
        row.pack(anchor="w", padx=18)
        for key, text in (("heavy", "Heavy"), ("light", "Light"), ("both", "Both"), ("pulse", "Pulse"),
                          ("ramp", "Ramp up")):
            ttk.Button(row, text=text, style="T.TButton", command=lambda k=key: slot.rum_test(k)).pack(side="left", padx=3)
        ttk.Button(row, text="Stop", style="T.TButton", command=slot.rum_stop).pack(side="left", padx=(12, 0))
        tk.Label(t, bg=BG, fg=DIM, wraplength=520, justify="left",
                 text="Games vibrate only while Enable is on and the output is a DualShock 4 or Xbox pad (not "
                      "Keyboard + Mouse). Needs a controller with motors. Only the two main motors are supported "
                      "(not the Xbox One trigger motors).").pack(anchor="w", padx=18, pady=(8, 0))
        ttk.Button(t, text="Close", style="T.TButton", command=self.close).pack(pady=(8, 14))

    def changed(self):
        self.slot.rum["on"] = bool(self.v_on.get())
        self.slot.rum["swap"] = bool(self.v_swap.get())
        self.slot.save()

    def on_strength(self, k, x):
        v = round(float(x) / 5) * 5 / 100
        self.slot.rum[k] = v
        self.sl[k].config(text=f"{v * 100:.0f}%")
        self.slot.save()

    def refresh(self):
        live = self.slot.rum_live
        for (src, n), (bar, y) in self.bars.items():
            self.cv.coords(bar, 190, y, 190 + 300 * clamp(live[src][n], 0.0, 1.0), y + 14)

    def close(self):
        self.slot.rdlg = None
        self.top.destroy()


HEAD_PS = (("triangle", "#3ddc97"), ("circle", "#ff5d73"), ("cross", "#5b8cff"), ("square", "#f08ad4"))
HEAD_XB = (("Y", FACE_XB["triangle"]), ("B", FACE_XB["circle"]), ("A", FACE_XB["cross"]), ("X", FACE_XB["square"]))


class DonateDialog:
    def __init__(self, app):
        self.app = app
        t = self.top = tk.Toplevel(app.root)
        t.title("Donate")
        t.resizable(False, False)
        t.transient(app.root)
        t.protocol("WM_DELETE_WINDOW", self.close)
        self.build()

    def build(self):
        t = self.top
        for w in t.winfo_children():
            w.destroy()
        t.configure(bg=BG)
        tk.Label(t, text="Support PX VirtualPad", bg=BG, fg=FG, font=("Segoe UI", 15, "bold")).pack(
            anchor="w", padx=20, pady=(16, 2))
        tk.Label(t, text="A huge thanks if you donate to this project!", bg=BG, fg=DIM).pack(anchor="w", padx=20, pady=(0, 8))
        self.row("Vodafone Cash", DONATE_VODAFONE, "Egypt", DONATE_VODAFONE, None)
        self.row("Airtm", DONATE_AIRTM.replace("https://", ""), None, DONATE_AIRTM, DONATE_AIRTM)
        ttk.Button(t, text="Close", style="T.TButton", command=self.close).pack(pady=(10, 16))

    def row(self, title, value, tag, copy_text, url):
        f = tk.Frame(self.top, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        f.pack(fill="x", padx=20, pady=5)
        tk.Label(f, text=title, bg=PANEL, fg=DIM, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(10, 0))
        line = tk.Frame(f, bg=PANEL)
        line.pack(fill="x", padx=14, pady=(2, 12))
        tk.Label(line, text=value, bg=PANEL, fg=ACC, font=("Consolas", 14, "bold")).pack(side="left")
        if tag:
            tk.Label(line, text=tag, bg=PANEL, fg=DIM, font=("Segoe UI", 10)).pack(side="left", padx=(10, 0))
        cb = ttk.Button(line, text="Copy", style="T.TButton")
        cb.config(command=lambda: self.copy(copy_text, cb))
        cb.pack(side="right")
        if url:
            ttk.Button(line, text="Open", style="T.TButton",
                       command=lambda: webbrowser.open(url)).pack(side="right", padx=(0, 6))

    def copy(self, text, btn):
        self.top.clipboard_clear()
        self.top.clipboard_append(text)
        btn.config(text="Copied \u2713")

        def back():
            try:
                btn.config(text="Copy")
            except Exception:
                pass
        self.top.after(1500, back)

    def close(self):
        self.app.ddlg = None
        self.top.destroy()


class SettingsDialog:
    def __init__(self, app):
        self.app = app
        t = self.top = tk.Toplevel(app.root)
        t.title("Settings")
        t.resizable(True, True)                     # drag the edges / maximize to any size you like
        t.minsize(380, 280)
        t.transient(app.root)
        t.protocol("WM_DELETE_WINDOW", self.close)
        t.bind("<MouseWheel>", self.on_wheel)
        self.wraps = []
        self.build()
        t.update_idletasks()                        # first size: fit the content, but never taller than the screen
        w = min(max(t.winfo_reqwidth(), 520), t.winfo_screenwidth() - 40)
        h = min(max(t.winfo_reqheight(), 760), t.winfo_screenheight() - 120)       # taller by default (still resizable)
        t.geometry(f"{w}x{h}+{max(0, (t.winfo_screenwidth() - w) // 2)}+{max(0, (t.winfo_screenheight() - h) // 2 - 30)}")

    def on_wheel(self, e):
        cv = getattr(self, "scv", None)
        if cv and cv.winfo_exists():
            lo, hi = cv.yview()
            if lo > 0.0 or hi < 1.0:                # only scroll when the content does not fit
                cv.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def build(self):
        app, t = self.app, self.top
        for w in t.winfo_children():
            w.destroy()
        self.wraps = []
        t.configure(bg=BG)
        tk.Label(t, text="Settings", bg=BG, fg=FG, font=("Segoe UI", 15, "bold")).pack(
            side="top", anchor="w", padx=20, pady=(16, 4))
        # the Close button stays at the bottom; everything between is scrollable
        ttk.Button(t, text="Close", style="T.TButton", command=self.close).pack(side="bottom", pady=(8, 14))
        vsb = ttk.Scrollbar(t, orient="vertical")
        vsb.pack(side="right", fill="y")
        cv = self.scv = tk.Canvas(t, bg=BG, highlightthickness=0, yscrollcommand=vsb.set)
        cv.pack(side="left", fill="both", expand=True)
        vsb.config(command=cv.yview)
        body = tk.Frame(cv, bg=BG)
        win = cv.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))

        def fit(e):
            cv.itemconfigure(win, width=e.width)
            for lb in self.wraps:                   # text re-wraps to the window width
                lb.config(wraplength=max(180, e.width - 90))
        cv.bind("<Configure>", fit)
        t = body
        self.build_updates(t)
        self.build_appearance(t)
        self.vars = {}
        rows = [("always_enable", "Always enable virtual pad",
                 "When the program starts, the virtual pad is switched on automatically for every player that has "
                 "a controller, so you do not have to press Enable each time."),
                ("fx", "Visual effects",
                 "Turns the moving animation in the top bar of the window (the falling symbols and the sweeping light) on or off. "
                 "Nothing else changes. Turn this off to save a little CPU / GPU."),
                ("pause_bg", "Pause effects while the window is in the background",
                 "Effects stop automatically when you are in a game or the window is hidden."),
                ("tray_close", "Close button hides the program to the system tray",
                 "Emulation keeps running. Click the tray icon to show it, right-click for Enable / Disable and Exit."),
                ("tray_always", "Always show the tray icon",
                 "The icon stays in the tray even while the window is open. It shows whether emulation is on "
                 "(green dot) and has quick commands."),
                ("tray_notify", "Tray notifications",
                 "A small Windows notification when emulation turns on or off while the window is hidden."),
                ("autostart", "Start with Windows  (minimized to the tray)",
                 "Off by default. Starting alone does not turn emulation on. Hiding the real controller still "
                 "needs Administrator rights.")]
        if os.name == "nt":
            rows.append(("always_admin", "Always run as Administrator",
                         "Every time the program starts it asks Windows for Administrator rights (needed to hide the "
                         "real controller). Windows shows its confirmation prompt each time.\n"
                         + ("Running as Administrator right now." if is_admin() else "Not running as Administrator right now.")))
        for key, title, desc in rows:
            f = tk.Frame(t, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
            f.pack(fill="x", padx=20, pady=5)
            v = tk.BooleanVar(value=autostart_get() if key == "autostart" else bool(app.set.get(key, False)))
            ttk.Checkbutton(f, text=title, variable=v, style="P.TCheckbutton",
                            command=lambda k=key: self.changed(k)).pack(anchor="w", padx=12, pady=(10, 0))
            dl = tk.Label(f, text=desc, bg=PANEL, fg=DIM, wraplength=440, justify="left")
            dl.pack(anchor="w", padx=34, pady=(0, 10))
            self.wraps.append(dl)
            self.vars[key] = v
        if not (PIL_OK and TRAY_OK):
            tk.Label(t, text="System tray needs:  pip install pystray pillow", bg=BG, fg=PENDING).pack(padx=20, pady=4)

    def build_updates(self, t):
        app = self.app
        box = tk.Frame(t, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        box.pack(fill="x", padx=20, pady=5)
        tk.Label(box, text="Updates", bg=PANEL, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        top = tk.Frame(box, bg=PANEL)
        top.pack(fill="x", padx=12)
        self.upd_lab = tk.Label(top, text="", bg=PANEL, fg=FG, anchor="w", justify="left")
        self.upd_lab.pack(side="left", fill="x", expand=True)
        self.upd_btn = ttk.Button(top, text="Check now", style="T.TButton", command=self.check_now)
        self.upd_btn.pack(side="right")
        self.upd_dl = ttk.Button(top, text="Download", style="T.TButton", command=app.open_update_page)
        self.upd_sub = tk.Label(box, text="", bg=PANEL, fg=DIM, font=("Segoe UI", 8), anchor="w")
        self.upd_sub.pack(fill="x", padx=12, pady=(2, 0))
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(8, 10))
        self.upd_auto = tk.BooleanVar(value=bool(app.set.get("upd_auto", True)))
        ttk.Checkbutton(row, text="Check for updates automatically, every", variable=self.upd_auto,
                        style="P.TCheckbutton", command=self.upd_changed).pack(side="left")
        self.upd_every = ttk.Combobox(row, state="readonly", width=8, values=list(UPDATE_EVERY))
        ev = app.set.get("upd_every", "Week")
        self.upd_every.set(ev if ev in UPDATE_EVERY else "Week")
        self.upd_every.pack(side="left", padx=8)
        self.upd_every.bind("<<ComboboxSelected>>", lambda e: self.upd_changed())
        self.refresh_upd()

    def upd_changed(self):
        self.app.set["upd_auto"] = bool(self.upd_auto.get())
        self.app.set["upd_every"] = self.upd_every.get()
        self.app.save()

    def check_now(self):
        self.app.check_updates(manual=True)

    def refresh_upd(self):
        """Show the current update state (called by the app whenever it changes)."""
        try:
            st = self.app.upd
            k = st.get("kind", "idle")
            last = self.app.set.get("upd_last", 0)
            sub = ("Last checked: " + time.strftime("%Y-%m-%d  %H:%M", time.localtime(last))) if last else "Never checked yet"
            text, col = f"Version {APP_VERSION}", FG
            if k == "checking":
                text = "Checking for updates..."
            elif k == "latest":
                text, col = f"\u2714  You are on the latest version  (v{APP_VERSION})", GREEN
            elif k == "new":
                text, col = f"A new version is available:  v{st['latest']}   (you have v{APP_VERSION})", PENDING
            elif k == "downloading":
                pc = st.get("pct", 0)
                text = "Downloading the update..." + (f"  {pc}%" if pc >= 0 else "")
            elif k == "error":
                text, col = "Could not check for updates", PENDING
                sub = st.get("err", "") + ("   |   " + sub if last else "")
            self.upd_lab.config(text=text, fg=col)
            self.upd_sub.config(text=sub)
            self.upd_btn.config(state="disabled" if k in ("checking", "downloading") else "normal")
            self.upd_dl.config(text="Download & install" if st.get("setup") else "Download page")
            if k == "new" and not self.upd_dl.winfo_manager():
                self.upd_dl.pack(side="right", padx=(0, 8))
            elif k != "new" and self.upd_dl.winfo_manager():
                self.upd_dl.pack_forget()
        except Exception:
            pass                                    # the dialog was rebuilt or closed meanwhile

    def build_appearance(self, t):
        st = self.app.set
        self.mode_var = tk.StringVar(value=st.get("theme_mode", "dark"))
        self.acc_key = st.get("theme_accent", "default") if st.get("theme_accent") in ACCENTS else "default"
        ap = tk.Frame(t, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        ap.pack(fill="x", padx=20, pady=5)
        tk.Label(ap, text="Theme", bg=PANEL, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        mr = tk.Frame(ap, bg=PANEL)
        mr.pack(anchor="w", padx=12)
        for val, txt in (("dark", "\u263e  Dark mode"), ("light", "\u2600  Light mode")):
            ttk.Radiobutton(mr, text=txt, value=val, variable=self.mode_var, style="P.TRadiobutton",
                            command=self.theme_pick).pack(side="left", padx=(0, 22))
        tk.Label(ap, text="Colour", bg=PANEL, fg=DIM, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        sw = tk.Frame(ap, bg=PANEL)
        sw.pack(anchor="w", padx=12)
        self.swatch = {}
        for key, info in ACCENTS.items():
            col = tk.Frame(sw, bg=PANEL)
            col.pack(side="left", padx=4)
            box = tk.Label(col, width=5, height=2, cursor="hand2", highlightthickness=3, highlightbackground=PANEL)
            box.pack()
            box.bind("<Button-1>", lambda e, k=key: self.accent_pick(k))
            tk.Label(col, text=info[0], bg=PANEL, fg=DIM, font=("Segoe UI", 7)).pack(pady=(2, 0))
            self.swatch[key] = box
        tk.Label(ap, text="Changes apply instantly. Your settings and mappings are kept.", bg=PANEL, fg=DIM,
                 font=("Segoe UI", 8)).pack(anchor="w", padx=12, pady=(10, 10))
        self.theme_refresh()

    def theme_refresh(self):
        light = self.mode_var.get() == "light"
        for key, box in self.swatch.items():
            info = ACCENTS[key]
            box.config(bg=info[2] if light else info[1],
                       highlightbackground=FG if key == self.acc_key else PANEL)

    def theme_pick(self):
        self.apply_theme()

    def accent_pick(self, key):
        self.acc_key = key
        self.apply_theme()

    def apply_theme(self):
        self.app.set["theme_mode"] = self.mode_var.get()
        self.app.set["theme_accent"] = self.acc_key
        self.app.save()
        self.top.after(10, self._apply)          # let the clicked widget finish before it is rebuilt

    def _apply(self):
        self.app.retheme()
        self.build()

    def changed(self, key):
        v = self.vars[key].get()
        if key == "autostart":
            try:
                autostart_set(v)
            except Exception as e:
                self.vars[key].set(not v)
                messagebox.showerror("Start with Windows", str(e))
        elif key == "always_admin":
            self.app.set[key] = v
            self.app.save()
            if v and not is_admin() and not self.app.restart_admin():
                self.vars[key].set(False)           # Windows prompt refused: keep the option off
                self.app.set[key] = False
                self.app.save()
                messagebox.showinfo("Administrator", "Windows did not give Administrator rights, so the option stays off.")
        else:
            self.app.set[key] = v
            self.app.save()
            if key == "fx":
                self.app.fx = v                     # the Visual effects switch now works instantly
                self.app.apply_fx()
            elif key == "tray_always":
                self.app.tray_always_changed()

    def close(self):
        self.app.sdlg = None
        self.top.destroy()


# ------------------------------------------------------------ one player slot
class Slot:
    def __init__(self, app, n, parent):
        self.app, self.n = app, n
        self.js, self.dev_id = None, None
        self.rest, self.map, self.dz = [], default_map(), DZ_DEFAULT
        self.dzs = {k: DZ_DEFAULT for k in DIRLABELS}      # one dead zone per stick direction (lu, ld, ...)
        self.soft = {k: True for k in SOFT_KEYS}            # soft start per direction
        self.prio = default_prio()                          # sync / priority / override per stick axis
        self.locked = {}                                    # live: which axis has its opposite cancelled
        self.tth = {"l2": TTH_DEFAULT, "r2": TTH_DEFAULT}   # press point of the triggers
        self.ton = {"l2": False, "r2": False}               # trigger dead zone switched on? (off by default)
        self.rum = default_rum()                            # vibration settings of this controller
        self.rum_live, self.rum_last, self.rum_t, self.test = {"game": (0.0, 0.0), "pad": (0.0, 0.0)}, (0.0, 0.0), 0.0, None
        self.sticks = {}
        self.pending, self.queue, self.wait, self.chain, self.auto = None, [], False, [], None
        self.out, self.mode, self.kbm = None, "ds4", default_kbm()
        self.items, self.fills, self.dots, self.cache = [], {}, {}, {}
        self.txt, self.facecol = {}, FACE
        self.dlg, self.kdlg, self.rdlg, self.last_raw = None, None, None, None
        self.sel = None
        self.lname, self.hide = "", False
        self.halos, self.tgt, self.anim, self.tfill, self.cy, self.tdot, self.cd = {}, {}, {}, {}, {}, {}, {}
        self.aura, self.body, self.lightbar, self.edge_col = [], None, None, "#3a4052"
        self.lay, self.caps, self.krec = LAYOUTS["ds4"], {}, None
        self.frame = tk.Frame(parent, bg=BG)
        self.build()

    # ----- UI
    def build(self):
        top = tk.Frame(self.frame, bg=BG)
        top.pack(fill="x", padx=14, pady=(12, 4))
        self.combo = ttk.Combobox(top, state="readonly", width=38)
        self.combo.pack(side="left")
        self.combo.bind("<<ComboboxSelected>>", self.on_combo)
        self.ricon = None
        if PIL_OK:
            try:
                self.ricon = ImageTk.PhotoImage(make_refresh_icon(ACC))
            except Exception:
                self.ricon = None
        if self.ricon:
            self.rbtn = ttk.Button(top, image=self.ricon, style="I.TButton", command=self.app.scan)
        else:
            self.rbtn = ttk.Button(top, text="\u21bb", style="I.TButton", width=2, command=self.app.scan)
        self.rbtn.pack(side="left", padx=(6, 0))
        self.tip(self.rbtn, "Refresh controllers")
        self.pill = tk.Label(top, font=("Segoe UI", 9, "bold"), padx=10, pady=3)
        self.pill.pack(side="left", padx=10)
        self.emu = tk.Button(top, font=("Segoe UI", 10, "bold"), bd=0, padx=16, pady=6,
                             cursor="hand2", command=self.toggle)
        self.emu.pack(side="right")
        self.emu.bind("<Enter>", lambda e: self.emu.config(bg=self.emu["activebackground"]))
        self.emu.bind("<Leave>", lambda e: self.update_status())

        card = tk.Frame(self.frame, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="x", padx=14, pady=(4, 4))
        cap = lambda p, t: tk.Label(p, text=t, bg=PANEL, fg=DIM, font=("Segoe UI", 8, "bold"))
        ra = tk.Frame(card, bg=PANEL)
        ra.pack(fill="x", padx=10, pady=(8, 3))
        cap(ra, "OUTPUT").pack(side="left")
        self.mode_cb = ttk.Combobox(ra, state="readonly", width=30, values=[m[1] for m in MODES])
        self.mode_cb.pack(side="left", padx=8)
        self.mode_cb.bind("<<ComboboxSelected>>", self.on_mode)
        ttk.Button(ra, text="Keyboard / Mouse...", style="T.TButton", command=self.open_kbm).pack(side="left", padx=(0, 6))
        ttk.Button(ra, text="Output info", style="T.TButton",
                   command=lambda: messagebox.showinfo("Output types", OUTPUT_INFO)).pack(side="left", padx=(0, 6))
        ttk.Button(ra, text="Vibration...", style="T.TButton", command=self.open_rumble).pack(side="left")
        ttk.Button(ra, text="Reset mapping", style="T.TButton", command=self.reset).pack(side="right", padx=(6, 0))
        rb = tk.Frame(card, bg=PANEL)
        rb.pack(fill="x", padx=10, pady=(3, 8))
        cap(rb, "LAYOUT").pack(side="left")
        self.name_var = tk.StringVar(value=self.lname)
        ne = tk.Entry(rb, textvariable=self.name_var, width=24, bg=BODY, fg=FG, insertbackground=FG,
                      relief="flat", font=("Segoe UI", 10))
        ne.pack(side="left", padx=8, ipady=3)
        ne.bind("<KeyRelease>", lambda e: self.on_name())
        ttk.Button(rb, text="Export layout...", style="T.TButton", command=self.export_layout).pack(side="left", padx=(0, 6))
        ttk.Button(rb, text="Import layout...", style="T.TButton", command=self.import_layout).pack(side="left", padx=(0, 16))
        self.hide_var = tk.BooleanVar(value=self.hide)
        ttk.Checkbutton(rb, text="Hide the real controller while emulating", variable=self.hide_var,
                        style="P.TCheckbutton", command=self.on_hide).pack(side="left")

        body = tk.Frame(self.frame, bg=BG)
        body.pack(fill="x")
        self.cv = tk.Canvas(body, width=760, height=430, bg=BG, highlightthickness=0)
        self.cv.pack(side="left")
        self.build_editor(body)
        self.hint = tk.Label(self.frame, bg=BG, fg=ACC, font=("Segoe UI", 10), height=1)
        self.hint.pack(pady=(2, 0))
        self.info = tk.Label(self.frame, bg=BG, fg=FG, font=("Segoe UI", 11, "bold"), wraplength=740)
        self.info.pack()
        self.raw = tk.Label(self.frame, bg=BG, fg=DIM, font=("Consolas", 9))
        self.raw.pack(pady=(2, 10))
        self.apply_theme()
        self.say()
        self.update_status()

    def rebuild_ui(self):
        """Rebuild this player's widgets with the current colours (used when the theme changes).
        Mapping, output and controller state are untouched."""
        self.cancel()
        for d in (self.dlg, self.kdlg, self.rdlg):
            if d:
                d.close()
        vals, txt = list(self.combo["values"]), self.combo.get()
        for w in self.frame.winfo_children():
            w.destroy()
        self.frame.configure(bg=BG)
        self.build()
        self.combo["values"] = vals
        self.combo.set(txt)

    def bind(self, item, keys):
        keys = list(keys)
        self.cv.tag_bind(item, "<Button-1>", lambda e: self.select(keys))
        self.cv.tag_bind(item, "<Button-3>", lambda e: self.clear(keys))
        self.cv.tag_bind(item, "<Enter>", lambda e: self.hover(keys))
        self.cv.tag_bind(item, "<Leave>", lambda e: self.hover(None))

    def _mk(self, kind, coords, **kw):
        r = kw.pop("r", 9)
        if kind == "round":
            x0, y0, x1, y1 = coords
            r = max(1, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
            pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
                   x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
            return self.cv.create_polygon(pts, smooth=True, **kw)
        return getattr(self.cv, "create_" + kind)(*coords, **kw)

    def shape(self, kind, keys, coords, base=None, on=None, width=2, r=9):
        base = base or PBTN
        on = on or PRESSED
        tag = ("k_" + keys[0],)
        x0, y0, x1, y1 = coords
        halo = [self._mk(kind, (x0 - g, y0 - g, x1 + g, y1 + g), r=r + g, fill="", outline=PSPOT, width=w,
                         tags=tag, state="hidden") for g, w in ((7, 4), (3, 3))]
        item = self._mk(kind, coords, r=r, fill=base, outline=POUT, width=width, tags=tag)
        self.halos[item] = halo
        self.items.append((item, tuple(keys), base, on))
        self.bind(item, keys)
        return item

    def label(self, x, y, text, keys=None, size=12, color=None):
        color = color or PFG
        font = ("Segoe UI Symbol", size, "bold")
        item = self.cv.create_text(x, y, text=text, fill=color, font=font,
                                   tags=("k_" + keys[0],) if keys else ())
        if keys:
            self.bind(item, keys)
            if len(keys) == 1:
                self.txt[keys[0]] = (item, text, color, font)

    def spot(self, cx=380, cy=235):
        """Soft spotlight behind the pad + a floor shadow."""
        last = None
        for i in range(24, 0, -1):
            r = i / 24
            c = mix(BG, SPOT_HI, (1 - r) ** 1.3)
            if c == last:                       # same colour as the oval around it: invisible, so skip it
                continue
            last = c
            self.cv.create_oval(cx - 80 - 300 * r, cy - 40 - 190 * r, cx + 80 + 300 * r, cy + 40 + 190 * r,
                                fill=c, outline="")
        for i, c in enumerate(SHADOW):
            self.cv.create_oval(150 + i * 25, 392 + i * 3, 610 - i * 25, 428 - i * 2, fill=c, outline="")

    def draw(self):
        cv = self.cv
        cv.delete("all")
        self.items, self.fills, self.dots, self.txt, self.caps = [], {}, {}, {}, {}
        self.halos, self.tgt, self.anim, self.tfill, self.cy, self.tdot, self.cd = {}, {}, {}, {}, {}, {}, {}
        self.cache.clear()
        self.lightbar = None
        L = self.lay = LAYOUTS[LAYOUT_OF.get(self.mode, "ds4")]
        dim, fam, pts = L["dim"], L["fam"], L["pts"]
        self.spot()

        # glow layers, body and a dome-like shading
        self.aura = [cv.create_polygon(pts, smooth=True, splinesteps=10, fill="", outline=SPOT, width=w)
                     for w in (30, 22, 15, 9)]
        self.edge_col = L["rim"]
        self.body = cv.create_polygon(pts, smooth=True, splinesteps=14, fill=L["edge"], outline=L["rim"], width=2)
        mx = sum(p[0] for p in pts) / len(pts)
        my = sum(p[1] for p in pts) / len(pts)
        n = 8
        for i in range(1, n + 1):
            t = i / n
            sc, up = 1 - .17 * t, 20 * t
            flat = [v for x, y in pts for v in (mx + (x - mx) * sc, my + (y - my) * sc - up)]
            cv.create_polygon(flat, smooth=True, splinesteps=12, fill=mix(L["edge"], L["hi"], t ** .8), outline="")

        # shoulders and triggers
        xl, xr, sw = L["sh"]
        for key, x in (("l1", xl), ("r1", xr)):
            self.shape("round", [key], (x, 90, x + sw, 116), r=7)
            self.label(x + sw / 2, 103, key.upper(), [key], 10)
        for key, x in (("l2", 165), ("r2", 495)):
            self.shape("round", [key], (x, 30, x + 100, 82), r=7)
            f = cv.create_rectangle(x + 5, 78, x + 95, 78, fill=L["acc"], outline="", tags=("k_" + key,))
            self.bind(f, [key])
            self.fills[key] = (f, x)
            self.label(x + 50, 56, key.upper(), [key], 11)

        # D-pad
        dx, dy = L["dpad"]
        cv.create_rectangle(dx - 13, dy - 13, dx + 13, dy + 13, fill="#232948", outline="")
        for key, box, sym in (("up", (dx - 12, dy - 38, dx + 12, dy - 12), "▲"),
                              ("down", (dx - 12, dy + 12, dx + 12, dy + 38), "▼"),
                              ("left", (dx - 38, dy - 12, dx - 12, dy + 12), "◀"),
                              ("right", (dx + 12, dy - 12, dx + 38, dy + 12), "▶")):
            self.shape("round", [key], box, r=5)
            self.label((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, sym, [key], 9)

        # face buttons
        fx, fy = L["face"]
        for key, (ox, oy), sym in (("triangle", (0, -35), "△"), ("circle", (35, 0), "○"),
                                   ("cross", (0, 35), "✕"), ("square", (-35, 0), "□")):
            self.shape("oval", [key], (fx + ox - 17, fy + oy - 17, fx + ox + 17, fy + oy + 17), on=FACE[key])
            self.label(fx + ox, fy + oy, sym, [key], 14, FACE[key])

        # centre buttons
        if fam == "ds4":
            self.shape("round", ["touchpad"], (312, 112, 448, 200), base="#252b4a", r=12)
            self.label(380, 156, "TOUCHPAD", ["touchpad"], 9, dim)
        for key, (px, py) in (("share", L["sel"]), ("options", L["start"])):
            if fam == "ds4":
                self.shape("round", [key], (px - 8, py - 20, px + 8, py + 20), r=6)
                self.label(px, py + 32, key.upper(), [key], 7, dim)
            elif fam == "ps":
                self.shape("round", [key], (px - 18, py - 6, px + 18, py + 6), r=5)
                self.label(px, py + 16, key.upper(), [key], 7, dim)
            else:
                self.shape("oval", [key], (px - 11, py - 11, px + 11, py + 11))
                self.label(px, py + 21, key.upper(), [key], 7, dim)
        if L.get("ps"):
            px, py = L["ps"]
            r_ = L["psr"]
            self.shape("oval", ["ps"], (px - r_, py - r_, px + r_, py + r_))
            self.label(px, py, "PS", ["ps"], L["pssz"])
        if L.get("analog"):
            ax, ay = L["analog"]
            cv.create_text(ax, ay, text="ANALOG", fill=dim, font=("Segoe UI", 7, "bold"))
            cv.create_oval(ax - 5, ay + 8, ax + 5, ay + 16, fill="#c0392b", outline="")

        # analog sticks
        for side, (cx, cy) in zip("lr", L["sticks"] or ()):
            self.shape("oval", [side + "x", side + "y"], (cx - 38, cy - 38, cx + 38, cy + 38), base=PWELL)
            ring = cv.create_oval(cx - 27, cy - 27, cx + 27, cy + 27, outline="#1d2340", width=2,
                                  tags=("k_" + side + "x",))
            self.bind(ring, [side + "x", side + "y"])
            d = self.shape("oval", [side + "3"], (cx - 14, cy - 14, cx + 14, cy + 14))
            self.label(cx, cy + 54, side.upper() + "3", [side + "3"], 8, dim)
            self.dots[side] = (d, cx, cy)
            grp = [side + "x", side + "y"]                  # the click belongs to its stick: one control
            self.bind(d, grp)
            self.bind(self.txt[side + "3"][0], grp)
            if self.mode == "kbm":
                self.caps[side] = cv.create_text(cx, cy - 52, text="", fill=ACC, font=("Segoe UI", 9, "bold"))

    def ctl_name(self, k):
        st = STYLES[self.mode]
        if k in st["text"]:
            return st["text"][k].capitalize()
        if st["xb"] and k in XB_TEXT:
            t = XB_TEXT[k]
            return t if len(t) > 1 else t + " button"
        return LABELS.get(k, k)

    def update_labels(self):
        st = STYLES[self.mode]
        xb, kbm = st["xb"], self.mode == "kbm"
        keys = self.kbm["keys"]
        for k, (item, text, color, font) in self.txt.items():
            if kbm:
                v = keys.get(k, "(none)")
                self.cv.itemconfig(item, text=short_key(v), fill=ACC if v != "(none)" else PDIM,
                                   font=("Segoe UI", 8, "bold"))
            else:
                t = st["text"].get(k) or (XB_TEXT[k] if xb and k in XB_TEXT else text)
                self.cv.itemconfig(item, text=t, fill=self.facecol.get(k, color), font=font)
        ms = self.kbm.get("mouse_stick") or ("r" if self.kbm.get("right_mouse", True) else "none")
        for side, item in self.caps.items():
            if ms == side:
                t = "MOUSE"
            elif side == "l" and self.kbm.get("left_keys", True):
                t = " ".join(short_key(keys.get(x, "(none)")) for x in ("ls_up", "ls_left", "ls_down", "ls_right"))
            else:
                t = "—"
            self.cv.itemconfig(item, text=t)

    def hover(self, keys):
        if not keys or not self.js:
            self.hint.config(text="")
            return
        k, kbm = keys[0], self.mode == "kbm"
        if k in STICK_KEYS:
            side = k[0]
            dirs, names = self.stick_dirs(side), []
            for d in "udlr":
                n = self.src_name(dirs[d])
                if n != "(none)":
                    n = n.rstrip("+-").strip() if n.startswith("Axis") else n
                    if n not in names:
                        names.append(n)
            text = f"{'Left' if side == 'l' else 'Right'} stick   ←   {', '.join(names) or '(not set)'}"
            text += f"   |   {side.upper()}3 click   ←   {self.src_name(self.map.get(side + '3'))}"
            if kbm:
                text += "   →   " + self.cur_role(side).lower()
        else:
            text = f"{self.ctl_name(k)}   ←   {self.src_name(self.map.get(k))}"
            if kbm:
                text += "   →   presses " + short_key(self.kbm["keys"].get(k, "(none)"))
        self.hint.config(text=text)

    def kbm_changed(self):
        self.save()
        self.update_labels()
        self.refresh_editor()

    def refresh_legend(self):
        for w in self.legend.winfo_children():
            w.destroy()
        if not self.js:
            self.legend_title.config(text="")
            return
        st, kbm = STYLES[self.mode], self.mode == "kbm"
        self.legend_title.config(text="WHAT EACH CONTROL DOES" if kbm else "CONTROL MAP")
        rows = []
        if kbm:
            for k, n in (("ls_up", "L-stick ↑"), ("ls_left", "L-stick ←"), ("ls_down", "L-stick ↓"),
                         ("ls_right", "L-stick →")):
                rows.append((None, n, "stick", short_key(self.kbm["keys"].get(k, "(none)"))))
        for k in DIGITAL:
            if k in st["hide"]:
                continue
            act = short_key(self.kbm["keys"].get(k, "(none)")) if kbm else ""
            name = self.ctl_name(k).split(" (")[0].replace(" button", "")
            rows.append((k, name, self.src_name(self.map.get(k)), act))
        half = (len(rows) + 1) // 2
        ncol = 3 if kbm else 2
        heads = ("Control", "Pad", "Does") if kbm else ("Control", "Your pad")
        self.legend.grid_columnconfigure(ncol, minsize=16)
        for g in range(2):
            for c, h in enumerate(heads):
                tk.Label(self.legend, text=h, bg=PANEL, fg=DIM, font=("Segoe UI", 7, "bold"), anchor="w").grid(
                    row=0, column=g * (ncol + 1) + c, sticky="w", padx=(6, 2))
        cols = (FG, DIM, ACC)
        for i, (k, name, src, act) in enumerate(rows):
            g, r = divmod(i, half)
            sel = bool(k and self.sel and self.sel[0] == k)
            for c, v in enumerate((name, src, act)[:ncol]):
                lb = tk.Label(self.legend, text=v, bg=BTN if sel else PANEL, fg=ACC if sel and c == 0 else cols[c],
                              font=("Segoe UI", 8), anchor="w")
                lb.grid(row=r + 1, column=g * (ncol + 1) + c, sticky="we", padx=(6, 2))
                if k:
                    lb.bind("<Button-1>", lambda e, k=k: self.frame.after(1, lambda: self.select([k])))

    def say(self, text=None):
        if text is None:
            text = "Click any control on the picture to select it, then choose its source from the list below (or press Detect)."
        self.info.config(text=text)
        if self.dlg:
            self.dlg.msg.config(text=text)

    # ----- profile / device
    def save(self):
        if self.dev_id:
            self.app.cfg["profiles"][self.dev_id] = self.profile()
            self.app.save()

    def profile(self):
        return {"map": self.map, "dz": self.dz, "dzs": self.dzs, "soft": self.soft, "prio": self.prio, "tth": self.tth, "ton": self.ton, "rum": self.rum,
                "mode": self.mode, "kbm": self.kbm,
                "name": self.lname, "hide": self.hide}

    def load_profile(self, prof):
        self.map = default_map()
        self.map.update(prof.get("map", {}))
        self.dz = prof.get("dz", DZ_DEFAULT)
        self.dzs = {k: self.dz for k in DIRLABELS}          # old profiles: one value for everything
        for k, v in prof.get("dzs", {}).items():
            if k in self.dzs:
                try:
                    self.dzs[k] = clamp(float(v), 0.0, DZ_MAX)
                except (TypeError, ValueError):
                    pass
        self.soft = {k: True for k in SOFT_KEYS}
        for k, v in prof.get("soft", {}).items():
            if k in self.soft:
                self.soft[k] = bool(v)
        self.prio = default_prio()
        for k, v in prof.get("prio", {}).items():
            if k in self.prio and isinstance(v, dict):
                ok = ("", "l", "r") if k[1] == "x" else ("", "d", "u")
                c = self.prio[k]
                c["sync"] = bool(v.get("sync", True))
                c["pri"] = v.get("pri", "") if v.get("pri", "") in ok else ""
                try:
                    c["th"] = clamp(float(v.get("th", TH_DEFAULT)), 0.1, 1.0)
                except (TypeError, ValueError):
                    pass
        self.locked = {}
        self.tth = {"l2": TTH_DEFAULT, "r2": TTH_DEFAULT}
        for k, v in prof.get("tth", {}).items():
            if k in self.tth:
                try:
                    self.tth[k] = clamp(float(v), 0.0, 1.0)
                except (TypeError, ValueError):
                    pass
        self.ton = {"l2": False, "r2": False}
        for k, v in prof.get("ton", {}).items():
            if k in self.ton:
                self.ton[k] = bool(v)
        self.rum = default_rum()
        r = prof.get("rum", {})
        if isinstance(r, dict):
            self.rum["on"], self.rum["swap"] = bool(r.get("on", True)), bool(r.get("swap", False))
            for k in ("heavy", "light"):
                try:
                    self.rum[k] = clamp(float(r.get(k, 1.0)), 0.0, 1.0)      # 100 % is the maximum
                except (TypeError, ValueError):
                    pass
        self.mode = prof.get("mode", "ds4")
        if self.mode == "xone":                     # the old "Xbox One / Series" style is the same pad as Xbox 360
            self.mode = "x360"
        if self.mode not in STYLES:
            self.mode = "ds4"
        self.kbm = default_kbm()
        saved = prof.get("kbm", {})
        self.kbm.update({k: v for k, v in saved.items() if k != "keys"})
        self.kbm["keys"].update(saved.get("keys", {}))
        if "mouse_stick" not in saved:
            self.kbm["mouse_stick"] = "r" if saved.get("right_mouse", True) else "none"
        self.lname, self.hide = prof.get("name", ""), bool(prof.get("hide", False))
        self.name_var.set(self.lname)
        self.hide_var.set(self.hide)

    def on_name(self):
        self.lname = self.name_var.get().strip()
        self.save()

    def on_hide(self):
        want = self.hide_var.get()
        if want and not self.app.hider.ok:
            self.hide_var.set(False)
            messagebox.showinfo("HidHide needed",
                                "To hide the real controller from games you need the free HidHide driver "
                                "(made by the author of ViGEmBus).\n\nDownload: "
                                "https://github.com/nefarius/HidHide/releases\n"
                                "Install it, reboot, and run this program as Administrator.")
            return
        self.hide = want
        self.save()
        if self.out:
            if want and not self.hide_now():
                self.hide = False
                self.hide_var.set(False)
                self.save()
            elif not want:
                self.app.hider.release(self.n)

    def hide_now(self):
        try:
            self.app.hider.hide(self.n, self.js)
            return True
        except Exception as e:
            return messagebox.askyesno("Hide real controller",
                                       f"Could not hide the real controller:\n\n{e}\n\nEnable the emulation anyway?")

    def export_layout(self):
        if not self.js:
            self.say("Select a controller first.")
            return
        name = self.name_var.get().strip() or "My layout"
        path = filedialog.asksaveasfilename(title="Export layout", initialfile=name, defaultextension=".psl",
                                            filetypes=[("PX VirtualPad layout", "*.psl"), ("JSON", "*.json")])
        if not path:
            return
        data = {"format": "px_virtualpad_layout", "version": 1, "controller": self.js.get_name(), **self.profile()}
        data["name"] = name
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            self.say(f'Layout "{name}" exported.')
        except Exception as e:
            messagebox.showerror("Export", str(e))

    def import_layout(self):
        if not self.js:
            self.say("Select a controller first.")
            return
        path = filedialog.askopenfilename(title="Import layout",
                                          filetypes=[("PX VirtualPad layout", "*.psl *.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("format") not in ("px_virtualpad_layout", "ps_emulator_layout"):
                raise ValueError("This is not a PX VirtualPad layout file.")
        except Exception as e:
            messagebox.showerror("Import", str(e))
            return
        other = data.get("controller", "")
        if other and other != self.js.get_name() and not messagebox.askyesno(
                "Import layout", f'This layout was made for "{other}", but this player uses '
                                 f'"{self.js.get_name()}".\nButton numbers may not match. Import anyway?'):
            return
        self.load_profile(data)
        self.save()
        self.apply_theme()
        self.refresh_editor()
        if self.out:
            self.stop_output()
            self.toggle()
        self.update_status()
        self.say(f'Layout "{self.lname or "(no name)"}" imported.')

    def attach(self, dev):
        self.cancel()
        self.locked = {}
        self.rum_stop()
        if dev is None:
            self.stop_output()
            self.js, self.dev_id, self.rest = None, None, []
        else:
            self.js = pygame.joystick.Joystick(dev["idx"])
            self.js.init()
            self.dev_id = dev["id"]
            self.load_profile(self.app.cfg["profiles"].get(self.dev_id, {}))
            pygame.event.pump()
            self.rest = [self.js.get_axis(i) for i in range(self.js.get_numaxes())]
        if self.dlg:
            self.dlg.close()
        if self.kdlg:
            self.kdlg.close()
        if self.rdlg:
            self.rdlg.close()
        self.apply_theme()
        self.update_status()
        self.refresh_editor()

    def on_combo(self, _e=None):
        i = self.combo.current()
        dev = self.app.devs[i - 1] if i > 0 else None
        self.app.cfg["slots"][self.n] = dev["id"] if dev else ""
        if dev:
            for s in self.app.slots:           # one physical pad = one player
                if s is not self and s.dev_id == dev["id"]:
                    s.attach(None)
                    s.combo.current(0)
                    self.app.cfg["slots"][s.n] = ""
        self.attach(dev)
        self.app.save()

    def recalibrate(self):
        if self.js:
            self.say("Calibrating... don't touch the controller.")
            self.app.root.after(700, self._cal)

    def _cal(self):
        pygame.event.pump()
        self.rest = [self.js.get_axis(i) for i in range(self.js.get_numaxes())]
        self.say()

    def reset(self):
        if self.js and messagebox.askyesno("Reset", "Reset this controller's mapping to the common default?"):
            self.map, self.dz = default_map(), DZ_DEFAULT
            self.dzs = {k: DZ_DEFAULT for k in DIRLABELS}
            self.soft = {k: True for k in SOFT_KEYS}
            self.tth = {"l2": TTH_DEFAULT, "r2": TTH_DEFAULT}
            self.ton = {"l2": False, "r2": False}
            self.prio, self.locked = default_prio(), {}
            self.save()
            self.refresh_editor()
            if self.dlg:
                self.dlg.sync()

    def update_status(self):
        if self.out:
            text = "● EMULATING " + STYLES[self.mode]["name"].split("  (")[0]
            bg, fg = GREEN, ON_GREEN
        elif self.js:
            text, bg, fg = "● Connected", ACC, ON_ACC
        else:
            text, bg, fg = "● No controller", BTN, DIM
        self.pill.config(text=text, bg=bg, fg=fg)
        if self.out:
            self.emu.config(text="Disable", bg="#c0392b", fg="white", activebackground="#e74c3c")
        else:
            self.emu.config(text="Enable", bg=GREEN, fg=ON_GREEN, activebackground=mix(GREEN, "#ffffff", .3))
        try:
            self.app.nb.tab(self.frame, text=f"  Player {self.n + 1}  ", compound="right",
                            image=self.app.tab_dot(GREEN) if self.out else "")   # green dot = this player is on
        except Exception:
            pass

    def apply_theme(self):
        st = STYLES[self.mode]
        self.mode_cb.current([m[0] for m in MODES].index(self.mode))
        self.facecol = FACE_XB if st["xb"] else FACE
        self.draw()
        for k in st["hide"]:
            self.cv.itemconfigure("k_" + k, state="hidden")
        self.update_labels()
        self.set_fx()
        self.refresh_legend()

    def make_output(self):
        if self.mode == "kbm":
            if os.name != "nt":
                raise RuntimeError("Keyboard + Mouse mode works on Windows only.")
            return KbmOutput(self)
        if vg is None:
            raise RuntimeError(f"vgamepad / ViGEmBus not available:\n{VG_ERR}")
        return PadOutput(STYLES[self.mode]["out"])

    def stop_output(self):
        self.locked = {}
        self.rum_stop()
        if self.out:
            self.out.close()
            self.out = None
        self.app.hider.release(self.n)

    def toggle(self):
        if self.out:
            self.stop_output()
        else:
            if not self.js:
                self.say("Select a controller first.")
                return
            if self.hide and not self.hide_now():
                return
            try:
                self.out = self.make_output()
            except Exception as e:
                messagebox.showerror("Output", f"Could not start this output.\nIs ViGEmBus installed?\n\n{e}")
                return
        self.update_status()

    def on_mode(self, _e=None):
        self.mode = MODES[self.mode_cb.current()][0]
        self.save()
        self.apply_theme()
        if self.out:                      # switch live
            self.stop_output()
            self.toggle()
        else:
            self.update_status()

    def open_rumble(self):
        if not self.js:
            self.say("Select a controller first.")
        elif self.rdlg:
            self.rdlg.top.lift()
        else:
            self.rdlg = RumbleDialog(self)

    def rum_stop(self):
        self.rum_last, self.test = (0.0, 0.0), None
        if self.js is not None:
            try:
                self.js.stop_rumble()
            except Exception:
                pass

    def rum_test(self, kind):
        self.test = (time.time(), RUMBLE_TESTS[kind])

    def apply_rumble(self):
        """Send the game's vibration (or a test) to the real controller's two motors."""
        cfg, now = self.rum, time.time()
        lo, hi = getattr(self.out, "rumble", (0.0, 0.0)) if (self.out and cfg["on"]) else (0.0, 0.0)
        if self.test:
            t0, steps = self.test
            el, acc = now - t0, 0.0
            for dur, a, b in steps:
                if el < acc + dur:
                    lo, hi = a, b
                    break
                acc += dur
            else:
                self.test = None
        game = (lo, hi)
        if cfg["swap"]:
            lo, hi = hi, lo
        lo, hi = clamp(lo * cfg["heavy"], 0.0, 1.0), clamp(hi * cfg["light"], 0.0, 1.0)
        self.rum_live = {"game": game, "pad": (lo, hi)}
        key = (round(lo, 2), round(hi, 2))
        try:
            if key == (0.0, 0.0):
                if self.rum_last != key:
                    self.js.stop_rumble()
            elif key != self.rum_last or now - self.rum_t > 0.3:
                ok = self.js.rumble(lo, hi, 600)                 # lo = heavy (left), hi = light (right)
                self.rum_t = now
                if ok is False and not getattr(self, "rum_warned", False):
                    self.rum_warned = True
                    self.say("This controller refused the vibration command (connection or driver does not "
                             "support rumble). Try a USB cable, or close Steam / DS4Windows.")
        except Exception as e:
            self.rum_t = now
            if not getattr(self, "rum_warned", False):
                self.rum_warned = True
                self.say(f"Vibration error: {e}. Update pygame:  python -m pip install -U pygame")
        self.rum_last = key

    def open_kbm(self):
        if self.kdlg:
            self.kdlg.top.lift()
        else:
            self.kdlg = KbmDialog(self)

    # ----- x360ce-style editor under the picture
    def build_editor(self, parent):
        ed = self.ed = tk.Frame(parent, bg=BG, highlightthickness=1, highlightbackground=BORDER)
        ed.pack(side="right", anchor="n", padx=(0, 14), pady=(10, 0))
        self.ed_title = tk.Label(ed, bg=BG, fg=ACC, font=("Segoe UI", 10, "bold"), anchor="w",
                                 justify="left", wraplength=430)
        self.ed_title.pack(fill="x", padx=10, pady=(4, 2))

        self.ed_dig = tk.Frame(ed, bg=BG)
        self.ed_src = ttk.Combobox(self.ed_dig, state="readonly", width=20, height=16)
        self.ed_src.pack(side="left", padx=(0, 8))
        self.ed_src.bind("<<ComboboxSelected>>", self.on_src)
        ttk.Button(self.ed_dig, text="Detect (press the button)", style="T.TButton",
                   command=lambda: self.sel and self.begin(list(self.sel))).pack(side="left", padx=4)
        ttk.Button(self.ed_dig, text="Clear", style="T.TButton",
                   command=lambda: self.sel and self.clear(list(self.sel))).pack(side="left")

        tr = self.ed_trig = tk.Frame(ed, bg=BG)
        r1 = tk.Frame(tr, bg=BG)
        r1.pack(anchor="w")
        self.trig_soft = Chip(r1, "\u2248 Soft start", self.on_trig_soft, ACC)
        self.trig_soft.pack(side="left")
        tk.Label(r1, text="on = gradual pull   \u00b7   off = like a key: pressed = 100%", bg=BG, fg=DIM,
                 font=("Segoe UI", 8)).pack(side="left", padx=10)
        self.tip(self.trig_soft, "Soft start: the more you pull, the more it gives. Off = like a keyboard key: "
                                 "pressed is instantly 100%.")
        r2 = tk.Frame(tr, bg=BG)
        r2.pack(anchor="w", pady=(6, 0))
        self.trig_on = Chip(r2, "Dead zone", self.on_trig_on, ACC)
        self.trig_on.pack(side="left", padx=(0, 8))
        self.tip(self.trig_on, "Trigger dead zone. OFF (default): the whole pull is sent to the game. "
                               "ON: nothing is sent until you pull past the press point.")
        tk.Label(r2, text="PRESS POINT", bg=BG, fg=VIOLET, font=("Segoe UI", 8, "bold"), width=12,
                 anchor="w").pack(side="left")
        self.tbar = DzBar(r2, self.on_tth, default=TTH_DEFAULT)
        self.tbar.cv.pack(side="left")
        self.tlab = tk.Label(r2, text="", width=6, bg=BG, fg=VIOLET, font=("Segoe UI", 9, "bold"), anchor="w")
        self.tlab.pack(side="left", padx=(6, 0))
        self.tip(self.tbar.cv, "Press point: how far you must pull (0-100%) before anything is sent (needs 'Dead zone' ON; "
                               "dragging it switches it on). Wheel = fine, double-click = 50%.")
        g = self.ed_stick = tk.Frame(ed, bg=BG)
        self.dsrc, self.dbar, self.dbtn, self.dzlab = {}, {}, {}, {}
        self.soft_chip, self.pri_chip = {}, {}
        self.sync_chip, self.ov_frame, self.ov_var, self.ov_lab = {}, {}, {}, {}
        self.dz_link = tk.BooleanVar(value=False)
        gr = 0
        for d, text, ax in (("u", "UP  \u25b2", "y"), ("d", "DOWN  \u25bc", "y"),
                            ("l", "LEFT  \u25c0", "x"), ("r", "RIGHT  \u25b6", "x")):
            if d in "dr":                                       # sync tag between the two opposite directions
                sr = tk.Frame(g, bg=BG)
                sr.grid(row=gr, column=0, sticky="w", pady=(4, 2))
                gr += 1
                chip = Chip(sr, "", lambda ax=ax: self.on_sync(ax), GREEN)
                chip.pack(side="left")
                self.tip(chip, "Synced = normal. Unsynced = choose a priority direction; its opposite gets "
                               "cancelled (kills one-sided drift).")
                ov = tk.Frame(sr, bg=BG)
                tk.Label(ov, text="Override at", bg=BG, fg=DIM, font=("Segoe UI", 8)).pack(side="left", padx=(0, 6))
                tv = tk.DoubleVar(value=TH_DEFAULT * 100)
                sc = ttk.Scale(ov, from_=10, to=100, length=120, variable=tv,
                               command=lambda v, ax=ax: self.on_th(ax, v))
                sc.pack(side="left")
                tl = tk.Label(ov, text="", width=5, bg=BG, fg=VIOLET, font=("Segoe UI", 9, "bold"))
                tl.pack(side="left")
                self.tip(sc, "Override at: how hard you must push the cancelled direction to break the lock.")
                self.sync_chip[ax], self.ov_frame[ax], self.ov_var[ax], self.ov_lab[ax] = chip, ov, tv, tl
            blk = tk.Frame(g, bg=BG)
            blk.grid(row=gr, column=0, sticky="w", pady=((8, 0) if d == "l" else (2, 0)))
            gr += 1
            top = tk.Frame(blk, bg=BG)
            top.pack(anchor="w")
            tk.Label(top, text=text, bg=BG, fg=FG, width=9, anchor="w",
                     font=("Segoe UI", 9, "bold")).pack(side="left")
            cb = ttk.Combobox(top, state="readonly", width=12, height=16)
            cb.pack(side="left", padx=4)
            cb.bind("<<ComboboxSelected>>", lambda e, d=d: self.on_dir(d))
            btn = ttk.Button(top, text="Record", style="S.TButton", command=lambda d=d: self.record_dir(d))
            btn.pack(side="left", padx=4)
            bot = tk.Frame(blk, bg=BG)
            bot.pack(anchor="w", pady=(2, 0))
            bar = DzBar(bot, lambda v, d=d: self.on_dzbar(d, v))
            bar.cv.pack(side="left")
            lab = tk.Label(bot, text="", width=6, bg=BG, fg=VIOLET, font=("Segoe UI", 9, "bold"), anchor="w")
            lab.pack(side="left", padx=(6, 0))
            soft = Chip(bot, "\u2248 Soft start", lambda d=d: self.on_soft(d), ACC)
            soft.pack(side="left", padx=3)
            self.tip(soft, "Soft start: a light push moves gently. Off = like a keyboard key: past the dead zone "
                           "it is instantly 100%.")
            pri = Chip(bot, "\u2605 Priority", lambda d=d: self.on_pri(d), PENDING, on=False)
            self.tip(pri, "Priority: when this direction is pushed, the opposite one is cancelled until "
                          "you push it past 'Override at'.")
            self.dsrc[d], self.dbar[d], self.dbtn[d], self.dzlab[d] = cb, bar, btn, lab
            self.soft_chip[d], self.pri_chip[d] = soft, pri
        rr = tk.Frame(g, bg=BG)
        rr.grid(row=gr, column=0, sticky="w", pady=(8, 0))
        gr += 1
        ttk.Button(rr, text="Record all 4 directions", style="T.TButton",
                   command=self.record_all).pack(side="left")
        ttk.Checkbutton(rr, text="Move the 4 dead zones together", variable=self.dz_link,
                        style="T.TCheckbutton").pack(side="left", padx=12)
        cr = tk.Frame(g, bg=BG)
        cr.grid(row=gr, column=0, sticky="w", pady=(12, 0))
        gr += 1
        self.cl_lab = tk.Label(cr, text="L3 CLICK", bg=BG, fg=FG, width=9, anchor="w", font=("Segoe UI", 9, "bold"))
        self.cl_lab.pack(side="left")
        self.cl_src = ttk.Combobox(cr, state="readonly", width=12, height=16)
        self.cl_src.pack(side="left", padx=4)
        self.cl_src.bind("<<ComboboxSelected>>", self.on_click_src)
        ttk.Button(cr, text="Detect", style="S.TButton",
                   command=lambda: self.begin([self.click_key()])).pack(side="left", padx=4)
        ttk.Button(cr, text="Clear", style="S.TButton",
                   command=lambda: self.clear([self.click_key()])).pack(side="left")
        self.tip(self.cl_src, "Pressing the stick down (L3 / R3). Same setting as the L3 / R3 button on the picture.")
        self.cl_kbm = tk.Frame(g, bg=BG)
        self.cl_kbm.grid(row=gr, column=0, sticky="w", pady=(4, 0))
        gr += 1
        tk.Label(self.cl_kbm, text="PRESSES", bg=BG, fg=VIOLET, font=("Segoe UI", 8, "bold")).pack(
            side="left", padx=(0, 8))
        self.cl_key = ttk.Combobox(self.cl_kbm, state="readonly", width=14, height=16, values=KEY_NAMES)
        self.cl_key.pack(side="left", padx=(0, 8))
        self.cl_key.bind("<<ComboboxSelected>>", self.on_click_key)
        self.cl_rec = ttk.Button(self.cl_kbm, text="Record key", style="T.TButton", command=self.rec_click_key)
        self.cl_rec.pack(side="left")
        tk.Label(g, text="amber = drift (ignored)  \u00b7  green = movement  \u00b7  white line = peak drift  \u00b7  "
                         "red = cancelled\nviolet marker = dead zone: drag it, wheel = fine step, double-click = reset",
                 bg=BG, fg=DIM, font=("Segoe UI", 7), anchor="w", justify="left").grid(
            row=gr, column=0, sticky="w", pady=(6, 0))
        k = self.ed_kbm = tk.Frame(ed, bg=BG)
        tk.Label(k, text="PRESSES", bg=BG, fg=VIOLET, font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 8))
        self.ed_key = ttk.Combobox(k, state="readonly", width=14, height=16, values=KEY_NAMES)
        self.ed_key.pack(side="left", padx=(0, 8))
        self.ed_key.bind("<<ComboboxSelected>>", self.on_key_pick)
        self.ed_rec = ttk.Button(k, text="Record key", style="T.TButton", command=self.rec_key)
        self.ed_rec.pack(side="left")
        r = self.ed_role = tk.Frame(ed, bg=BG)
        tk.Label(r, text="THIS STICK", bg=BG, fg=VIOLET, font=("Segoe UI", 8, "bold")).pack(side="left", padx=(0, 8))
        self.ed_rolecb = ttk.Combobox(r, state="readonly", width=24)
        self.ed_rolecb.pack(side="left")
        self.ed_rolecb.bind("<<ComboboxSelected>>", self.on_role)
        ttk.Button(r, text="Keys / mouse...", style="T.TButton", command=self.open_kbm).pack(side="left", padx=8)
        self.legend_title = tk.Label(ed, text="", bg=BG, fg=VIOLET, font=("Segoe UI", 8, "bold"), anchor="w")
        self.legend_title.pack(fill="x", padx=10, pady=(6, 2))
        self.legend = tk.Frame(ed, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        self.legend.pack(fill="x", padx=10, pady=(0, 8))
        self.refresh_editor()

    def select(self, keys):
        keys = list(keys)
        if keys and keys[0] in ("l3", "r3"):                # L3 / R3 = the stick itself
            keys = [keys[0][0] + "x", keys[0][0] + "y"]
        self.sel = tuple(keys)
        self.refresh_editor()

    def _pack_legend(self):
        self.legend_title.pack(fill="x", padx=10, pady=(6, 2))
        self.legend.pack(fill="x", padx=10, pady=(0, 8))

    def refresh_editor(self):
        k = self.sel
        for w in (self.ed_dig, self.ed_trig, self.ed_stick, self.ed_kbm, self.ed_role, self.legend_title,
                  self.legend):
            w.pack_forget()
        self.refresh_legend()
        if not k or not self.js:
            self.ed_title.config(text="Click a stick, button or D-Pad on the picture to edit it")
            self._pack_legend()
            return
        kbm = self.mode == "kbm"
        pk = dict(padx=10, pady=(0, 6), anchor="w")
        if k[0] in STICK_KEYS:
            side = k[0][0]
            self.ed_title.config(text=("LEFT" if side == "l" else "RIGHT") +
                                 " stick  -  press Record next to a direction, then push the stick that way")
            if kbm:
                self.ed_rolecb["values"] = ROLES_L if side == "l" else ROLES_R
                self.ed_rolecb.set(self.cur_role(side))
                self.ed_role.pack(**pk)
            names, dirs = self.src_names(), self.stick_dirs(side)
            for d in "udlr":
                self.dsrc[d]["values"] = names
                self.dsrc[d].set(self.src_name(dirs[d]))
            self.sync_dz(side)
            ck = side + "3"                                     # the click of this stick
            self.cl_lab.config(text=ck.upper() + " CLICK")
            self.cl_src["values"] = names
            self.cl_src.set(self.src_name(self.map.get(ck)))
            if kbm:
                self.cl_key.set(self.kbm["keys"].get(ck, "(none)"))
                self.cl_kbm.grid()
            else:
                self.cl_kbm.grid_remove()
            self.ed_stick.pack(**pk)
            return                                              # control map stays hidden for sticks
        self.ed_title.config(text=f"{self.ctl_name(k[0])}   -   choose the source on your controller")
        self.ed_src["values"] = self.src_names()
        self.ed_src.set(self.src_name(self.map.get(k[0])))
        self.ed_dig.pack(**pk)
        if k[0] in ("l2", "r2"):
            self.trig_soft.set(self.soft.get(k[0], True))
            self.trig_on.set(self.ton.get(k[0], False))
            self.tbar.set_dz(self.tth[k[0]])
            self.tlab.config(text=f"{self.tth[k[0]] * 100:g}%")
            self.ed_trig.pack(**pk)
        if kbm and k[0] in DIGITAL:
            self.ed_key.set(self.kbm["keys"].get(k[0], "(none)"))
            self.ed_kbm.pack(**pk)
        self._pack_legend()

    def cur_role(self, side):
        ms = self.kbm.get("mouse_stick") or ("r" if self.kbm.get("right_mouse", True) else "none")
        if ms == side:
            return ROLES_L[1]
        if side == "l" and self.kbm.get("left_keys", True):
            return ROLES_L[0]
        return ROLES_L[2]

    def on_role(self, _e=None):
        if not (self.sel and self.sel[0] in STICK_KEYS):
            return
        side, v, kbm = self.sel[0][0], self.ed_rolecb.get(), self.kbm
        ms = kbm.get("mouse_stick") or ("r" if kbm.get("right_mouse", True) else "none")
        if v == ROLES_L[1]:
            kbm["mouse_stick"] = side
        else:
            if ms == side:
                kbm["mouse_stick"] = "none"
            if side == "l":
                kbm["left_keys"] = (v == ROLES_L[0])
        self.kbm_changed()

    def on_key_pick(self, _e=None):
        if self.sel:
            self.kbm["keys"][self.sel[0]] = self.ed_key.get()
            self.kbm_changed()

    def rec_key(self):
        if not self.sel:
            return
        again = self.krec == self.sel[0]
        self.stop_krec()
        if not again:
            self.krec = self.sel[0]
            self.ed_rec.config(text="Press a key...")
            self.cv.focus_set()

    def stop_krec(self):
        if self.krec:
            self.krec = None
            self.ed_rec.config(text="Record key")
            self.cl_rec.config(text="Record key")

    def key_event(self, e):
        name = VK_NAMES.get(e.keycode)
        if self.krec and name:
            self.kbm["keys"][self.krec] = name
            self.stop_krec()
            self.kbm_changed()
        return "break"

    def src_names(self):
        js, out = self.js, ["(none)"]
        out += [f"Button {i}" for i in range(js.get_numbuttons())]
        for h in range(js.get_numhats()):
            out += [f"POV {h + 1} {d}" for d in HAT_DIRS]
        for i in range(js.get_numaxes()):
            out += [f"Axis {i} +", f"Axis {i} -"]
        return out

    @staticmethod
    def src_name(m):
        if not m:
            return "(none)"
        if m[0] == "button":
            return f"Button {m[1]}"
        if m[0] == "hat":
            d = next((n for n, v in HAT_DIRS.items() if tuple(v) == tuple(m[2])), "Up")
            return f"POV {m[1] + 1} {d}"
        return f"Axis {m[1]} {'+' if m[2] > 0 else '-'}"

    @staticmethod
    def src_parse(s):
        p = s.split()
        if p[0] == "Button":
            return ["button", int(p[1])]
        if p[0] == "POV":
            return ["hat", int(p[1]) - 1, list(HAT_DIRS[p[2]])]
        if p[0] == "Axis":
            return ["axis", int(p[1]), 1 if p[2] == "+" else -1]
        return None

    def on_src(self, _e=None):
        if self.sel and self.sel[0] not in STICK_KEYS:
            self.map[self.sel[0]] = self.src_parse(self.ed_src.get())
            self.save()

    def click_key(self):
        return (self.sel[0][0] if self.sel else "l") + "3"

    def on_click_src(self, _e=None):
        if self.sel and self.sel[0] in STICK_KEYS:
            self.map[self.click_key()] = self.src_parse(self.cl_src.get())
            self.save()

    def on_click_key(self, _e=None):
        if self.sel and self.sel[0] in STICK_KEYS:
            self.kbm["keys"][self.click_key()] = self.cl_key.get()
            self.kbm_changed()

    def rec_click_key(self):
        if not (self.sel and self.sel[0] in STICK_KEYS):
            return
        ck = self.click_key()
        again = self.krec == ck
        self.stop_krec()
        if not again:
            self.krec = ck
            self.cl_rec.config(text="Press a key...")
            self.cv.focus_set()

    def stick_dirs(self, side):
        m = self.map
        ks = {d: side + d for d in "udlr"}
        if any(k in m for k in ks.values()):
            return {d: m.get(k) for d, k in ks.items()}
        r = dict.fromkeys("udlr")
        y, x = m.get(side + "y"), m.get(side + "x")
        if y and y[0] == "axis":
            r["u"], r["d"] = ["axis", y[1], y[2]], ["axis", y[1], -y[2]]
        if x and x[0] == "axis":
            r["r"], r["l"] = ["axis", x[1], x[2]], ["axis", x[1], -x[2]]
        return r

    def stick_values(self):
        out = {}
        for side in "lr":
            dirs = self.stick_dirs(side)
            raw = {d: dir_raw(self.js, self.rest, dirs[d]) for d in "udlr"}
            a = {d: (dz_apply(raw[d], self.dzs[side + d], self.soft[side + d])
                     if dirs[d] and dirs[d][0] == "axis" else raw[d]) for d in "udlr"}
            for ax, (neg, pos) in PAIRS:
                self.apply_lock(side + ax, neg, pos, raw, a)
            out[side + "x"] = clamp(a["r"] - a["l"], -1.0, 1.0)
            out[side + "y"] = clamp(a["u"] - a["d"], -1.0, 1.0)
        return out

    def apply_lock(self, key, neg, pos, raw, a):
        """Unsynced axis: once the priority direction has been used, its opposite is cancelled
        until the opposite is pushed on purpose (past 'Override at')."""
        c = self.prio[key]
        p = c["pri"]
        if c["sync"] or p not in (neg, pos):
            self.locked.pop(key, None)
            return
        o = pos if p == neg else neg
        lk = self.locked.get(key, False)
        if a[p] > 0:
            lk = True
        elif lk and raw[o] >= c["th"]:
            lk = False
        self.locked[key] = lk
        if lk:
            a[o] = 0.0

    def materialize(self):
        side = self.sel[0][0]
        for d, m in self.stick_dirs(side).items():
            self.map[side + d] = m

    def on_dir(self, d):
        if self.sel and self.sel[0] in STICK_KEYS:
            self.materialize()
            self.map[self.sel[0][0] + d] = self.src_parse(self.dsrc[d].get())
            self.save()

    def record_dir(self, d):
        if self.sel and self.sel[0] in STICK_KEYS:
            self.materialize()
            self.begin([self.sel[0][0] + d])

    def record_all(self):
        if self.sel and self.sel[0] in STICK_KEYS:
            self.materialize()
            self.begin([self.sel[0][0] + d for d in "udlr"])

    def tip(self, w, text):
        w.bind("<Enter>", lambda e: self.hint.config(text=text), add="+")
        w.bind("<Leave>", lambda e: self.hint.config(text=""), add="+")

    def sync_dz(self, side, scale=True):
        """Show this stick's dead zones, soft-start tags and direction locks on the controls."""
        for d in "udlr":
            v = self.dzs[side + d]
            self.dbar[d].set_dz(v)
            self.dzlab[d].config(text=f"{v * 100:g}%")
            self.soft_chip[d].set(self.soft[side + d])
        for ax, (neg, pos) in PAIRS:
            c = self.prio[side + ax]
            syn = c["sync"]
            chip = self.sync_chip[ax]
            chip.col = GREEN if syn else PENDING
            chip.set(True, "\u21c4  Synced  (normal)" if syn else "\u21c4  Unsynced  (priority)")
            if scale:
                self.ov_var[ax].set(c["th"] * 100)
            self.ov_lab[ax].config(text=f"{c['th'] * 100:.0f}%")
            fr = self.ov_frame[ax]
            if syn and fr.winfo_manager():
                fr.pack_forget()
            elif not syn and not fr.winfo_manager():
                fr.pack(side="left", padx=12)
            for d, o in ((neg, pos), (pos, neg)):
                ch = self.pri_chip[d]
                if syn and ch.winfo_manager():
                    ch.pack_forget()
                elif not syn and not ch.winfo_manager():
                    ch.pack(side="left", padx=3)
                ch.set(c["pri"] == d)
                self.dbar[o].set_th(c["th"] if (not syn and c["pri"] == d) else None)

    def _side(self):
        return self.sel[0][0] if (self.sel and self.sel[0] in STICK_KEYS) else None

    def on_dzbar(self, d, v):
        side = self._side()
        if not side:
            return
        for x in ("udlr" if self.dz_link.get() else d):
            self.dzs[side + x] = v
        self.sync_dz(side)
        self.save()

    def on_tth(self, v):
        k = self.sel[0] if self.sel else None
        if k in ("l2", "r2"):
            self.tth[k] = v
            if not self.ton[k]:                         # touching the slider means you want it on
                self.ton[k] = True
                self.trig_on.set(True)
            self.tlab.config(text=f"{v * 100:g}%")
            self.save()

    def on_trig_on(self):
        k = self.sel[0] if self.sel else None
        if k in ("l2", "r2"):
            self.ton[k] = not self.ton[k]
            self.trig_on.set(self.ton[k])
            self.save()

    def on_trig_soft(self):
        k = self.sel[0] if self.sel else None
        if k in ("l2", "r2"):
            self.soft[k] = not self.soft.get(k, True)
            self.trig_soft.set(self.soft[k])
            self.save()

    def on_soft(self, d):
        side = self._side()
        if side:
            self.soft[side + d] = not self.soft[side + d]
            self.sync_dz(side)
            self.save()

    def on_sync(self, ax):
        side = self._side()
        if side:
            c = self.prio[side + ax]
            c["sync"] = not c["sync"]
            self.locked.pop(side + ax, None)
            self.sync_dz(side)
            self.save()

    def on_pri(self, d):
        side = self._side()
        if side:
            ax = "x" if d in "lr" else "y"
            c = self.prio[side + ax]
            c["pri"] = "" if c["pri"] == d else d                 # one priority direction per pair
            self.locked.pop(side + ax, None)
            self.sync_dz(side)
            self.save()

    def on_th(self, ax, v):
        side = self._side()
        if side:
            self.prio[side + ax]["th"] = clamp(round(float(v)) / 100, 0.1, 1.0)
            self.sync_dz(side, scale=False)
            self.save()

    def set_all_dz(self, v):
        v = clamp(round(v * 200) / 200, 0.0, DZ_MAX)
        self.dz = v
        self.dzs = {k: v for k in DIRLABELS}
        if self._side():
            self.sync_dz(self._side())
        self.save()

    def paint_editor(self):
        side = self.sel[0][0]
        dirs = self.stick_dirs(side)
        now = time.time()
        for d in "udlr":
            self.dbar[d].update(dir_raw(self.js, self.rest, dirs[d]), now)
        for ax, (neg, pos) in PAIRS:
            c = self.prio[side + ax]
            lk = (not c["sync"]) and c["pri"] in (neg, pos) and self.locked.get(side + ax, False)
            for d in (neg, pos):
                self.dbar[d].set_locked(bool(lk) and d != c["pri"])
        for d in "udlr":
            t = "Move stick..." if self.pending == side + d else "Record"
            if self.cache.get(("t", d)) != t:
                self.dbtn[d].config(text=t)
                self.cache[("t", d)] = t

    # ----- remapping
    def begin(self, keys):
        if not self.js:
            self.say("No controller selected.")
            return
        self.auto = None
        self.queue = list(keys)
        self.next_assign()

    def begin_wizard(self):
        if not self.js:
            self.say("No controller selected.")
            return
        st = STYLES[self.mode]
        self.chain = [] if st.get("nosticks") else ["l", "r"]
        self.begin([k for k in DIGITAL if k not in st["hide"]])

    def next_assign(self):
        self.wait = True
        if self.queue:
            self.pending = self.queue.pop(0)
            self.say(f"{DIRLABELS.get(self.pending) or self.ctl_name(self.pending)}  -  now do it on your controller   (Esc = cancel)")
        else:
            self.pending = None
            if self.chain:
                self.auto_start(self.chain.pop(0))
            else:
                self.say("Done. Saved.")

    def cancel(self):
        self.queue, self.pending, self.chain, self.auto = [], None, [], None
        self.say()

    def clear(self, keys):
        keys = list(keys)
        for k in list(keys):                                # clearing a stick also clears its click + directions
            if k in STICK_KEYS:
                for x in (k[0] + "3",) + tuple(k[0] + d for d in "udlr"):
                    if x not in keys:
                        keys.append(x)
        for k in keys:
            self.map[k] = None
        self.save()
        if self.dlg:
            self.dlg.sync()
        self.refresh_editor()
        self.say("Cleared: " + ", ".join(LABELS.get(k, k) for k in keys))

    def open_sticks(self):
        if not self.js:
            self.say("No controller selected.")
        elif self.dlg:
            self.dlg.top.lift()
        else:
            self.dlg = StickDialog(self)

    # ----- stick auto-detect (state machine run from poll)
    def auto_start(self, side):
        if not self.js:
            self.say("No controller selected.")
            return
        self.pending, self.queue = None, []
        self.auto = {"side": side, "phase": "base", "t": time.time()}
        self.say(f"{'LEFT' if side == 'l' else 'RIGHT'} stick setup: keep your hands off the controller...")

    def auto_step(self):
        a, js, now = self.auto, self.js, time.time()
        n = js.get_numaxes()
        vals = [js.get_axis(i) for i in range(n)]
        name = "LEFT" if a["side"] == "l" else "RIGHT"
        ph = a["phase"]
        if ph == "base":
            if now - a["t"] > 0.8:
                self.rest = vals[:]
                a["lo"], a["hi"], a["phase"], a["t"] = vals[:], vals[:], "circle", now
                self.say(f"Move the {name} stick in BIG circles for 3 seconds")
        elif ph == "circle":
            for i, v in enumerate(vals):
                a["lo"][i], a["hi"][i] = min(a["lo"][i], v), max(a["hi"][i], v)
            if now - a["t"] > 3:
                rng = sorted(range(n), key=lambda i: a["hi"][i] - a["lo"][i], reverse=True)[:2]
                if len(rng) < 2 or a["hi"][rng[1]] - a["lo"][rng[1]] < 0.8:
                    self.auto, self.chain = None, []
                    self.say("Couldn't see the stick move. If your pad has an ANALOG button, turn it on and try again.")
                else:
                    a["c"], a["phase"] = rng, "right"
                    self.say(f"Now push the {name} stick fully RIGHT and hold it")
        elif ph == "right":
            d = {i: vals[i] - self.rest[i] for i in a["c"]}
            i = max(d, key=lambda k: abs(d[k]))
            if abs(d[i]) > 0.6:
                a["x"], a["xs"] = i, (1 if d[i] > 0 else -1)
                a["y"] = [c for c in a["c"] if c != i][0]
                a["phase"] = "rel"
                self.say("Release the stick...")
        elif ph == "rel":
            if all(abs(vals[i] - self.rest[i]) < 0.3 for i in a["c"]):
                a["phase"] = "up"
                self.say(f"Now push the {name} stick fully UP and hold it")
        elif ph == "up":
            d = vals[a["y"]] - self.rest[a["y"]]
            if abs(d) > 0.6:
                s = a["side"]
                self.map[s + "x"] = ["axis", a["x"], a["xs"]]
                self.map[s + "y"] = ["axis", a["y"], 1 if d > 0 else -1]
                for dd in "udlr":
                    self.map.pop(s + dd, None)
                self.save()
                self.auto = None
                self.refresh_editor()
                if self.dlg:
                    self.dlg.sync()
                if self.chain:
                    self.auto_start(self.chain.pop(0))
                else:
                    self.say(f"{name} stick done. Saved.")

    # ----- main per-tick work
    def poll(self, visible):
        js = self.js
        if not js:
            return
        if self.auto:
            self.auto_step()
        elif self.pending:
            if self.wait:
                if detect(js, self.rest, single_hat=False) is None:
                    self.wait = False
            else:
                inp = detect(js, self.rest)
                if inp:
                    self.map[self.pending] = inp
                    self.save()
                    self.refresh_editor()
                    self.next_assign()

        m, rest = self.map, self.rest
        pressed = {k: is_pressed(js, rest, m.get(k)) for k in DIGITAL}
        amt = {k: trigger_amount(js, rest, m.get(k)) for k in ("l2", "r2")}
        for k in amt:
            soft = self.soft.get(k, True)
            if self.ton.get(k):
                # dead zone ON: nothing is sent until the pull passes the press point
                raw = amt[k]
                pressed[k] = raw > 0 and raw >= self.tth[k]
                amt[k] = dz_apply(raw, self.tth[k], soft) if pressed[k] else 0.0
            else:
                # dead zone OFF (default): the full pull is sent, the digital click is at half pull
                pressed[k] = amt[k] >= TTH_DEFAULT
                if not soft:                            # Soft start off: acts like a key, pressed = 100 %
                    amt[k] = 1.0 if pressed[k] else 0.0
        self.sticks = self.stick_values()
        if STYLES[self.mode].get("nosticks"):
            self.sticks = dict.fromkeys(STICK_KEYS, 0.0)

        if self.out:
            self.out.update(pressed, amt, self.sticks)
        self.apply_rumble()
        if visible:
            self.paint(pressed, amt)
        if self.dlg:
            self.dlg.refresh()
        if self.rdlg:
            self.rdlg.refresh()

    def set_fx(self):
        for a in self.aura:
            self.cv.itemconfigure(a, state="hidden")      # glow() shows them again only while emulating
        self.cv.itemconfig(self.body, outline=self.edge_col)
        self.cache.clear()

    def glow(self, t):
        """Green light around the pad while the virtual pad is on; no light at all when it is off.
        The canvas is touched only when the state changes (every change repaints the whole pad)."""
        cache, L = self.cache, self.lay
        on = bool(self.out)
        if cache.get("glow") == on:
            return
        cache["glow"] = on
        if on:
            for item, a in zip(self.aura, (.10, .20, .36, .60)):
                self.cv.itemconfig(item, outline=mix(SPOT, GREEN, a * .8), state="normal")
            self.cv.itemconfig(self.body, outline=mix(L["rim"], GREEN, .6))
        else:
            for item in self.aura:
                self.cv.itemconfig(item, state="hidden")
            self.cv.itemconfig(self.body, outline=self.edge_col)

    def render(self, k):
        """Move what is drawn towards the targets set by paint(); k = 1 snaps, <1 animates."""
        cv, cache, anim, fx = self.cv, self.cache, self.anim, self.app.fx
        for item, keys, base, on in self.items:
            ta, oc, sel = self.tgt.get(item, (0.0, on, False))
            a = anim.get(item, 0.0)
            a = ta if (k >= 1 or abs(ta - a) < .03) else a + (ta - a) * k
            anim[item] = a
            fill = mix(base, oc, a)
            if sel:
                out, w = ACC, 4
            else:
                out, w = mix(POUT, mix(oc, "#ffffff", .4), a), 2 + round(2 * a)
            key = (fill, out, w)
            if cache.get(item) != key:
                cv.itemconfig(item, fill=fill, outline=out, width=w)
                cache[item] = key
            halo = self.halos.get(item)
            if halo:
                if a > .04 or sel:
                    gc, g = (ACC, .35) if sel and a <= .04 else (oc, a)
                    hk = (mix(PSPOT, gc, .5 * g), mix(PSPOT, gc, .22 * g))
                    if cache.get(("h", item)) != hk:
                        cv.itemconfig(halo[0], outline=hk[0], state="normal")
                        cv.itemconfig(halo[1], outline=hk[1], state="normal")
                        cache[("h", item)] = hk
                elif cache.get(("h", item)) != "off":
                    cv.itemconfig(halo[0], state="hidden")
                    cv.itemconfig(halo[1], state="hidden")
                    cache[("h", item)] = "off"
        for key, (f, x) in self.fills.items():
            ty, y = self.tfill.get(key, 78), self.cy.get(key, 78)
            y = ty if (k >= 1 or abs(ty - y) < .6) else y + (ty - y) * k
            self.cy[key] = y
            if cache.get(f) != round(y):
                cv.coords(f, x + 5, round(y), x + 95, 78)
                cache[f] = round(y)
        for side, (d, cx, cy) in self.dots.items():
            tx, ty = self.tdot.get(side, (cx, cy))
            px, py = self.cd.get(side, (cx, cy))
            if k >= 1 or (abs(tx - px) < .6 and abs(ty - py) < .6):
                px, py = tx, ty
            else:
                px, py = px + (tx - px) * k, py + (ty - py) * k
            self.cd[side] = (px, py)
            q = (round(px), round(py))
            if cache.get(d) != q:
                cv.coords(d, q[0] - 14, q[1] - 14, q[0] + 14, q[1] + 14)
                cache[d] = q

    def paint(self, pressed, amt):
        hot = set()
        if self.pending:
            hot.add(self.pending)
        if self.auto:
            hot |= {self.auto["side"] + "x", self.auto["side"] + "y"}
        if self.pending in DIRLABELS or self.pending in ("l3", "r3"):
            hot |= {self.pending[0] + "x", self.pending[0] + "y", self.pending[0] + "3"}
        sel = set(self.sel) if self.sel else set()
        if self.sel and self.sel[0] in STICK_KEYS:          # selecting a stick selects its click too
            sel.add(self.sel[0][0] + "3")
        for item, keys, base, on in self.items:
            ks = set(keys)
            if hot & ks:
                t = (1.0, PENDING)
            elif any(pressed.get(k) for k in keys):
                t = (1.0, self.facecol.get(keys[0], on))
            else:
                t = (0.0, self.tgt.get(item, (0, on))[1])
            self.tgt[item] = t + (bool(sel & ks),)
        for k in self.fills:
            self.tfill[k] = round(78 - amt[k] * 44)
        for side, (d, cx, cy) in self.dots.items():
            self.tdot[side] = (cx + self.sticks[side + "x"] * 22, cy - self.sticks[side + "y"] * 22)
        if not self.app.fx_on:
            self.render(1.0)

        js, rest = self.js, self.rest
        parts = [f"Btn{i}" for i in range(js.get_numbuttons()) if js.get_button(i)]
        parts += [f"Hat{h}{js.get_hat(h)}" for h in range(js.get_numhats()) if js.get_hat(h) != (0, 0)]
        parts += [f"Axis{i}:{js.get_axis(i):+.1f}" for i in range(js.get_numaxes())
                  if i < len(rest) and abs(js.get_axis(i) - rest[i]) > 0.3]
        if self.sel and self.sel[0] in STICK_KEYS:
            self.paint_editor()
        elif self.sel and self.sel[0] in ("l2", "r2"):
            self.tbar.update(trigger_amount(js, rest, self.map.get(self.sel[0])), time.time())
        text = "Raw input: " + (" ".join(parts) if parts else "-")
        if text != self.last_raw:
            self.raw.config(text=text)
            self.last_raw = text


# ------------------------------------------------------------ application
class App:
    def __init__(self, root):
        self.root = root
        root.title("PX VirtualPad")
        root.configure(bg=BG)
        root.resizable(True, True)                  # the window can be resized freely
        pygame.init()
        try:
            pygame.mixer.quit()                     # not used: do not keep an audio device open
        except Exception:
            pass
        pygame.joystick.init()
        self.cfg = self.load()
        self.devs = []
        self.hider = Hider(self)
        if self.cfg.get("hidden"):
            self.hider.restore_all()
        self.theme()
        self.set = self.cfg["settings"]
        self.fx, self.fx_on = bool(self.set["fx"]), True
        self.shown, self.fn, self.t0, self.sdlg, self.ddlg = True, 0, time.time(), None, None
        self.tray, self.sweep, self.pics = Tray(self), [], []
        if PIL_OK:
            try:
                self.pics.append(ImageTk.PhotoImage(make_icon(64)))
                root.iconphoto(True, self.pics[0])
            except Exception:
                pass

        self.build_header()

        # everything under the header lives in a scrollable area, so a small window never hides anything
        self.holder = hold = tk.Frame(root, bg=BG)
        hold.pack(fill="both", expand=True)
        hold.grid_rowconfigure(0, weight=1)
        hold.grid_columnconfigure(0, weight=1)
        self.mcv = mcv = tk.Canvas(hold, bg=BG, highlightthickness=0)
        mvs = ttk.Scrollbar(hold, orient="vertical", command=mcv.yview)
        mhs = ttk.Scrollbar(hold, orient="horizontal", command=mcv.xview)
        mcv.grid(row=0, column=0, sticky="nsew")

        def _auto(bar, row, col, sticky):
            def f(lo, hi):
                bar.set(lo, hi)
                if float(lo) <= 0.0 and float(hi) >= 1.0:
                    bar.grid_remove()               # scrollbars only show when they are needed
                else:
                    bar.grid(row=row, column=col, sticky=sticky)
            return f
        mcv.configure(yscrollcommand=_auto(mvs, 0, 1, "ns"), xscrollcommand=_auto(mhs, 1, 0, "ew"))
        self.inner = inner = tk.Frame(mcv, bg=BG)
        self.mwin = mcv.create_window((0, 0), window=inner, anchor="nw")

        def _sync(_e=None):
            rw, rh = inner.winfo_reqwidth(), inner.winfo_reqheight()
            cw, ch = mcv.winfo_width(), mcv.winfo_height()
            W, H = max(cw, rw), max(ch, rh)
            mcv.itemconfigure(self.mwin, width=W, height=H)
            mcv.configure(scrollregion=(0, 0, W, H))
        mcv.bind("<Configure>", _sync)
        inner.bind("<Configure>", _sync)
        root.bind("<MouseWheel>", self.on_wheel, add="+")
        root.bind("<Shift-MouseWheel>", lambda e: self.on_wheel(e, True), add="+")

        self.nb = ttk.Notebook(inner)
        self.nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.slots = [Slot(self, i, self.nb) for i in range(SLOTS)]
        for s in self.slots:
            self.nb.add(s.frame, text=f"  Player {s.n + 1}  ")
            s.update_status()

        root.bind("<Escape>", self.on_escape)
        root.bind("<KeyPress>", self.on_key)
        root.protocol("WM_DELETE_WINDOW", self.on_close_btn)
        self.scan()
        self.apply_fx()
        self._tsig = None
        self.upd = {"kind": "idle"}
        self.upd_q = queue.Queue()
        self.build_version()
        self.fit_window()
        self.root.after(4000, self.upd_schedule)
        self.root.after(400, self.auto_enable)
        if self.set.get("tray_always") and PIL_OK and TRAY_OK:
            self.tray.start()
        self.tick()
        self.anim_tick()
        if "--tray" in sys.argv:
            if PIL_OK and TRAY_OK:
                self.hide_to_tray()
            else:
                root.iconify()
        elif self.fx:
            self.fade(0.0)

    def fit_window(self):
        """Default size 1160 x 835 (smaller only if the screen is smaller). After that it is yours to resize."""
        r = self.root
        r.update_idletasks()
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        w, h = min(DEFAULT_W, sw - 40), min(DEFAULT_H, sh - 90)
        r.minsize(560, 360)
        r.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 20)}")

    def on_wheel(self, e, horizontal=False):
        """Mouse wheel scrolls the page - except over controls that use the wheel themselves."""
        w = e.widget
        try:
            if isinstance(w, (ttk.Combobox, tk.Listbox, tk.Text)) or (not horizontal and w.bind("<MouseWheel>")):
                return
        except Exception:
            return
        cv = self.mcv
        if horizontal:
            if cv.xview() != (0.0, 1.0):
                cv.xview_scroll(-1 if e.delta > 0 else 1, "units")
        elif cv.yview() != (0.0, 1.0):
            cv.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def build_header(self):
        hd = self.head = tk.Canvas(self.root, height=68, bg=BG, highlightthickness=0)
        hd.pack(fill="x", **({"before": self.holder} if getattr(self, "holder", None) else {}))
        self.glyphs, self._hkind = [], None
        cols = [mix(HEAD, BG, min(1.0, ((x // 10 * 10) / 820) ** .8)) for x in range(1800)]
        grad = tk.PhotoImage(width=1800, height=1)
        grad.put("{" + " ".join(cols) + "}", to=(0, 0))
        self.pics.append(grad.zoom(1, 66))
        hd.create_image(0, 0, image=self.pics[-1], anchor="nw")
        for ox, oy, rr, cc in ((190, 14, 44, ORBS[0]), (340, 58, 30, ORBS[1]), (60, 66, 34, ORBS[2]),
                               (520, 10, 24, ORBS[3])):
            hd.create_oval(ox - rr, oy - rr, ox + rr, oy + rr, outline="", tags="orb",
                           fill=mix(mix(HEAD, BG, min(1.0, (ox / 820) ** .8)), cc, .20))
        hd.create_rectangle(0, 66, 1800, 67, fill=mix(BG, ACC, .22), outline="", tags="ui")
        if PIL_OK:
            self.pics.append(ImageTk.PhotoImage(make_icon(46)))
            hd.create_image(18, 11, image=self.pics[-1], anchor="nw", tags="ui")
        hd.create_text(80, 24, text="PX VirtualPad", anchor="w", fill=FG, font=("Segoe UI", 17, "bold"), tags="ui")
        hd.create_text(80, 48, text="Any gamepad  \u2192  PlayStation / Xbox pad  or  keyboard + mouse",
                       anchor="w", fill=DIM, font=("Segoe UI", 9), tags="ui")
        self.sweep = [hd.create_rectangle(0, 66, 0, 68, fill=c, outline="") for c in
                      (mix(BG, ACC, .3), ACC, mix(BG, ACC, .3))]
        btn = ttk.Button(hd, text="\u2699  Settings", style="T.TButton", command=self.open_settings)
        win = hd.create_window(0, 33, window=btn, anchor="e")
        btn2 = ttk.Button(hd, text="Show hidden controllers", style="T.TButton", command=self.unhide_all)
        win2 = hd.create_window(0, 33, window=btn2, anchor="e")
        btn3 = ttk.Button(hd, text="\u2665  Donate", style="D.TButton", command=self.open_donate)
        win3 = hd.create_window(0, 33, window=btn3, anchor="e")

        def place(e=None):
            x = hd.winfo_width() - 18
            hd.coords(win3, x, 33)
            x -= btn3.winfo_reqwidth() + 10
            hd.coords(win, x, 33)
            x -= btn.winfo_reqwidth() + 10
            hd.coords(win2, x, 33)
            self.move_glyphs(0, time.time() - getattr(self, "t0", time.time()))
        hd.bind("<Configure>", place)
        self.sync_glyphs()

    def head_kind(self):
        """Which symbols fall in the header: from the output chosen for the player that is on screen."""
        try:
            m = self.slots[self.nb.index("current")].mode
        except Exception:
            m = "ds4"
        return {"ds4": "ps", "x360": "xb", "kbm": "kbm"}.get(m, "orb")

    def sync_glyphs(self):
        kind = self.head_kind()
        if kind == self._hkind:
            return
        self._hkind = kind
        hd = self.head
        hd.delete("glyph")
        self.glyphs = []
        hd.itemconfigure("orb", state="normal" if kind == "orb" else "hidden")
        if kind == "orb":
            return
        base = mix(HEAD, BG, .35)
        if kind == "ps":
            syms = [(n, mix(base, c, .45)) for n, c in HEAD_PS]
        elif kind == "xb":
            syms = [(n, mix(base, c, .45)) for n, c in HEAD_XB]
        else:                                               # keyboard + mouse: cursors and key caps
            keys = ("W", "A", "S", "D", "E", "Shift", "Q", "R", "Space", "F", "Ctrl", "Tab")
            syms = []
            for i in range(12):
                syms.append(("cursor", mix(base, FG, .45)) if i % 3 == 0
                            else (keys[i], mix(base, ACC, .55)))
        n = 34
        for i in range(n):
            name, col = syms[i % len(syms)]
            d, tag = 14 + (i * 5) % 8, f"g{i}"
            tg = ("glyph", tag)
            if name == "cross":
                h = d * .32
                hd.create_line(-h, -h, h, h, fill=col, width=3, capstyle="round", tags=tg)
                hd.create_line(-h, h, h, -h, fill=col, width=3, capstyle="round", tags=tg)
            elif name == "circle":
                hd.create_oval(-d * .36, -d * .36, d * .36, d * .36, outline=col, width=3, tags=tg)
            elif name == "square":
                hd.create_rectangle(-d * .3, -d * .3, d * .3, d * .3, outline=col, width=3, tags=tg)
            elif name == "triangle":
                r = d * .4
                hd.create_polygon(0, -r, r * .9, r * .7, -r * .9, r * .7, fill="", outline=col, width=3,
                                  joinstyle="round", tags=tg)
            elif name == "cursor":                          # mouse arrow
                k = d / 16
                pts = [(0, 0), (0, 15), (4, 11.3), (6.6, 17.2), (9, 16.2), (6.4, 10.4), (11.2, 10.4)]
                hd.create_polygon([v for px, py in pts for v in ((px - 5.6) * k, (py - 8.6) * k)],
                                  fill=mix(base, col, .35), outline=col, width=2, joinstyle="round", tags=tg)
            elif kind == "kbm":                             # key cap with its label
                w2, h2, r = d * (.95 if len(name) > 1 else .5), d * .5, 3
                x1, y1, x2, y2 = -w2, -h2, w2, h2
                hd.create_polygon(x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
                                  x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1, smooth=True, splinesteps=6,
                                  fill="", outline=col, width=2, tags=tg)
                hd.create_text(0, 0, text=name, fill=col, tags=tg,
                               font=("Segoe UI", 7 if len(name) > 1 else max(7, int(d * .5)), "bold"))
            else:                                           # Xbox letters inside a ring
                hd.create_oval(-d * .5, -d * .5, d * .5, d * .5, outline=col, width=2, tags=tg)
                hd.create_text(0, 0, text=name, fill=col, font=("Segoe UI", max(7, int(d * .45)), "bold"), tags=tg)
            hd.tag_lower(tag, "ui")
            m = d * 1.1
            self.glyphs.append(dict(tag=tag, d=d, m=m, ox=0.0, oy=0.0,
                                    fx=((i + 1) * 0.6180339887) % 1.0,           # spread evenly, no clusters
                                    p0=((i + 1) * 0.7548776662) % 1.0 * (66 + 2 * m),
                                    vy=9 + (i * 7) % 6,                          # slow: 9..14 px/s down
                                    k=2.0 + (i * 3) % 5 / 4))                    # and 2..3 px right per px down
        self.move_glyphs(0, 0)

    def move_glyphs(self, dt, t):
        """Every symbol drifts slowly from the top-left towards the bottom-right, all the time.
        Positions come straight from the clock, so there are no pauses and no bunching."""
        hd, W = self.head, max(self.head.winfo_width(), 1)
        for g in self.glyphs:
            m = g["m"]
            p = g["p0"] + t * g["vy"]
            ww = W + 2 * m
            y = p % (66 + 2 * m) - m
            x = (g["fx"] * ww + p * g["k"]) % ww - m
            hd.move(g["tag"], x - g["ox"], y - g["oy"])
            g["ox"], g["oy"] = x, y

    def retheme(self):
        """Apply the theme chosen in Settings right now, without restarting."""
        global THEME_MODE, THEME_ACCENT
        THEME_MODE = "light" if self.set.get("theme_mode") == "light" else "dark"
        acc = self.set.get("theme_accent", "default")
        THEME_ACCENT = acc if acc in ACCENTS else "default"
        globals().update(make_palette(THEME_MODE, THEME_ACCENT))
        self.root.configure(bg=BG)
        self.theme()
        self.head.destroy()
        self.build_header()
        for sl in self.slots:
            sl.rebuild_ui()
        self.apply_fx()
        self.build_version()
        if self.ddlg:
            self.ddlg.build()

    def cur_slot(self):
        try:
            return self.slots[self.nb.index("current")]
        except Exception:
            return self.slots[0]

    def on_key(self, e):
        s = self.cur_slot()
        if s.krec:
            return s.key_event(e)
        return None

    def on_escape(self, e):
        s = self.cur_slot()
        if s.krec:
            return s.key_event(e)
        for x in self.slots:
            x.cancel()
        return None

    def theme(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        hov = HOV
        for name, pad, size in (("T.TButton", (14, 7), 9), ("S.TButton", (8, 3), 8)):
            s.configure(name, background=BTN, foreground=FG, bordercolor=BTN, lightcolor=BTN, darkcolor=BTN,
                        borderwidth=0, focusthickness=0, padding=pad, font=("Segoe UI", size))
            s.map(name, background=[("pressed", VIOLET), ("active", hov)], bordercolor=[("active", hov)],
                  lightcolor=[("active", hov)], darkcolor=[("active", hov)])
        r_, g_, b_ = (int(ACC[i:i + 2], 16) for i in (1, 3, 5))
        on_acc = "#0b0d14" if 0.299 * r_ + 0.587 * g_ + 0.114 * b_ > 140 else "#ffffff"
        s.configure("D.TButton", background=ACC, foreground=on_acc, bordercolor=ACC, lightcolor=ACC, darkcolor=ACC,
                    borderwidth=0, focusthickness=0, padding=(14, 7), font=("Segoe UI", 9, "bold"))
        s.map("D.TButton", background=[("pressed", mix(ACC, "#000000", .2)), ("active", mix(ACC, "#ffffff", .18))],
              bordercolor=[("active", mix(ACC, "#ffffff", .18))], lightcolor=[("active", mix(ACC, "#ffffff", .18))],
              darkcolor=[("active", mix(ACC, "#ffffff", .18))])
        s.configure("I.TButton", background=BTN, foreground=ACC, bordercolor=BTN, lightcolor=BTN, darkcolor=BTN,
                    borderwidth=0, focusthickness=0, padding=(6, 3), font=("Segoe UI Symbol", 12, "bold"))
        s.map("I.TButton", background=[("pressed", VIOLET), ("active", hov)], bordercolor=[("active", hov)],
              lightcolor=[("active", hov)], darkcolor=[("active", hov)])
        s.configure("TCombobox", fieldbackground=BODY, background=BTN, foreground=FG, arrowcolor=ACC,
                    bordercolor=OUT, lightcolor=BODY, darkcolor=BODY, borderwidth=1, padding=4, arrowsize=14)
        s.map("TCombobox", fieldbackground=[("readonly", BODY)], foreground=[("readonly", FG)],
              selectbackground=[("readonly", BODY)], selectforeground=[("readonly", FG)],
              bordercolor=[("focus", ACC)])
        self.root.option_add("*TCombobox*Listbox.background", BODY)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", PRESSED)
        s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(2, 6, 2, 0))
        s.configure("TNotebook.Tab", background=PANEL, foreground=DIM, padding=(18, 9), borderwidth=0,
                    lightcolor=PANEL, bordercolor=BG, font=("Segoe UI", 10, "bold"))
        s.map("TNotebook.Tab", background=[("selected", TABSEL), ("active", BTN)],
              foreground=[("selected", ACC)], lightcolor=[("selected", TABSEL)])
        s.configure("P.TRadiobutton", background=PANEL, foreground=FG)
        s.map("P.TRadiobutton", background=[("active", PANEL)])
        s.configure("P.TCheckbutton", background=PANEL, foreground=FG)
        s.map("P.TCheckbutton", background=[("active", PANEL)])
        s.configure("Horizontal.TScale", background=ACC, troughcolor=BODY)
        s.configure("T.TCheckbutton", background=BG, foreground=FG)
        s.map("T.TCheckbutton", background=[("active", BG)])

    def load(self):
        cfg = {"slots": [None] * SLOTS, "profiles": {}, "hidden": [], "settings": dict(SETTINGS_DEFAULT)}
        try:
            with open(CFG, encoding="utf-8") as f:
                data = json.load(f)
            cfg["profiles"] = data.get("profiles", {})
            cfg["hidden"] = data.get("hidden", [])
            cfg["settings"].update(data.get("settings", {}))
            for i, v in enumerate(data.get("slots", [])[:SLOTS]):
                cfg["slots"][i] = v
        except Exception:
            pass
        return cfg

    def save(self):
        try:
            with open(CFG, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=1)
        except Exception:
            pass

    def scan(self):
        pygame.joystick.quit()
        pygame.joystick.init()
        kinds = {s.out.kind for s in self.slots if s.out}
        occ, devs = {}, []
        for i in range(pygame.joystick.get_count()):
            name = pygame.joystick.Joystick(i).get_name()
            low = name.lower()                                 # skip our own virtual pads
            if ("ds4" in kinds and name == "Wireless Controller") or ("x360" in kinds and "xbox 360" in low):
                continue
            k = occ.get(name, 0)
            occ[name] = k + 1
            devs.append({"idx": i, "name": name, "id": f"{name}#{k}"})
        self.devs = devs
        values = ["(none)"] + [f"{d['idx']}: {d['name']}" for d in devs]
        used = set()
        for s in self.slots:
            s.combo["values"] = values
            want = self.cfg["slots"][s.n]
            dev = None
            if want == "":
                pass
            elif want is None:                                   # first run: auto-pick a free pad
                dev = next((d for d in devs if d["id"] not in used), None)
                if dev:
                    self.cfg["slots"][s.n] = dev["id"]
            else:
                dev = next((d for d in devs if d["id"] == want and d["id"] not in used), None)
            if dev:
                used.add(dev["id"])
                s.attach(dev)
                s.combo.current(devs.index(dev) + 1)
            else:
                s.attach(None)
                s.combo.current(0) if want in ("", None) else s.combo.set(f"(not connected) {want}")
        self.save()

    def auto_enable(self, tries=0):
        """Option "Always enable virtual pad": switch the virtual pad on for every player that has a controller.
        If no controller is there yet (for example when starting with Windows) look again a few times."""
        if not self.set.get("always_enable", True):
            return
        ready = [s for s in self.slots if s.js and not s.out]
        for s in ready:
            s.toggle()
            if not s.out:                          # it could not start (message already shown): stop here
                return
        if not any(s.js or s.out for s in self.slots) and tries < 3:
            def again():
                if not any(s.out for s in self.slots):
                    self.scan()
                self.auto_enable(tries + 1)
            self.root.after((3000, 5000, 7000)[tries], again)

    def apply_fx(self):
        for item in self.sweep:
            self.head.itemconfigure(item, state="normal" if self.fx else "hidden")
        for s in self.slots:
            s.set_fx()
            s.update_status()
            if self.shown and s.js:
                s.render(1.0)
        if not self.fx:
            try:
                self.root.attributes("-alpha", 1.0)
            except Exception:
                pass
        self.fx_on = self.shown

    def fade(self, a):
        try:
            self.root.attributes("-alpha", min(1.0, a))
        except Exception:
            return
        if a < 1.0:
            self.root.after(16, lambda: self.fade(a + 0.1))

    def open_donate(self):
        if self.ddlg:
            self.ddlg.top.lift()
        else:
            self.ddlg = DonateDialog(self)

    # ----- update check (runs in a background thread, never blocks the window)
    @staticmethod
    def _vtuple(v):
        return tuple(int(x) for x in re.findall(r"\d+", str(v))) or (0,)

    def upd_schedule(self):
        """Automatic check: when it is due, and then re-checked every hour while the program stays open."""
        try:
            if self.set.get("upd_auto", True) and UPDATE_URL and self.upd.get("kind") != "checking":
                gap = UPDATE_EVERY.get(self.set.get("upd_every", "Week"), UPDATE_EVERY["Week"])
                if time.time() - float(self.set.get("upd_last", 0) or 0) >= gap:
                    self.check_updates(manual=False)
        finally:
            self.root.after(3600 * 1000, self.upd_schedule)

    def check_updates(self, manual=False):
        if self.upd.get("kind") == "checking":
            return
        if not UPDATE_URL:
            self.upd = {"kind": "error", "err": "No update address is set in this build (UPDATE_URL)."}
            self.upd_refresh()
            return
        self.upd = {"kind": "checking"}
        self.upd_refresh()

        def work():
            import urllib.request
            try:
                req = urllib.request.Request(UPDATE_URL, headers={"User-Agent": "PX-VirtualPad-update-check",
                                                                  "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                latest = str(data.get("tag_name") or data.get("version") or "").strip()
                if not latest:
                    raise ValueError("the answer has no version number")
                setup = ""
                for a in data.get("assets") or []:      # the Setup.exe attached to the release
                    if str(a.get("name", "")).lower().endswith("setup.exe"):
                        setup = a.get("browser_download_url") or ""
                        break
                self.upd_q.put({"latest": latest.lstrip("vV"), "url": data.get("html_url") or data.get("url") or "",
                                "setup": setup})
            except Exception as e:
                self.upd_q.put({"err": str(e)[:120] or "no connection"})
        import threading
        threading.Thread(target=work, daemon=True).start()
        self.root.after(300, self.upd_poll)

    def upd_poll(self):
        try:
            r = self.upd_q.get_nowait()
        except queue.Empty:
            self.root.after(300, self.upd_poll)
            return
        if "err" in r:
            self.upd = {"kind": "error", "err": r["err"]}
        else:
            self.set["upd_last"] = time.time()
            self.save()
            if self._vtuple(r["latest"]) > self._vtuple(APP_VERSION):
                self.upd = {"kind": "new", "latest": r["latest"], "url": r["url"], "setup": r.get("setup", "")}
            else:
                self.upd = {"kind": "latest"}
        self.upd_refresh()

    def upd_refresh(self):
        self.build_version()
        if self.sdlg:
            self.sdlg.refresh_upd()

    def open_update_page(self):
        """Download the new Setup.exe and start its wizard (Next, Next, Finish); no Setup file -> open the page."""
        st = self.upd
        if st.get("kind") == "new" and st.get("setup"):
            if not messagebox.askyesno("Update", f"Download version {st['latest']} now?\n\n"
                                       "When it is downloaded, PX VirtualPad closes and the setup wizard opens.\n"
                                       "Just press Next and Finish. Your settings and mappings are kept.",
                                       parent=self.sdlg.top if self.sdlg else self.root):
                return
            self.upd = dict(st, kind="downloading", pct=0)
            self.upd_refresh()
            import threading
            threading.Thread(target=self._download_setup, args=(st["setup"],), daemon=True).start()
            self.root.after(250, self.dl_poll)
            return
        url = st.get("url") or ""
        if url.startswith("http"):
            webbrowser.open(url)

    def _download_setup(self, url):
        import tempfile
        import urllib.request
        try:
            path = os.path.join(tempfile.gettempdir(), "PX_VirtualPad_Setup.exe")
            req = urllib.request.Request(url, headers={"User-Agent": "PX-VirtualPad-update"})
            with urllib.request.urlopen(req, timeout=20) as r, open(path, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    b = r.read(65536)
                    if not b:
                        break
                    f.write(b)
                    got += len(b)
                    self.upd_q.put({"pct": int(got * 100 / total) if total else -1})
            self.upd_q.put({"done": path})
        except Exception as e:
            self.upd_q.put({"dlerr": str(e)[:120] or "download failed"})

    def dl_poll(self):
        last = None
        try:
            while True:
                last = self.upd_q.get_nowait()
                if "done" in last or "dlerr" in last:
                    break
        except queue.Empty:
            pass
        if last is None:
            self.root.after(250, self.dl_poll)
            return
        if "pct" in last:
            if last["pct"] != self.upd.get("pct"):
                self.upd["pct"] = last["pct"]
                self.upd_refresh()
            self.root.after(250, self.dl_poll)
        elif "dlerr" in last:
            self.upd = {"kind": "error", "err": "Download failed: " + last["dlerr"]}
            self.upd_refresh()
        else:
            try:
                os.startfile(last["done"])           # the setup wizard
            except Exception as e:
                self.upd = {"kind": "error", "err": "Could not start the setup: " + str(e)[:100]}
                self.upd_refresh()
                return
            self.root.after(800, self.on_close)      # close ourselves so the installer can replace the program

    def tab_dot(self, color):
        """Small round dot (a tk image, so it can have its own colour) shown on the tab of a player that is on."""
        cache = self.__dict__.setdefault("_dots", {})
        img = cache.get(color)
        if img is None:
            n = 11
            img = tk.PhotoImage(master=self.root, width=n, height=n)
            c = (n - 1) / 2
            for y in range(n):
                for x in range(n):
                    if (x - c) ** 2 + (y - c) ** 2 <= (n / 2 - .4) ** 2:
                        img.put(color, (x, y))
            cache[color] = img
        return img

    def build_version(self):
        """Program version, small, in the bottom-right corner of the window."""
        old = getattr(self, "ver", None)
        if old:
            old.destroy()
        new = self.upd.get("kind") == "new"
        self.ver = tk.Label(self.root, bg=BG, fg=PENDING if new else DIM, font=("Segoe UI", 8),
                            text=f"v{APP_VERSION}" + (f"   \u2022   Update available: v{self.upd['latest']}  (click to install)" if new else ""),
                            cursor="hand2" if new else "")
        if new:
            self.ver.bind("<Button-1>", lambda e: self.open_update_page())
        self.ver.place(relx=1.0, rely=1.0, anchor="se", x=-24, y=-6)
        self.ver.lift()

    def open_settings(self):
        if self.sdlg:
            self.sdlg.top.lift()
        else:
            self.sdlg = SettingsDialog(self)

    def hide_to_tray(self):
        self.root.withdraw()
        self.shown = self.fx_on = False
        self.tray.start()

    def show_window(self):
        if not self.set.get("tray_always"):
            self.tray.stop()
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()
        self.shown, self.fx_on = True, True

    def tray_cmd(self, cmd):
        if cmd[0] == "show":
            self.show_window()
        elif cmd[0] == "toggle":
            self.slots[cmd[1]].toggle()
        elif cmd[0] == "settings":
            self.show_window()
            self.open_settings()
        elif cmd[0] == "refresh":
            self.scan()
            n = len(self.devs)
            self.tray.notify(f"{n} controller{'s' if n != 1 else ''} found." if n else "No controller found.")
        elif cmd[0] == "unhide":
            self.unhide_all(from_tray=True)
        elif cmd[0] == "fx":
            self.fx = not self.fx
            self.set["fx"] = self.fx
            self.save()
            self.apply_fx()
            if self.sdlg:
                self.sdlg.build()
            self.tray.refresh()
        elif cmd[0] == "exit":
            self.on_close()

    def tray_always_changed(self):
        if self.set.get("tray_always"):
            if PIL_OK and TRAY_OK:
                self.tray.start()
        elif self.shown:
            self.tray.stop()

    def tray_tip(self):
        if self.set.get("tray_notify", True) and not self.set.get("tray_tip_done"):
            self.set["tray_tip_done"] = True
            self.save()
            self.tray.notify("Still running in the tray. Click the icon to open it, right-click for commands.")

    def tray_sync(self):
        """Keep the tray icon / tooltip / menu in step with the players; notify about emulation changes."""
        sig = (tuple(bool(s.out) for s in self.slots), tuple(bool(s.js) for s in self.slots))
        if sig == self._tsig:
            return
        old, self._tsig = self._tsig, sig
        self.tray.refresh()
        if old and not self.shown and self.set.get("tray_notify", True):
            for n, (a, b) in enumerate(zip(sig[0], old[0])):
                if a != b:
                    self.tray.notify(f"Player {n + 1}: emulation {'on' if a else 'off'}")

    def tick(self):
        pygame.event.clear()
        self.fn += 1
        if self.fn % 12 == 0:
            self.shown = self.root.state() not in ("withdrawn", "iconic")
            try:
                fo = self.root.focus_displayof() is not None
            except Exception:
                fo = True
            self.fx_on = self.shown and (fo or not self.set.get("pause_bg", True))
            self.tray_sync()
            self.sync_glyphs()
        while True:
            try:
                self.tray_cmd(self.tray.q.get_nowait())
            except queue.Empty:
                break
        try:
            cur = self.nb.index("current")
        except Exception:
            cur = 0
        draw = self.shown and self.fn % 4 == 0
        for s in self.slots:
            try:
                s.poll(draw and s.n == cur)
            except Exception as e:
                s.say(f"Error: {e}")
        self.root.after(8, self.tick)

    def anim_tick(self):
        if self.fx_on:
            t = time.time() - self.t0
            try:
                cur = self.nb.index("current")
            except Exception:
                cur = 0
            s = self.slots[cur]
            s.render(0.38)
            s.glow(t)
            if s.out:
                q = (s.n, round((0.5 + 0.5 * math.sin(t * 4)) * 12))
                if q != getattr(self, "_pq", None):
                    self._pq = q
                    s.pill.config(bg=mix(GREEN, GREEN_DIM, q[1] / 12))
            if self.fx:                              # the Visual effects switch only moves the top-bar animation
                now = time.time()
                dt = min(now - getattr(self, "_ht", now), .1)
                self._ht = now
                self.move_glyphs(dt, t)
                x = (t * 320) % (self.head.winfo_width() + 260) - 260
                for i, item in enumerate(self.sweep):
                    self.head.coords(item, x + i * 60, 66, x + i * 60 + 60, 68)
        self.root.after(33, self.anim_tick)

    def unhide_all(self, from_tray=False):
        if not self.hider.ok:
            kind, msg = "info", "HidHide is not installed, so nothing is hidden by this program."
        elif self.hider.restore_all():
            kind, msg = "info", "All controllers hidden by this program are visible again."
        else:
            kind, msg = "error", "Could not restore them. Run this program as Administrator and try again."
        if from_tray and self.tray.icon:
            self.tray.notify(msg)
        elif kind == "info":
            messagebox.showinfo("HidHide", msg)
        else:
            messagebox.showerror("HidHide", msg)

    def restart(self):
        """Start a fresh copy of the program (used to apply a new theme) and close this one."""
        args = "" if getattr(sys, "frozen", False) else f'"{os.path.abspath(__file__)}"'
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        os.environ.pop("_MEIPASS2", None)
        try:
            if ctypes.windll.shell32.ShellExecuteW(None, "open", sys.executable, args, None, 1) > 32:
                self.on_close()
                return
        except Exception:
            pass
        messagebox.showinfo("Theme saved", "The theme is saved. Close and open the program again to see it.")

    def restart_admin(self):
        if relaunch("runas"):
            self.on_close()
            return True
        return False

    def on_close_btn(self):
        if self.set.get("tray_close") and PIL_OK and TRAY_OK:
            self.hide_to_tray()
            self.root.after(600, self.tray_tip)
        else:
            self.on_close()

    def on_close(self):
        self.tray.stop()
        for s in self.slots:
            s.stop_output()
        self.hider.restore_all()
        self.root.destroy()


if __name__ == "__main__":
    if os.name == "nt" and not is_admin() and _read_setting("always_admin"):
        if relaunch("runas"):                       # if Windows' prompt is refused, just keep running normally
            sys.exit(0)
    root = tk.Tk()
    App(root)
    root.mainloop()

# Send a screenshot tool's hotkey (Snipaste F1, PrintScreen, ...) with SendInput.
# Used by ThunderTiel's screenshot shortcut, see take_screenshot() in __init__.py.

import ctypes
from ctypes import wintypes as wt

INPUT_KEYBOARD, KEYEVENTF_KEYUP, KEYEVENTF_EXTENDEDKEY = 1, 0x2, 0x1

MODS = {"CTRL": (0x11,), "CONTROL": (0x11,), "SHIFT": (0x10,), "ALT": (0x12,),
        "WIN": (0x5B, 0x5C)}
NAMED = {"PRINTSCREEN": 0x2C, "PRTSC": 0x2C, "PRINT": 0x2C, "PAUSE": 0x13, "INSERT": 0x2D,
         "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "SCROLLLOCK": 0x91}
EXTENDED = {0x2C, 0x2D, 0x24, 0x23, 0x21, 0x22}


def parse_hotkey(text):
    """'F1', 'PrintScreen', 'Ctrl+Shift+A', 'Win+Shift+S' -> (vk, [modifier vk tuples]) or None."""
    parts = [p.strip().upper().replace(" ", "") for p in text.split("+") if p.strip()]
    if not parts:
        return None
    *mods, key = parts
    try:
        mods = [MODS[m] for m in mods]
    except KeyError:
        return None
    if key in NAMED:
        vk = NAMED[key]
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    elif len(key) == 1 and key.isalnum():
        vk = ord(key)
    else:
        return None
    return vk, mods


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):  # only here so the union has the right size
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


u32 = ctypes.windll.user32
u32.GetAsyncKeyState.restype, u32.GetAsyncKeyState.argtypes = ctypes.c_short, [ctypes.c_int]
u32.SendInput.restype, u32.SendInput.argtypes = wt.UINT, [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]


def send_hotkey(vk, mods):
    """Press modifiers, tap the key, release modifiers. Modifiers the user is still holding
    (e.g. Ctrl from ThunderTiel's Ctrl+F1) are released first, or the tool would see Ctrl+F1."""
    seq = [m[0] for m in mods]
    held = [v for v in (0xA2, 0xA3, 0xA0, 0xA1, 0xA4, 0xA5, 0x5B, 0x5C)  # L/R Ctrl, Shift, Alt, Win
            if u32.GetAsyncKeyState(v) & 0x8000]
    events = [(v, KEYEVENTF_KEYUP) for v in held] + [(m, 0) for m in seq] + [(vk, 0), (vk, KEYEVENTF_KEYUP)] + [(m, KEYEVENTF_KEYUP) for m in reversed(seq)]
    arr = (INPUT * len(events))()
    for i, (v, f) in enumerate(events):
        if v in EXTENDED or v in (0x5B, 0x5C):
            f |= KEYEVENTF_EXTENDEDKEY
        arr[i].type = INPUT_KEYBOARD
        arr[i].u.ki = KEYBDINPUT(v, 0, f, 0, 0)
    u32.SendInput(len(events), arr, ctypes.sizeof(INPUT))

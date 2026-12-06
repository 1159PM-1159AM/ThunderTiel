# Let screenshot tools (Snipaste, Print Screen...) capture Blender while ThunderTiel is on.
#
# ThunderTiel hides Blender from screen capture (it captures the screen behind Blender
# itself). When the user presses the screenshot hotkey, a low-level keyboard hook holds
# that key back for a moment, freezes the backdrop on its last frame, makes Blender
# capturable again, then passes the key on to the screenshot tool. A second later Blender
# is hidden from capture again and the live backdrop resumes.
#
# Only the configured hotkey is looked at; every other key passes straight through.

import ctypes, threading, time
from ctypes import wintypes as wt

WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_QUIT = 0x100, 0x101, 0x104, 0x105, 0x12
INPUT_KEYBOARD, KEYEVENTF_KEYUP, KEYEVENTF_EXTENDEDKEY = 1, 0x2, 0x1
MARK = 0x54544C31  # dwExtraInfo on keys we inject, so the hook lets them through

FREEZE_WAIT = 0.04    # let the capture thread finish its current frame
SHOW_WAIT = 0.25      # let Windows redraw Blender as capturable before the tool grabs
RESTORE_AFTER = 1.5   # then hide Blender from capture again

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


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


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


LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

u32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32
u32.SetWindowsHookExW.restype, u32.SetWindowsHookExW.argtypes = ctypes.c_void_p, [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]
u32.CallNextHookEx.restype, u32.CallNextHookEx.argtypes = LRESULT, [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
u32.UnhookWindowsHookEx.restype, u32.UnhookWindowsHookEx.argtypes = wt.BOOL, [ctypes.c_void_p]
u32.GetMessageW.restype, u32.GetMessageW.argtypes = wt.BOOL, [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
u32.PostThreadMessageW.restype, u32.PostThreadMessageW.argtypes = wt.BOOL, [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.SendInput.restype, u32.SendInput.argtypes = wt.UINT, [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
u32.GetAsyncKeyState.restype, u32.GetAsyncKeyState.argtypes = ctypes.c_short, [ctypes.c_int]
k32.GetModuleHandleW.restype, k32.GetModuleHandleW.argtypes = ctypes.c_void_p, [wt.LPCWSTR]
k32.GetCurrentThreadId.restype = wt.DWORD
k32.GetTickCount.restype = wt.DWORD


def _send_key(vk):
    flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0
    arr = (INPUT * 2)()
    for i, f in enumerate((flags, flags | KEYEVENTF_KEYUP)):
        arr[i].type = INPUT_KEYBOARD
        arr[i].u.ki = KEYBDINPUT(vk, 0, f, 0, MARK)
    u32.SendInput(2, arr, ctypes.sizeof(INPUT))


class SnapHook:
    """on_begin(): freeze backdrop + make Blender capturable. on_end(): undo it.
    Both are called from a worker thread and must be thread-safe."""

    def __init__(self, hotkey, on_begin, on_end):
        self.key = parse_hotkey(hotkey)
        self.on_begin, self.on_end = on_begin, on_end
        self.busy = False
        self.eat_vk = None     # the real key presses of the hotkey we are holding back
        self.tid = None
        self.thread = None
        self._proc = HOOKPROC(self._hook)  # keep a reference or ctypes frees the callback

    def _mods_held(self, mods):
        return all(any(u32.GetAsyncKeyState(v) & 0x8000 for v in alt) for alt in mods)

    def _hook(self, code, wparam, lparam):
        try:
            if code == 0 and self.key:
                k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk, mods = self.key
                if k.vkCode == vk and k.dwExtraInfo != MARK:
                    down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    if self.eat_vk == vk:
                        if not down:
                            self.eat_vk = None
                        return 1        # held-back key (and its auto-repeat / release)
                    if down and not self.busy and self._mods_held(mods):
                        print("ThunderTiel: screenshot: key reached ThunderTiel %d ms after it was pressed"
                              % ((k32.GetTickCount() - k.time) & 0xFFFFFFFF))
                        self.busy, self.eat_vk = True, vk
                        threading.Thread(target=self._snap, args=(vk,), daemon=True).start()
                        return 1
        except Exception as e:
            print("ThunderTiel: screenshot hook error:", e)
        return u32.CallNextHookEx(None, code, wparam, lparam)

    def _snap(self, vk):
        try:
            self.on_begin(FREEZE_WAIT)
            time.sleep(SHOW_WAIT)
            _send_key(vk)                 # now the screenshot tool sees the key
            print("ThunderTiel: screenshot: key passed on to the screenshot tool")
            time.sleep(RESTORE_AFTER)
        except Exception as e:
            print("ThunderTiel: screenshot passthrough failed:", e)
        finally:
            try:
                self.on_end()
            finally:
                self.busy = False

    def _loop(self, ready):
        self.tid = k32.GetCurrentThreadId()
        h = u32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, k32.GetModuleHandleW(None), 0)
        ready.set()
        if not h:
            print("ThunderTiel: could not install screenshot hotkey hook, error", ctypes.GetLastError())
            return
        print("ThunderTiel: screenshot hotkey hook on, key", self.key)
        msg = wt.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            u32.UnhookWindowsHookEx(h)

    def start(self):
        if self.key is None:
            print("ThunderTiel: screenshot hotkey not understood")
            return
        ready = threading.Event()
        self.thread = threading.Thread(target=self._loop, args=(ready,), daemon=True, name="ThunderTielSnapKey")
        self.thread.start()
        ready.wait(1.0)

    def stop(self):
        if self.thread is not None and self.tid:
            u32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
            self.thread.join(timeout=1.0)
        self.thread = None

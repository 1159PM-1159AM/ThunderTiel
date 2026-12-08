"""Hold-to-control: while the hold key is held down (Caps Lock by default), the
mouse goes through Blender to the window behind it, so you can click, scroll or
type in YouTube, PureRef, etc. without leaving Blender. Let go and Blender
takes the focus back.

How (Windows):
  - The key is caught by the F1 helper's keyboard hook (snip.py), outside
    Blender, so the press, its repeats and its release never reach any app,
    even after the focus has moved to the window behind.
  - Press: every Blender window becomes click-through (WS_EX_TRANSPARENT; it
    is already a layered window while ThunderTiel is on) and is kept on top
    (TOPMOST), so clicking the window behind gives it the keyboard focus
    without covering Blender. If the area under the mouse has a pinned window
    (pin.py), that window is made topmost too, right under Blender, so the
    clicks reach it even if other windows were covering it. Clicking it lifts
    it above Blender, so Blender is put back on top every 30 ms while held.
  - Release: Blender stops being click-through and topmost, the pinned window
    goes back to where it was in the window stack, and Blender gets the focus
    back.
"""

import sys, bpy

SUPPORTED = sys.platform == "win32"

KEYS = [   # (enum id, label, virtual-key code)
    ('NONE', "Off", 0),
    ('CAPSLOCK', "Caps Lock", 0x14),
    ('RCTRL', "Right Ctrl", 0xA3),
    ('SCROLLLOCK', "Scroll Lock", 0x91),
    ('PAUSE', "Pause", 0x13),
    ('INSERT', "Insert", 0x2D),
]
DEFAULT_KEY = 'CAPSLOCK'


def vk_of(key_id):
    return next((vk for k, _, vk in KEYS if k == key_id), 0)


_h = {"on": False, "focus": None, "blender": [], "was_top": set(), "pinned": 0, "pin_prev": 0, "pin_was_top": False}

if SUPPORTED:
    import ctypes
    from ctypes import wintypes as wt

    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    P = ctypes.c_void_p
    for fn, res, args in [
        (u32.IsWindow, wt.BOOL, [P]),
        (u32.IsIconic, wt.BOOL, [P]),
        (u32.GetWindow, P, [P, wt.UINT]),
        (u32.GetWindowLongW, wt.LONG, [P, ctypes.c_int]),
        (u32.SetWindowLongW, wt.LONG, [P, ctypes.c_int, wt.LONG]),
        (u32.SetWindowPos, wt.BOOL, [P, P, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]),
        (u32.GetForegroundWindow, P, []),
        (u32.SetForegroundWindow, wt.BOOL, [P]),
        (u32.BringWindowToTop, wt.BOOL, [P]),
        (u32.GetWindowThreadProcessId, wt.DWORD, [P, ctypes.POINTER(wt.DWORD)]),
        (u32.AttachThreadInput, wt.BOOL, [wt.DWORD, wt.DWORD, wt.BOOL]),
        (k32.GetCurrentThreadId, wt.DWORD, []),
    ]:
        fn.restype, fn.argtypes = res, args

    GWL_EXSTYLE = -20
    WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_LAYERED = 0x8, 0x20, 0x80000
    HWND_TOP, HWND_TOPMOST, HWND_NOTOPMOST = P(0), P(-1), P(-2)
    SWP_FLAGS = 0x1 | 0x2 | 0x10   # NOSIZE | NOMOVE | NOACTIVATE
    GW_HWNDPREV = 3

    def _style(h):
        return u32.GetWindowLongW(h, GWL_EXSTYLE)

    def _click_through(h, on):
        st = _style(h)
        if on:
            st |= WS_EX_TRANSPARENT | WS_EX_LAYERED   # layered is already set while ThunderTiel is on
        else:
            st &= ~WS_EX_TRANSPARENT
        u32.SetWindowLongW(h, GWL_EXSTYLE, st)

    def _focus(h):
        """Give the keyboard focus back to Blender (Windows only lets the app in front
        hand out the focus, so borrow its input queue for a moment)."""
        fg = u32.GetForegroundWindow()
        if fg == h:
            return
        me = k32.GetCurrentThreadId()
        other = u32.GetWindowThreadProcessId(fg, None) if fg else 0
        att = bool(other) and other != me and u32.AttachThreadInput(me, other, True)
        u32.BringWindowToTop(h)
        u32.SetForegroundWindow(h)
        if att:
            u32.AttachThreadInput(me, other, False)


def holding():
    return _h["on"]


def start(blender_hwnds, pinned_hwnd=0):
    """Key pressed: make Blender click-through, lift the pinned window (if any) under it."""
    if not SUPPORTED or _h["on"]:
        return
    wins = [h for h in blender_hwnds if h and u32.IsWindow(h)]
    if not wins:
        return
    fg = u32.GetForegroundWindow()
    _h.update(on=True, blender=wins, focus=fg if fg in wins else wins[0],
              pinned=0, pin_prev=0, pin_was_top=False)
    _h["was_top"] = {h for h in wins if _style(h) & WS_EX_TOPMOST}
    if pinned_hwnd and u32.IsWindow(pinned_hwnd) and not u32.IsIconic(pinned_hwnd):
        _h["pinned"] = pinned_hwnd
        _h["pin_prev"] = u32.GetWindow(pinned_hwnd, GW_HWNDPREV) or 0
        _h["pin_was_top"] = bool(_style(pinned_hwnd) & WS_EX_TOPMOST)
        u32.SetWindowPos(pinned_hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)
    for h in wins:
        u32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)   # stays above the pinned / clicked window
        _click_through(h, True)
    if _h["pinned"] and not bpy.app.timers.is_registered(_keep_on_top):
        bpy.app.timers.register(_keep_on_top, first_interval=KEEP_TOP)


KEEP_TOP = 0.03


def _keep_on_top():
    """While held: a click on the (topmost) pinned window lifts it above Blender; put Blender back on top."""
    if not _h["on"] or not _h["pinned"]:
        return None
    pw = _h["pinned"]
    prev = u32.GetWindow(_h["blender"][0], GW_HWNDPREV) if u32.IsWindow(pw) else None
    while prev:                          # is the pinned window above Blender?
        if prev == pw:
            for h in _h["blender"]:
                if u32.IsWindow(h):
                    u32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS)
            break
        prev = u32.GetWindow(prev, GW_HWNDPREV)
    return KEEP_TOP


def stop():
    """Key released: Blender takes clicks and the focus again."""
    if not SUPPORTED or not _h["on"]:
        return
    _h["on"] = False
    wins = [h for h in _h["blender"] if u32.IsWindow(h)]
    if bpy.app.timers.is_registered(_keep_on_top):
        bpy.app.timers.unregister(_keep_on_top)
    pw = _h["pinned"]
    if pw and u32.IsWindow(pw) and not _h["pin_was_top"]:
        u32.SetWindowPos(pw, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_FLAGS)   # before Blender, so Blender ends up above it
        prev = _h["pin_prev"]
        if prev and u32.IsWindow(prev) and prev not in wins and not _style(prev) & WS_EX_TOPMOST:
            u32.SetWindowPos(pw, prev, 0, 0, 0, 0, SWP_FLAGS)   # back under the window that was above it
    for h in wins:                      # after the pinned window, so Blender ends up above it
        _click_through(h, False)
        if h not in _h["was_top"]:
            u32.SetWindowPos(h, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_FLAGS)   # top of the normal windows
            u32.SetWindowPos(h, HWND_TOP, 0, 0, 0, 0, SWP_FLAGS)
    target = _h["focus"] if _h["focus"] in wins else (wins[0] if wins else None)
    _h.update(blender=[], was_top=set(), pinned=0, pin_prev=0, focus=None)
    if target:
        try:
            _focus(target)
        except Exception as e:
            print("ThunderTiel: could not focus Blender:", e)

"""Control the window behind: press the key once (Caps Lock by default) and the
mouse goes through Blender to the window behind it, so you can click, scroll or
type in YouTube, PureRef, etc. without leaving Blender. Press it again and
Blender takes the clicks and the focus back. (It used to work only while held.)

How (Windows):
  - The key is caught by the F1 helper's keyboard hook (snip.py), outside
    Blender, so the press, its repeats and its release never reach any app,
    even after the focus has moved to the window behind.
  - 1st press: every Blender window becomes click-through (WS_EX_TRANSPARENT; it
    is already a layered window while ThunderTiel is on) and is kept on top
    (TOPMOST), so clicking the window behind gives it the keyboard focus
    without covering Blender. If the area under the mouse has a pinned window
    (pin.py), that window is made topmost too, right under Blender, so the
    clicks reach it even if other windows were covering it. Clicking it lifts
    it above Blender, so Blender is put back on top every 30 ms while on.
    Only inside the editors with see-through on (the yellow frames): outside
    them the mouse works in Blender as usual (checked every 30 ms; not changed
    while a mouse button is held, so a drag isn't cut in two).
    If the clicked window is full screen (YouTube full screen in the browser),
    Windows hides the taskbar under it, so the taskbar is told that window
    is not full screen (until turned off).
  - 2nd press: Blender stops being click-through and topmost, the pinned window
    goes back to where it was in the window stack, and Blender gets the focus
    back.
"""

import sys, bpy, gpu
from gpu_extras.batch import batch_for_shader

SUPPORTED = sys.platform == "win32"

DEFAULT_VK = 0x14   # Caps Lock; any key can be picked in Preferences (0 = off)

NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x13: "Pause", 0x14: "Caps Lock",
         0x1B: "Esc", 0x20: "Space", 0x21: "Page Up", 0x22: "Page Down", 0x23: "End",
         0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
         0x2C: "Print Screen", 0x2D: "Insert", 0x2E: "Delete", 0x5B: "Left Win", 0x5C: "Right Win",
         0x5D: "Menu", 0x90: "Num Lock", 0x91: "Scroll Lock",
         0xA0: "Left Shift", 0xA1: "Right Shift", 0xA2: "Left Ctrl", 0xA3: "Right Ctrl",
         0xA4: "Left Alt", 0xA5: "Right Alt", 0xC0: "` (Grave)"}
NAMES.update({0x30 + i: str(i) for i in range(10)})
NAMES.update({0x41 + i: chr(0x41 + i) for i in range(26)})
NAMES.update({0x60 + i: "Numpad " + str(i) for i in range(10)})
NAMES.update({0x70 + i: "F%d" % (i + 1) for i in range(24)})


def key_name(vk):
    return "Off" if not vk else NAMES.get(vk, "Key 0x%02X" % vk)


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
        (u32.GetAsyncKeyState, ctypes.c_short, [ctypes.c_int]),
        (u32.GetCursorPos, wt.BOOL, [ctypes.POINTER(wt.POINT)]),
        (u32.GetWindowRect, wt.BOOL, [P, ctypes.POINTER(wt.RECT)]),
        (u32.MonitorFromWindow, P, [P, wt.DWORD]),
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

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    u32.GetMonitorInfoW.restype, u32.GetMonitorInfoW.argtypes = wt.BOOL, [P, ctypes.POINTER(_MONITORINFO)]

    def _covers_monitor(h):
        """True if window h fills its whole monitor (full-screen video, game...)."""
        r, mi = wt.RECT(), _MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        mon = u32.MonitorFromWindow(h, 2)   # MONITOR_DEFAULTTONEAREST
        if not (mon and u32.GetWindowRect(h, ctypes.byref(r)) and u32.GetMonitorInfoW(mon, ctypes.byref(mi))):
            return False
        m = mi.rcMonitor
        return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom

    u32.SetPropW.restype, u32.SetPropW.argtypes = wt.BOOL, [P, wt.LPCWSTR, P]
    u32.RemovePropW.restype, u32.RemovePropW.argtypes = P, [P, wt.LPCWSTR]
    NON_RUDE = "NonRudeHWND"   # the taskbar doesn't hide for a window with this property

    def _taskbar_not_fullscreen(h):
        """Tell the taskbar that window h is not full screen, so it stays visible.
        ITaskbarList2::MarkFullscreenWindow(h, FALSE) undoes the browser's own mark;
        the NonRudeHWND property stops the taskbar's "fills the monitor" guess."""
        u32.SetPropW(h, NON_RUDE, P(1))
        ole = ctypes.windll.ole32
        hr = ole.CoInitializeEx(None, 2)   # COINIT_APARTMENTTHREADED; fine if COM is already set up
        try:
            clsid, iid = (ctypes.c_byte * 16)(), (ctypes.c_byte * 16)()
            ole.CLSIDFromString("{56FDF344-FD6D-11d0-958A-006097C9A090}", clsid)   # CLSID_TaskbarList
            ole.CLSIDFromString("{602D4995-B13A-429b-A66E-1935E44F4317}", iid)     # IID_ITaskbarList2
            tb = P()
            if ole.CoCreateInstance(clsid, None, 1, iid, ctypes.byref(tb)) != 0 or not tb:
                return
            vt = ctypes.cast(ctypes.cast(tb, ctypes.POINTER(P))[0], ctypes.POINTER(P))
            f = lambda i, *a: ctypes.WINFUNCTYPE(ctypes.c_long, P, *a)(vt[i])
            try:
                if f(3)(tb) == 0:                                   # HrInit
                    f(8, P, wt.BOOL)(tb, h, False)                   # MarkFullscreenWindow
            finally:
                f(2)(tb)                                             # Release
        finally:
            if hr in (0, 1):
                ole.CoUninitialize()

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


# ---------------------------------------------------------------- yellow frame
# While on, every 3D Viewport and Image Editor with see-through on gets a yellow frame around the whole
# editor (header included), so it's clear that clicks go to the window behind.
FRAME_COLOR = (1.0, 0.85, 0.0, 1.0)
FRAME_PX = 3                       # at 100% UI scale
FRAME_REGIONS = ('WINDOW', 'HEADER', 'TOOL_HEADER', 'TOOLS', 'UI')
_frame = []                        # [(space class, handler, region type)]
area_is_on = lambda area: True     # set by __init__: is see-through on in this area?
zones = lambda: []                 # set by __init__: screen rects (l, t, r, b) of those editors


def _draw_frame():
    a, r = bpy.context.area, bpy.context.region
    if a is None or r is None or not area_is_on(a):
        return
    t = max(1.0, FRAME_PX * bpy.context.preferences.system.ui_scale)
    # the whole editor's outline in this region's coordinates; the region clips it
    x0, y0 = a.x - r.x, a.y - r.y
    x1, y1 = x0 + a.width, y0 + a.height
    quads = ((x0, y0, x1, y0 + t), (x0, y1 - t, x1, y1), (x0, y0, x0 + t, y1), (x1 - t, y0, x1, y1))
    pos = []
    for qx0, qy0, qx1, qy1 in quads:
        pos += [(qx0, qy0), (qx1, qy0), (qx1, qy1), (qx0, qy0), (qx1, qy1), (qx0, qy1)]
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    sh.bind()
    sh.uniform_float("color", FRAME_COLOR)
    batch_for_shader(sh, 'TRIS', {"pos": pos}).draw(sh)
    gpu.state.blend_set('NONE')


def _redraw_editors():
    wm = getattr(bpy.context, "window_manager", None)
    for w in (wm.windows if wm else ()):
        for a in w.screen.areas:
            if a.type in {'VIEW_3D', 'IMAGE_EDITOR'}:
                a.tag_redraw()


def _show_frame(on):
    while _frame:
        cls, h, rt = _frame.pop()
        try:
            cls.draw_handler_remove(h, rt)
        except Exception:
            pass
    if on:
        for cls in (bpy.types.SpaceView3D, bpy.types.SpaceImageEditor):
            for rt in FRAME_REGIONS:
                try:
                    _frame.append((cls, cls.draw_handler_add(_draw_frame, (), rt, 'POST_PIXEL'), rt))
                except Exception:
                    pass
    try:
        _redraw_editors()
    except Exception:
        pass


def start(blender_hwnds, pinned_hwnd=0):
    """Toggled on: make Blender click-through, lift the pinned window (if any) under it."""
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
    _h["through"] = None
    _follow_mouse()
    if not bpy.app.timers.is_registered(_follow_mouse):
        bpy.app.timers.register(_follow_mouse, first_interval=FOLLOW)
    if _h["pinned"] and not bpy.app.timers.is_registered(_keep_on_top):
        bpy.app.timers.register(_keep_on_top, first_interval=KEEP_TOP)
    if not bpy.app.timers.is_registered(_keep_taskbar):
        bpy.app.timers.register(_keep_taskbar, first_interval=KEEP_TASKBAR)
    _show_frame(True)


KEEP_TOP = 0.03
FOLLOW = 0.03


def _follow_mouse():
    """While on: click-through only while the mouse is inside a yellow frame."""
    if not _h["on"]:
        return None
    try:
        if any(u32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x01, 0x02, 0x04)):
            return FOLLOW                # a button is held: don't switch in the middle of a drag
        pt = wt.POINT()
        if not u32.GetCursorPos(ctypes.byref(pt)):
            return FOLLOW
        inside = any(l <= pt.x < r and t <= pt.y < b for l, t, r, b in zones())
        if inside != _h.get("through"):
            _h["through"] = inside
            for h in _h["blender"]:
                if u32.IsWindow(h):
                    _click_through(h, inside)
    except Exception as e:
        print("ThunderTiel: mouse zone check failed:", e)
    return FOLLOW
KEEP_TASKBAR = 0.3
_not_full = set()                  # windows told "not full screen" while on


def _keep_taskbar():
    """A click through Blender gives the focus to the window behind. If that is a
    full-screen window (YouTube full screen in the browser), Windows hides the
    taskbar under it, although Blender covers the window. Tell the taskbar once
    that this window is not full screen. Undone when turned off."""
    if not _h["on"]:
        return None
    try:
        fg = u32.GetForegroundWindow()
        if fg and fg not in _h["blender"] and fg not in _not_full and _covers_monitor(fg):
            _not_full.add(fg)
            _taskbar_not_fullscreen(fg)
    except Exception as e:
        print("ThunderTiel: could not keep the taskbar:", e)
    return KEEP_TASKBAR


def _keep_on_top():
    """While on: a click on the (topmost) pinned window lifts it above Blender; put Blender back on top."""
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
    """Toggled off: Blender takes clicks and the focus again."""
    if not SUPPORTED or not _h["on"]:
        return
    _h["on"] = False
    _show_frame(False)
    wins = [h for h in _h["blender"] if u32.IsWindow(h)]
    if bpy.app.timers.is_registered(_keep_on_top):
        bpy.app.timers.unregister(_keep_on_top)
    for t in (_keep_taskbar, _follow_mouse):
        if bpy.app.timers.is_registered(t):
            bpy.app.timers.unregister(t)
    while _not_full:                    # full-screen windows hide the taskbar again as usual
        w = _not_full.pop()
        if u32.IsWindow(w):
            u32.RemovePropW(w, NON_RUDE)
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


# ---------------------------------------------------------------- picking the key

GENERIC = {0x10, 0x11, 0x12}       # Shift / Ctrl / Alt without left or right: use the L/R code instead
MOUSE = {0x01, 0x02, 0x04, 0x05, 0x06}


def pressed_vk():
    """Windows virtual-key code of a key held down right now, or 0."""
    if not SUPPORTED:
        return 0
    for vk in range(0x08, 0xFF):
        if vk not in GENERIC and vk not in MOUSE and u32.GetAsyncKeyState(vk) & 0x8000:
            return vk
    return 0


_picking = {"on": False}


def picking():
    return _picking["on"]


class WM_OT_thundertiel_pick_hold_key(bpy.types.Operator):
    bl_idname = "wm.thundertiel_pick_hold_key"
    bl_label = "Pick Hold Key"
    bl_description = ("Click, then press the key that turns controlling the window behind Blender on and off "
                      "(Esc cancels). While ThunderTiel is on and Blender is in front, this key "
                      "no longer reaches Blender")

    def _redraw(self, context):
        for w in context.window_manager.windows:
            for a in w.screen.areas:
                a.tag_redraw()

    def invoke(self, context, event):
        if not SUPPORTED:
            return {'CANCELLED'}
        _picking["on"] = True
        self._redraw(context)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _done(self, context):
        _picking["on"] = False
        self._redraw(context)

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self._done(context)
            return {'CANCELLED'}
        if event.value != 'PRESS' or 'MOUSE' in event.type or event.type.startswith(('WHEEL', 'TRACKPAD', 'TIMER', 'NDOF')):
            return {'RUNNING_MODAL'}
        vk = pressed_vk()
        if not vk:
            return {'RUNNING_MODAL'}
        addon = context.preferences.addons.get(__package__)
        if addon and addon.preferences:
            addon.preferences.hold_vk = vk
        self._done(context)
        return {'FINISHED'}


classes = (WM_OT_thundertiel_pick_hold_key,)

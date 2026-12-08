# Pin a window: the see-through view shows only that window (YouTube, PureRef, any
# app), and nothing else covers it.
#
# How: the capture already sees every window behind Blender. While Blender is the
# active window, the pinned window is kept directly behind Blender in the window
# stack, so no other window sits between them, and the backdrop is drawn only
# inside the pinned window's rectangle. The rest of the viewport keeps Blender's
# own background. Video keeps playing, since Desktop Duplication still sees it.
#
# The pin lasts for this Blender session. It is cleared when the window closes.

import bpy, sys, time

SUPPORTED = sys.platform == "win32"

_pin = {"hwnd": 0, "last_order": 0.0}
ORDER_EVERY = 0.2   # seconds between checks that the pinned window is still right behind Blender

if SUPPORTED:
    import ctypes
    from ctypes import wintypes as wt

    u32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    P = ctypes.c_void_p
    for fn, res, args in [
        (u32.IsWindow, wt.BOOL, [P]),
        (u32.IsWindowVisible, wt.BOOL, [P]),
        (u32.IsIconic, wt.BOOL, [P]),
        (u32.GetWindow, P, [P, wt.UINT]),
        (u32.GetForegroundWindow, P, []),
        (u32.GetWindowTextLengthW, ctypes.c_int, [P]),
        (u32.GetWindowTextW, ctypes.c_int, [P, wt.LPWSTR, ctypes.c_int]),
        (u32.GetClassNameW, ctypes.c_int, [P, wt.LPWSTR, ctypes.c_int]),
        (u32.GetWindowLongW, wt.LONG, [P, ctypes.c_int]),
        (u32.GetWindowRect, wt.BOOL, [P, ctypes.POINTER(wt.RECT)]),
        (u32.GetWindowThreadProcessId, wt.DWORD, [P, ctypes.POINTER(wt.DWORD)]),
        (u32.ShowWindow, wt.BOOL, [P, ctypes.c_int]),
        (u32.SetWindowPos, wt.BOOL, [P, P, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]),
        (dwm.DwmGetWindowAttribute, ctypes.c_long, [P, wt.DWORD, P, wt.DWORD]),
    ]:
        fn.restype, fn.argtypes = res, args
    _EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, P, P)
    u32.EnumWindows.restype, u32.EnumWindows.argtypes = wt.BOOL, [_EnumProc, P]

    GW_HWNDNEXT, GW_OWNER = 2, 4
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x80, 0x8
    DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
    SW_SHOWNOACTIVATE = 4
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
    SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "GHOST_WindowClass"}

    def _text(hwnd):
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _class(hwnd):
        buf = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(hwnd, buf, 64)
        return buf.value

    def _cloaked(hwnd):
        v = wt.DWORD(0)
        dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
        return v.value != 0

    def list_windows():
        """(hwnd, title) of the app windows a person would see in Alt+Tab, top first."""
        pid = ctypes.windll.kernel32.GetCurrentProcessId()
        out = []

        def cb(hwnd, _):
            if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, GW_OWNER):
                return True
            if u32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            owner = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid or _class(hwnd) in SKIP_CLASSES or _cloaked(hwnd):
                return True
            title = _text(hwnd)
            if title:
                out.append((hwnd, title))
            return True
        u32.EnumWindows(_EnumProc(cb), None)
        return out

    def window_rect(hwnd):
        """Visible screen rect (left, top, right, bottom), without the invisible resize border."""
        rc = wt.RECT()
        if dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rc), ctypes.sizeof(rc)) != 0:
            u32.GetWindowRect(hwnd, ctypes.byref(rc))
        return rc.left, rc.top, rc.right, rc.bottom

    def keep_behind(blender_hwnds, hwnd):
        """While a Blender window is active, put `hwnd` right behind Blender's
        windows, so no other app's window sits between them (and none covers it in
        the capture). Owned popups of the pinned window may stay on top of it."""
        fg = u32.GetForegroundWindow()
        if not fg or fg not in blender_hwnds or u32.IsIconic(hwnd):
            return
        if u32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST:
            return   # always-on-top windows are already above everything (and must stay so)
        # The last Blender window in the run that starts at the active one.
        after, h = fg, u32.GetWindow(fg, GW_HWNDNEXT)
        while h:
            if h == hwnd:
                return   # already right behind Blender
            if u32.IsWindowVisible(h) and u32.GetWindow(h, GW_OWNER) != hwnd:
                if h not in blender_hwnds:
                    break
                after = h
            h = u32.GetWindow(h, GW_HWNDNEXT)
        u32.SetWindowPos(hwnd, after, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)


def pinned():
    """HWND of the pinned window, or 0. Clears the pin once the window is gone."""
    h = _pin["hwnd"]
    if h and SUPPORTED and not u32.IsWindow(h):
        _pin["hwnd"] = h = 0
    return h


def pinned_title():
    h = pinned()
    return _text(h) if h else ""


def show_rect():
    """Screen rect the backdrop is limited to: None = no pin (show everything),
    () = pinned window is minimised (show nothing), else (l, t, r, b)."""
    h = pinned()
    if not h:
        return None
    if u32.IsIconic(h) or not u32.IsWindowVisible(h):
        return ()
    return window_rect(h)


def tick(blender_hwnds):
    """Called from the see-through redraw timer."""
    h = pinned()
    if not h:
        return
    now = time.monotonic()
    if now - _pin["last_order"] >= ORDER_EVERY:
        _pin["last_order"] = now
        keep_behind(set(blender_hwnds), h)


def _changed(context):
    _pin["last_order"] = 0.0
    for w in context.window_manager.windows:
        for a in w.screen.areas:
            if a.type in {'VIEW_3D', 'IMAGE_EDITOR'}:
                a.tag_redraw()


def _short(title, n=40):
    return title if len(title) <= n else title[:n - 1] + "…"


class WM_OT_thundertiel_pin(bpy.types.Operator):
    bl_idname = "wm.thundertiel_pin"
    bl_label = "Pin Window"
    bl_description = "Show only this window through the see-through view, with no other window covering it"

    hwnd: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        try:
            h = int(self.hwnd)
        except ValueError:
            return {'CANCELLED'}
        if not SUPPORTED or not u32.IsWindow(h):
            self.report({'WARNING'}, "That window is closed")
            return {'CANCELLED'}
        if u32.IsIconic(h):
            u32.ShowWindow(h, SW_SHOWNOACTIVATE)   # un-minimise without taking the focus from Blender
        _pin["hwnd"] = h
        _changed(context)
        return {'FINISHED'}


class WM_OT_thundertiel_unpin(bpy.types.Operator):
    bl_idname = "wm.thundertiel_unpin"
    bl_label = "Unpin Window"
    bl_description = "See everything behind Blender again"

    def execute(self, context):
        _pin["hwnd"] = 0
        _changed(context)
        return {'FINISHED'}


class THUNDERTIEL_MT_pin(bpy.types.Menu):
    bl_idname = "THUNDERTIEL_MT_pin"
    bl_label = "Pin Window"

    def draw(self, context):
        layout = self.layout
        if not SUPPORTED:
            layout.label(text="Windows only")
            return
        cur = pinned()
        if cur:
            layout.operator(WM_OT_thundertiel_unpin.bl_idname, text="Unpin", icon='UNPINNED')
            layout.separator()
        wins = list_windows()
        if not wins:
            layout.label(text="No windows found")
        for h, title in wins[:40]:
            op = layout.operator(WM_OT_thundertiel_pin.bl_idname, text=_short(title),
                                 icon='PINNED' if h == cur else 'WINDOW', depress=h == cur)
            op.hwnd = str(h)


def draw_button(layout):
    """Pin button for the 3D Viewport header (before the media controls)."""
    title = pinned_title()
    row = layout.row(align=True)
    row.menu(THUNDERTIEL_MT_pin.bl_idname, text=_short(title, 14) if title else "",
             icon='PINNED' if title else 'UNPINNED')


classes = (WM_OT_thundertiel_pin, WM_OT_thundertiel_unpin, THUNDERTIEL_MT_pin)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    _pin["hwnd"] = 0
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

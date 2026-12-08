# Pin a window: the see-through view shows only that window (YouTube, PureRef, any
# app), and nothing else covers it.
#
# How: while a window is pinned, the capture thread takes that window's own image
# with Windows Graphics Capture (wgc.py) instead of the screen, so windows on top
# of it don't show, and draws it where the window really is on screen. The rest
# of the viewport keeps Blender's own background. If Windows Graphics Capture is
# not available, the normal screen capture is used, limited to the window's
# rectangle (other windows on top of it then show).
#
# Each 3D Viewport / Image Editor area has its own pin (or none).
# Pins last for this Blender session. A pin is cleared when its window closes.

import bpy, sys
from . import tabs

SUPPORTED = sys.platform == "win32"

_pins = {}   # area.as_pointer() -> HWND pinned in that area (each 3D Viewport / Image Editor has its own)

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
        (u32.GetWindowTextLengthW, ctypes.c_int, [P]),
        (u32.GetWindowTextW, ctypes.c_int, [P, wt.LPWSTR, ctypes.c_int]),
        (u32.GetClassNameW, ctypes.c_int, [P, wt.LPWSTR, ctypes.c_int]),
        (u32.GetWindowLongW, wt.LONG, [P, ctypes.c_int]),
        (u32.GetWindowRect, wt.BOOL, [P, ctypes.POINTER(wt.RECT)]),
        (u32.GetWindowThreadProcessId, wt.DWORD, [P, ctypes.POINTER(wt.DWORD)]),
        (u32.ShowWindow, wt.BOOL, [P, ctypes.c_int]),
        (dwm.DwmGetWindowAttribute, ctypes.c_long, [P, wt.DWORD, P, wt.DWORD]),
    ]:
        fn.restype, fn.argtypes = res, args
    _EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, P, P)
    u32.EnumWindows.restype, u32.EnumWindows.argtypes = wt.BOOL, [_EnumProc, P]

    GW_OWNER = 4
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x80
    DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
    SW_SHOWNOACTIVATE = 4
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
        """(hwnd, title, class) of the app windows a person would see in Alt+Tab, top first."""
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
                out.append((hwnd, title, _class(hwnd)))
            return True
        u32.EnumWindows(_EnumProc(cb), None)
        return out

    def window_rect(hwnd):
        """Visible screen rect (left, top, right, bottom), without the invisible resize border."""
        rc = wt.RECT()
        if dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rc), ctypes.sizeof(rc)) != 0:
            u32.GetWindowRect(hwnd, ctypes.byref(rc))
        return rc.left, rc.top, rc.right, rc.bottom

    def capture_rect(hwnd, iw, ih):
        """Screen rect of a window image iw x ih from Windows Graphics Capture:
        the visible frame, or the full window rect (with the invisible resize
        border) if that matches the image size better."""
        vis = window_rect(hwnd)
        rc = wt.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(rc))
        full = (rc.left, rc.top, rc.right, rc.bottom)
        d = lambda r: abs(r[2] - r[0] - iw) + abs(r[3] - r[1] - ih)
        return full if d(full) < d(vis) else vis

def pinned(area_key):
    """HWND pinned in an area (area.as_pointer()), or 0. Clears the pin once the window is gone."""
    h = _pins.get(area_key, 0)
    if h and SUPPORTED and not u32.IsWindow(h):
        _pins.pop(area_key, None)
        h = 0
    return h


def pinned_title(area_key):
    h = pinned(area_key)
    return _text(h) if h else ""


def show_rect(area_key):
    """Screen rect an area's backdrop is limited to: None = no pin (show everything),
    () = pinned window is minimised (show nothing), else (l, t, r, b)."""
    h = pinned(area_key)
    if not h:
        return None
    if u32.IsIconic(h) or not u32.IsWindowVisible(h):
        return ()
    return window_rect(h)


def _changed(context):
    for w in context.window_manager.windows:
        for a in w.screen.areas:
            if a.type in {'VIEW_3D', 'IMAGE_EDITOR'}:
                a.tag_redraw()


def _short(title, n=40):
    return title if len(title) <= n else title[:n - 1] + "…"


class WM_OT_thundertiel_pin(bpy.types.Operator):
    bl_idname = "wm.thundertiel_pin"
    bl_label = "Pin Window"
    bl_description = "Show only this window through the see-through view of this area, with no other window covering it"

    hwnd: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    area: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    tab_index: bpy.props.IntProperty(default=-1, options={'HIDDEN', 'SKIP_SAVE'})
    tab_name: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, props):
        if props.tab_index >= 0:
            return ("Switch that browser window to this tab and pin the window. "
                    "A browser window shows one tab at a time: switching tabs there changes what Blender shows")
        return cls.bl_description

    def execute(self, context):
        try:
            h, area = int(self.hwnd), int(self.area)
        except ValueError:
            return {'CANCELLED'}
        if not SUPPORTED or not u32.IsWindow(h):
            self.report({'WARNING'}, "That window is closed")
            return {'CANCELLED'}
        if u32.IsIconic(h):
            u32.ShowWindow(h, SW_SHOWNOACTIVATE)   # un-minimise without taking the focus from Blender
        if self.tab_index >= 0:
            tabs.select(h, self.tab_index, self.tab_name)
        _pins[area] = h
        _changed(context)
        return {'FINISHED'}


class WM_OT_thundertiel_unpin(bpy.types.Operator):
    bl_idname = "wm.thundertiel_unpin"
    bl_label = "Unpin Window"
    bl_description = "See everything behind Blender again in this area"

    area: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        try:
            _pins.pop(int(self.area), None)
        except ValueError:
            return {'CANCELLED'}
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
        if context.area is None:
            return
        area = str(context.area.as_pointer())
        cur = pinned(context.area.as_pointer())
        if cur:
            layout.operator(WM_OT_thundertiel_unpin.bl_idname, text="Unpin", icon='UNPINNED').area = area
            layout.separator()
        wins = list_windows()
        if not wins:
            layout.label(text="No windows found")
        wins = wins[:40]
        browser_tabs = tabs.tabs_of([h for h, _t, c in wins if c in tabs.BROWSER_CLASSES])
        for h, title, cls in wins:
            tl = (browser_tabs or {}).get(h)
            if tl and len(tl) > 1:
                # A browser window with several tabs: one row per tab. Picking one
                # switches the window to it and pins the window.
                for i, name, sel in tl:
                    op = layout.operator(WM_OT_thundertiel_pin.bl_idname, text=_short(name),
                                         icon='PINNED' if h == cur and sel else ('URL' if sel else 'BLANK1'),
                                         depress=h == cur and sel)
                    op.hwnd, op.area, op.tab_index, op.tab_name = str(h), area, i, name
                layout.separator()
                continue
            op = layout.operator(WM_OT_thundertiel_pin.bl_idname, text=_short(title),
                                 icon='PINNED' if h == cur else 'WINDOW', depress=h == cur)
            op.hwnd, op.area = str(h), area
        if browser_tabs is None:
            layout.label(text="Reading browser tabs...", icon='TIME')


def draw_button(layout, area):
    """Pin button for an area's header (3D Viewport: before the media controls)."""
    title = pinned_title(area.as_pointer())
    row = layout.row(align=True)
    row.menu(THUNDERTIEL_MT_pin.bl_idname, text=_short(title, 14) if title else "",
             icon='PINNED' if title else 'UNPINNED')


classes = (WM_OT_thundertiel_pin, WM_OT_thundertiel_unpin, THUNDERTIEL_MT_pin)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    _pins.clear()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

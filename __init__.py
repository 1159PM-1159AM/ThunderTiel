# See View: a fork of GhostView by JR3DFUL (https://github.com/JR3DFUL/ghostview)
# SPDX-License-Identifier: GPL-3.0-or-later
#
# GhostView made the whole Blender window semi-transparent.
# See View makes only the 3D Viewport look see-through, while Blender keeps
# working normally (no click-through, UI stays opaque):
#
#   1. The Blender window is excluded from screen capture
#      (SetWindowDisplayAffinity / WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+).
#   2. A timer grabs the part of the screen behind each 3D Viewport. Because
#      Blender is excluded, this is whatever is *behind* the Blender window.
#   3. That image is drawn over the viewport with (100% - opacity) alpha.
#
# Nothing about the real window changes, so every click still goes to Blender.

bl_info = {
    "name": "See View",
    "author": "Spider1642, based on GhostView by JR3DFUL",
    "version": (0, 2, 0),
    "blender": (4, 2, 0),
    "location": "Top Bar (right side)",
    "description": "See-through 3D Viewport with opacity slider (Windows only)",
    "category": "3D View",
    "doc_url": "https://github.com/Spider1642/See-view",
    # License: GPL-3.0-or-later (see LICENSE)
}

import bpy, sys, gpu
import numpy as np  # bundled with Blender
from gpu_extras.batch import batch_for_shader

SUPPORTED = sys.platform == "win32"
CAPTURE_SCALE = 0.5     # capture at half resolution, plenty for a ghosted backdrop
FPS = 30

# ================================================================ Win32

if SUPPORTED:
    import ctypes
    from ctypes import wintypes as wt

    u32, g32 = ctypes.windll.user32, ctypes.windll.gdi32
    P = ctypes.c_void_p
    for fn, res, args in [
        (u32.GetActiveWindow, P, []),
        (u32.GetDC, P, [P]),
        (u32.ReleaseDC, ctypes.c_int, [P, P]),
        (u32.ClientToScreen, wt.BOOL, [P, ctypes.POINTER(wt.POINT)]),
        (u32.GetClientRect, wt.BOOL, [P, ctypes.POINTER(wt.RECT)]),
        (u32.SetWindowDisplayAffinity, wt.BOOL, [P, wt.DWORD]),
        (u32.IsWindow, wt.BOOL, [P]),
        (g32.CreateCompatibleDC, P, [P]),
        (g32.CreateCompatibleBitmap, P, [P, ctypes.c_int, ctypes.c_int]),
        (g32.SelectObject, P, [P, P]),
        (g32.DeleteObject, wt.BOOL, [P]),
        (g32.DeleteDC, wt.BOOL, [P]),
        (g32.SetStretchBltMode, ctypes.c_int, [P, ctypes.c_int]),
        (g32.StretchBlt, wt.BOOL, [P] + [ctypes.c_int] * 4 + [P] + [ctypes.c_int] * 4 + [wt.DWORD]),
        (g32.GetDIBits, ctypes.c_int, [P, P, wt.UINT, wt.UINT, P, P, wt.UINT]),
    ]:
        fn.restype, fn.argtypes = res, args

    WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
    SRCCOPY, HALFTONE = 0x00CC0020, 4

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    def set_capture_excluded(hwnd, on):
        if hwnd and u32.IsWindow(hwnd):
            return bool(u32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))
        return False

    def window_client_info(hwnd):
        pt, rc = wt.POINT(0, 0), wt.RECT()
        u32.ClientToScreen(hwnd, ctypes.byref(pt))
        u32.GetClientRect(hwnd, ctypes.byref(rc))
        return pt.x, pt.y, rc.bottom - rc.top

    def grab(sx, sy, sw, sh, dw, dh, dest_ptr):
        """Copy screen rect (sx, sy, sw, sh) scaled to dw x dh BGRA, top-down, into dest_ptr."""
        sdc = u32.GetDC(None)
        mdc = g32.CreateCompatibleDC(sdc)
        bmp = g32.CreateCompatibleBitmap(sdc, dw, dh)
        old = g32.SelectObject(mdc, bmp)
        g32.SetStretchBltMode(mdc, HALFTONE)
        g32.StretchBlt(mdc, 0, 0, dw, dh, sdc, sx, sy, sw, sh, SRCCOPY)
        g32.SelectObject(mdc, old)
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), dw, -dh, 1, 32, 0, 0, 0, 0, 0, 0)
        g32.GetDIBits(mdc, bmp, 0, dh, dest_ptr, ctypes.byref(bi), 0)
        g32.DeleteObject(bmp)
        g32.DeleteDC(mdc)
        u32.ReleaseDC(None, sdc)
else:
    def set_capture_excluded(hwnd, on):
        return False


# ================================================================ drawing

_state = {"hwnd": None, "handler": None, "frames": {}}

def draw_backdrop():
    p = bpy.context.window_manager.see_view_props
    if not p.opacity_enabled or p.window_opacity >= 100:
        return
    r = bpy.context.region
    f = _state["frames"].get(r.as_pointer())
    if not f:
        return
    if f["tex"] is None:
        try:
            f["tex"] = gpu.types.GPUTexture((f["w"], f["h"]), format='RGBA16F', data=f["buf"])
        except Exception as e:
            print("See View: texture upload failed:", e)
            _state["frames"].pop(r.as_pointer(), None)
            return
    tex = f["tex"]
    sh = gpu.shader.from_builtin('IMAGE_COLOR')
    W, H = r.width, r.height
    # DIB rows are top-down, texture rows bottom-up: flip v.
    batch = batch_for_shader(sh, 'TRIS', {
        "pos": ((0, 0), (W, 0), (W, H), (0, H)),
        "texCoord": ((0, 1), (1, 1), (1, 0), (0, 0))},
        indices=((0, 1, 2), (0, 2, 3)))
    gpu.state.blend_set('ALPHA')
    sh.bind()
    sh.uniform_float("color", (1.0, 1.0, 1.0, 1.0 - p.window_opacity / 100))
    sh.uniform_sampler("image", tex)
    batch.draw(sh)
    gpu.state.blend_set('NONE')

def _to_gpu_buffer(bgra):
    """BGRA uint8 (h, w, 4) -> RGBA float Buffer with alpha 1."""
    rgba = bgra[..., [2, 1, 0, 3]].astype(np.float32)
    rgba *= 1.0 / 255.0
    rgba[..., 3] = 1.0
    return gpu.types.Buffer('FLOAT', rgba.size, rgba.ravel())

def capture_tick():
    wm = bpy.context.window_manager
    p = getattr(wm, "see_view_props", None)
    hwnd = _state["hwnd"]
    if p is None or not p.opacity_enabled or not hwnd:
        _state["frames"].clear()
        return None
    try:
        cx, cy, ch = window_client_info(hwnd)
        seen = set()
        win = wm.windows[0]  # main window = the one excluded from capture
        for area in win.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            for r in area.regions:
                if r.type != 'WINDOW' or r.width < 2 or r.height < 2:
                    continue
                key = r.as_pointer()
                seen.add(key)
                dw, dh = max(1, int(r.width * CAPTURE_SCALE)), max(1, int(r.height * CAPTURE_SCALE))
                bgra = np.empty((dh, dw, 4), dtype=np.uint8)
                sx = cx + r.x
                sy = cy + ch - (r.y + r.height)
                grab(sx, sy, r.width, r.height, dw, dh, bgra.ctypes.data)
                _state["frames"][key] = {"buf": _to_gpu_buffer(bgra), "w": dw, "h": dh, "tex": None}
                area.tag_redraw()
        for k in list(_state["frames"]):
            if k not in seen:
                del _state["frames"][k]
    except Exception as e:
        print("See View: capture stopped:", e)
        return None
    return 1.0 / FPS


# ================================================================ on / off

def set_enabled(on):
    if not SUPPORTED:
        return
    if on:
        hwnd = _state["hwnd"] or u32.GetActiveWindow()
        _state["hwnd"] = hwnd
        if not set_capture_excluded(hwnd, True):
            # Without the exclusion the capture would show Blender itself.
            print("See View: SetWindowDisplayAffinity failed (needs Windows 10 2004 or newer)")
            return
        if _state["handler"] is None:
            _state["handler"] = bpy.types.SpaceView3D.draw_handler_add(draw_backdrop, (), 'WINDOW', 'POST_PIXEL')
        if not bpy.app.timers.is_registered(capture_tick):
            bpy.app.timers.register(capture_tick, first_interval=0.05)
    else:
        set_capture_excluded(_state["hwnd"], False)
        if bpy.app.timers.is_registered(capture_tick):
            bpy.app.timers.unregister(capture_tick)
        if _state["handler"] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_state["handler"], 'WINDOW')
            _state["handler"] = None
        _state["frames"].clear()
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()

def upd_opacity(s, c):
    for w in c.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()

def upd_enabled(s, c):
    set_enabled(s.opacity_enabled)


# ================================================================ UI (same as GhostView)

class WinOpacityProps(bpy.types.PropertyGroup):
    window_opacity: bpy.props.FloatProperty(name="Viewport Opacity", default=60, min=10, max=100, step=100, precision=0, subtype='PERCENTAGE', update=upd_opacity)
    opacity_enabled: bpy.props.BoolProperty(name="See-through Viewport", default=False, update=upd_enabled)
    opacity_locked: bpy.props.BoolProperty(name="Lock", default=False)

class WINOPACITY_OT_toggle(bpy.types.Operator):
    bl_idname = "winopacity.toggle"
    bl_label = "Toggle See-through Viewport"
    bl_description = "Toggle see-through 3D Viewport on/off"
    def execute(self, context):
        if not SUPPORTED:
            self.report({'WARNING'}, "See View works on Windows only")
            return {'CANCELLED'}
        p = context.window_manager.see_view_props
        p.opacity_enabled = not p.opacity_enabled
        return {'FINISHED'}

def draw(s, c):
    if c.region.alignment == 'RIGHT':
        p = c.window_manager.see_view_props
        r = s.layout.row(align=True)
        r.separator(factor=1)
        r.prop(p, "opacity_enabled", text="", icon='GHOST_ENABLED' if p.opacity_enabled else 'GHOST_DISABLED', emboss=False)
        sub = r.row(align=True)
        sub.ui_units_x = 4.5
        sub.enabled = not p.opacity_locked and p.opacity_enabled
        sub.prop(p, "window_opacity", text="", slider=True)
        r.prop(p, "opacity_locked", text="", icon='LOCKED' if p.opacity_locked else 'UNLOCKED', emboss=False)

class SeeViewPreferences(bpy.types.AddonPreferences):
    # Kept only to undo the magenta theme background left by See View 0.1.
    bl_idname = __package__
    has_saved: bpy.props.BoolProperty(default=False)
    saved_type: bpy.props.StringProperty(default='SINGLE_COLOR')
    saved_color: bpy.props.FloatVectorProperty(size=3, subtype='COLOR_GAMMA', default=(0.188, 0.188, 0.188))

    def draw(self, context):
        col = self.layout.column()
        if not SUPPORTED:
            col.label(text="See View works on Windows only.", icon='ERROR')
        col.label(text="Blender is hidden from screenshots/screen sharing while See View is on.", icon='INFO')

def undo_old_magenta_theme():
    try:
        g = bpy.context.preferences.themes[0].view_3d.space.gradients
        if all(abs(a - b) < 1e-4 for a, b in zip(g.high_gradient, (1.0, 0.0, 1.0))):
            a = bpy.context.preferences.addons.get(__package__)
            p = a.preferences if a else None
            if p is not None and p.has_saved:
                g.background_type = p.saved_type
                g.high_gradient = p.saved_color
                p.has_saved = False
            else:
                g.high_gradient = (0.188, 0.188, 0.188)
    except Exception as e:
        print("See View: could not reset theme:", e)

addon_keymaps = []
classes = [WinOpacityProps, WINOPACITY_OT_toggle, SeeViewPreferences]

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.see_view_props = bpy.props.PointerProperty(type=WinOpacityProps)
    bpy.types.TOPBAR_HT_upper_bar.append(draw)
    undo_old_magenta_theme()
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Window", space_type='EMPTY')
        kmi = km.keymap_items.new("winopacity.toggle", type='H', value='PRESS', ctrl=True, alt=True, shift=True)
        addon_keymaps.append((km, kmi))

def unregister():
    set_enabled(False)
    bpy.types.TOPBAR_HT_upper_bar.remove(draw)
    del bpy.types.WindowManager.see_view_props
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()

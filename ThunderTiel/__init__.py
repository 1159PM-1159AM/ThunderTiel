bl_info = {
    "name": "ThunderTiel",
    "author": "1159PM",
    "version": (1, 2, 0),
    "blender": (5, 2, 0),
    "location": "Top Bar (right side)",
    "description": "See-through 3D Viewport with opacity slider (Windows only)",
    "category": "3D View"
}

import bpy, sys, gpu
from . import updater
import numpy as np  # bundled with Blender
from gpu_extras.batch import batch_for_shader

SUPPORTED = sys.platform == "win32"
CAPTURE_FPS = 60     # background capture thread rate
REDRAW_FPS = 60      # how often the viewport is refreshed with a new frame

# ================================================================ Win32

if SUPPORTED:
    import ctypes
    from . import dda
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
        (u32.GetWindowDisplayAffinity, wt.BOOL, [P, ctypes.POINTER(wt.DWORD)]),
        (u32.RedrawWindow, wt.BOOL, [P, P, P, wt.UINT]),
        (u32.IsWindow, wt.BOOL, [P]),
        (u32.GetWindowLongW, wt.LONG, [P, ctypes.c_int]),
        (u32.SetWindowLongW, wt.LONG, [P, ctypes.c_int, wt.LONG]),
        (u32.SetLayeredWindowAttributes, wt.BOOL, [P, wt.DWORD, ctypes.c_ubyte, wt.DWORD]),
        (g32.CreateCompatibleDC, P, [P]),
        (g32.CreateCompatibleBitmap, P, [P, ctypes.c_int, ctypes.c_int]),
        (g32.SelectObject, P, [P, P]),
        (g32.DeleteObject, wt.BOOL, [P]),
        (g32.DeleteDC, wt.BOOL, [P]),
        (g32.BitBlt, wt.BOOL, [P] + [ctypes.c_int] * 4 + [P, ctypes.c_int, ctypes.c_int, wt.DWORD]),
        (g32.GetDIBits, ctypes.c_int, [P, P, wt.UINT, wt.UINT, P, P, wt.UINT]),
    ]:
        fn.restype, fn.argtypes = res, args

    WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
    SRCCOPY = 0x00CC0020

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

    def set_capture_excluded(hwnd, on):
        if hwnd and u32.IsWindow(hwnd):
            return bool(u32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))
        return False

    GWL_EXSTYLE, WS_EX_LAYERED, LWA_ALPHA = -20, 0x80000, 0x2

    def set_not_occluding(hwnd, on):
        """Browsers (Chrome/Edge) stop drawing, and video goes black, when a window
        covers them completely, e.g. a maximised Blender. They ignore windows that
        are not fully opaque, so make Blender 254/255 opaque: invisible to the eye,
        and clicks still land on Blender (only alpha 0 passes clicks through)."""
        if not (hwnd and u32.IsWindow(hwnd)):
            return
        s = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if on:
            _state["had_layered"] = bool(s & WS_EX_LAYERED)
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, s | WS_EX_LAYERED)
            u32.SetLayeredWindowAttributes(hwnd, 0, 254, LWA_ALPHA)
        else:
            u32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            if not _state.get("had_layered"):
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, s & ~WS_EX_LAYERED)

    def window_client_info(hwnd):
        pt, rc = wt.POINT(0, 0), wt.RECT()
        u32.ClientToScreen(hwnd, ctypes.byref(pt))
        u32.GetClientRect(hwnd, ctypes.byref(rc))
        return pt.x, pt.y, rc.bottom - rc.top

    class Grabber:
        """Full-resolution BitBlt into a reused GDI bitmap. Used from the capture thread only."""
        def __init__(self):
            self.sdc = self.mdc = self.bmp = self.old = None
            self.size = (0, 0)
            self.bi = BITMAPINFOHEADER()

        def _alloc(self, w, h):
            self.free()
            self.sdc = u32.GetDC(None)
            self.mdc = g32.CreateCompatibleDC(self.sdc)
            self.bmp = g32.CreateCompatibleBitmap(self.sdc, w, h)
            self.size = (w, h)
            self.bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)

        def grab(self, sx, sy, w, h, out):
            """Screen rect -> out (uint8 array h x w x 4, BGRA, top-down)."""
            if self.size != (w, h):
                self._alloc(w, h)
            old = g32.SelectObject(self.mdc, self.bmp)
            g32.BitBlt(self.mdc, 0, 0, w, h, self.sdc, sx, sy, SRCCOPY)
            g32.SelectObject(self.mdc, old)
            g32.GetDIBits(self.mdc, self.bmp, 0, h, out.ctypes.data, ctypes.byref(self.bi), 0)

        def free(self):
            if self.bmp: g32.DeleteObject(self.bmp)
            if self.mdc: g32.DeleteDC(self.mdc)
            if self.sdc: u32.ReleaseDC(None, self.sdc)
            self.sdc = self.mdc = self.bmp = None
            self.size = (0, 0)
else:
    def set_capture_excluded(hwnd, on):
        return False


# ================================================================ drawing

import threading

_state = {"hwnd": None, "handler": None, "timer_on": False,
          "rects": {},      # region ptr -> (sx, sy, w, h) screen rect, written by main thread
          "frames": {},     # region ptr -> [float32 array, serial], written by capture thread
          "uploaded": {},   # region ptr -> (serial, GPUTexture), main thread only
          "thread": None, "stop": None, "lock": threading.Lock(),
          "frozen": False,  # backdrop held still while a screenshot tool captures Blender
          "snap": None}     # snapkey.SnapHook while ThunderTiel is on


# ---- let screenshot tools capture Blender (see snapkey.py)

# The window's capture setting is changed on Blender's main thread (in redraw_tick),
# because SetWindowDisplayAffinity can refuse calls from other threads.
_snap_applied = threading.Event()

def _request_capturable(on):
    _snap_applied.clear()
    _state["want_capturable"] = on
    if not _snap_applied.wait(0.5):
        print("ThunderTiel: screenshot: Blender did not apply the capture change in time")

def _snap_begin(wait):
    import time
    print("ThunderTiel: screenshot hotkey pressed, letting the screenshot tool see Blender")
    _state["frozen"] = True
    time.sleep(wait)
    _request_capturable(True)

def _snap_end():
    if _state["thread"] is not None:   # still on: hide from capture again, resume live backdrop
        _request_capturable(False)
    _state["frozen"] = False

def _apply_snap_request():
    """Main thread, from redraw_tick."""
    want = _state.get("want_capturable")
    if want is None:
        return
    _state["want_capturable"] = None
    ok = u32.SetWindowDisplayAffinity(_state["hwnd"], WDA_NONE if want else WDA_EXCLUDEFROMCAPTURE)
    if not ok:
        print("ThunderTiel: screenshot: SetWindowDisplayAffinity failed, error", ctypes.GetLastError())
    cur = wt.DWORD(99)
    u32.GetWindowDisplayAffinity(_state["hwnd"], ctypes.byref(cur))
    print("ThunderTiel: screenshot: Blender %s (affinity now 0x%x)" % ("capturable" if want else "hidden again", cur.value))
    if want:
        # When Blender is the front window, Windows keeps showing the old (excluded) image until
        # Blender draws a new frame: force a full repaint so the screenshot sees it.
        u32.RedrawWindow(_state["hwnd"], None, None, 0x1 | 0x80 | 0x100 | 0x400)  # INVALIDATE|ALLCHILDREN|UPDATENOW|FRAME
        try:
            for w in bpy.context.window_manager.windows:
                for ar in w.screen.areas:
                    ar.tag_redraw()
        except Exception:
            pass
    _snap_applied.set()

def _addon_prefs():
    a = bpy.context.preferences.addons.get(__package__)
    return a.preferences if a else None

def start_snap_hook():
    stop_snap_hook()
    p = _addon_prefs()
    if not SUPPORTED or p is None or not p.snap_enabled or _state["thread"] is None:
        print("ThunderTiel: screenshot hotkey off (prefs found: %s, allowed: %s)"
              % (p is not None, getattr(p, "snap_enabled", None)))
        return
    from . import snapkey
    h = snapkey.SnapHook(p.snap_hotkey, _snap_begin, _snap_end)
    h.start()
    _state["snap"] = h

def stop_snap_hook():
    if _state["snap"] is not None:
        _state["snap"].stop()
        _state["snap"] = None
    _state["frozen"] = False

def upd_snap(s, c):
    if _state["thread"] is not None:
        start_snap_hook()


def capture_loop(stop):
    """Background thread: grab the screen behind each viewport, convert to float.
    ctypes and numpy release the GIL, so Blender's UI is not blocked.

    Uses DXGI Desktop Duplication (sees hardware-accelerated video such as
    YouTube); falls back to GDI BitBlt if that is not available."""
    dup, use_gdi = None, False
    grabbers, bgra, serial, last_rects = {}, {}, 0, {}
    try:
        while not stop.wait(1.0 / CAPTURE_FPS):
            if _state["frozen"]:
                continue      # a screenshot is being taken: keep the last frame
            with _state["lock"]:
                rects = dict(_state["rects"])
            if not rects:
                continue
            changed = rects != last_rects
            last_rects = rects

            if not use_gdi:
                hmon = dda.monitor_of_window(_state["hwnd"])
                try:
                    if dup is None:
                        dup = dda.DesktopDuplicator()
                    if not dup.contains(hmon):
                        dup.open(hmon)
                        changed = True
                    changed |= dup.update(0)
                except ConnectionResetError:
                    dup.close()          # reopened on the next pass
                    dup = None
                    continue
                except Exception as e:
                    print("ThunderTiel: desktop duplication unavailable, using GDI:", e)
                    if dup is not None:
                        dup.close()
                    dup, use_gdi = None, True
                    changed = True
                if not use_gdi and not changed:
                    continue          # nothing new behind Blender: keep last frame

            for key, (sx, sy, w, h) in rects.items():
                a = bgra.get(key)
                if a is None or a.shape[:2] != (h, w):
                    a = bgra[key] = np.empty((h, w, 4), dtype=np.uint8)
                if use_gdi:
                    grabbers.setdefault(key, Grabber()).grab(sx, sy, w, h, a)
                else:
                    dup.read(sx, sy, w, h, a)
                f = a.astype(np.float32)   # new array each frame: no tearing
                serial += 1
                with _state["lock"]:
                    _state["frames"][key] = (f, serial)
            for key in list(bgra):
                if key not in rects:
                    bgra.pop(key, None)
                    if key in grabbers:
                        grabbers.pop(key).free()
    finally:
        for g in grabbers.values():
            g.free()
        if dup is not None:
            dup.close()


_shader = None
def get_shader():
    """Full-viewport quad at (almost) the far plane, BGRA (0..255) texture drawn
    as RGB with a uniform alpha. With a LESS depth test it only lands where
    nothing was drawn, i.e. on the background, so models stay opaque."""
    global _shader
    if _shader is None:
        iface = gpu.types.GPUStageInterfaceInfo("thundertiel_iface")
        iface.smooth('VEC2', "uv")
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('FLOAT', "depth")
        info.push_constant('FLOAT', "alpha")
        info.sampler(0, 'FLOAT_2D', "image")
        info.vertex_in(0, 'VEC2', "pos")
        info.vertex_in(1, 'VEC2', "texCoord")
        info.vertex_out(iface)
        info.fragment_out(0, 'VEC4', "FragColor")
        info.vertex_source(
            "void main() { uv = texCoord;"
            " gl_Position = vec4(pos, depth, 1.0); }")
        info.fragment_source(
            # The viewport framebuffer is linear and gets sRGB-encoded on display,
            # while screen pixels are already sRGB: decode them, or the image
            # is encoded twice and looks washed out.
            "vec3 srgb_to_linear(vec3 c) {"
            " return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }"
            "void main() { vec4 c = texture(image, uv) * (1.0 / 255.0);"
            " FragColor = vec4(srgb_to_linear(c.bgr), alpha); }")
        _shader = gpu.shader.create_from_info(info)
    return _shader


def draw_backdrop():
    p = bpy.context.window_manager.thundertiel_props
    if not p.opacity_enabled or p.window_opacity >= 100:
        return
    r = bpy.context.region
    key = r.as_pointer()
    with _state["lock"]:
        f = _state["frames"].get(key)
    if f is None:
        return
    arr, serial = f
    up = _state["uploaded"].get(key)
    if up is None or up[0] != serial:
        h, w = arr.shape[:2]
        try:
            buf = gpu.types.Buffer('FLOAT', arr.size, arr.reshape(-1))
            tex = gpu.types.GPUTexture((w, h), format='RGBA32F', data=buf)
        except Exception as e:
            print("ThunderTiel: texture upload failed:", e)
            return
        up = _state["uploaded"][key] = (serial, tex)
    tex = up[1]
    sh = get_shader()
    # Quad in clip space covering the whole region.
    # DIB rows are top-down, texture rows bottom-up: flip v.
    batch = batch_for_shader(sh, 'TRIS', {
        "pos": ((-1, -1), (1, -1), (1, 1), (-1, 1)),
        "texCoord": ((0, 1), (1, 1), (1, 0), (0, 0))},
        indices=((0, 1, 2), (0, 2, 3)))
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_mask_set(False)
    gpu.state.depth_test_set('LESS' if p.keep_models else 'NONE')
    sh.bind()
    sh.uniform_float("depth", 0.999999)   # just in front of the cleared far plane
    sh.uniform_float("alpha", 1.0 - p.window_opacity / 100)
    sh.uniform_sampler("image", tex)
    batch.draw(sh)
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')


def redraw_tick():
    """Main thread: publish viewport rects to the capture thread, redraw when a new frame is in."""
    wm = bpy.context.window_manager
    p = getattr(wm, "thundertiel_props", None)
    hwnd = _state["hwnd"]
    if p is None or not p.opacity_enabled or not hwnd:
        _state["timer_on"] = False
        return None
    _apply_snap_request()
    try:
        cx, cy, ch = window_client_info(hwnd)
        rects, areas = {}, {}
        win = wm.windows[0]  # main window = the one excluded from capture
        for area in win.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            for r in area.regions:
                if r.type == 'WINDOW' and r.width > 1 and r.height > 1:
                    key = r.as_pointer()
                    rects[key] = (cx + r.x, cy + ch - (r.y + r.height), r.width, r.height)
                    areas[key] = area
        with _state["lock"]:
            _state["rects"] = rects
            for k in list(_state["frames"]):
                if k not in rects:
                    del _state["frames"][k]
            fresh = {k: s for k, (_, s) in _state["frames"].items()}
        for k in list(_state["uploaded"]):
            if k not in rects:
                del _state["uploaded"][k]
        for k, area in areas.items():
            up = _state["uploaded"].get(k)
            if k in fresh and (up is None or up[0] != fresh[k]):
                area.tag_redraw()
    except Exception as e:
        print("ThunderTiel: stopped:", e)
        _state["timer_on"] = False
        return None
    return 1.0 / REDRAW_FPS


# ================================================================ on / off

def set_enabled(on):
    if not SUPPORTED:
        return
    if on:
        hwnd = _state["hwnd"] or u32.GetActiveWindow()
        _state["hwnd"] = hwnd
        if not set_capture_excluded(hwnd, True):
            # Without the exclusion the capture would show Blender itself.
            print("ThunderTiel: SetWindowDisplayAffinity failed (needs Windows 10 2004 or newer)")
            return
        set_not_occluding(hwnd, True)
        if _state["handler"] is None:
            _state["handler"] = bpy.types.SpaceView3D.draw_handler_add(draw_backdrop, (), 'WINDOW', 'POST_VIEW')
        if _state["thread"] is None:
            stop = threading.Event()
            t = threading.Thread(target=capture_loop, args=(stop,), daemon=True, name="ThunderTielCapture")
            _state["stop"], _state["thread"] = stop, t
            t.start()
        if not bpy.app.timers.is_registered(redraw_tick):
            bpy.app.timers.register(redraw_tick, first_interval=0.0)
        start_snap_hook()
    else:
        stop_snap_hook()
        set_capture_excluded(_state["hwnd"], False)
        if SUPPORTED:
            set_not_occluding(_state["hwnd"], False)
        if bpy.app.timers.is_registered(redraw_tick):
            bpy.app.timers.unregister(redraw_tick)
        if _state["thread"] is not None:
            _state["stop"].set()
            _state["thread"].join(timeout=1.0)
            _state["thread"] = _state["stop"] = None
        if _state["handler"] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_state["handler"], 'WINDOW')
            _state["handler"] = None
        with _state["lock"]:
            _state["frames"].clear()
            _state["rects"] = {}
        _state["uploaded"].clear()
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

SLIDER_W = 2.8       # opacity bar width (UI units)


class ThunderTielProps(bpy.types.PropertyGroup):
    window_opacity: bpy.props.FloatProperty(name="Viewport Opacity", default=60, min=0, max=100, step=100, precision=0, subtype='PERCENTAGE', update=upd_opacity)
    opacity_enabled: bpy.props.BoolProperty(name="See-through Viewport", default=False, update=upd_enabled)
    opacity_locked: bpy.props.BoolProperty(name="Lock", default=False)
    expanded: bpy.props.BoolProperty(name="Show ThunderTiel Controls", description="Show or hide the ThunderTiel controls", default=False)
    keep_models: bpy.props.BoolProperty(
        name="Keep Models Opaque",
        description="Only the empty background is see-through; models stay fully visible",
        default=True, update=upd_opacity)

class THUNDERTIEL_OT_toggle(bpy.types.Operator):
    bl_idname = "thundertiel.toggle"
    bl_label = "Toggle See-through Viewport"
    bl_description = "Toggle see-through 3D Viewport on/off"
    def execute(self, context):
        if not SUPPORTED:
            self.report({'WARNING'}, "ThunderTiel works on Windows only")
            return {'CANCELLED'}
        p = context.window_manager.thundertiel_props
        p.opacity_enabled = not p.opacity_enabled
        return {'FINISHED'}

ICON_SCALE_X = 1.0   # icon button width (1 = Blender default)
GAP = 0.25           # space between controls
EDGE = 0.6           # space between the frame and the first/last icon

def draw(s, c):
    if c.region.alignment == 'RIGHT':
        p = c.window_manager.thundertiel_props
        s.layout.separator(factor=1)
        r = s.layout.box().row(align=True)  # frame around all ThunderTiel controls

        def icons_row(enabled=True, gap=True):
            if gap:
                r.separator(factor=GAP)
            row = r.row(align=True)
            row.scale_x = ICON_SCALE_X
            row.enabled = enabled
            return row

        ic = _icons.get("bird_on" if p.opacity_enabled else "bird_off") if _icons else None
        r.separator(factor=EDGE)
        b = icons_row(gap=False)
        if ic:
            b.prop(p, "opacity_enabled", text="", icon_value=ic.icon_id, emboss=False)
        else:
            b.prop(p, "opacity_enabled", text="", icon='GHOST_ENABLED' if p.opacity_enabled else 'GHOST_DISABLED', emboss=False)
        if p.expanded:
            r.separator(factor=GAP)
            sub = r.row(align=True)
            sub.ui_units_x = SLIDER_W
            sub.enabled = not p.opacity_locked and p.opacity_enabled
            sub.prop(p, "window_opacity", text="", slider=True)
            icons_row(p.opacity_enabled).prop(p, "keep_models", text="", icon='MESH_CUBE' if p.keep_models else 'CUBE', emboss=False)
            icons_row().prop(p, "opacity_locked", text="", icon='LOCKED' if p.opacity_locked else 'UNLOCKED', emboss=False)
            updater.draw_button(icons_row(), _icons)
        a = icons_row()
        a.alert = not p.expanded and updater.has_update()  # hint while the red update icon is hidden
        a.prop(p, "expanded", text="", icon='TRIA_LEFT' if p.expanded else 'TRIA_RIGHT', emboss=False)
        r.separator(factor=EDGE)

class ThunderTielPreferences(bpy.types.AddonPreferences):
    # Kept only to undo the magenta theme background left by See View 0.1 (old name).
    bl_idname = __package__
    has_saved: bpy.props.BoolProperty(default=False)
    saved_type: bpy.props.StringProperty(default='SINGLE_COLOR')
    saved_color: bpy.props.FloatVectorProperty(size=3, subtype='COLOR_GAMMA', default=(0.188, 0.188, 0.188))
    snap_enabled: bpy.props.BoolProperty(
        name="Allow Screenshots",
        description="When the screenshot hotkey is pressed, briefly let screenshot tools (Snipaste, Print Screen...) capture Blender with the backdrop",
        default=True, update=upd_snap)
    snap_hotkey: bpy.props.StringProperty(
        name="Screenshot Hotkey",
        description="The hotkey of your screenshot tool, e.g. F1 (Snipaste), PrintScreen, Ctrl+Shift+A, Win+Shift+S",
        default="F1", update=upd_snap)

    def draw(self, context):
        col = self.layout.column()
        if not SUPPORTED:
            col.label(text="ThunderTiel works on Windows only.", icon='ERROR')
        col.label(text="Blender is hidden from screenshots/screen sharing while ThunderTiel is on.", icon='INFO')
        col.separator()
        col.prop(self, "snap_enabled")
        row = col.row()
        row.enabled = self.snap_enabled
        row.prop(self, "snap_hotkey")
        if self.snap_enabled:
            ok = True
            if SUPPORTED:
                from . import snapkey
                ok = snapkey.parse_hotkey(self.snap_hotkey) is not None
            if not ok:
                col.label(text="Hotkey not understood. Examples: F1, PrintScreen, Ctrl+Shift+A", icon='ERROR')
            col.label(text="Pressing it pauses the backdrop for a moment so the screenshot shows what you see.")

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
        print("ThunderTiel: could not reset theme:", e)

addon_keymaps = []
classes = [ThunderTielProps, THUNDERTIEL_OT_toggle, ThunderTielPreferences]

_icons = None

def load_icons():
    global _icons
    import os, bpy.utils.previews
    _icons = bpy.utils.previews.new()
    d = os.path.join(os.path.dirname(__file__), "icons")
    for name in ("bird_on", "bird_off", "update", "update_new"):
        f = os.path.join(d, name + ".png")
        if os.path.exists(f):
            _icons.load(name, f, 'IMAGE')

def free_icons():
    global _icons
    if _icons is not None:
        import bpy.utils.previews
        bpy.utils.previews.remove(_icons)
        _icons = None

def register():
    load_icons()
    for cls in classes:
        bpy.utils.register_class(cls)
    updater.register()
    bpy.types.WindowManager.thundertiel_props = bpy.props.PointerProperty(type=ThunderTielProps)
    bpy.types.TOPBAR_HT_upper_bar.append(draw)
    undo_old_magenta_theme()
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Window", space_type='EMPTY')
        kmi = km.keymap_items.new("thundertiel.toggle", type='H', value='PRESS', ctrl=True, alt=True, shift=True)
        addon_keymaps.append((km, kmi))

def unregister():
    free_icons()
    set_enabled(False)
    bpy.types.TOPBAR_HT_upper_bar.remove(draw)
    updater.unregister()
    del bpy.types.WindowManager.thundertiel_props
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()

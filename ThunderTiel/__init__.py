bl_info = {
    "name": "ThunderTiel",
    "author": "1159PM",
    "version": (1, 0, 2),
    "blender": (5, 2, 0),
    "location": "Top Bar (right side)",
    "description": "See-through 3D Viewport and Image Editor with opacity slider (Windows only)",
    "category": "3D View"
}

import bpy, sys, gpu, math
from . import updater, preview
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
        (u32.GetWindowThreadProcessId, wt.DWORD, [P, ctypes.POINTER(wt.DWORD)]),
        (u32.GetClassNameW, ctypes.c_int, [P, wt.LPWSTR, ctypes.c_int]),
        (u32.IsWindowVisible, wt.BOOL, [P]),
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

    _EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, P, P)
    u32.EnumWindows.restype, u32.EnumWindows.argtypes = wt.BOOL, [_EnumProc, P]

    def blender_hwnds():
        """All visible top-level Blender windows of this process: the main window
        and floating ones (e.g. an Image Editor opened in a new window)."""
        pid, found, buf = ctypes.windll.kernel32.GetCurrentProcessId(), [], ctypes.create_unicode_buffer(64)
        def cb(hwnd, _):
            owner = wt.DWORD()
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and u32.IsWindowVisible(hwnd):
                u32.GetClassNameW(hwnd, buf, 64)
                if buf.value == "GHOST_WindowClass":
                    found.append(hwnd)
            return True
        u32.EnumWindows(_EnumProc(cb), None)
        return found

    def match_hwnds(windows, hwnds):
        """Blender window -> HWND, matched by client size (Blender sizes are in
        screen pixels on Windows), ties broken by horizontal position."""
        info = {}
        for h in hwnds:
            x, y, ch = window_client_info(h)
            rc = wt.RECT()
            u32.GetClientRect(h, ctypes.byref(rc))
            info[h] = (x, rc.right - rc.left, ch)
        out, free = {}, set(hwnds)
        for w in windows:
            best = min(free, default=None, key=lambda h: (
                abs(info[h][1] - w.width) + abs(info[h][2] - w.height), abs(info[h][0] - w.x)))
            if best is not None:
                out[w.as_pointer()] = best
                free.discard(best)
        return out

    def set_not_occluding(hwnd, on):
        """Browsers (Chrome/Edge) stop drawing, and video goes black, when a window
        covers them completely, e.g. a maximised Blender. They ignore windows that
        are not fully opaque, so make Blender 254/255 opaque: invisible to the eye,
        and clicks still land on Blender (only alpha 0 passes clicks through)."""
        if not (hwnd and u32.IsWindow(hwnd)):
            return
        s = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        had = _state.setdefault("had_layered", {})
        if on:
            if hwnd in had:
                return
            had[hwnd] = bool(s & WS_EX_LAYERED)
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, s | WS_EX_LAYERED)
            u32.SetLayeredWindowAttributes(hwnd, 0, 254, LWA_ALPHA)
        else:
            u32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            if not had.pop(hwnd, False):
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
          "image_handler": None,
          "areas_off": set(),  # area ptrs the user turned see-through off for (header bird button)
          "excluded": set(),  # every Blender window hidden from capture (main + floating)
          "win_hwnds": {},    # Blender window ptr -> HWND
          "win_keys": None,   # window ptrs win_hwnds was built for
          "rects": {},      # region ptr -> (sx, sy, w, h) screen rect, written by main thread
          "frames": {},     # region ptr -> [float32 array, serial], written by capture thread
          "uploaded": {},   # region ptr -> (serial, GPUTexture), main thread only
          "thread": None, "stop": None, "lock": threading.Lock()}


def capture_loop(stop):
    """Background thread: grab the screen behind each viewport, convert to float.
    ctypes and numpy release the GIL, so Blender's UI is not blocked.

    Uses DXGI Desktop Duplication (sees hardware-accelerated video such as
    YouTube); falls back to GDI BitBlt if that is not available."""
    dup, use_gdi = None, False
    grabbers, bgra, serial, last_rects = {}, {}, 0, {}
    try:
        while not stop.wait(1.0 / CAPTURE_FPS):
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
        iface.smooth('VEC2', "rp")   # 0..1 across the region, bottom-up
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('FLOAT', "depth")
        info.push_constant('FLOAT', "alpha")
        info.push_constant('VEC4', "hole")
        info.push_constant('FLOAT', "dot_pitch")    # px between dots in a row; 0 = smooth opacity
        info.push_constant('FLOAT', "dot_radius")   # px   # region 0..1 rect left opaque (the image in the Image Editor)
        info.sampler(0, 'FLOAT_2D', "image")
        info.vertex_in(0, 'VEC2', "pos")
        info.vertex_in(1, 'VEC2', "texCoord")
        info.vertex_out(iface)
        info.fragment_out(0, 'VEC4', "FragColor")
        info.vertex_source(
            "void main() { uv = texCoord; rp = pos * 0.5 + 0.5;"
            " gl_Position = vec4(pos, depth, 1.0); }")
        info.fragment_source(
            # The viewport framebuffer is linear and gets sRGB-encoded on display,
            # while screen pixels are already sRGB: decode them, or the image
            # is encoded twice and looks washed out.
            "vec3 srgb_to_linear(vec3 c) {"
            " return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }"
            "void main() {"
            " if (all(greaterThan(rp, hole.xy)) && all(lessThan(rp, hole.zw))) discard;"
            " vec4 c = texture(image, uv) * (1.0 / 255.0);"
            " float a = alpha;"
            # Dot pattern (screen door): the screen behind only shows through round
            # dots on a staggered grid, fixed to screen pixels. Distance to the
            # nearest dot centre, with a 1 px soft edge against jaggies.
            " if (dot_pitch > 0.0) {"
            "  vec2 fc = gl_FragCoord.xy;"
            "  float h = dot_pitch * 0.5;"
            "  float d = min(length(mod(fc, dot_pitch) - h), length(mod(fc + h, dot_pitch) - h));"
            "  a *= 1.0 - smoothstep(dot_radius - 0.5, dot_radius + 0.5, d); }"
            " FragColor = vec4(srgb_to_linear(c.bgr), a); }")
        _shader = gpu.shader.create_from_info(info)
    return _shader


def draw_backdrop():
    p = bpy.context.window_manager.thundertiel_props
    if not p.opacity_enabled or p.window_opacity >= 100:
        return
    r = bpy.context.region
    if bpy.context.area.as_pointer() in _state["areas_off"]:
        return
    is_image = bpy.context.area.type == 'IMAGE_EDITOR'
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
    hole = (2.0, 2.0, -1.0, -1.0)   # empty: nothing kept opaque
    if is_image:
        # No depth buffer here, so "Keep Models" keeps the image (or the empty
        # UV grid) opaque instead: the 0..1 view square is the image.
        if p.keep_models and r.width > 0 and r.height > 0:
            v2d = r.view2d
            x0, y0 = v2d.view_to_region(0.0, 0.0, clip=False)
            x1, y1 = v2d.view_to_region(1.0, 1.0, clip=False)
            hole = (x0 / r.width, y0 / r.height, x1 / r.width, y1 / r.height)
        gpu.state.depth_test_set('NONE')
    else:
        gpu.state.depth_test_set('LESS' if p.keep_models else 'NONE')
    sh.bind()
    sh.uniform_float("depth", 0.999999)   # just in front of the cleared far plane
    sh.uniform_float("hole", hole)
    see = 1.0 - p.window_opacity / 100   # how much of the screen behind shows
    if p.dot_pattern:
        # Same slider, but it sets the dot size: the share of the area covered by
        # dots is the see-through amount. One dot per pitch^2/2 px on this grid,
        # and at radius pitch/2 the dots merge and cover everything.
        pitch = float(p.dot_spacing)
        sh.uniform_float("alpha", p.dot_strength / 100)
        sh.uniform_float("dot_pitch", pitch)
        sh.uniform_float("dot_radius", min(pitch * 0.5, pitch * math.sqrt(see / (2 * math.pi))) if see < 0.999 else pitch)
    else:
        sh.uniform_float("alpha", see)
        sh.uniform_float("dot_pitch", 0.0)
        sh.uniform_float("dot_radius", 0.0)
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
    try:
        refresh_windows(wm)
        rects, areas = {}, {}
        for win in wm.windows:
            whwnd = _state["win_hwnds"].get(win.as_pointer())
            if not whwnd:
                continue
            cx, cy, ch = window_client_info(whwnd)
            for area in win.screen.areas:
                if area.type not in AREA_TYPES or area.as_pointer() in _state["areas_off"]:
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

AREA_TYPES = {'VIEW_3D', 'IMAGE_EDITOR'}


def refresh_windows(wm):
    """Find the HWND of every Blender window and hide each one from capture.
    Redone only when a window is opened or closed (e.g. a floating Image Editor)."""
    keys = tuple(w.as_pointer() for w in wm.windows)
    if keys == _state["win_keys"]:
        return
    _state["win_keys"] = keys
    hwnds = blender_hwnds() or [h for h in (_state["hwnd"],) if h]
    _state["win_hwnds"] = match_hwnds(wm.windows, hwnds)
    main = _state["win_hwnds"].get(keys[0]) if keys else None
    if main:
        _state["hwnd"] = main   # its monitor is the one captured
    for h in hwnds:
        if h not in _state["excluded"] and set_capture_excluded(h, True):
            _state["excluded"].add(h)
            set_not_occluding(h, True)
    _state["excluded"] = {h for h in _state["excluded"] if u32.IsWindow(h)}


def tag_redraw_all(wm):
    for w in wm.windows:
        for a in w.screen.areas:
            if a.type in AREA_TYPES:
                a.tag_redraw()

def set_enabled(on):
    if not SUPPORTED:
        return
    if on:
        _state["hwnd"] = _state["hwnd"] or u32.GetActiveWindow()
        _state["win_keys"] = None
        refresh_windows(bpy.context.window_manager)
        if not _state["excluded"]:
            # Without the exclusion the capture would show Blender itself.
            print("ThunderTiel: SetWindowDisplayAffinity failed (needs Windows 10 2004 or newer)")
            return
        if _state["handler"] is None:
            _state["handler"] = bpy.types.SpaceView3D.draw_handler_add(draw_backdrop, (), 'WINDOW', 'POST_VIEW')
        if _state["image_handler"] is None:
            _state["image_handler"] = bpy.types.SpaceImageEditor.draw_handler_add(draw_backdrop, (), 'WINDOW', 'POST_VIEW')
        if _state["thread"] is None:
            stop = threading.Event()
            t = threading.Thread(target=capture_loop, args=(stop,), daemon=True, name="ThunderTielCapture")
            _state["stop"], _state["thread"] = stop, t
            t.start()
        if not bpy.app.timers.is_registered(redraw_tick):
            bpy.app.timers.register(redraw_tick, first_interval=0.0)
    else:
        for h in _state["excluded"]:
            set_capture_excluded(h, False)
            set_not_occluding(h, False)
        _state["excluded"] = set()
        _state["win_hwnds"], _state["win_keys"] = {}, None
        if bpy.app.timers.is_registered(redraw_tick):
            bpy.app.timers.unregister(redraw_tick)
        if _state["thread"] is not None:
            _state["stop"].set()
            _state["thread"].join(timeout=1.0)
            _state["thread"] = _state["stop"] = None
        if _state["handler"] is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_state["handler"], 'WINDOW')
            _state["handler"] = None
        if _state["image_handler"] is not None:
            bpy.types.SpaceImageEditor.draw_handler_remove(_state["image_handler"], 'WINDOW')
            _state["image_handler"] = None
        with _state["lock"]:
            _state["frames"].clear()
            _state["rects"] = {}
        _state["uploaded"].clear()
    tag_redraw_all(bpy.context.window_manager)

def upd_opacity(s, c):
    tag_redraw_all(c.window_manager)

def upd_enabled(s, c):
    set_enabled(s.opacity_enabled)


# ================================================================ UI (same as GhostView)

class ThunderTielProps(bpy.types.PropertyGroup):
    window_opacity: bpy.props.FloatProperty(name="Viewport Opacity", default=60, min=0, max=100, step=100, precision=0, subtype='PERCENTAGE', update=upd_opacity)
    opacity_enabled: bpy.props.BoolProperty(name="See-through Viewport", default=False, update=upd_enabled)
    opacity_locked: bpy.props.BoolProperty(name="Lock", default=False)
    expanded: bpy.props.BoolProperty(name="Show ThunderTiel Controls", description="Show or hide the ThunderTiel controls", default=False)
    keep_models: bpy.props.BoolProperty(
        name="Keep Models Opaque",
        description="Only the empty background is see-through; models (and the image in the Image Editor) stay fully visible",
        default=True, update=upd_opacity)
    dot_pattern: bpy.props.BoolProperty(
        name="Dot Pattern",
        description="See through tiny dots (screen door) instead of smooth transparency. The opacity slider then sets the dot size",
        default=False, update=upd_opacity)
    dot_spacing: bpy.props.IntProperty(
        name="Dot Spacing",
        description="Distance between dots in screen pixels. Larger is coarser; try a few values, small spacings can shimmer (moire) on some screens",
        default=12, min=3, max=40, update=upd_opacity)
    dot_strength: bpy.props.FloatProperty(
        name="Dot Strength",
        description="How strongly the screen behind shows inside each dot",
        default=100, min=0, max=100, step=100, precision=0, subtype='PERCENTAGE', update=upd_opacity)

class THUNDERTIEL_OT_toggle(bpy.types.Operator):
    bl_idname = "wm.thundertiel_toggle"  # "wm." prefix so right-click "Assign Shortcut" is offered (Window keymap)
    bl_label = "Toggle ThunderTiel"
    bl_description = "Toggle see-through 3D Viewport and Image Editor on/off"

    @classmethod
    def description(cls, context, properties):
        # Tooltip line under the title: the current state. (The title itself can't
        # change at runtime, and keeping this one operator keeps the "Shortcut:"
        # line and right-click shortcut editing working.)
        p = context.window_manager.thundertiel_props
        return "ThunderTiel : On" if p.opacity_enabled else "ThunderTiel : Off"

    def execute(self, context):
        if not SUPPORTED:
            self.report({'WARNING'}, "ThunderTiel works on Windows only")
            return {'CANCELLED'}
        p = context.window_manager.thundertiel_props
        p.opacity_enabled = not p.opacity_enabled
        preview.show(context, p.opacity_enabled)
        return {'FINISHED'}

class THUNDERTIEL_OT_toggle_keep_models(bpy.types.Operator):
    bl_idname = "wm.thundertiel_toggle_keep_models"  # "wm." prefix: Blender puts shortcuts for WM_OT_* in the Window keymap, so "Assign Shortcut..." works
    bl_label = "Hide / Unhide models"
    bl_description = "Fade models with the see-through background, or keep them fully visible"
    def execute(self, context):
        p = context.window_manager.thundertiel_props
        p.keep_models = not p.keep_models
        return {'FINISHED'}

class THUNDERTIEL_OT_toggle_area(bpy.types.Operator):
    bl_idname = "wm.thundertiel_toggle_area"
    bl_label = "Toggle See-through in This Area"
    bl_description = "Turn see-through on or off for this area only"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type in AREA_TYPES

    def execute(self, context):
        k = context.area.as_pointer()
        off = _state["areas_off"]
        if k in off:
            off.discard(k)
        else:
            off.add(k)
        preview.show(context, k not in off, context.area)
        context.area.tag_redraw()
        return {'FINISHED'}

def draw_area_button(s, c):
    """Bird button in each 3D Viewport / Image Editor header, shown while ThunderTiel is on."""
    p = c.window_manager.thundertiel_props
    if not p.opacity_enabled or c.area is None:
        return
    on = c.area.as_pointer() not in _state["areas_off"]
    ic = _icons.get("bird_on" if on else "bird_off") if _icons else None
    kw = {"icon_value": ic.icon_id} if ic else {"icon": 'GHOST_ENABLED' if on else 'GHOST_DISABLED'}
    s.layout.operator(THUNDERTIEL_OT_toggle_area.bl_idname, text="", emboss=False, depress=on, **kw)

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
        bird_op = THUNDERTIEL_OT_toggle.bl_idname
        r.separator(factor=EDGE)
        b = icons_row(gap=False)
        if ic:
            b.operator(bird_op, text="", icon_value=ic.icon_id, emboss=False, depress=p.opacity_enabled)
        else:
            b.operator(bird_op, text="", icon='GHOST_ENABLED' if p.opacity_enabled else 'GHOST_DISABLED', emboss=False, depress=p.opacity_enabled)
        if p.expanded:
            r.separator(factor=GAP)
            sub = r.row(align=True)
            sub.ui_units_x = 2.8   # opacity bar
            sub.enabled = not p.opacity_locked and p.opacity_enabled
            sub.prop(p, "window_opacity", text="", slider=True)
            icons_row(p.opacity_enabled).prop(p, "dot_pattern", text="", icon='PARTICLES', emboss=False)
            if p.dot_pattern:
                r.separator(factor=GAP)
                d = r.row(align=True)
                d.ui_units_x = 4.4
                d.enabled = p.opacity_enabled
                d.prop(p, "dot_spacing", text="")
                d.prop(p, "dot_strength", text="", slider=True)
            icons_row(p.opacity_enabled).operator(THUNDERTIEL_OT_toggle_keep_models.bl_idname, text="", icon='MESH_CUBE' if p.keep_models else 'CUBE', emboss=False, depress=p.keep_models)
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

    def draw(self, context):
        col = self.layout.column()
        if not SUPPORTED:
            col.label(text="ThunderTiel works on Windows only.", icon='ERROR')
        col.label(text="Blender is hidden from screenshots/screen sharing while ThunderTiel is on.", icon='INFO')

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
classes = [ThunderTielProps, THUNDERTIEL_OT_toggle, THUNDERTIEL_OT_toggle_keep_models, THUNDERTIEL_OT_toggle_area, ThunderTielPreferences]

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
    preview.register()
    bpy.types.WindowManager.thundertiel_props = bpy.props.PointerProperty(type=ThunderTielProps)
    bpy.types.TOPBAR_HT_upper_bar.append(draw)
    bpy.types.VIEW3D_HT_header.append(draw_area_button)
    bpy.types.IMAGE_HT_header.append(draw_area_button)
    undo_old_magenta_theme()
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Window", space_type='EMPTY')
        kmi = km.keymap_items.new(THUNDERTIEL_OT_toggle.bl_idname, type='H', value='PRESS', ctrl=True, alt=True, shift=True)
        addon_keymaps.append((km, kmi))

def unregister():
    free_icons()
    set_enabled(False)
    bpy.types.TOPBAR_HT_upper_bar.remove(draw)
    bpy.types.VIEW3D_HT_header.remove(draw_area_button)
    bpy.types.IMAGE_HT_header.remove(draw_area_button)
    updater.unregister()
    preview.unregister()
    del bpy.types.WindowManager.thundertiel_props
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()

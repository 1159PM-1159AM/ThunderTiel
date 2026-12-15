bl_info = {
    "name": "ThunderTiel",
    "author": "1159PM",
    "version": (1, 0, 3),
    "blender": (5, 2, 0),
    "location": "Top Bar (right side)",
    "description": "See-through 3D Viewport and Image Editor with opacity slider (Windows only)",
    "category": "3D View"
}

import bpy, sys, os, json, gpu
from . import updater, preview, youtube, snip, pin, hold, autopilot
import numpy as np  # bundled with Blender
from gpu_extras.batch import batch_for_shader

SUPPORTED = sys.platform == "win32"
CAPTURE_FPS = 60     # background capture thread rate
REDRAW_FPS = 60      # how often the viewport is refreshed with a new frame

# ================================================================ Win32

if SUPPORTED:
    import ctypes
    from . import dda, wgc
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
        (u32.GetCursorPos, wt.BOOL, [ctypes.POINTER(wt.POINT)]),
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
                if buf.value == "GHOST_WindowClass":   # window class Blender itself registers on Windows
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

    ALMOST_OPAQUE = 254

    def set_not_occluding(hwnd, on):
        """Chrome and Edge pause painting (video turns black) behind a window that
        hides them completely, such as a maximised Blender, but they skip that check
        for windows that are not fully opaque. So while ThunderTiel is on, Blender
        is given an alpha of 254 out of 255: the eye can't tell, and mouse input still
        goes to Blender (only a fully transparent window lets clicks through)."""
        if not hwnd or not u32.IsWindow(hwnd):
            return
        layered_before = _state.setdefault("had_layered", {})
        style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if not on:
            u32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
            if not layered_before.pop(hwnd, False):
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_LAYERED)
            return
        if hwnd not in layered_before:
            layered_before[hwnd] = (style & WS_EX_LAYERED) != 0
            if not layered_before[hwnd]:
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
            u32.SetLayeredWindowAttributes(hwnd, 0, ALMOST_OPAQUE, LWA_ALPHA)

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
          "areas_known": set(),  # every 3D Viewport / Image Editor area seen so far
          "areas_seeded": False, # areas_known holds the file's areas (set on the first look)
          "excluded": set(),  # every Blender window hidden from capture (main + floating)
          "win_hwnds": {},    # Blender window ptr -> HWND
          "win_keys": None,   # window ptrs win_hwnds was built for
          "rects": {},      # region ptr -> (sx, sy, w, h) screen rect, written by main thread
          "frames": {},     # region ptr -> [float32 array, serial], written by capture thread
          "uploaded": {},   # region ptr -> (serial, GPUTexture), main thread only
          "show": {},
          "rect_pins": {},  # region ptr -> HWND pinned in its area, written by main thread       # region ptr -> region 0..1 rect to draw in (pinned window), None = nothing
          "paused": False,  # True while Blender is shown to a Snipaste screenshot: keep the last frame
          "thread": None, "stop": None, "lock": threading.Lock()}


def capture_loop(stop):
    """Background thread: grab the screen behind each viewport, convert to float.
    ctypes and numpy release the GIL, so Blender's UI is not blocked.

    Uses DXGI Desktop Duplication (sees hardware-accelerated video such as
    YouTube); falls back to GDI BitBlt if that is not available."""
    dups, use_gdi = {}, False        # HMONITOR -> DesktopDuplicator (one per monitor in use)
    grabbers, bgra, serial, last_rects = {}, {}, 0, {}
    rect_mons = {}                   # region ptr -> HMONITORs its rect overlaps
    caps, cap_failed, cap_rects = {}, set(), {}   # pinned windows: HWND -> wgc.WindowCapture / failed / screen rect
    last_pins = {}
    try:
        while not stop.wait(1.0 / CAPTURE_FPS):
            if _state["paused"]:
                continue          # Blender is visible to capture now: grabbing would show Blender itself
            with _state["lock"]:
                all_rects = dict(_state["rects"])
                pins = dict(_state["rect_pins"])
            if not all_rects:
                continue
            changed = all_rects != last_rects or pins != last_pins
            last_rects, last_pins = all_rects, pins

            # Regions whose area has a pinned window get that window's own image,
            # so nothing on top of it shows (wgc.py). Each area may pin another window.
            wanted = {h for h in pins.values() if h and h not in cap_failed}
            for h in list(caps):
                if h not in wanted:
                    caps.pop(h).close()
                    cap_rects.pop(h, None)
            fresh = set()     # HWNDs with a new image or a new position
            for h in wanted:
                cap = caps.get(h)
                if cap is None:
                    try:
                        cap = caps[h] = wgc.WindowCapture(h)
                    except Exception as e:
                        print("ThunderTiel: window capture unavailable, pinned window may be covered:", e)
                        cap_failed.add(h)
                        continue
                try:
                    new = cap.update()
                except Exception as e:
                    print("ThunderTiel: window capture stopped:", e)
                    caps.pop(h).close()
                    cap_failed.add(h)
                    continue
                if cap.size[0]:
                    wr = pin.capture_rect(h, *cap.size)
                    if new or wr != cap_rects.get(h):
                        fresh.add(h)
                    cap_rects[h] = wr
            for key, (sx, sy, w, h) in all_rects.items():
                ph = pins.get(key)
                cap = caps.get(ph)
                if cap is None or not cap.size[0] or not (changed or ph in fresh):
                    continue
                a = bgra.get(key)
                if a is None or a.shape[:2] != (h, w):
                    a = bgra[key] = np.empty((h, w, 4), dtype=np.uint8)
                cap.read(cap_rects[ph], sx, sy, w, h, a)
                f = a.astype(np.float32)
                serial += 1
                with _state["lock"]:
                    _state["frames"][key] = (f, serial)

            # Everything else: the screen behind Blender.
            rects = {k: r for k, r in all_rects.items() if pins.get(k) not in caps}
            for key in list(bgra):
                if key not in all_rects:
                    bgra.pop(key, None)
                    if key in grabbers:
                        grabbers.pop(key).free()
            if not rects:
                continue

            if not use_gdi:
                # Every viewport (main window or a floating window) may sit on
                # any monitor, or across two: duplicate each monitor in use.
                if changed or rect_mons.keys() != rects.keys():
                    rect_mons = {k: dda.monitors_of_rect(*r) for k, r in rects.items()}
                needed = {m for ms in rect_mons.values() for m in ms}
                for m in list(dups):
                    if m not in needed:
                        dups.pop(m).close()
                try:
                    for m in needed:
                        if m not in dups:
                            d = dda.DesktopDuplicator()
                            try:
                                d.open(m)
                            except Exception:
                                d.close()
                                raise
                            dups[m] = d
                            changed = True
                    for m, d in list(dups.items()):
                        try:
                            changed |= d.update(0)
                        except ConnectionResetError:
                            dups.pop(m).close()   # reopened on the next pass
                            changed = True
                except Exception as e:
                    print("ThunderTiel: desktop duplication unavailable, using GDI:", e)
                    for d in dups.values():
                        d.close()
                    dups, use_gdi = {}, True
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
                    a[:] = 0
                    for m in rect_mons.get(key, ()):
                        d = dups.get(m)
                        if d is not None:
                            d.read(sx, sy, w, h, a, clear=False)
                f = a.astype(np.float32)   # new array each frame: no tearing
                serial += 1
                with _state["lock"]:
                    _state["frames"][key] = (f, serial)
    finally:
        for c in caps.values():
            c.close()
        for g in grabbers.values():
            g.free()
        for d in dups.values():
            d.close()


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
        info.push_constant('VEC4', "hole")   # region 0..1 rect left opaque (the image in the Image Editor)
        info.push_constant('VEC4', "show")   # region 0..1 rect the backdrop is limited to (pinned window)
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
            " if (any(lessThan(rp, show.xy)) || any(greaterThan(rp, show.zw))) discard;"
            " vec4 c = texture(image, uv) * (1.0 / 255.0);"
            " FragColor = vec4(srgb_to_linear(c.bgr), alpha); }")
        _shader = gpu.shader.create_from_info(info)
    return _shader


# ---- Depth for "Keep Models" when Blender's depth can't be trusted.
# EEVEE (Material Preview / Rendered) only stores a proper scene depth when
# overlays are on; with Show Overlays off the depth it leaves behind is stale or
# jittered (it changes every sample while the view moves), so the see-through
# image flickers or vanishes when orbiting. External engines such as Cycles
# write no depth at all. In that case clear the depth and draw the visible
# objects' depth ourselves (colour writes off) before the backdrop.
DEPTH_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META', 'CURVES', 'POINTCLOUD'}
_depth_cache = {}   # evaluated data ptr -> GPUBatch (or None: nothing to draw)

def _clear_depth_cache(*_args):
    _depth_cache.clear()

def _on_depsgraph_update(scene, depsgraph):
    if any(u.is_updated_geometry for u in depsgraph.updates):
        _depth_cache.clear()

def _needs_own_depth(space):
    return (space.shading.type in {'MATERIAL', 'RENDERED'}
            and not space.overlay.show_overlays)

def _depth_batch(ob, sh):
    key = ob.data.as_pointer() if ob.data is not None else ob.as_pointer()
    if key in _depth_cache:
        return _depth_cache[key]
    batch = None
    try:
        me = ob.to_mesh()
    except RuntimeError:
        me = None
    if me is not None:
        try:
            me.calc_loop_triangles()
            nv, nt = len(me.vertices), len(me.loop_triangles)
            if nv and nt:
                co = np.empty(nv * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                tri = np.empty(nt * 3, dtype=np.int32)
                me.loop_triangles.foreach_get("vertices", tri)
                batch = batch_for_shader(sh, 'TRIS', {"pos": co.reshape(-1, 3)},
                                         indices=tri.reshape(-1, 3))
        finally:
            ob.to_mesh_clear()
    _depth_cache[key] = batch
    return batch

def draw_model_depth(context):
    space = context.space_data
    depsgraph = context.evaluated_depsgraph_get()
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.color_mask_set(False, False, False, False)
    gpu.state.depth_mask_set(True)
    gpu.state.active_framebuffer_get().clear(depth=1.0)
    gpu.state.depth_test_set('LESS_EQUAL')
    sh.bind()
    sh.uniform_float("color", (0.0, 0.0, 0.0, 1.0))
    try:
        for inst in depsgraph.object_instances:
            ob = inst.object
            if ob.type not in DEPTH_TYPES or ob.display_type in {'WIRE', 'BOUNDS'}:
                continue
            owner = inst.parent if inst.is_instance else ob
            if owner is None or not owner.original.visible_get(viewport=space):
                continue
            if not inst.is_instance and not inst.show_self:
                continue
            batch = _depth_batch(ob, sh)
            if batch is None:
                continue
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(inst.matrix_world)
                batch.draw(sh)
    finally:
        gpu.state.color_mask_set(True, True, True, True)
        gpu.state.depth_mask_set(False)


def draw_backdrop():
    p = bpy.context.window_manager.thundertiel_props
    if not p.see_through or p.opacity >= 100:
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
    show = _state["show"].get(key, (0.0, 0.0, 1.0, 1.0))
    if show is None:
        return   # the pinned window is minimised, or not over this area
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
        if p.keep_models and _needs_own_depth(bpy.context.space_data):
            draw_model_depth(bpy.context)
        gpu.state.depth_test_set('LESS' if p.keep_models else 'NONE')
    sh.bind()
    sh.uniform_float("depth", 0.999999)   # just in front of the cleared far plane
    sh.uniform_float("hole", hole)
    sh.uniform_float("show", show)
    sh.uniform_float("alpha", 1.0 - p.opacity / 100)
    sh.uniform_sampler("image", tex)
    batch.draw(sh)
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')


def note_new_areas():
    """New areas (a split, a new window, a new workspace) start with see-through off.
    The areas already in the file when ThunderTiel first looks keep it on. Every
    screen is looked at, not only the shown ones, so switching workspace tabs
    doesn't count as new."""
    known, off = _state["areas_known"], _state["areas_off"]
    seeded = _state["areas_seeded"]
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type in AREA_TYPES:
                k = area.as_pointer()
                if k not in known:
                    known.add(k)
                    if seeded:
                        off.add(k)
    _state["areas_seeded"] = True

@bpy.app.handlers.persistent
def _forget_areas(*_):
    """Another file was opened: its areas are the file's own, not new ones."""
    _state["areas_known"].clear()
    _state["areas_off"].clear()
    _state["areas_seeded"] = False
    try:
        note_new_areas()
    except Exception:
        pass


def redraw_tick():
    """Main thread: publish viewport rects to the capture thread, redraw when a new frame is in."""
    wm = bpy.context.window_manager
    p = getattr(wm, "thundertiel_props", None)
    hwnd = _state["hwnd"]
    if p is None or not p.see_through or not hwnd:
        _state["timer_on"] = False
        return None
    try:
        refresh_windows(wm)
        note_new_areas()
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
        pins = update_show_rects(rects, areas)
        with _state["lock"]:
            _state["rect_pins"] = pins
        for k, area in areas.items():
            up = _state["uploaded"].get(k)
            if k in fresh and (up is None or up[0] != fresh[k]):
                area.tag_redraw()
    except Exception as e:
        print("ThunderTiel: stopped:", e)
        _state["timer_on"] = False
        return None
    return 1.0 / REDRAW_FPS


def update_show_rects(rects, areas):
    """Pinned windows (each area has its own, see pin.py): limit each area's
    backdrop to its pinned window's rectangle, and tell the capture thread
    which window each region shows. Returns region ptr -> pinned HWND."""
    show, pins = {}, {}
    for k, (sx, sy, w, h) in rects.items():
        ak = areas[k].as_pointer()
        pr = pin.show_rect(ak)
        if pr is None:
            continue
        pins[k] = pin.pinned(ak)
        if not pr:
            show[k] = None
            continue
        l, t, r, b = pr
        # screen rect (top-down) -> region 0..1, bottom-up
        s = ((l - sx) / w, (sy + h - b) / h, (r - sx) / w, (sy + h - t) / h)
        show[k] = s if s[0] < 1 and s[1] < 1 and s[2] > 0 and s[3] > 0 else None
    if show != _state["show"]:
        _state["show"] = show
        for k, area in areas.items():
            area.tag_redraw()
    return pins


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
        _state["hwnd"] = main
    for h in hwnds:
        if h not in _state["excluded"] and set_capture_excluded(h, True):
            _state["excluded"].add(h)
            set_not_occluding(h, True)
    _state["excluded"] = {h for h in _state["excluded"] if u32.IsWindow(h)}


def pin_under_cursor():
    """Window pinned in the 3D Viewport / Image Editor under the mouse, or 0."""
    pt = wt.POINT()
    if not u32.GetCursorPos(ctypes.byref(pt)):
        return 0
    for win in bpy.context.window_manager.windows:
        whwnd = _state["win_hwnds"].get(win.as_pointer())
        if not whwnd:
            continue
        cx, cy, ch = window_client_info(whwnd)
        for a in win.screen.areas:
            l, t = cx + a.x, cy + ch - (a.y + a.height)
            if a.type in AREA_TYPES and l <= pt.x < l + a.width and t <= pt.y < t + a.height:
                return pin.pinned(a.as_pointer())
    return 0


def see_zones():
    """Screen rects (l, t, r, b) of the 3D Viewports / Image Editors with see-through on
    (the yellow frames): the only places where clicks go through Blender (hold.py)."""
    out = []
    for win in bpy.context.window_manager.windows:
        whwnd = _state["win_hwnds"].get(win.as_pointer())
        if not whwnd:
            continue
        cx, cy, ch = window_client_info(whwnd)
        for a in win.screen.areas:
            if a.type in AREA_TYPES and a.as_pointer() not in _state["areas_off"]:
                l, t = cx + a.x, cy + ch - (a.y + a.height)
                out.append((l, t, l + a.width, t + a.height))
    return out


def _on_hold(on):
    """Control-behind key toggled on / off (see hold.py)."""
    was = hold.holding()
    if not on:
        hold.stop()
    elif _state["excluded"]:
        hold.start(list(_state["excluded"]), pin_under_cursor())
    if hold.holding() != was:   # flash the bird: "ThunderTiel See : On/Off"
        preview.show(bpy.context, hold.holding(), label="ThunderTiel See")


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
        if _on_depsgraph_update not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_update)
        if _clear_depth_cache not in bpy.app.handlers.frame_change_post:
            bpy.app.handlers.frame_change_post.append(_clear_depth_cache)
    else:
        hold.stop()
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
            _state["rect_pins"] = {}
        _state["uploaded"].clear()
        _state["show"] = {}
        if _on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_update)
        if _clear_depth_cache in bpy.app.handlers.frame_change_post:
            bpy.app.handlers.frame_change_post.remove(_clear_depth_cache)
        _depth_cache.clear()
    tag_redraw_all(bpy.context.window_manager)

def _redraw_on_change(props, context):
    tag_redraw_all(context.window_manager)


# Opacity and its lock live on the window manager, which every opened file resets
# (back to 60 %). Keep them in a small file in Blender's user config folder instead,
# so they stay the same across files and Blender restarts.
REMEMBERED = ("opacity", "slider_locked")
_restoring = False

def _settings_path():
    return os.path.join(bpy.utils.user_resource('CONFIG', path="thundertiel", create=True), "settings.json")

def _save_settings(props, context=None):
    if _restoring:
        return
    try:
        with open(_settings_path(), "w", encoding="utf-8") as f:
            json.dump({k: getattr(props, k) for k in REMEMBERED}, f)
    except Exception as e:
        print("ThunderTiel: could not save settings:", e)

def _restore_settings():
    global _restoring
    try:
        p = bpy.context.window_manager.thundertiel_props
    except Exception:   # window manager not ready yet (Blender still starting)
        p = None
    if p is None:
        return
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    _restoring = True
    try:
        for k in REMEMBERED:
            if k in data:
                try:
                    setattr(p, k, data[k])
                except Exception:
                    pass
    finally:
        _restoring = False

@bpy.app.handlers.persistent
def _restore_on_load(*_):
    _restore_settings()

def _on_opacity(props, context):
    _redraw_on_change(props, context)
    _save_settings(props)

def _apply_see_through(props, context):
    set_enabled(props.see_through)


# ================================================================ UI

class ThunderTielProps(bpy.types.PropertyGroup):
    see_through: bpy.props.BoolProperty(
        name="See-through Viewport", default=False, update=_apply_see_through)
    opacity: bpy.props.IntProperty(
        name="Viewport Opacity", description="How solid the 3D Viewport looks; lower shows more of the screen behind Blender",
        subtype='PERCENTAGE', default=60, min=0, max=100, update=_on_opacity)
    slider_locked: bpy.props.BoolProperty(
        name="Lock Opacity", description="Lock the opacity slider so it can't be changed by accident", default=False,
        update=_save_settings)
    expanded: bpy.props.BoolProperty(name="Show ThunderTiel Controls", description="Show or hide the ThunderTiel controls", default=False)
    keep_models: bpy.props.BoolProperty(
        name="Keep Models Opaque",
        description="Only the empty background is see-through; models (and the image in the Image Editor) stay fully visible",
        default=True, update=_redraw_on_change)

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
        return "ThunderTiel : On" if p.see_through else "ThunderTiel : Off"

    def execute(self, context):
        if not SUPPORTED:
            self.report({'WARNING'}, "ThunderTiel works on Windows only")
            return {'CANCELLED'}
        p = context.window_manager.thundertiel_props
        p.see_through = not p.see_through
        preview.show(context, p.see_through)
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
    if not p.see_through or c.area is None:
        return
    on = c.area.as_pointer() not in _state["areas_off"]
    ic = _icons.get("bird_on" if on else "bird_off") if _icons else None
    kw = {"icon_value": ic.icon_id} if ic else {"icon": 'HIDE_OFF' if on else 'HIDE_ON'}
    s.layout.operator(THUNDERTIEL_OT_toggle_area.bl_idname, text="", emboss=False, depress=on, **kw)
    if c.area.type == 'IMAGE_EDITOR' and SUPPORTED:
        pin.draw_button(s.layout, c.area)   # the 3D Viewport has its own, by the media controls

def _draw_pin_button(layout, context):
    """Pin button in the 3D Viewport header, left of the media controls, while ThunderTiel is on."""
    p = getattr(context.window_manager, "thundertiel_props", None)
    if SUPPORTED and p is not None and p.see_through and context.area is not None:
        pin.draw_button(layout, context.area)
        layout.separator(factor=1)
        return True
    return False

ICON_SCALE_X = 1.0   # icon button width (1 = Blender default)
GAP = 0.25           # space between controls
EDGE = 0.6           # space between the frame and the first/last icon

def draw_topbar(header, context):
    """ThunderTiel controls in a frame at the right end of the top bar:
    bird toggle, then (when expanded) opacity, model, lock, Auto Pilot and update buttons,
    then the expand arrow."""
    if context.region.alignment != 'RIGHT':
        return
    p = context.window_manager.thundertiel_props
    on = p.see_through
    header.layout.separator(factor=1)
    frame = header.layout.box().row(align=True)

    def slot(gap=GAP, enabled=True):
        if gap:
            frame.separator(factor=gap)
        cell = frame.row(align=True)
        cell.scale_x = ICON_SCALE_X
        cell.enabled = enabled
        return cell

    bird = _icons.get("bird_on" if on else "bird_off") if _icons else None
    icon_kw = {"icon_value": bird.icon_id} if bird else {"icon": 'HIDE_OFF' if on else 'HIDE_ON'}
    slot(gap=EDGE).operator(THUNDERTIEL_OT_toggle.bl_idname, text="", emboss=False, depress=on, **icon_kw)

    if p.expanded:
        bar = slot(enabled=on and not p.slider_locked)
        bar.ui_units_x = 2.8
        bar.prop(p, "opacity", text="", slider=True)
        slot(enabled=on).operator(THUNDERTIEL_OT_toggle_keep_models.bl_idname, text="", emboss=False,
                                  icon='MESH_CUBE' if p.keep_models else 'CUBE', depress=p.keep_models)
        slot().prop(p, "slider_locked", text="", emboss=False, icon='LOCKED' if p.slider_locked else 'UNLOCKED')
        autopilot.draw_button(slot())   # Auto Pilot: works with see-through on or off
        updater.draw_button(slot(), _icons)

    arrow = slot()
    arrow.alert = not p.expanded and updater.has_update()  # hint while the red update icon is hidden
    arrow.prop(p, "expanded", text="", emboss=False, icon='TRIA_LEFT' if p.expanded else 'TRIA_RIGHT')
    frame.separator(factor=EDGE)

class ThunderTielPreferences(bpy.types.AddonPreferences):
    # Kept only to undo the magenta theme background left by See View 0.1 (old name).
    bl_idname = __package__
    has_saved: bpy.props.BoolProperty(default=False)
    saved_type: bpy.props.StringProperty(default='SINGLE_COLOR')
    saved_color: bpy.props.FloatVectorProperty(size=3, subtype='COLOR_GAMMA', default=(0.188, 0.188, 0.188))
    show_youtube: bpy.props.BoolProperty(
        name="Show Media Controls",
        description="Show the song bar and play buttons in the 3D Viewport header",
        default=True, update=lambda s, c: youtube.set_enabled(s.show_youtube))
    hold_vk: bpy.props.IntProperty(   # Windows virtual-key code, 0 = off; set with the Pick button
        default=hold.DEFAULT_VK, min=0, max=254, update=lambda s, c: snip.set_hold_key(s.hold_vk))

    def draw(self, context):
        layout = self.layout
        if not SUPPORTED:
            layout.label(text="ThunderTiel works on Windows only.", icon='ERROR')

        def line(label):
            """Label on the left (right-aligned), control on the right, like Blender's own settings."""
            split = layout.split(factor=0.4)
            left = split.row()
            left.alignment = 'RIGHT'
            left.label(text=label)
            return split.row(align=True)

        line("Media Controls").prop(self, "show_youtube", text="Show in 3D Viewport Header")
        row = line("Toggle Control of Window Behind")
        row.operator(hold.WM_OT_thundertiel_pick_hold_key.bl_idname,
                     text="Press a key... (Esc cancels)" if hold.picking() else hold.key_name(self.hold_vk),
                     icon='EVENT_ESC' if hold.picking() else 'KEYINGSET', depress=hold.picking())
        if self.hold_vk:
            op = row.operator("wm.context_set_int", text="", icon='X')
            op.data_path, op.value = "preferences.addons[\"%s\"].preferences.hold_vk" % __package__, 0
        err = snip.error() if SUPPORTED else ""
        if err:
            line("").label(text="Key helper: " + err, icon='ERROR')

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

_shortcuts = []   # (keymap, keymap item) pairs added by ThunderTiel

def add_shortcuts():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:
        return
    km = kc.keymaps.new(name="Window", space_type='EMPTY')
    item = km.keymap_items.new(THUNDERTIEL_OT_toggle.bl_idname, 'H', 'PRESS', shift=True, ctrl=True, alt=True)
    _shortcuts.append((km, item))
    item = km.keymap_items.new(autopilot.WM_OT_thundertiel_autopilot.bl_idname, 'P', 'PRESS', shift=True, ctrl=True, alt=True)
    _shortcuts.append((km, item))

def remove_shortcuts():
    while _shortcuts:
        km, item = _shortcuts.pop()
        km.keymap_items.remove(item)

_register_classes, _unregister_classes = bpy.utils.register_classes_factory((
    ThunderTielProps,
    THUNDERTIEL_OT_toggle,
    THUNDERTIEL_OT_toggle_keep_models,
    THUNDERTIEL_OT_toggle_area,
    ThunderTielPreferences,
) + hold.classes + autopilot.classes)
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

HEADER_HOOKS = (
    (bpy.types.TOPBAR_HT_upper_bar, draw_topbar),
    (bpy.types.VIEW3D_HT_header, draw_area_button),
    (bpy.types.IMAGE_HT_header, draw_area_button),
)

def register():
    load_icons()
    if SUPPORTED:
        snip.register(_state, set_capture_excluded, on_hold=_on_hold)
    _register_classes()
    updater.register()
    preview.register()
    pin.register()
    autopilot.register()
    youtube.register(pin_button=_draw_pin_button)
    hold.area_is_on = lambda a: a.as_pointer() not in _state["areas_off"]
    hold.zones = see_zones
    addon = bpy.context.preferences.addons.get(__package__)
    if addon and addon.preferences:
        youtube.set_enabled(addon.preferences.show_youtube)
        snip.set_hold_key(addon.preferences.hold_vk)
    else:
        snip.set_hold_key(hold.DEFAULT_VK)
    bpy.types.WindowManager.thundertiel_props = bpy.props.PointerProperty(type=ThunderTielProps)
    for header, fn in HEADER_HOOKS:
        header.append(fn)
    undo_old_magenta_theme()
    add_shortcuts()
    if _forget_areas not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_forget_areas)
    if _restore_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_restore_on_load)
    # register() may run before the window manager is ready; try again shortly after
    _restore_settings()
    bpy.app.timers.register(lambda: _restore_settings() and None, first_interval=0.1)

def unregister():
    if _restore_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_restore_on_load)
    if _forget_areas in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_forget_areas)
    if SUPPORTED:
        snip.unregister()
    free_icons()
    set_enabled(False)
    for header, fn in HEADER_HOOKS:
        header.remove(fn)
    updater.unregister()
    preview.unregister()
    youtube.unregister()
    pin.unregister()
    autopilot.unregister()
    del bpy.types.WindowManager.thundertiel_props
    _unregister_classes()
    remove_shortcuts()

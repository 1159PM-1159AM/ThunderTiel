"""Large bird logo shown while the mouse rests on a bird button.

Python can't put a picture in a Blender tooltip, so we piggyback on it:
Blender asks the operator for its tooltip text (description) only after the
mouse has rested on the button for the tooltip delay. At that moment a small
modal operator starts, draws the big logo in the editor below the button and
hides it again once the mouse moves away, a button/key is pressed or the
window loses focus.
"""

import os
import bpy, gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

WIDTH = 248          # logo width in pixels at 100% UI scale (files are 496 px wide)
LEAVE_DIST = 12      # pixels (at 100% UI scale) the mouse may move before the logo hides
PAD = 10             # padding of the dark panel around the logo

# get_state(kind, area) -> bool, set by __init__: is the bird for this button "on"?
get_state = None

_cache = {}          # "on"/"off" -> (w, h, Buffer) and ("tex", key) -> GPUTexture
_shown = {"area": None, "rect": None, "on": True, "handler": None, "pending": False}


def _load(key):
    """Read icons/logo_<key>.png into a float buffer (sRGB values, as stored)."""
    if key in _cache:
        return _cache[key]
    path = os.path.join(os.path.dirname(__file__), "icons", f"logo_{key}.png")
    if not os.path.exists(path):
        _cache[key] = None
        return None
    img = bpy.data.images.load(path, check_existing=False)
    try:
        w, h = img.size
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        _cache[key] = (w, h, gpu.types.Buffer('FLOAT', px.size, px))
    finally:
        bpy.data.images.remove(img)   # don't leave an image data-block in the file
    return _cache[key]


def _texture(key):
    t = _cache.get(("tex", key))
    if t is None:
        data = _cache.get(key)
        if not data:
            return None
        w, h, buf = data
        t = _cache[("tex", key)] = gpu.types.GPUTexture((w, h), format='RGBA32F', data=buf)
    return t


def _draw():
    a = bpy.context.area
    if _shown["rect"] is None or a is None or a.as_pointer() != _shown["area"]:
        return
    tex = _texture("on" if _shown["on"] else "off")
    if tex is None:
        return
    r = bpy.context.region
    x, y, w, h, pad = _shown["rect"]
    x -= r.x
    y -= r.y
    gpu.state.blend_set('ALPHA')
    # Tooltip-coloured panel behind the logo so it reads on any background.
    try:
        bg = tuple(bpy.context.preferences.themes[0].user_interface.wcol_tooltip.inner)
    except Exception:
        bg = (0.1, 0.1, 0.1, 0.9)
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    sh.bind()
    sh.uniform_float("color", bg)
    batch_for_shader(sh, 'TRI_FAN', {"pos": (
        (x - pad, y - pad), (x + w + pad, y - pad), (x + w + pad, y + h + pad), (x - pad, y + h + pad))}).draw(sh)
    sh = gpu.shader.from_builtin('IMAGE')
    sh.bind()
    sh.uniform_sampler("image", tex)
    batch_for_shader(sh, 'TRI_FAN', {
        "pos": ((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
        "texCoord": ((0, 0), (1, 0), (1, 1), (0, 1))}).draw(sh)
    gpu.state.blend_set('NONE')


def _tooltip_drop():
    """How far below the mouse Blender's text tooltip ends (it's always drawn on
    top, so the logo has to stay clear of it): button half height + gap + lines."""
    lines = 3 + (1 if bpy.context.preferences.view.show_tooltips_python else 0)
    return (16 + lines * 18 + 20) * bpy.context.preferences.system.ui_scale


def _fit(band, mx, logo_w, logo_h, s):
    """Biggest logo rect (x, y, w, h, pad) inside band = (x0, y0, x1, y1), near mouse x, at its top."""
    pad = PAD * s
    m = pad + 4 * s
    x0, y0, x1, y1 = band
    w = WIDTH * s
    h = w * logo_h / logo_w
    k = min(1.0, (x1 - x0 - 2 * m) / w, (y1 - y0 - 2 * m) / h)
    if k <= 0.25:
        return None
    w, h = w * k, h * k
    x = min(max(mx - w / 2, x0 + m), x1 - w - m)
    return (x, y1 - m - h, w, h, pad)


def _place(screen, mx, my, logo_w, logo_h):
    """Pick the editor, under the mouse column, where the logo can be biggest
    without going under the text tooltip. Returns (area, rect) or (None, None)."""
    s = bpy.context.preferences.system.ui_scale
    tip_bottom = my - _tooltip_drop()
    best = (None, None)
    areas = sorted(screen.areas, key=lambda a: not (a.y <= my < a.y + a.height))  # hovered editor first
    for a in areas:
        if a.type in {'TOPBAR', 'STATUSBAR'} or not (a.x <= mx < a.x + a.width):
            continue
        r = next((r for r in a.regions if r.type == 'WINDOW'), None)
        if r is None:
            continue
        bands = [(r.x, r.y, r.x + r.width, min(r.y + r.height, tip_bottom))]
        if a.y <= my < a.y + a.height:
            # Header at the bottom of the editor: room above the mouse.
            bands.append((r.x, max(r.y, my + 24 * s), r.x + r.width, r.y + r.height))
        for band in bands:
            rect = _fit(band, mx, logo_w, logo_h, s)
            if rect and (best[1] is None or rect[2] > best[1][2] + 1):
                best = (a, rect)
    return best


def _hide():
    h = _shown["handler"]
    if h is not None:
        try:
            h[0].draw_handler_remove(h[1], 'WINDOW')
        except Exception:
            pass
    _shown["handler"] = _shown["rect"] = None
    area_ptr, _shown["area"] = _shown["area"], None
    if area_ptr is not None:
        for win in bpy.context.window_manager.windows:
            for a in win.screen.areas:
                if a.as_pointer() == area_ptr:
                    a.tag_redraw()


class THUNDERTIEL_OT_bird_preview(bpy.types.Operator):
    bl_idname = "wm.thundertiel_bird_preview"
    bl_label = "ThunderTiel Logo Preview"
    bl_options = {'INTERNAL'}

    kind: bpy.props.StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        _hide()
        mx, my = event.mouse_x, event.mouse_y
        hover = next((a for a in context.screen.areas
                      if a.x <= mx < a.x + a.width and a.y <= my < a.y + a.height), None)
        on = bool(get_state(self.kind, hover)) if get_state else True
        logo = _load("on" if on else "off")
        if not logo:
            return {'CANCELLED'}
        area, rect = _place(context.screen, mx, my, logo[0], logo[1])
        if area is None:
            return {'CANCELLED'}
        space_cls = type(area.spaces.active)
        try:
            h = space_cls.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')
        except Exception:
            return {'CANCELLED'}
        _shown.update(area=area.as_pointer(), rect=rect, on=on, handler=(space_cls, h))
        area.tag_redraw()
        self.start = (mx, my)
        self.dist = LEAVE_DIST * context.preferences.system.ui_scale
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if _shown["rect"] is None:   # hidden from elsewhere (e.g. add-on disabled)
            return {'FINISHED', 'PASS_THROUGH'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if max(abs(event.mouse_x - self.start[0]), abs(event.mouse_y - self.start[1])) > self.dist:
                _hide()
                return {'FINISHED', 'PASS_THROUGH'}
        elif event.type == 'WINDOW_DEACTIVATE' or (
                event.value == 'PRESS' and not event.type.startswith(('TIMER', 'NDOF'))):
            _hide()
            return {'FINISHED', 'PASS_THROUGH'}
        return {'PASS_THROUGH'}

    def cancel(self, context):
        _hide()


def request(context, kind):
    """Called from a bird operator's description(), i.e. when its tooltip is about to show."""
    if _shown["rect"] is not None or _shown["pending"]:
        return
    region = getattr(context, "region", None)
    if region is not None and region.type == 'TEMPORARY':   # tooltip inside a menu/search popup
        return
    win = getattr(context, "window", None)
    if win is None:
        return
    win_ptr = win.as_pointer()
    _shown["pending"] = True

    def start():
        _shown["pending"] = False
        w = next((w for w in bpy.context.window_manager.windows if w.as_pointer() == win_ptr), None)
        if w is None:
            return None
        try:
            with bpy.context.temp_override(window=w, screen=w.screen):
                bpy.ops.wm.thundertiel_bird_preview('INVOKE_DEFAULT', kind=kind)
        except Exception as e:
            print("ThunderTiel: logo preview failed:", e)
        return None

    # Not from inside the tooltip code: run it right after.
    bpy.app.timers.register(start, first_interval=0.0)


def register():
    bpy.utils.register_class(THUNDERTIEL_OT_bird_preview)


def unregister():
    _hide()
    _cache.clear()
    bpy.utils.unregister_class(THUNDERTIEL_OT_bird_preview)

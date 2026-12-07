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
TOOLTIP_GAP = 90     # keep clear of the text tooltip right under the button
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


def _target_area(screen, mx, my):
    """The editor to draw in: the one under the mouse (bird in an editor header),
    or for the top bar the editor right below the mouse."""
    best = None
    for a in screen.areas:
        if a.type in {'TOPBAR', 'STATUSBAR'} or not (a.x <= mx < a.x + a.width):
            continue
        if a.y <= my < a.y + a.height:
            return a
        if a.y + a.height <= my and (best is None or a.y + a.height > best.y + best.height):
            best = a
    return best


def _layout(region, mx, my, logo_w, logo_h):
    s = bpy.context.preferences.system.ui_scale
    pad = PAD * s
    w = WIDTH * s
    h = w * logo_h / logo_w
    # Shrink to fit small editors.
    k = min(1.0, (region.width - 2 * pad - 8 * s) / w, (region.height - 2 * pad - 8 * s) / h)
    if k <= 0.2:
        return None
    w, h = w * k, h * k
    rx, ry, rw, rh = region.x, region.y, region.width, region.height
    x = min(max(mx - w / 2, rx + pad + 4 * s), rx + rw - w - pad - 4 * s)
    top = min(my - TOOLTIP_GAP * s, ry + rh - pad - 4 * s)
    y = top - h
    if y < ry + pad + 4 * s:
        # Header at the bottom of the editor: show it above the mouse instead.
        above = my + 24 * s
        if above + h + pad <= ry + rh:
            y = above
        else:
            y = ry + pad + 4 * s
    return (x, y, w, h, pad)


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
        area = _target_area(context.screen, mx, my)
        if area is None:
            return {'CANCELLED'}
        region = next((r for r in area.regions if r.type == 'WINDOW'), None)
        on = bool(get_state(self.kind, hover)) if get_state else True
        logo = _load("on" if on else "off")
        if region is None or not logo:
            return {'CANCELLED'}
        rect = _layout(region, mx, my, logo[0], logo[1])
        if rect is None:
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

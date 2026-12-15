"""Bird logo flashed in the 3D Viewport when ThunderTiel is switched on or off.

Clicking the bird (or the shortcut) shows the on/off logo with a
"ThunderTiel : On/Off" label in the bottom-right corner of the 3D Viewport for
about a second, then it fades out.
"""

import os, time
import bpy, gpu, blf
import numpy as np
from gpu_extras.batch import batch_for_shader

WIDTH = 98           # logo width in pixels at 100% UI scale
MARGIN = 10          # gap between the logo/label and the viewport's bottom-right corner
TEXT_SIZE = 10       # "ThunderTiel : On/Off" label under the logo, px at 100% UI scale
LINE_STEP = 1.3     # line spacing for two-line labels, in TEXT_SIZE units
TEXT_GAP = 4         # space between the logo and the label
TEXT_CENTER = 0.545  # label centred under the eye (fraction of the logo width), not under the crest
HOLD = 1.0           # seconds fully visible
FADE = 0.3           # seconds to fade out after that

_cache = {}          # "on"/"off" -> (w, h, Buffer) and ("tex", key) -> GPUTexture
_shown = {"area": None, "rect": None, "on": True, "label": "ThunderTiel", "handler": None, "start": 0.0}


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
    x, y, w, h, s = _shown["rect"]
    x -= r.x
    y -= r.y
    t = time.monotonic() - _shown["start"]
    alpha = 1.0 if t <= HOLD else max(0.0, 1.0 - (t - HOLD) / FADE)
    if alpha <= 0.0:
        return
    gpu.state.blend_set('ALPHA')
    sh = gpu.shader.from_builtin('IMAGE_COLOR')
    sh.bind()
    sh.uniform_sampler("image", tex)
    sh.uniform_float("color", (1.0, 1.0, 1.0, alpha))
    batch_for_shader(sh, 'TRI_FAN', {
        "pos": ((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
        "texCoord": ((0, 0), (1, 0), (1, 1), (0, 1))}).draw(sh)
    gpu.state.blend_set('NONE')
    # Status label centred under the logo, with a shadow so it reads on any background.
    # A label with "\n" is drawn on several lines, each centred under the eye.
    text = "%s : %s" % (_shown["label"], "On" if _shown["on"] else "Off")
    f = 0
    blf.size(f, TEXT_SIZE * s)
    v = 1.0 if _shown["on"] else 0.75
    blf.color(f, v, v, v, alpha)
    blf.enable(f, blf.SHADOW)
    blf.shadow(f, 3, 0.0, 0.0, 0.0, 0.9 * alpha)
    blf.shadow_offset(f, 1, -1)
    for i, line in enumerate(text.split("\n")):
        tw = blf.dimensions(f, line)[0]
        tx = x + w * TEXT_CENTER - tw / 2
        tx = max(MARGIN * s, min(tx, r.width - MARGIN * s - tw))   # keep inside the editor
        blf.position(f, tx, y - TEXT_GAP * s - TEXT_SIZE * s * (0.8 + LINE_STEP * i), 0)
        blf.draw(f, line)
    blf.disable(f, blf.SHADOW)


def _place(screen, area, logo_w, logo_h, lines=1):
    """Bottom-right corner of the given editor (bird in an editor header), else
    of the biggest 3D Viewport on screen (top-bar bird, shortcut). Returns (area, rect)."""
    s = bpy.context.preferences.system.ui_scale
    if area is not None and area.type in {'VIEW_3D', 'IMAGE_EDITOR'}:
        pass
    else:
        cands = [a for a in screen.areas if a.type == 'VIEW_3D'] or \
                [a for a in screen.areas if a.type not in {'TOPBAR', 'STATUSBAR'}]
        area = max(cands, key=lambda a: a.width * a.height, default=None)
    if area is None:
        return None, None
    win = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if win is None:
        return None, None
    right = win.x + win.width   # stays in the corner even with the N panel open
    w = WIDTH * s
    h = w * logo_h / logo_w
    m = MARGIN * s
    label = (TEXT_SIZE * (1 + LINE_STEP * (lines - 1)) + TEXT_GAP) * s
    k = min(1.0, (right - win.x - 2 * m) / w, (win.height - 2 * m - label) / h)
    if k <= 0.25:
        return None, None
    w, h = w * k, h * k
    return area, (right - m - w, win.y + m + label, w, h, s)


def _tag(area_ptr):
    if area_ptr is None:
        return
    for win in bpy.context.window_manager.windows:
        for a in win.screen.areas:
            if a.as_pointer() == area_ptr:
                a.tag_redraw()


def _hide():
    for cls, h, rtype in _shown["handler"] or ():
        try:
            cls.draw_handler_remove(h, rtype)
        except Exception:
            pass
    _shown["handler"] = _shown["rect"] = None
    area_ptr, _shown["area"] = _shown["area"], None
    _tag(area_ptr)


def _tick():
    """Redraw during the fade, then remove the logo."""
    if _shown["rect"] is None:
        return None
    t = time.monotonic() - _shown["start"]
    if t >= HOLD + FADE:
        _hide()
        return None
    _tag(_shown["area"])
    return 1 / 30 if t >= HOLD else HOLD - t


def show(context, on, area=None, label="ThunderTiel"):
    """Flash the on/off logo. area: the editor whose header bird was clicked.
    label: text before " : On/Off" (the Caps Lock toggle uses "ThunderTiel See")."""
    try:
        logo = _load("on" if on else "off")
        screen = context.window.screen if context.window else context.screen
        if screen is None:   # from a timer (no window): the main Blender window
            wins = context.window_manager.windows
            screen = wins[0].screen if len(wins) else None
        if not logo or screen is None:
            return
        _hide()
        target, rect = _place(screen, area, logo[0], logo[1], label.count("\n") + 1)
        if target is None:
            return
        space_cls = type(target.spaces.active)
        # Draw in the editor and again in its sidebar (N panel), which Blender
        # draws over the editor: the logo stays on top of the N panel.
        handlers = [(space_cls, space_cls.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL'), 'WINDOW')]
        try:
            handlers.append((space_cls, space_cls.draw_handler_add(_draw, (), 'UI', 'POST_PIXEL'), 'UI'))
        except Exception:
            pass
        _shown.update(area=target.as_pointer(), rect=rect, on=on, label=label, handler=handlers,
                      start=time.monotonic())
        target.tag_redraw()
        if not bpy.app.timers.is_registered(_tick):
            bpy.app.timers.register(_tick, first_interval=HOLD)
    except Exception as e:
        print("ThunderTiel: logo flash failed:", e)


def register():
    pass


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _hide()
    _cache.clear()

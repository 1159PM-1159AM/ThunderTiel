"""Fake right-click menu for Auto Pilot.

It is only a picture drawn over the 3D Viewport (POST_PIXEL), styled with the
current theme: it can't be clicked and runs nothing. A drawn arrow cursor
moves over the items and the item under it lights up, then the menu vanishes.
The same drawn cursor is shown in one 3D Viewport the whole time Auto Pilot
runs, moving with each drag, pan and zoom (positions come from autopilot.py).
"""

import random, time
import bpy, blf, gpu
from gpu_extras.batch import batch_for_shader

# Blender's Object context menu (Object Mode): (label, shortcut, submenu); None = separator
ITEMS = [
    ("Shade Smooth", "", False), ("Shade Auto Smooth", "", False), ("Shade Flat", "", False), None,
    ("Convert To", "", True), ("Set Origin", "", True), None,
    ("Copy Objects", "Ctrl C", False), ("Paste Objects", "Ctrl V", False), None,
    ("Duplicate Objects", "Shift D", False), ("Duplicate Linked", "Alt D", False), None,
    ("Rename Active Object...", "F2", False), None,
    ("Mirror", "", True), ("Snap", "", True), ("Parent", "", True), ("Move to Collection", "", True), None,
    ("Insert Keyframe", "", False), ("Insert Keyframe with Keying Set...", "", False), None,
    ("Delete", "X", False),
]

_menu = {"area": None, "x": 0, "y": 0, "t0": 0.0, "path": [], "end": 0.0, "cx": 0, "cy": 0}
_cur = {"area": None, "x": 0, "y": 0}   # fake mouse cursor shown while Auto Pilot runs
_box = {"area": None, "rect": (0, 0, 0, 0)}   # fake box-select rectangle being dragged
_handle = None


def show(area, x, y, speed=1.0):
    """Open the fake menu at region pixel (x, y) of area; returns how long it stays (seconds)."""
    rows = [i for i, it in enumerate(ITEMS) if it]
    t, path = random.uniform(0.3, 0.6), [(0.0, None)]   # (time, item index the cursor heads to)
    cur = random.choice(rows[:4])
    for _ in range(random.randint(2, 5)):
        path.append((t, cur))
        t += random.uniform(0.35, 0.9)
        cur = rows[max(0, min(len(rows) - 1, rows.index(cur) + random.choice((-3, -2, -1, 1, 1, 2, 3, 4))))]
    k = 1.0 / max(speed, 0.1)   # faster tempo: the cursor hops between items sooner
    path = [(pt * k, idx) for pt, idx in path]
    _menu.update(area=area.as_pointer(), x=x, y=y, cx=x, cy=y, t0=time.perf_counter(), path=path,
                 end=(t + random.uniform(0.2, 0.5)) * k, glide=0.25 * k)
    area.tag_redraw()
    return _menu["end"]


def hide():
    _menu["area"] = None


def menu_cursor():
    """Where the menu's cursor ended up (region pixels)."""
    return _menu["cx"], _menu["cy"]


def cursor_set(area_ptr, x, y):
    _cur.update(area=area_ptr, x=x, y=y)


def cursor_hide():
    _cur["area"] = None


def box_set(area_ptr, x0, y0, x1, y1):
    _box.update(area=area_ptr, rect=(x0, y0, x1, y1))


def box_hide():
    _box["area"] = None


def _draw_box(s):
    """Dashed rectangle with a light fill, like Blender's box select."""
    x0, y0, x1, y1 = _box["rect"]
    x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    _rect(x0, y0, x1, y1, (1, 1, 1, 0.08))
    dash = 4 * s
    segs = []
    for (ax, ay), (bx, by) in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        length = max(abs(bx - ax), abs(by - ay))
        n = int(length // (2 * dash)) + 1
        for i in range(n):
            u0, u1 = (2 * i * dash) / max(length, 1), min((2 * i + 1) * dash / max(length, 1), 1.0)
            if u0 >= 1.0:
                break
            segs += [(ax + (bx - ax) * u0, ay + (by - ay) * u0), (ax + (bx - ax) * u1, ay + (by - ay) * u1)]
    if segs:
        sh = gpu.shader.from_builtin('UNIFORM_COLOR')
        b = batch_for_shader(sh, 'LINES', {"pos": segs})
        sh.uniform_float("color", (1, 1, 1, 0.9))
        b.draw(sh)


def active():
    return _menu["area"] is not None and time.perf_counter() - _menu["t0"] < _menu["end"]


def _scale():
    s = bpy.context.preferences.system.ui_scale
    return s if s > 0 else 1.0


def _rect(x0, y0, x1, y1, color, r=0.0):
    import math
    if r <= 0:
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    else:
        pts = []
        for cx, cy, a0 in ((x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180), (x1 - r, y0 + r, 270)):
            for k in range(5):
                a = math.radians(a0 + k * 22.5)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    verts = [centre] + pts + [pts[0]]
    idx = [(0, i, i + 1) for i in range(1, len(verts) - 1)]
    b = batch_for_shader(sh, 'TRIS', {"pos": verts}, indices=idx)
    sh.uniform_float("color", color)
    b.draw(sh)


def _cursor(x, y, s):
    shape = [(0, 0), (0, -17), (4, -13), (7, -20), (9.5, -19), (6.5, -12), (12, -12)]
    pts = [(x + px * s, y + py * s) for px, py in shape]
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    fan = [(0, i, i + 1) for i in range(1, len(pts) - 1)]
    b = batch_for_shader(sh, 'TRIS', {"pos": pts}, indices=fan)
    sh.uniform_float("color", (1, 1, 1, 1))
    b.draw(sh)
    b = batch_for_shader(sh, 'LINE_LOOP', {"pos": pts})
    sh.uniform_float("color", (0, 0, 0, 1))
    b.draw(sh)


def _draw():
    a = bpy.context.area
    if a is None or a.as_pointer() != _menu["area"]:
        return
    t = time.perf_counter() - _menu["t0"]
    if t >= _menu["end"]:
        _menu["area"] = None
        return
    region = bpy.context.region
    s = _scale()
    th = bpy.context.preferences.themes[0].user_interface
    back, item = th.wcol_menu_back, th.wcol_menu_item
    row_h, pad, w = 20 * s, 5 * s, 260 * s
    h = row_h * (1 + sum(1 for it in ITEMS if it)) + 6 * s * sum(1 for it in ITEMS if not it) + 2 * pad
    # Blender opens the menu with the first items around the cursor
    x0 = min(max(_menu["x"] - 40 * s, 4), region.width - w - 4)
    y1 = min(max(_menu["y"] + row_h * 2, h + 4), region.height - 4)
    y0 = y1 - h

    gpu.state.blend_set('ALPHA')
    _rect(x0 + 3 * s, y0 - 4 * s, x0 + w + 3 * s, y1 - 4 * s, (0, 0, 0, th.menu_shadow_fac * 1.5), 6 * s)
    _rect(x0, y0, x0 + w, y1, tuple(back.inner), back.roundness * 10 * s)

    # where each item sits
    rows, y = {}, y1 - pad - row_h
    for i, it in enumerate(ITEMS):
        if it is None:
            y -= 6 * s
        else:
            y -= row_h
            rows[i] = y

    # cursor position along its path
    path, cx, cy = _menu["path"], _menu["x"], _menu["y"]
    target = None
    for k, (pt, idx) in enumerate(path):
        if t < pt or idx is None:
            continue
        px, py = (cx, cy)
        tx, ty = x0 + w * (0.25 + 0.1 * (k % 3)), rows[idx] + row_h * 0.45
        u = min((t - pt) / _menu.get("glide", 0.25), 1.0)
        u = u * u * (3 - 2 * u)
        cx, cy = px + (tx - px) * u, py + (ty - py) * u
    for i, ry in rows.items():
        if x0 <= cx <= x0 + w and ry <= cy < ry + row_h:
            target = i

    blf.size(0, 11 * s)
    tc = tuple(back.text)
    blf.color(0, tc[0], tc[1], tc[2], 0.8)
    blf.position(0, x0 + pad + 4 * s, y1 - pad - row_h + 6 * s, 0)
    blf.draw(0, "Object")
    sep = (tc[0], tc[1], tc[2], 0.15)
    yy = y1 - pad - row_h
    for i, it in enumerate(ITEMS):
        if it is None:
            yy -= 6 * s
            _rect(x0 + pad, yy + 3 * s, x0 + w - pad, yy + 3 * s + max(1, s), sep)
            continue
        yy -= row_h
        label, key, sub = it
        sel = i == target
        if sel:
            _rect(x0 + 2 * s, yy, x0 + w - 2 * s, yy + row_h, tuple(item.inner_sel), item.roundness * 8 * s)
        c = tuple(item.text_sel if sel else item.text)
        blf.color(0, c[0], c[1], c[2], 1.0)
        blf.position(0, x0 + pad + 24 * s, yy + 6 * s, 0)
        blf.draw(0, label)
        right = key if key else ("▸" if sub else "")
        if right:
            blf.color(0, c[0], c[1], c[2], 0.55 if key else 0.8)
            tw = blf.dimensions(0, right)[0]
            blf.position(0, x0 + w - pad - 8 * s - tw, yy + 6 * s, 0)
            blf.draw(0, right)
    _menu["cx"], _menu["cy"] = cx, cy
    _cursor(cx, cy, s)
    gpu.state.blend_set('NONE')
    a.tag_redraw()


def _draw_all():
    a = bpy.context.area
    if a is None:
        return
    p = a.as_pointer()
    if p == _menu["area"]:
        _draw()
    elif p == _cur["area"] or p == _box["area"]:
        gpu.state.blend_set('ALPHA')
        if p == _box["area"]:
            _draw_box(_scale())
        if p == _cur["area"]:
            _cursor(_cur["x"], _cur["y"], _scale())
        gpu.state.blend_set('NONE')


def register():
    global _handle
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw_all, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    global _handle
    hide()
    cursor_hide()
    box_hide()
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None

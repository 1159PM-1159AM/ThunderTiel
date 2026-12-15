"""ThunderTiel Auto Pilot: moves every 3D Viewport like someone checking their work.

It acts like a hand on the mouse: picks a model (or the whole scene), slides
it to the middle (Shift + middle mouse), scrolls in one wheel click at a time,
drags around it in every direction (middle mouse), nudges, scrolls out, with
short pauses in between and the small wobble of a real hand. Now and then it
jumps to a numpad view (Top / Front / Back / Right / Left), scrolls the
Outliner (Scene Collection) up and down with the wheel, or "right-clicks" the
model: the menu is only a picture (fakemenu.py) and can't be clicked. It also
pretends to Tab into Edit Mode: the mesh's wires and dots are drawn over it
(fakeedit.py) while the object stays in Object Mode.

Only the view (each viewport's own angle, zoom and centre) is changed. Objects
are only read (their position and size); no object, mesh, material, scene or
other data is touched, and nothing goes on the undo stack. When Auto Pilot is
turned off, every viewport goes back to the view it had when it was turned on.

While it runs, Windows is also asked to keep the display on
(SetThreadExecutionState), because Windows decides about sleep from input, not
from what the screen shows.
"""

import math, random, sys, time
import bpy
from bpy_extras import view3d_utils
from mathutils import Euler, Quaternion, Vector
from . import fakemenu, fakeedit, preview

TICK = 1 / 30               # seconds between view updates
TEMPOS = ((1.0, 1), (1.8, 1), (2.4, 0.5))   # (speed, weight): calm, brisk, very brisk; picked for each model looked at

# Blender's own numpad views (view_rotation)
AXIS_VIEWS = {
    "top": Euler((0.0, 0.0, 0.0)),
    "front": Euler((math.pi / 2, 0.0, 0.0)),
    "back": Euler((math.pi / 2, 0.0, math.pi)),
    "right": Euler((math.pi / 2, 0.0, math.pi / 2)),
    "left": Euler((math.pi / 2, 0.0, -math.pi / 2)),
}
DETAIL_TYPES = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT', 'CURVES', 'POINTCLOUD', 'VOLUME', 'GPENCIL', 'GREASEPENCIL'}

_state = {"on": False, "views": {}, "saved": {}, "outliner": {}}   # outliner: area ptr -> net wheel notches down

if sys.platform == "win32":
    import ctypes
    _k32 = ctypes.windll.kernel32
    _k32.SetThreadExecutionState.restype = ctypes.c_uint32
    _k32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002

    def _keep_awake(on):
        # Called from Blender's main thread (operator and timer), so the flag
        # set here is cleared on the same thread.
        _k32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else ES_CONTINUOUS)
else:
    def _keep_awake(on):
        pass


def running():
    return _state["on"]


def _views():
    """(window, area, region_3d) of every 3D Viewport that shows a free view."""
    wm = bpy.context.window_manager
    for win in (wm.windows if wm else ()):
        for area in win.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            space = area.spaces.active
            r3d = getattr(space, "region_3d", None)
            if r3d is None or space.region_quadviews:
                continue   # quad view: leave the fixed axis views alone
            if r3d.view_perspective == 'CAMERA' or r3d.lock_rotation:
                continue   # moving would need the camera object or breaks a locked view
            if getattr(space, "lock_object", None) is not None or getattr(space, "lock_cursor", False):
                continue
            yield win, area, r3d


# ---------------------------------------------------------------- what to look at

def _bounds(obj):
    """World-space centre and size of an object's bounding box (read only)."""
    m = obj.matrix_world
    pts = [m @ Vector(c) for c in obj.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return (lo + hi) / 2, max((hi - lo).length, 0.05), lo, hi


def _targets(win):
    """Visible objects worth looking at, and the box around all of them."""
    items = []
    try:
        vl = win.view_layer
        for obj in vl.objects:
            if obj.type in DETAIL_TYPES and obj.visible_get(view_layer=vl):
                items.append(_bounds(obj) + (obj,))
    except Exception:
        pass
    if not items:
        return [], Vector((0, 0, 0)), 10.0
    lo = Vector((min(i[2].x for i in items), min(i[2].y for i in items), min(i[2].z for i in items)))
    hi = Vector((max(i[3].x for i in items), max(i[3].y for i in items), max(i[3].z for i in items)))
    return items, (lo + hi) / 2, max((hi - lo).length, 1.0)


EDIT_LOOK_CHANCE = 0.6          # pretend to Tab into Edit Mode on the model being looked at
BOX_SELECT_CHANCE = 0.2        # drag a box-select rectangle between orbit drags (Object Mode)
RIGHT_CLICK_CHANCE = 0.8        # fake right-click after looking around a model
RIGHT_CLICK_LOOK_CHANCE = 0.2   # ...and between orbit drags
ZOOM_STEP = 1.2
PX_PER_DEG = 3.0   # fake cursor travel per degree of orbit (like a middle-mouse drag)
EDGE = 30          # keep the fake cursor this many pixels inside the viewport   # one mouse-wheel notch, like Blender's own scroll zoom


def _bell(u):
    """How far along a hand movement is at time fraction u: slow start, fast middle, slow stop."""
    return (1 - math.cos(math.pi * min(max(u, 0.0), 1.0))) / 2


def _tilt(rot):
    """Degrees from looking straight down (0 = Top view, 90 = side view, 180 = from below)."""
    d = rot @ Vector((0.0, 0.0, -1.0))
    return math.degrees(math.acos(max(-1.0, min(1.0, -d.z))))


def _turn(r3d, yaw, pitch):
    """Middle-mouse orbit (turntable): yaw around world Z, pitch around the view's own X."""
    r3d.view_rotation = Quaternion((0, 0, 1), yaw) @ r3d.view_rotation @ Quaternion((1, 0, 0), pitch)


# Each move below is a generator: it changes the view a little, then yields
# until the next tick. st["r3d"] / st["dt"] are set before every step.

def _clamp_cur(st, x, y):
    r = st["region"]
    st["cur"] = [max(EDGE, min(r.width - EDGE, x)), max(EDGE, min(r.height - EDGE, y))]


def _glide(st, tx, ty, lo=0.25, hi=0.7):
    """Move the fake cursor to (tx, ty) along a slight curve, like a hand."""
    x0, y0 = st["cur"]
    dx, dy = tx - x0, ty - y0
    arc, t, dur = random.uniform(-0.15, 0.15), 0.0, random.uniform(lo, hi) * min(1.0, 0.4 + math.hypot(dx, dy) / 500)
    while t < dur:
        t += st["dt"]
        u = _bell(t / dur)
        bend = arc * math.sin(math.pi * min(t / dur, 1.0))
        _clamp_cur(st, x0 + dx * u - dy * bend, y0 + dy * u + dx * bend)
        yield


def _glide_to(st, world):
    """Move the fake cursor onto a 3D point (if it is on screen)."""
    p = view3d_utils.location_3d_to_region_2d(st["region"], st["r3d"], world)
    if p is not None:
        yield from _glide(st, p.x + random.uniform(-15, 15), p.y + random.uniform(-15, 15))


def _room(st, dx, dy):
    """Before a drag of (dx, dy) pixels: if it would run off the viewport, first move the hand back."""
    r, (x, y) = st["region"], st["cur"]
    tx = x if EDGE <= x + dx <= r.width - EDGE else r.width / 2 - dx / 2 + random.uniform(-40, 40)
    ty = y if EDGE <= y + dy <= r.height - EDGE else r.height / 2 - dy / 2 + random.uniform(-40, 40)
    if (tx, ty) != (x, y):
        yield from _glide(st, tx, ty)
        yield from _pause(st, 0.05, 0.2)


def _idle(st, lo, hi):
    """A pause where the hand sometimes wanders a little."""
    dur = random.uniform(lo, hi)
    if st.get("lead") and not st.get("cur_hidden") and random.random() < 0.6:
        x, y = st["cur"]
        t0 = time.perf_counter()
        yield from _glide(st, x + random.uniform(-120, 120), y + random.uniform(-90, 90), 0.3, min(0.9, dur))
        dur -= time.perf_counter() - t0
    if dur > 0:
        yield from _pause(st, dur, dur)


def _pause(st, lo, hi):
    t, dur = 0.0, random.uniform(lo, hi)
    while t < dur:
        yield
        t += st["dt"]


def _orbit(st, dx, dy, dur):
    """Middle-mouse drag: dx/dy degrees, with the small wobble of a real hand."""
    t, done, wob_done = 0.0, 0.0, 0.0
    wob, freq, ph = random.uniform(2, 6), random.uniform(1.0, 2.5), random.uniform(0, 6.3)
    perp = Vector((-dy, dx)).normalized() if (dx or dy) else Vector((0, 0))
    while t < dur:
        t += st["dt"]
        f = _bell(t / dur)
        w = wob * math.sin(2 * math.pi * freq * t + ph) * math.sin(math.pi * min(t / dur, 1))
        step, wstep = f - done, w - wob_done
        done, wob_done = f, w
        ddx, ddy = dx * step + perp.x * wstep, dy * step + perp.y * wstep
        _turn(st["r3d"], math.radians(ddx), math.radians(ddy))
        _clamp_cur(st, st["cur"][0] + ddx * PX_PER_DEG, st["cur"][1] - ddy * PX_PER_DEG)
        yield


def _pan(st, world_delta, dur):
    """Shift + middle-mouse drag: slide the view by world_delta (only its part across the screen)."""
    r3d = st["r3d"]
    rot = r3d.view_rotation
    right, up = rot @ Vector((1, 0, 0)), rot @ Vector((0, 1, 0))
    move = right * world_delta.dot(right) + up * world_delta.dot(up)
    px = st["region"].height / max(r3d.view_distance, 1e-4) * 0.9   # rough pixels per unit at the focus
    sx, sy = -world_delta.dot(right) * px, -world_delta.dot(up) * px   # the hand drags the picture along
    sx, sy = max(-400, min(400, sx)), max(-300, min(300, sy))
    yield from _room(st, sx, sy)
    t, done = 0.0, 0.0
    while t < dur:
        t += st["dt"]
        f = _bell(t / dur)
        st["r3d"].view_location = st["r3d"].view_location + move * (f - done)
        _clamp_cur(st, st["cur"][0] + sx * (f - done), st["cur"][1] + sy * (f - done))
        done = f
        yield


def _zoom(st, notches, toward=None):
    """Mouse-wheel zoom, one notch at a time; zooming in also drifts toward what we look at."""
    for _ in range(abs(notches)):
        r3d = st["r3d"]
        d0 = r3d.view_distance
        d1 = d0 / ZOOM_STEP if notches > 0 else d0 * ZOOM_STEP
        l0 = r3d.view_location.copy()
        l1 = l0.lerp(toward, 0.35 * (1 - 1 / ZOOM_STEP)) if (toward is not None and notches > 0) else l0
        t, dur = 0.0, random.uniform(0.07, 0.12)
        while t < dur:
            t += st["dt"]
            k = _bell(t / dur)
            st["r3d"].view_distance = d0 + (d1 - d0) * k
            st["r3d"].view_location = l0.lerp(l1, k)
            yield
        yield from _pause(st, 0.03, 0.16)   # gap between wheel clicks


def _snap(st, view):
    """Numpad view change (Blender animates it quickly)."""
    r0, t, dur = st["r3d"].view_rotation.copy(), 0.0, 0.25
    while t < dur:
        t += st["dt"]
        st["r3d"].view_rotation = r0.slerp(view, _bell(t / dur))
        yield


def _random_drag(st):
    """One orbit drag in any direction, keeping the view from flipping upside down."""
    kind = random.random()
    a = random.uniform(20, 110)
    if kind < 0.45:
        dx, dy = a * random.choice((-1, 1)), random.uniform(-6, 6)
    elif kind < 0.7:
        dx, dy = random.uniform(-8, 8), a * 0.6 * random.choice((-1, 1))
    else:
        ang = random.uniform(0, 2 * math.pi)
        dx, dy = a * math.cos(ang), a * 0.7 * math.sin(ang)
    tilt = _tilt(st["r3d"].view_rotation)
    if tilt + dy > 150 or tilt + dy < 5:
        dy = -dy   # turn back instead of rolling over the top or far underneath
    yield from _room(st, dx * PX_PER_DEG, -dy * PX_PER_DEG)
    yield from _orbit(st, dx, dy, random.uniform(0.35, 1.5) * (0.6 + a / 110))


def _outliners(win):
    for area in win.screen.areas:
        if area.type == 'OUTLINER':
            for region in area.regions:
                if region.type == 'WINDOW':
                    yield area, region


def _wheel(win, area, region, down):
    """One mouse-wheel notch in the Outliner: only scrolls the list, nothing is clicked or selected."""
    try:
        with bpy.context.temp_override(window=win, area=area, region=region):
            (bpy.ops.view2d.scroll_down if down else bpy.ops.view2d.scroll_up)()
        n = _state["outliner"]
        n[area.as_pointer()] = n.get(area.as_pointer(), 0) + (1 if down else -1)
        area.tag_redraw()
    except Exception as e:
        print("ThunderTiel Auto Pilot (outliner):", e)


def _outliner_glance(st, win):
    """Scroll the Scene Collection down a bit, look, scroll a bit more, then back up."""
    areas = list(_outliners(win))
    if not areas:
        return
    area, region = random.choice(areas)
    key = area.as_pointer()
    # the hand leaves the viewport toward the Outliner
    yield from _glide(st, st["region"].width + 50, st["cur"][1] + random.uniform(-80, 80), 0.3, 0.6)
    st["cur_hidden"] = True
    for _ in range(random.randint(1, 3)):
        for _ in range(random.randint(1, 5)):
            _wheel(win, area, region, True)
            yield from _pause(st, 0.04, 0.15)
        yield from _pause(st, 0.5, 1.8)
        if random.random() < 0.3:
            for _ in range(random.randint(1, 2)):
                _wheel(win, area, region, False)
                yield from _pause(st, 0.05, 0.15)
            yield from _pause(st, 0.4, 1.2)
    while _state["outliner"].get(key, 0) > 0:   # back to where the list was
        _wheel(win, area, region, False)
        yield from _pause(st, 0.04, 0.12)
    yield from _pause(st, 0.2, 0.5)
    st["cur_hidden"] = False   # the hand comes back into the viewport
    r = st["region"]
    yield from _glide(st, r.width * random.uniform(0.4, 0.7), r.height * random.uniform(0.3, 0.7), 0.3, 0.7)


def _right_click(st, focus):
    """Fake right-click on what we're looking at: a drawn menu that can't be clicked."""
    area = st.get("area")
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    if region is None:
        return
    yield from _glide_to(st, focus)   # move onto the model, then "right-click"
    yield from _pause(st, 0.1, 0.3)
    st["cur_hidden"] = True           # the menu draws its own cursor
    fakemenu.show(area, *st["cur"], speed=st.get("speed", 1.0))
    while fakemenu.active():
        yield
    fakemenu.hide()
    _clamp_cur(st, *fakemenu.menu_cursor())
    st["cur_hidden"] = False
    yield from _pause(st, 0.3, 1.0)


def _box_select(st, focus=None):
    """Drag a box-select rectangle with the fake cursor (draws only; in fake Edit Mode the
    vertices inside light up)."""
    if focus is not None:
        yield from _glide_to(st, focus)
    r = st["region"]
    w, h = random.uniform(80, 320), random.uniform(60, 240)
    sx, sy = random.choice((-1, 1)), random.choice((-1, 1))
    x0, y0 = st["cur"]
    x0 = min(max(x0 - sx * w * 0.5, EDGE), r.width - EDGE)   # start a bit to one side, drag across
    y0 = min(max(y0 - sy * h * 0.5, EDGE), r.height - EDGE)
    yield from _glide(st, x0, y0, 0.15, 0.4)
    yield from _pause(st, 0.05, 0.2)
    key = st["area"].as_pointer()
    tx, ty = x0 + sx * w, y0 + sy * h
    t, dur = 0.0, random.uniform(0.4, 1.0)
    while t < dur:
        t += st["dt"]
        u = _bell(t / dur)
        _clamp_cur(st, x0 + (tx - x0) * u, y0 + (ty - y0) * u)
        fakemenu.box_set(key, x0, y0, *st["cur"])
        yield
    yield from _pause(st, 0.05, 0.25)
    x1, y1 = st["cur"]
    fakemenu.box_hide()   # mouse released
    if fakeedit.active():
        fakeedit.select_in_box(st["region"], st["r3d"], x0, y0, x1, y1)
    yield from _pause(st, 0.2, 0.6)


def _fake_edit(st, obj, focus):
    """Look like Edit Mode on obj for a while: wires and dots drawn over it, some 'selected'."""
    if not fakeedit.show(st["area"], obj):
        return
    try:
        yield from _pause(st, 0.3, 0.8)
        fakeedit.select_random()   # Edit Mode opens with something already selected
        for _ in range(random.randint(4, 9)):
            r = random.random()
            if r < 0.1:
                fakeedit.select_random(everything=True)   # "A": select all
                yield from _pause(st, 0.6, 1.4)
                fakeedit.deselect()                       # "Alt+A"
            elif r < 0.3:
                yield from _box_select(st)   # drag a box over some vertices
            elif r < 0.5:
                yield from _glide(st, st["cur"][0] + random.uniform(-150, 150), st["cur"][1] + random.uniform(-100, 100), 0.2, 0.5)
                fakeedit.select_random()   # "click" some vertices
            elif r < 0.8:
                yield from _random_drag(st)
            else:
                yield from _zoom(st, random.choice((-2, -1, 1, 2, 3)), focus)
            yield from _idle(st, 0.3, 1.2)
    finally:
        fakeedit.hide()   # "Tab" back to Object Mode
    yield from _pause(st, 0.2, 0.6)


def _inspect(st, win):
    """Endless inspection: pick something, go to it, zoom in, look around, zoom out, repeat."""
    while True:
        # mix brisk and calm stretches, like a person who speeds up and slows down
        st["speed"] = random.choices([t for t, _ in TEMPOS], weights=[w for _, w in TEMPOS])[0]
        items, centre, size = _targets(win)
        r3d = st["r3d"]
        if items and random.random() < 0.75:
            c, s, lo, hi, obj = random.choice(items)
            spot = Vector(random.uniform(a, b) for a, b in zip(lo, hi))
            focus, want = c.lerp(spot, random.uniform(0.2, 0.7)), s * random.uniform(0.5, 1.4)
        else:
            focus, want, obj = centre, size * random.uniform(0.9, 1.3), None
        yield from _idle(st, 0.3, 1.2)
        if random.random() < 0.25:
            yield from _snap(st, random.choice(list(AXIS_VIEWS.values())).to_quaternion())
            yield from _idle(st, 0.4, 1.2)
        # slide the thing to the middle of the screen (a hand is never exact)
        miss = Vector(random.gauss(0, 0.05) for _ in range(3)) * st["r3d"].view_distance
        yield from _pan(st, focus + miss - st["r3d"].view_location, random.uniform(0.5, 1.1))
        yield from _idle(st, 0.15, 0.6)
        # scroll in, in one to three bursts
        notches = max(-14, min(14, round(math.log(max(st["r3d"].view_distance, 1e-4) / max(want, 1e-4)) / math.log(ZOOM_STEP))))
        if st.get("lead"):
            yield from _glide_to(st, focus)   # Blender zooms toward the mouse
        for part in _split(notches, random.randint(1, 3)):
            yield from _zoom(st, part, focus)
            yield from _idle(st, 0.2, 0.8)
        # sometimes "Tab" into Edit Mode (drawn only) and look around there
        if st.get("lead") and fakeedit.can_show(obj) and random.random() < EDIT_LOOK_CHANCE:
            yield from _fake_edit(st, obj, focus)
        # look around the detail
        for _ in range(random.randint(2, 5)):
            yield from _random_drag(st)
            yield from _idle(st, 0.2, 1.3)
            r = random.random()
            if r < 0.3:
                nudge = (st["r3d"].view_rotation @ Vector((random.uniform(-1, 1), random.uniform(-1, 1), 0))) * st["r3d"].view_distance * 0.15
                yield from _pan(st, nudge, random.uniform(0.3, 0.8))
                yield from _idle(st, 0.2, 0.8)
            elif r < 0.55:
                yield from _zoom(st, random.choice((-3, -2, -1, 1, 2, 3)), focus)
                yield from _idle(st, 0.2, 0.8)
            if st.get("lead") and random.random() < RIGHT_CLICK_LOOK_CHANCE:
                yield from _right_click(st, focus)
            if st.get("lead") and random.random() < BOX_SELECT_CHANCE:
                yield from _box_select(st, focus)
        # glance at the Scene Collection, or right-click the model (only one viewport does these)
        if st.get("lead"):
            if random.random() < 0.35:
                yield from _outliner_glance(st, win)
            if random.random() < RIGHT_CLICK_CHANCE:
                yield from _right_click(st, focus)
        # scroll back out and turn a bit more
        yield from _zoom(st, -random.randint(3, 8))
        yield from _idle(st, 0.2, 0.9)
        for _ in range(random.randint(1, 3)):
            yield from _random_drag(st)
            yield from _idle(st, 0.2, 1.0)


def _split(n, parts):
    """Split n wheel notches into a few bursts of the same sign."""
    sign, n = (1 if n >= 0 else -1), abs(n)
    cuts = sorted(random.randint(0, n) for _ in range(parts - 1))
    sizes = [b - a for a, b in zip([0] + cuts, cuts + [n])]
    return [sign * x for x in sizes if x]


def _tick():
    if not _state["on"]:
        return None   # stops the timer
    now = time.perf_counter()
    try:
        seen = set()
        for n, (win, area, r3d) in enumerate(_views()):
            k = area.as_pointer()
            seen.add(k)
            st = _state["views"].setdefault(k, {"last": now})
            if k not in _state["saved"]:
                _state["saved"][k] = (r3d.view_rotation.copy(), r3d.view_distance, r3d.view_location.copy())
            dt = min(now - st["last"], 0.5)   # don't jump after a long pause (e.g. a modal dialog)
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is None:
                continue
            st["last"], st["r3d"], st["area"], st["lead"], st["region"] = now, r3d, area, n == 0, region
            st["dt"] = dt * st.get("speed", 1.0)   # tempo: every drag, zoom, glide and pause runs this much faster
            if "cur" not in st:
                st["cur"] = [region.width * 0.55, region.height * 0.45]
            if "gen" not in st:
                st["gen"] = _inspect(st, win)
            try:
                next(st["gen"])
            except Exception as e:
                st.pop("gen", None)   # start a fresh sequence next tick
                print("ThunderTiel Auto Pilot:", e)
            if n == 0:
                if st.get("cur_hidden"):
                    fakemenu.cursor_hide()
                else:
                    _clamp_cur(st, *st["cur"])
                    fakemenu.cursor_set(k, *st["cur"])
            st["r3d"] = st["area"] = st["region"] = None   # don't keep the viewport between ticks
            area.tag_redraw()
        for k in list(_state["views"]):
            if k not in seen:
                del _state["views"][k]   # area closed or no longer free; start fresh if it comes back
    except Exception as e:   # never let a bad tick leave the display forced on
        print("ThunderTiel Auto Pilot:", e)
    return TICK


def _restore_views():
    """Put every viewport back the way it was when Auto Pilot started."""
    live = {}
    try:
        for _win, area, r3d in _views():
            live[area.as_pointer()] = r3d
    except Exception:
        pass
    for k, (rot, dist, loc) in _state["saved"].items():
        r3d = live.get(k)
        if r3d is None:
            continue   # area gone (or file changed): nothing to restore
        try:
            r3d.view_rotation, r3d.view_distance, r3d.view_location = rot, dist, loc
        except Exception:
            pass
    wm = bpy.context.window_manager
    for win in (wm.windows if wm else ()):
        for area, region in _outliners(win):
            while _state["outliner"].get(area.as_pointer(), 0) > 0:
                before = _state["outliner"][area.as_pointer()]
                _wheel(win, area, region, False)
                if _state["outliner"].get(area.as_pointer(), 0) >= before:
                    break
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
    _state["outliner"].clear()
    fakemenu.hide()
    fakemenu.cursor_hide()
    fakemenu.box_hide()
    fakeedit.hide()


def set_running(on):
    if on == _state["on"]:
        return
    _state["on"] = on
    if on:
        _state["views"].clear()
        _state["saved"].clear()
        _state["outliner"].clear()
        _keep_awake(True)
        if not bpy.app.timers.is_registered(_tick):
            bpy.app.timers.register(_tick, first_interval=TICK, persistent=True)
    else:
        if bpy.app.timers.is_registered(_tick):
            bpy.app.timers.unregister(_tick)
        _keep_awake(False)
        _restore_views()
        _state["views"].clear()
        _state["saved"].clear()


def _forget_on_load(*_):
    # A new file has new areas; the saved views belong to the old one.
    _state["views"].clear()
    _state["saved"].clear()
    _state["outliner"].clear()
    fakemenu.hide()
    fakemenu.cursor_hide()
    fakemenu.box_hide()
    fakeedit.hide()


class WM_OT_thundertiel_autopilot(bpy.types.Operator):
    bl_idname = "wm.thundertiel_autopilot"   # "wm." prefix so right-click "Assign Shortcut" works
    bl_label = "ThunderTiel Auto Pilot"
    bl_description = ("Move the 3D Viewport like someone checking their work (overview, Top/Front/Side views, "
                      "close-ups, orbits) so the screen doesn't sleep. Only the view moves; the scene is never changed")

    @classmethod
    def description(cls, context, properties):
        return "Auto Pilot : On" if running() else "Auto Pilot : Off"

    def execute(self, context):
        set_running(not running())
        preview.show(context, running(), label="ThunderTiel\nAutoPilot")   # bird logo flash
        for win in context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == 'TOPBAR':
                    area.tag_redraw()
        return {'FINISHED'}


def draw_button(layout):
    layout.operator(WM_OT_thundertiel_autopilot.bl_idname, text="", emboss=False, depress=running(),
                    icon='ORIENTATION_GIMBAL')


classes = (WM_OT_thundertiel_autopilot,)


def register():
    fakemenu.register()
    fakeedit.register()
    if _forget_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_forget_on_load)


def unregister():
    set_running(False)
    if _forget_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_forget_on_load)
    fakemenu.unregister()
    fakeedit.unregister()

"""ThunderTiel Auto Pilot: moves every 3D Viewport like someone checking their work.

It plays an endless random sequence of "shots": an overview of the whole
scene, the Top / Front / Back / Right / Left views, zooming in on one object
to look at its details, and slow orbits left and right. Each move eases in and
out, then the view drifts slowly before the next one.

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
from mathutils import Euler, Quaternion, Vector

TICK = 1 / 30               # seconds between view updates
MOVE_TIME = (2.0, 4.0)      # seconds to ease into a new shot
HOLD_TIME = (2.5, 6.0)      # seconds to look at it afterwards
ORBIT_TIME = (6.0, 10.0)    # seconds for a slow orbit shot
DRIFT_SPEED = 2.5           # degrees per second of slow turning while holding

# Blender's own numpad views (view_rotation)
AXIS_VIEWS = {
    "top": Euler((0.0, 0.0, 0.0)),
    "front": Euler((math.pi / 2, 0.0, 0.0)),
    "back": Euler((math.pi / 2, 0.0, math.pi)),
    "right": Euler((math.pi / 2, 0.0, math.pi / 2)),
    "left": Euler((math.pi / 2, 0.0, -math.pi / 2)),
}
DETAIL_TYPES = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT', 'CURVES', 'POINTCLOUD', 'VOLUME', 'GPENCIL', 'GREASEPENCIL'}

_state = {"on": False, "views": {}, "saved": {}}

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
                items.append(_bounds(obj))
    except Exception:
        pass
    if not items:
        return [], Vector((0, 0, 0)), 10.0
    lo = Vector((min(i[2].x for i in items), min(i[2].y for i in items), min(i[2].z for i in items)))
    hi = Vector((max(i[3].x for i in items), max(i[3].y for i in items), max(i[3].z for i in items)))
    return items, (lo + hi) / 2, max((hi - lo).length, 1.0)


def _iso(pitch_deg=None, yaw_deg=None):
    pitch = math.radians(pitch_deg if pitch_deg is not None else random.uniform(45, 75))
    yaw = math.radians(yaw_deg if yaw_deg is not None else random.uniform(0, 360))
    return Euler((pitch, 0.0, yaw)).to_quaternion()


def _next_shot(win, cur):
    """Pick the next move. cur = (rotation, distance, location) now."""
    items, centre, size = _targets(win)
    kind = random.choices(("overview", "axis", "detail", "orbit"), weights=(2, 3, 4 if items else 0, 2))[0]
    rot, dist, loc = cur
    if kind == "overview":
        return _iso(), size * random.uniform(1.0, 1.4), centre.copy(), random.uniform(*MOVE_TIME), 0.0
    if kind == "axis":
        view = random.choice(list(AXIS_VIEWS.values())).to_quaternion()
        return view, size * random.uniform(0.8, 1.2), centre.copy(), random.uniform(*MOVE_TIME), 0.0
    if kind == "detail":
        c, s, lo, hi = random.choice(items)
        # look at a random spot inside the object, close up
        spot = Vector(random.uniform(a, b) for a, b in zip(lo, hi))
        look = c.lerp(spot, random.uniform(0.2, 0.6))
        return _iso(random.uniform(40, 80)), s * random.uniform(0.5, 1.2), look, random.uniform(*MOVE_TIME), 0.0
    # orbit left or right around what we are looking at now
    angle = math.radians(random.uniform(60, 150)) * random.choice((-1, 1))
    return rot, dist, loc.copy(), random.uniform(*ORBIT_TIME), angle


# ---------------------------------------------------------------- motion

def _ease(t):
    return t * t * (3 - 2 * t)   # smoothstep: slow start, slow stop


def _start_shot(st, win, r3d, now):
    cur = (r3d.view_rotation.copy(), r3d.view_distance, r3d.view_location.copy())
    rot, dist, loc, move, orbit = _next_shot(win, cur)
    st.update(src=cur, dst=(rot, dist, loc), orbit=orbit, t0=now, move=move,
              hold=random.uniform(*HOLD_TIME), drift=random.choice((-1, 1)))


def _step(st, win, area, r3d, now, dt):
    if st.get("t0") is None:
        _start_shot(st, win, r3d, now)
    t = now - st["t0"]
    (r0, d0, l0), (r1, d1, l1) = st["src"], st["dst"]
    if t < st["move"]:
        k = _ease(t / st["move"])
        if st["orbit"]:
            rot = Quaternion((0, 0, 1), st["orbit"] * k) @ r0
        else:
            rot = r0.slerp(r1, k)
        r3d.view_rotation = rot
        r3d.view_distance = math.exp(math.log(max(d0, 1e-4)) * (1 - k) + math.log(max(d1, 1e-4)) * k)
        r3d.view_location = l0.lerp(l1, k)
    elif t < st["move"] + st["hold"]:
        # slow drift while "looking", so the picture never stops
        yaw = Quaternion((0, 0, 1), math.radians(DRIFT_SPEED) * dt * st["drift"])
        r3d.view_rotation = yaw @ r3d.view_rotation
    else:
        _start_shot(st, win, r3d, now)
    area.tag_redraw()


def _tick():
    if not _state["on"]:
        return None   # stops the timer
    now = time.perf_counter()
    try:
        seen = set()
        for win, area, r3d in _views():
            k = area.as_pointer()
            seen.add(k)
            st = _state["views"].setdefault(k, {"last": now})
            if k not in _state["saved"]:
                _state["saved"][k] = (r3d.view_rotation.copy(), r3d.view_distance, r3d.view_location.copy())
            dt = min(now - st["last"], 0.5)   # don't jump after a long pause (e.g. a modal dialog)
            st["last"] = now
            _step(st, win, area, r3d, now, dt)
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
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def set_running(on):
    if on == _state["on"]:
        return
    _state["on"] = on
    if on:
        _state["views"].clear()
        _state["saved"].clear()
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
    if _forget_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_forget_on_load)


def unregister():
    set_running(False)
    if _forget_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_forget_on_load)

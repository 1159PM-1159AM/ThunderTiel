"""ThunderTiel Auto Pilot: slowly orbits every 3D Viewport so the screen stays awake.

Only the view (each viewport's own camera angle) is turned. No object, mesh,
material, scene or other data is touched, and nothing goes on the undo stack.
While it runs, Windows is also asked to keep the display on
(SetThreadExecutionState), because Windows decides about sleep from input, not
from what the screen shows.

Moving the mouse or orbiting by hand while it runs is fine: each step turns the
view from wherever it is now.
"""

import math, sys, time
import bpy
from mathutils import Quaternion, Vector

TICK = 1 / 30          # seconds between view updates
YAW_SPEED = 6.0        # degrees per second around the world Z axis
SWAY_DEG = 4.0         # gentle up/down tilt, so it looks like someone working
SWAY_PERIOD = 9.0      # seconds for one up/down cycle

_state = {"on": False, "t0": 0.0, "last": 0.0, "sway": 0.0}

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
    """Main region_3d of every 3D Viewport in every window that shows a free view."""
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
                continue   # turning would need the camera object or breaks a locked view
            if getattr(space, "lock_object", None) is not None or getattr(space, "lock_cursor", False):
                continue
            yield area, r3d


def _tick():
    if not _state["on"]:
        return None   # stops the timer
    now = time.perf_counter()
    dt = min(now - _state["last"], 0.5)   # don't jump after a long pause (e.g. a modal dialog)
    _state["last"] = now
    sway = math.radians(SWAY_DEG) * math.sin(2 * math.pi * (now - _state["t0"]) / SWAY_PERIOD)
    d_sway, _state["sway"] = sway - _state["sway"], sway
    yaw = Quaternion((0.0, 0.0, 1.0), math.radians(YAW_SPEED) * dt)
    try:
        for area, r3d in _views():
            rot = r3d.view_rotation.copy()
            right = rot @ Vector((1.0, 0.0, 0.0))
            r3d.view_rotation = yaw @ Quaternion(right, d_sway) @ rot
            area.tag_redraw()
    except Exception as e:   # never let a bad tick leave the display forced on
        print("ThunderTiel Auto Pilot:", e)
    return TICK


def set_running(on):
    if on == _state["on"]:
        return
    _state["on"] = on
    if on:
        _state["t0"] = _state["last"] = time.perf_counter()
        _state["sway"] = 0.0
        _keep_awake(True)
        if not bpy.app.timers.is_registered(_tick):
            bpy.app.timers.register(_tick, first_interval=TICK, persistent=True)
    else:
        if bpy.app.timers.is_registered(_tick):
            bpy.app.timers.unregister(_tick)
        _keep_awake(False)


class WM_OT_thundertiel_autopilot(bpy.types.Operator):
    bl_idname = "wm.thundertiel_autopilot"   # "wm." prefix so right-click "Assign Shortcut" works
    bl_label = "ThunderTiel Auto Pilot"
    bl_description = "Slowly orbit the 3D Viewport so the screen doesn't sleep. Only the view turns; the scene is never changed"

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
    on = running()
    layout.operator(WM_OT_thundertiel_autopilot.bl_idname, text="", emboss=False, depress=on,
                    icon='ORIENTATION_GIMBAL')


classes = (WM_OT_thundertiel_autopilot,)


def unregister():
    set_running(False)

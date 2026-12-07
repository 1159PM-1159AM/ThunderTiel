# YouTube remote for the 3D Viewport sidebar (N panel, "YouTube" tab).
#
# Nothing to install: the buttons send Windows media keys (play/pause, next,
# previous, stop), which Chrome/Edge route to the YouTube tab that is playing.
# The song name is read from the browser window title, so it shows only while the
# YouTube tab is the selected tab in its browser window.

import bpy, re, sys

SUPPORTED = sys.platform == "win32"
VK = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2}
_TITLE = re.compile(r"^(?:\(\d+\)\s*)?(.+?)\s*(?:-|\|)\s*YouTube( Music)?\b")
_now = ""   # last song seen, for redraw on change


def media_key(name):
    import ctypes
    k = ctypes.windll.user32.keybd_event
    k(VK[name], 0, 1, 0)        # KEYEVENTF_EXTENDEDKEY
    k(VK[name], 0, 1 | 2, 0)    # + KEYEVENTF_KEYUP


def youtube_title():
    """Song/video name from the first visible window whose title is a YouTube page."""
    if not SUPPORTED:
        return ""
    import ctypes
    from ctypes import wintypes as wt
    u32 = ctypes.windll.user32
    found = []
    buf = ctypes.create_unicode_buffer(512)

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if u32.IsWindowVisible(hwnd) and u32.GetWindowTextW(hwnd, buf, 512):
            m = _TITLE.match(buf.value)
            if m and m.group(1).strip() not in ("", "YouTube"):
                found.append(m.group(1).strip())
                return False
        return True

    u32.EnumWindows(cb, 0)
    return found[0] if found else ""


class THUNDERTIEL_OT_yt(bpy.types.Operator):
    bl_idname = "thundertiel.yt"
    bl_label = "YouTube Control"
    bl_description = "Control the YouTube tab playing in the browser (Windows media keys)"
    action: bpy.props.EnumProperty(items=[(k, k, "") for k in VK])

    @classmethod
    def poll(cls, context):
        return SUPPORTED

    def execute(self, context):
        media_key(self.action)
        return {'FINISHED'}


class THUNDERTIEL_PT_youtube(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "YouTube"
    bl_label = "YouTube"

    def draw(self, context):
        L = self.layout
        if not SUPPORTED:
            L.label(text="Windows only", icon='ERROR')
            return
        L.label(text=_now or "Open YouTube in Chrome or Edge", icon='PLAY_SOUND' if _now else 'INFO')
        r = L.row(align=True)
        r.scale_y = 1.4
        op = THUNDERTIEL_OT_yt.bl_idname
        r.operator(op, text="", icon='PREV_KEYFRAME').action = "prev"
        r.operator(op, text="", icon='PLAY').action = "play_pause"
        r.operator(op, text="", icon='NEXT_KEYFRAME').action = "next"
        r.operator(op, text="", icon=_STOP_ICON).action = "stop"


def _icon_or(name, fallback):
    try:
        ok = name in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items.keys()
    except Exception:
        ok = False
    return name if ok else fallback

_STOP_ICON = 'X'


def _tick():
    """Refresh the song name about once a second; redraw only when it changes."""
    global _now
    t = youtube_title()
    if t != _now:
        _now = t
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == 'VIEW_3D':
                    for reg in a.regions:
                        if reg.type == 'UI':
                            reg.tag_redraw()
    return 1.0


classes = [THUNDERTIEL_OT_yt, THUNDERTIEL_PT_youtube]


def register():
    global _STOP_ICON
    _STOP_ICON = _icon_or('SNAP_FACE', 'X')   # a filled square, if this Blender has it
    for c in classes:
        bpy.utils.register_class(c)
    if SUPPORTED:
        bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

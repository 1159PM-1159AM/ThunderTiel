# YouTube / YouTube Music remote for the 3D Viewport sidebar (N panel, "YouTube" tab).
#
# The browser extension in youtube_extension/ reads the player and the queue from an
# open YouTube Music or YouTube tab and posts them about once a second to a tiny HTTP
# server that this module runs on 127.0.0.1. Commands from the panel go back in the
# reply. Without the extension the buttons fall back to Windows media keys, which
# control whatever app Windows thinks is playing, and no song info or queue is shown.

import bpy, os, sys, json, time, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 47811
STALE_AFTER = 4.0     # seconds without a report before the tab counts as gone
QUEUE_SHOWN = 8
EXT_DIR = os.path.join(os.path.dirname(__file__), "youtube_extension")

_lock = threading.Lock()
_tabs = {}            # tab id -> {"state": dict, "seen": time}
_pending = []         # [(tab id, command dict)]
_server = None
_changed = False


def _active():
    """(tab id, state) of the tab to show: a playing tab first, else the latest one."""
    now = time.time()
    live = [(k, v) for k, v in _tabs.items() if now - v["seen"] < STALE_AFTER]
    if not live:
        return None, None
    live.sort(key=lambda kv: (bool(kv[1]["state"].get("playing")), kv[1]["seen"]), reverse=True)
    return live[0][0], live[0][1]["state"]


def active_state():
    with _lock:
        return _active()[1]


def send(cmd):
    """Queue a command for the active tab. Returns False when no tab is connected."""
    with _lock:
        tab, _ = _active()
        if tab is None:
            return False
        _pending.append((tab, cmd))
        return True


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        global _changed
        if self.path != "/state":
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > 1_000_000:
                raise ValueError("too large")
            data = json.loads(self.rfile.read(n))
            tab = str(data["tab"])
            state = data["state"]
            if not isinstance(state, dict):
                raise ValueError("bad state")
        except Exception:
            self.send_error(400)
            return
        with _lock:
            old = _tabs.get(tab, {}).get("state")
            _tabs[tab] = {"state": state, "seen": time.time()}
            _changed = _changed or old != state
            out = [c for t, c in _pending if t == tab]
            _pending[:] = [(t, c) for t, c in _pending if t != tab]
        body = json.dumps({"commands": out}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def _start_server():
    global _server
    if _server:
        return
    try:
        _server = ThreadingHTTPServer(("127.0.0.1", PORT), _Handler)
    except OSError as e:
        print("ThunderTiel YouTube: cannot listen on port", PORT, e)
        return
    _server.daemon_threads = True
    threading.Thread(target=_server.serve_forever, daemon=True).start()


def _stop_server():
    global _server
    if _server:
        _server.shutdown()
        _server.server_close()
        _server = None


# ---------------------------------------------------------------- media keys fallback

VK = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2}

def media_key(name):
    if sys.platform != "win32":
        return False
    import ctypes
    k = ctypes.windll.user32.keybd_event
    k(VK[name], 0, 1, 0)        # KEYEVENTF_EXTENDEDKEY
    k(VK[name], 0, 1 | 2, 0)    # + KEYEVENTF_KEYUP
    return True


# ---------------------------------------------------------------- UI

def _fmt(sec):
    try:
        sec = int(sec)
    except (TypeError, ValueError):
        return "-:--"
    return "%d:%02d" % (sec // 60, sec % 60)


class THUNDERTIEL_OT_yt(bpy.types.Operator):
    bl_idname = "thundertiel.yt"
    bl_label = "YouTube Control"
    bl_description = "Control the YouTube tab open in the browser"
    action: bpy.props.EnumProperty(items=[(k, k, "") for k in ("play_pause", "next", "prev", "stop", "play_index")])
    index: bpy.props.IntProperty(default=-1)

    def execute(self, context):
        cmd = {"action": self.action, "index": self.index}
        if send(cmd):
            return {'FINISHED'}
        if self.action != "play_index" and media_key(self.action):
            return {'FINISHED'}
        self.report({'WARNING'}, "No YouTube tab connected (install the ThunderTiel browser extension)")
        return {'CANCELLED'}


class THUNDERTIEL_OT_yt_open_ext(bpy.types.Operator):
    bl_idname = "thundertiel.yt_open_extension"
    bl_label = "Open Extension Folder"
    bl_description = "Open the browser extension folder (load it in chrome://extensions with Developer mode > Load unpacked)"

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=EXT_DIR)
        return {'FINISHED'}


def _icon_or(name, fallback):
    try:
        ok = name in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items.keys()
    except Exception:
        ok = False
    return name if ok else fallback

_STOP_ICON = 'X'


class THUNDERTIEL_PT_youtube(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "YouTube"
    bl_label = "YouTube"

    def draw(self, context):
        L = self.layout
        s = active_state()
        op = THUNDERTIEL_OT_yt.bl_idname

        if s:
            col = L.column(align=True)
            col.label(text=s.get("title") or "-", icon='PLAY_SOUND')
            if s.get("artist"):
                col.label(text=s["artist"])
            dur, cur = s.get("duration") or 0, s.get("time") or 0
            L.progress(factor=min(1.0, cur / dur) if dur else 0.0, type='BAR',
                       text="%s / %s" % (_fmt(cur), _fmt(dur)))
        else:
            L.label(text="No YouTube tab connected", icon='INFO')

        r = L.row(align=True)
        r.scale_y = 1.4
        r.operator(op, text="", icon='PREV_KEYFRAME').action = "prev"
        playing = bool(s and s.get("playing"))
        r.operator(op, text="", icon='PAUSE' if playing else 'PLAY').action = "play_pause"
        r.operator(op, text="", icon='NEXT_KEYFRAME').action = "next"
        r.operator(op, text="", icon=_STOP_ICON).action = "stop"

        if s:
            queue = s.get("queue") or []
            cur_i = s.get("current", -1)
            upcoming = [(i, q) for i, q in enumerate(queue) if i > cur_i][:QUEUE_SHOWN]
            if upcoming:
                box = L.box()
                box.label(text="Up next")
                for i, q in upcoming:
                    row = box.row(align=True)
                    b = row.operator(op, text=q.get("title") or "-", icon='PLAY', emboss=False)
                    b.action, b.index = "play_index", i
                    sub = row.row()
                    sub.alignment = 'RIGHT'
                    sub.label(text=q.get("duration") or "")
        else:
            L.operator(THUNDERTIEL_OT_yt_open_ext.bl_idname, icon='FILE_FOLDER')


_was_connected = False

def _tick():
    """Redraw the sidebar when the browser reports a change or the tab goes away."""
    global _changed, _was_connected
    with _lock:
        connected = _active()[0] is not None
        dirty, _changed = _changed or connected != _was_connected, False
        _was_connected = connected
    if dirty:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == 'VIEW_3D':
                    for reg in a.regions:
                        if reg.type == 'UI':
                            reg.tag_redraw()
    return 0.5


classes = [THUNDERTIEL_OT_yt, THUNDERTIEL_OT_yt_open_ext, THUNDERTIEL_PT_youtube]


def register():
    global _STOP_ICON
    _STOP_ICON = _icon_or('SNAP_FACE', 'X')   # a filled square, if this Blender has it
    for c in classes:
        bpy.utils.register_class(c)
    _start_server()
    bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _stop_server()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

# YouTube remote: prev / play-pause / next / stop in the 3D Viewport header.
#
# Nothing to install. A hidden Windows PowerShell process talks to the Windows media
# session (SMTC, GlobalSystemMediaTransportControlsSessionManager) and controls the
# browser's session directly (Chrome, Edge, Firefox...). No keys are pressed, so
# Blender and other apps never see the commands. It also reports the song name.

import bpy, sys, json, base64, threading, queue, subprocess, time

SUPPORTED = sys.platform == "win32"
ACTIONS = ("play_pause", "next", "prev", "stop")

_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) {
  $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$M = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$P = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
$mgr = Await ($M::RequestAsync()) $M
function Pick {
  $all = @($mgr.GetSessions() | Where-Object { $_.SourceAppUserModelId -match 'chrome|msedge|firefox|brave|opera|vivaldi' })
  $on = @($all | Where-Object { $_.GetPlaybackInfo().PlaybackStatus -eq 'Playing' })
  if ($on.Count) { $on[0] } elseif ($all.Count) { $all[0] } else { $null } }
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $out = @{}
  try {
    $s = Pick
    if ($s) {
      switch ($line) {
        'play_pause' { Await ($s.TryTogglePlayPauseAsync()) ([bool]) | Out-Null }
        'next'       { Await ($s.TrySkipNextAsync()) ([bool]) | Out-Null }
        'prev'       { Await ($s.TrySkipPreviousAsync()) ([bool]) | Out-Null }
        'stop'       { if (-not (Await ($s.TryStopAsync()) ([bool]))) { Await ($s.TryPauseAsync()) ([bool]) | Out-Null } }
      }
      if ($line -ne 'poll') { Start-Sleep -Milliseconds 300 }
      $p = Await ($s.TryGetMediaPropertiesAsync()) $P
      $out = @{ title = $p.Title; artist = $p.Artist; playing = ($s.GetPlaybackInfo().PlaybackStatus -eq 'Playing') }
    }
  } catch { $out = @{ error = $_.Exception.Message } }
  [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress)); [Console]::Out.Flush()
}
"""

_cmds = queue.Queue()
_state = {}          # last report: title, artist, playing / error
_failed = ""         # why the helper could not start
_lock = threading.Lock()
_changed = False
_stop = threading.Event()
_thread = None


def _worker():
    global _failed, _changed
    proc, fails = None, 0
    enc = base64.b64encode(_PS.encode("utf-16-le")).decode()
    while not _stop.is_set():
        try:
            if proc is None or proc.poll() is not None:
                proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=0x08000000,  # CREATE_NO_WINDOW
                    encoding="utf-8", errors="replace", bufsize=1)
            try:
                cmd = _cmds.get(timeout=1.0)
            except queue.Empty:
                cmd = "poll"
            proc.stdin.write(cmd + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("media helper stopped")
            data = json.loads(line)
            fails = 0
            with _lock:
                if data != _state or _failed:
                    _state.clear(); _state.update(data); _failed = ""; _changed = True
        except Exception as e:
            fails += 1
            with _lock:
                _failed, _changed = str(e) or "media helper failed", True
            if proc:
                try: proc.kill()
                except Exception: pass
            proc = None
            _stop.wait(min(30, 2 ** fails))
    if proc:
        try: proc.kill()
        except Exception: pass


class THUNDERTIEL_OT_yt(bpy.types.Operator):
    bl_idname = "thundertiel.yt"
    bl_label = "YouTube"
    bl_description = "Control the YouTube tab playing in the browser"
    action: bpy.props.EnumProperty(items=[(k, k, "") for k in ACTIONS])

    @classmethod
    def poll(cls, context):
        return SUPPORTED

    @classmethod
    def description(cls, context, props):
        names = {"play_pause": "Play / Pause", "next": "Next", "prev": "Previous", "stop": "Stop"}
        with _lock:
            s, err = dict(_state), _failed or _state.get("error", "")
        song = " - ".join(x for x in (s.get("title"), s.get("artist")) if x)
        return "YouTube: %s\n%s" % (names.get(props.action, ""),
                                     err or song or "Nothing playing in the browser")

    def execute(self, context):
        _cmds.put(self.action)
        return {'FINISHED'}


def draw_buttons(layout):
    with _lock:
        playing = bool(_state.get("playing"))
    r = layout.row(align=True)
    op = THUNDERTIEL_OT_yt.bl_idname
    r.operator(op, text="", icon='PREV_KEYFRAME').action = "prev"
    r.operator(op, text="", icon='PAUSE' if playing else 'PLAY').action = "play_pause"
    r.operator(op, text="", icon='NEXT_KEYFRAME').action = "next"
    r.operator(op, text="", icon=_STOP_ICON).action = "stop"


# The buttons go in the middle of the 3D Viewport header, right after the transform
# settings (orientation / pivot / snap / proportional), which Blender draws between
# two spacers. Modes without those settings there (sculpt, paint) show no buttons.
# If a Blender version has no draw_xform_template, they go at the right end instead.
_orig_xform = None

def _xform_with_buttons(layout, context):
    _orig_xform(layout, context)
    if context.region and context.region.type == 'HEADER':
        layout.separator(factor=2)
        draw_buttons(layout)

def _header_fallback(self, context):
    if _orig_xform is None:
        draw_buttons(self.layout)


def _icon_or(name, fallback):
    try:
        ok = name in bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items.keys()
    except Exception:
        ok = False
    return name if ok else fallback

_STOP_ICON = 'X'


def _tick():
    """Redraw the 3D Viewport headers when the song or play state changes."""
    global _changed
    with _lock:
        dirty, _changed = _changed, False
    if dirty:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == 'VIEW_3D':
                    for reg in a.regions:
                        if reg.type == 'HEADER':
                            reg.tag_redraw()
    return 0.5


classes = [THUNDERTIEL_OT_yt]


def register():
    global _STOP_ICON, _thread, _orig_xform
    _STOP_ICON = _icon_or('SNAP_FACE', 'X')   # a filled square, if this Blender has it
    for c in classes:
        bpy.utils.register_class(c)
    H = bpy.types.VIEW3D_HT_header
    if callable(getattr(H, "draw_xform_template", None)):
        _orig_xform = H.draw_xform_template
        H.draw_xform_template = staticmethod(_xform_with_buttons)
    else:
        H.append(_header_fallback)
    if SUPPORTED:
        _stop.clear()
        _thread = threading.Thread(target=_worker, daemon=True)
        _thread.start()
        bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)


def unregister():
    global _orig_xform
    H = bpy.types.VIEW3D_HT_header
    if _orig_xform is not None:
        H.draw_xform_template = staticmethod(_orig_xform)
        _orig_xform = None
    else:
        H.remove(_header_fallback)
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _stop.set()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

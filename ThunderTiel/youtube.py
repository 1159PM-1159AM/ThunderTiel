# YouTube remote for the 3D Viewport sidebar (N panel, "YouTube" tab).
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
    bl_label = "YouTube Control"
    bl_description = "Control the YouTube tab playing in the browser"
    action: bpy.props.EnumProperty(items=[(k, k, "") for k in ACTIONS])

    @classmethod
    def poll(cls, context):
        return SUPPORTED

    def execute(self, context):
        _cmds.put(self.action)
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
        with _lock:
            s, err = dict(_state), _failed or _state.get("error", "")
        if err:
            L.label(text=err, icon='ERROR')
        elif s.get("title"):
            col = L.column(align=True)
            col.label(text=s["title"], icon='PLAY_SOUND')
            if s.get("artist"):
                col.label(text=s["artist"])
        else:
            L.label(text="Play YouTube in your browser", icon='INFO')
        r = L.row(align=True)
        r.scale_y = 1.4
        op = THUNDERTIEL_OT_yt.bl_idname
        r.operator(op, text="", icon='PREV_KEYFRAME').action = "prev"
        r.operator(op, text="", icon='PAUSE' if s.get("playing") else 'PLAY').action = "play_pause"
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
    """Redraw the sidebar when the song or play state changes."""
    global _changed
    with _lock:
        dirty, _changed = _changed, False
    if dirty:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == 'VIEW_3D':
                    for reg in a.regions:
                        if reg.type == 'UI':
                            reg.tag_redraw()
    return 0.5


classes = [THUNDERTIEL_OT_yt, THUNDERTIEL_PT_youtube]


def register():
    global _STOP_ICON, _thread
    _STOP_ICON = _icon_or('SNAP_FACE', 'X')   # a filled square, if this Blender has it
    for c in classes:
        bpy.utils.register_class(c)
    if SUPPORTED:
        _stop.clear()
        _thread = threading.Thread(target=_worker, daemon=True)
        _thread.start()
        bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _stop.set()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

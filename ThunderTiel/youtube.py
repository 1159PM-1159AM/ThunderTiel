# YouTube remote in the 3D Viewport header: a seekable timeline bar with the song name
# scrolling inside it, and prev / back 10 s / play-pause / forward 10 s / next buttons.
#
# Nothing to install. A hidden Windows PowerShell process talks to the Windows media
# session (SMTC, GlobalSystemMediaTransportControlsSessionManager) and controls the
# browser's session directly (Chrome, Edge, Firefox...). No keys are pressed, so
# Blender and other apps never see the commands.

import bpy, blf, sys, json, base64, threading, queue, subprocess, time, unicodedata

SUPPORTED = sys.platform == "win32"
ACTIONS = ("play_pause", "next", "prev")

_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$inv = [Globalization.CultureInfo]::InvariantCulture
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$resultType) {
  $task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$MgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$PropsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
$mgr = Await ($MgrType::RequestAsync()) $MgrType
function Pick {
  $all = @($mgr.GetSessions() | Where-Object { $_.SourceAppUserModelId -match 'chrome|msedge|firefox|brave|opera|vivaldi' })
  $on = @($all | Where-Object { $_.GetPlaybackInfo().PlaybackStatus -eq 'Playing' })
  if ($on.Count) { $on[0] } elseif ($all.Count) { $all[0] } else { $null } }
$KeysReady = $false
function PressKey([string]$title, [string]$key) {
  # Post the key to the browser window whose title holds the clip title, i.e. the
  # window where the YouTube tab is the active tab. Posted, so Blender never sees it.
  if (-not $title) { return $false }
  if (-not $script:KeysReady) {
    Add-Type -TypeDefinition @'
using System; using System.Text; using System.Runtime.InteropServices;
public static class TTKeys {
  delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr p);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static bool Press(string title, char key) {
    IntPtr found = IntPtr.Zero;
    string want = title.Length > 40 ? title.Substring(0, 40) : title;
    EnumWindows((h, p) => {
      if (!IsWindowVisible(h)) return true;
      var c = new StringBuilder(256); GetClassName(h, c, 256);
      string cls = c.ToString();
      if (cls != "Chrome_WidgetWin_1" && cls != "MozillaWindowClass") return true;
      var t = new StringBuilder(1024); GetWindowText(h, t, 1024);
      if (t.ToString().IndexOf(want, StringComparison.OrdinalIgnoreCase) < 0) return true;
      found = h; return false; }, IntPtr.Zero);
    if (found == IntPtr.Zero) return false;
    int vk = char.ToUpper(key), scan = key == 'j' ? 0x24 : 0x26;
    PostMessage(found, 0x0100, (IntPtr)vk, (IntPtr)(1 | (scan << 16)));                       // WM_KEYDOWN
    PostMessage(found, 0x0102, (IntPtr)key, (IntPtr)(1 | (scan << 16)));                      // WM_CHAR
    PostMessage(found, 0x0101, (IntPtr)vk, (IntPtr)unchecked((int)(1 | (scan << 16) | 0xC0000000))); // WM_KEYUP
    return true; } }
'@
    $script:KeysReady = $true }
  [TTKeys]::Press($title, [char]$key) }
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $out = @{}
  try {
    $s = Pick
    if ($s) {
      if ($line -like 'jump *') {
        # jump <delta> <target>: seek to target when the clip has a timeline; live streams
        # have none (or refuse the seek), so press J / L in the browser tab instead.
        $a = $line.Split(' '); $delta = [double]::Parse($a[1], $inv); $target = [double]::Parse($a[2], $inv)
        $ok = $false
        if ($target -ge 0 -and $s.GetPlaybackInfo().Controls.IsPlaybackPositionEnabled) {
          $ok = Await ($s.TryChangePlaybackPositionAsync([long]($target * 10000000))) ([bool]) }
        if (-not $ok) {
          $props = Await ($s.TryGetMediaPropertiesAsync()) $PropsType
          if (-not (PressKey $props.Title ($(if ($delta -lt 0) { 'j' } else { 'l' })))) {
            throw 'Live: put the YouTube tab in front in its browser window' }
        }
      } elseif ($line -like 'seek *') {
        $sec = [double]::Parse($line.Substring(5), $inv)
        Await ($s.TryChangePlaybackPositionAsync([long]($sec * 10000000))) ([bool]) | Out-Null
      } else {
        switch ($line) {
          'play_pause' { Await ($s.TryTogglePlayPauseAsync()) ([bool]) | Out-Null }
          'next'       { Await ($s.TrySkipNextAsync()) ([bool]) | Out-Null }
          'prev'       { Await ($s.TrySkipPreviousAsync()) ([bool]) | Out-Null }
        }
      }
      if ($line -ne 'poll') { Start-Sleep -Milliseconds 300 }
      $props = Await ($s.TryGetMediaPropertiesAsync()) $PropsType
      $playing = $s.GetPlaybackInfo().PlaybackStatus -eq 'Playing'
      $tl = $s.GetTimelineProperties()
      $pos = $tl.Position.TotalSeconds
      if ($playing -and $tl.LastUpdatedTime.Year -gt 2000) { $pos += ([DateTimeOffset]::Now - $tl.LastUpdatedTime).TotalSeconds }
      $out = @{ title = $props.Title; artist = $props.Artist; playing = $playing;
                pos = [Math]::Round($pos, 2); end = [Math]::Round($tl.EndTime.TotalSeconds, 2) }
    }
  } catch { $out = @{ error = $_.Exception.Message } }
  [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress)); [Console]::Out.Flush()
}
"""

_cmds = queue.Queue()
_state = {}          # last report: title, artist, playing, pos, end / error
_got = 0.0           # time.time() of the last report, to move the bar between reports
_failed = ""         # why the helper could not start
_lock = threading.Lock()
_changed = False
_stop = threading.Event()
_thread = None
_drag = (0.0, -1.0)  # (time of the last drag, seconds) so the bar follows the mouse


def _next_cmd():
    """Wait up to 1 s for a command; of several queued seeks only the last is sent."""
    try:
        cmd = _cmds.get(timeout=1.0)
    except queue.Empty:
        return "poll"
    while cmd.startswith("seek "):
        try:
            nxt = _cmds.get_nowait()
        except queue.Empty:
            break
        if not nxt.startswith("seek "):
            _cmds.put(nxt)   # order vs. a button press hardly matters here
            break
        cmd = nxt
    return cmd


def _worker():
    global _failed, _changed, _got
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
            cmd = _next_cmd()
            proc.stdin.write(cmd + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("media helper stopped")
            data = json.loads(line)
            fails = 0
            with _lock:
                _state.clear(); _state.update(data); _got = time.time()
                _failed, _changed = "", True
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


def _position():
    """(seconds now, length) with the bar moving smoothly between reports."""
    with _lock:
        s, got = dict(_state), _got
    end = float(s.get("end") or 0)
    t, v = _drag
    if time.time() - t < 1.5:
        return v, end
    pos = float(s.get("pos") or 0)
    if s.get("playing"):
        pos += time.time() - got
    return (min(pos, end) if end else pos), end


def _fmt(sec, hours=False):
    """m:ss, or h:mm:ss for clips of an hour or more."""
    sec = max(0, int(sec))
    if hours or sec >= 3600:
        return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60)
    return "%d:%02d" % (sec // 60, sec % 60)


def _get_pct(self):
    pos, end = _position()
    return 100.0 * pos / end if end else 0.0

def _set_pct(self, value):
    global _drag
    _, end = _position()
    if end:
        sec = end * max(0.0, min(100.0, value)) / 100.0
        _drag = (time.time(), sec)
        _cmds.put("seek %.2f" % sec)


class _YTOp:
    """One operator per button, without properties. They live in the "wm." category
    because Blender's right-click > Assign Shortcut only offers itself for operator
    categories it can map to a keymap; "wm." maps to the Window keymap, so the
    shortcut works everywhere."""
    action = ""

    @classmethod
    def poll(cls, context):
        return SUPPORTED

    def execute(self, context):
        _cmds.put(self.action)
        return {'FINISHED'}


class WM_OT_thundertiel_yt_play_pause(_YTOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_play_pause"
    bl_label = "YouTube Play / Pause"
    bl_description = "Play or pause the YouTube tab playing in the browser"
    action = "play_pause"


JUMP_SEC = 10.0

class _YTJumpOp:
    """Jump back or forward JUMP_SEC seconds, using the same media-session seek as the
    timeline bar. Several quick presses add up, because the position counts from the
    last jump until the browser reports the new one. Live streams have no timeline in
    the media session, so there the helper posts YouTube's J / L key straight to the
    browser window (not a global key press, so Blender does not get it)."""
    step = 0.0

    @classmethod
    def poll(cls, context):
        return SUPPORTED

    def execute(self, context):
        global _drag
        pos, end = _position()
        sec = -1.0           # no timeline (live stream): the helper presses J / L instead
        if end:
            sec = max(0.0, min(end - 0.5, pos + self.step))
            _drag = (time.time(), sec)
        _cmds.put("jump %.2f %.2f" % (self.step, sec))
        return {'FINISHED'}


class WM_OT_thundertiel_yt_back10(_YTJumpOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_back10"
    bl_label = "YouTube Back 10 Seconds"
    bl_description = "Jump back 10 seconds in the song or clip playing in the browser"
    step = -JUMP_SEC


class WM_OT_thundertiel_yt_fwd10(_YTJumpOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_fwd10"
    bl_label = "YouTube Forward 10 Seconds"
    bl_description = "Jump forward 10 seconds in the song or clip playing in the browser"
    step = JUMP_SEC


class WM_OT_thundertiel_yt_prev(_YTOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_prev"
    bl_label = "YouTube Previous"
    bl_description = "Go to the previous song or clip in the browser"
    action = "prev"


class WM_OT_thundertiel_yt_next(_YTOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_next"
    bl_label = "YouTube Next"
    bl_description = "Go to the next song or clip in the browser"
    action = "next"


BAR_UNITS = 7.5      # width of the timeline bar in UI units
MARQUEE_SPEED = 4    # characters per second

def _clusters(text):
    """Split into characters with their combining marks (Thai vowels/tones) attached."""
    out = []
    for ch in text:
        if out and (unicodedata.combining(ch) or unicodedata.category(ch) == "Mn"):
            out[-1] += ch
        else:
            out.append(ch)
    return out

def _ui_scale():
    try:
        return bpy.context.preferences.system.ui_scale
    except Exception:
        return 1.0

def _text_px(text):
    blf.size(0, 11 * _ui_scale())
    return blf.dimensions(0, text)[0]

def _marquee(text, width_px):
    """The part of the name that fits width_px, sliding along in a loop when the name
    is too long."""
    cl = _clusters(text)
    if _text_px(text) <= width_px:
        window = text
    else:
        loop = cl + list("   \u2022   ")
        i = int(time.time() * MARQUEE_SPEED) % len(loop)
        window = ""
        for c in (loop + loop)[i:]:
            if _text_px(window + c) > width_px:
                break
            window += c
    return window

def _too_long(text):
    return bool(text) and _text_px(text) > _name_px()

def _name_px():
    """Room for the name: bar width minus the % value and the margins (on the safe side)."""
    k = _ui_scale()
    return max(0.0, BAR_UNITS * 20 * k - _text_px("100%") - 34 * k)

def _song_name():
    with _lock:
        s = dict(_state)
    return s.get("title") or ""


def draw_controls(layout):
    with _lock:
        s, err = dict(_state), _failed or _state.get("error", "")
    pos, end = _position()

    # timeline bar (drag to seek) with the scrolling clip name inside
    bar = layout.row(align=True)
    bar.ui_units_x = BAR_UNITS
    bar.enabled = SUPPORTED and end > 0
    name = _marquee(_song_name() or "Nothing playing", _name_px())
    bar.prop(bpy.context.window_manager, "thundertiel_yt_pos", slider=True, text=name)

    # the time sits right after the bar's %, in a box of fixed width so it never moves
    tm = layout.row()
    long_clip = end >= 3600
    tm.ui_units_x = 3.9 if long_clip else 2.7
    tm.label(text="%s/%s" % (_fmt(pos, long_clip), _fmt(end, long_clip)) if end else "")

    r = layout.row(align=True)
    r.operator(WM_OT_thundertiel_yt_prev.bl_idname, text="", icon='REW')
    r.operator(WM_OT_thundertiel_yt_back10.bl_idname, text="", icon='LOOP_BACK')
    r.operator(WM_OT_thundertiel_yt_play_pause.bl_idname, text="", icon='PAUSE' if s.get("playing") else 'PLAY')
    r.operator(WM_OT_thundertiel_yt_fwd10.bl_idname, text="", icon='LOOP_FORWARDS')
    r.operator(WM_OT_thundertiel_yt_next.bl_idname, text="", icon='FF')

    if err:
        layout.separator(factor=1.5)
        e = layout.row()
        e.ui_units_x = 9
        e.alert = True
        e.label(text=err)


# The controls go in the middle of the 3D Viewport header, right after the transform
# settings (orientation / pivot / snap / proportional), which Blender draws between
# two spacers. Modes without those settings there (sculpt, paint) show no controls.
# If a Blender version has no draw_xform_template, they go at the right end instead.
_orig_xform = None

def _xform_with_controls(layout, context):
    _orig_xform(layout, context)
    if context.region and context.region.type == 'HEADER':
        layout.separator(factor=2)
        draw_controls(layout)

def _header_fallback(self, context):
    if _orig_xform is None:
        draw_controls(self.layout)


def _tick():
    """Redraw the 3D Viewport headers on news, while playing, and while the name scrolls."""
    global _changed
    with _lock:
        dirty = _changed or bool(_state.get("playing"))
        _changed = False
    scrolling = _too_long(_song_name())
    dirty = dirty or scrolling
    if dirty:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == 'VIEW_3D':
                    for reg in a.regions:
                        if reg.type == 'HEADER':
                            reg.tag_redraw()
    return 1.0 / MARQUEE_SPEED if scrolling else 0.5


classes = [WM_OT_thundertiel_yt_prev, WM_OT_thundertiel_yt_back10, WM_OT_thundertiel_yt_play_pause,
           WM_OT_thundertiel_yt_fwd10, WM_OT_thundertiel_yt_next]


def register():
    global _thread, _orig_xform
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.thundertiel_yt_pos = bpy.props.FloatProperty(
        name="Position", description="Song position: drag to jump to another time",
        subtype='PERCENTAGE', min=0.0, max=100.0, precision=0, get=_get_pct, set=_set_pct)
    H = bpy.types.VIEW3D_HT_header
    if callable(getattr(H, "draw_xform_template", None)):
        _orig_xform = H.draw_xform_template
        H.draw_xform_template = staticmethod(_xform_with_controls)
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
    del bpy.types.WindowManager.thundertiel_yt_pos
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

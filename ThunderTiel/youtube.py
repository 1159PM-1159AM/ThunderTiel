# YouTube remote in the 3D Viewport header: a seekable timeline bar with the song name
# scrolling inside it, and prev / play-pause / next buttons.
#
# Nothing to install. A hidden Windows PowerShell process talks to the Windows media
# session (SMTC, GlobalSystemMediaTransportControlsSessionManager) and controls the
# browser's session directly (Chrome, Edge, Firefox...). No keys are pressed, so
# Blender and other apps never see the commands.

import bpy, blf, os, sys, json, tempfile, threading, queue, subprocess, time, unicodedata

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
# Fallback for next / prev when the page offers none to Windows (a single YouTube video
# or Shorts): bring the browser window that shows the clip to the front, press YouTube's
# own key (Shift+N = next video, the top "Up next" one; on Shorts Down / Up arrow), then
# give the focus back to Blender. Shorts are told apart by the address bar (read only).
Add-Type -ReferencedAssemblies UIAutomationClient, UIAutomationTypes -TypeDefinition @'
using System; using System.Text; using System.Threading; using System.Runtime.InteropServices;
using System.Windows.Automation;
public static class TTWin {
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint f);
  [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  // A full-screen browser that had the focus for a moment can leave the taskbar
  // hidden behind it. Put every taskbar (main and other monitors) back on top.
  static bool touched;   // the browser was pressed / focused during this skip
  static IntPtr Tray() {
    IntPtr t = IntPtr.Zero;
    EnumWindows((h, l) => {
      var sb = new StringBuilder(64); GetClassName(h, sb, 64);
      if (sb.ToString() == "Shell_TrayWnd") { t = h; return false; }
      return true; }, IntPtr.Zero);
    return t;
  }
  static void RaiseTaskbars() {
    EnumWindows((h, l) => {
      var sb = new StringBuilder(64); GetClassName(h, sb, 64); string c = sb.ToString();
      if (c == "Shell_TrayWnd" || c == "Shell_SecondaryTrayWnd")
        SetWindowPos(h, new IntPtr(-1), 0, 0, 0, 0, 0x2 | 0x1 | 0x10);   // TOPMOST, no move/size/activate
      return true; }, IntPtr.Zero);
  }
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr p);
  [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool on);
  [DllImport("user32.dll")] static extern short GetAsyncKeyState(int k);
  [DllImport("user32.dll")] static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);
  static void Focus(IntPtr h) {
    uint me = GetCurrentThreadId(), fg = GetWindowThreadProcessId(GetForegroundWindow(), IntPtr.Zero);
    bool att = fg != me && AttachThreadInput(me, fg, true);
    BringWindowToTop(h); SetForegroundWindow(h);
    if (att) AttachThreadInput(me, fg, false);
  }
  static bool Held() {  // Ctrl, Alt, Win: Ctrl+Shift+N would open an incognito window
    foreach (int k in new int[] {0x11, 0x12, 0x5B, 0x5C}) if ((GetAsyncKeyState(k) & 0x8000) != 0) return true;
    return false;
  }
  static bool IsShorts(IntPtr win) {
    try {
      var edit = AutomationElement.FromHandle(win).FindFirst(TreeScope.Descendants,
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit));
      object p;
      if (edit != null && edit.TryGetCurrentPattern(ValuePattern.Pattern, out p))
        return ((ValuePattern)p).Current.Value.Contains("/shorts/");
    } catch {}
    return false;
  }
  // Press the Shorts page's own up / down button (Down / Up arrow would go to whatever
  // has the keyboard focus in the page, such as the left side bar).
  static bool PressShortsButton(IntPtr win, bool forward) {
    string[] names = forward ? new[] {"Next video", "\u0e27\u0e34\u0e14\u0e35\u0e42\u0e2d\u0e16\u0e31\u0e14\u0e44\u0e1b"}
                             : new[] {"Previous video", "\u0e27\u0e34\u0e14\u0e35\u0e42\u0e2d\u0e01\u0e48\u0e2d\u0e19\u0e2b\u0e19\u0e49\u0e32"};
    try {
      var root = AutomationElement.FromHandle(win);
      foreach (var n in names) {
        var b = root.FindFirst(TreeScope.Descendants, new AndCondition(
          new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button),
          new PropertyCondition(AutomationElement.NameProperty, n)));
        object p;
        if (b != null && b.TryGetCurrentPattern(InvokePattern.Pattern, out p)) { ((InvokePattern)p).Invoke(); return true; }
      }
    } catch {}
    return false;
  }
  static bool Invoke(AutomationElement b) {
    object p;
    if (b == null || !b.TryGetCurrentPattern(InvokePattern.Pattern, out p)) return false;
    ((InvokePattern)p).Invoke();
    return true;
  }
  // Press the page's own button through accessibility, without bringing the browser
  // to the front. Shorts: the up / down buttons, found by their page id
  // (navigation-button-up / -down), so the YouTube language doesn't matter.
  // Normal video: the player's Next button, whose name ends in "(SHIFT+n)" in every
  // language. Returns false when there is no such button.
  static bool InvokeQuiet(IntPtr win, bool forward) {
    try {
      var root = AutomationElement.FromHandle(win);
      var nav = root.FindFirst(TreeScope.Descendants, new PropertyCondition(
        AutomationElement.AutomationIdProperty, forward ? "navigation-button-down" : "navigation-button-up"));
      if (nav != null) {
        var btn = nav.FindFirst(TreeScope.Subtree, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button));
        if (Invoke(btn)) return true;
      }
      if (!forward) return false;
      var all = root.FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Button));
      foreach (AutomationElement b in all) {
        string n = b.Current.Name ?? "";
        if (n.IndexOf("SHIFT+N", StringComparison.OrdinalIgnoreCase) >= 0) return Invoke(b);
      }
    } catch {}
    return false;
  }
  static void Key(byte vk, bool ext) {
    uint f = ext ? 1u : 0u;
    keybd_event(vk, 0, f, UIntPtr.Zero); keybd_event(vk, 0, f | 2u, UIntPtr.Zero);
  }
  // Returns "" when done, "restart" for prev on a normal video, or a message to show.
  // While the browser has to take the keyboard, Blender is kept "always on top" so the
  // browser never shows over it; the focus comes back to Blender right after.
  public static string Skip(string title, bool forward) {
    IntPtr top = GetForegroundWindow();
    bool wasTop = top == IntPtr.Zero || (GetWindowLong(top, -20) & 0x8) != 0;   // WS_EX_TOPMOST
    const uint NOMOVE = 0x2, NOSIZE = 0x1, NOACTIVATE = 0x10;
    if (!wasTop) SetWindowPos(top, new IntPtr(-1), 0, 0, 0, 0, NOMOVE | NOSIZE | NOACTIVATE);   // HWND_TOPMOST
    touched = false;
    try { return SkipInner(title, forward); }
    finally {
      if (!wasTop) {
        Thread.Sleep(50);
        SetWindowPos(top, new IntPtr(-2), 0, 0, 0, 0, NOMOVE | NOSIZE | NOACTIVATE);   // HWND_NOTOPMOST
      }
      // Windows hides the taskbar while a full-screen window has the focus, and decides
      // that a moment later, so: make sure Blender really has the focus back, then put
      // the taskbar on top a few times over the next second.
      for (int i = 0; i < 6; i++) {
        if (top != IntPtr.Zero && GetForegroundWindow() != top) Focus(top);
        RaiseTaskbars();
        Thread.Sleep(i < 3 ? 60 : 250);
      }
      // If the taskbar still thinks a full-screen window is in front, giving it the
      // focus for a moment (like clicking it) makes it show itself again.
      if (touched && top != IntPtr.Zero && GetForegroundWindow() == top) {
        IntPtr tray = Tray();
        if (tray != IntPtr.Zero) { Focus(tray); Thread.Sleep(30); Focus(top); RaiseTaskbars(); }
      }
    }
  }
  static string SkipInner(string title, bool forward) {
    // The browser window whose title holds the clip name; if the tab title differs
    // from the media name (Shorts, odd characters), any window showing YouTube.
    IntPtr win = IntPtr.Zero, any = IntPtr.Zero;
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(512); GetWindowText(h, sb, 512); string t = sb.ToString();
      if (!t.Contains("YouTube")) return true;
      if (t.Contains(title)) { win = h; return false; }
      if (any == IntPtr.Zero) any = h;
      return true; }, IntPtr.Zero);
    if (win == IntPtr.Zero) win = any;
    if (win == IntPtr.Zero) return forward ? "Open the YouTube tab in the browser to skip" : "restart";
    // First try without switching windows. If the browser takes the focus anyway,
    // hand it straight back to Blender.
    IntPtr fg = GetForegroundWindow();
    touched = true;
    if (InvokeQuiet(win, forward)) {
      for (int i = 0; i < 6; i++) {
        Thread.Sleep(25);
        if (GetForegroundWindow() != fg && fg != IntPtr.Zero) { Focus(fg); break; }
      }
      return "";
    }
    bool shorts = IsShorts(win);
    if (!forward && !shorts) return "restart";
    for (int i = 0; i < 40 && Held(); i++) Thread.Sleep(25);
    if (Held()) return "";
    IntPtr back = GetForegroundWindow();
    bool mini = IsIconic(win);
    if (mini) ShowWindow(win, 9);   // SW_RESTORE
    Focus(win);
    Thread.Sleep(150);
    if (GetForegroundWindow() == win) {
      if (shorts) { if (!PressShortsButton(win, forward)) Key(forward ? (byte)0x28 : (byte)0x26, true); }  // else Down / Up arrow
      else { keybd_event(0x10, 0, 0, UIntPtr.Zero); Key(0x4E, false); keybd_event(0x10, 0, 2, UIntPtr.Zero); }  // Shift+N
      Thread.Sleep(150);
    }
    if (mini) ShowWindow(win, 6);   // SW_MINIMIZE
    if (back != IntPtr.Zero) Focus(back);
    return "";
  }
}
'@
function Pick {
  $all = @($mgr.GetSessions() | Where-Object { $_.SourceAppUserModelId -match 'chrome|msedge|firefox|brave|opera|vivaldi' })
  $on = @($all | Where-Object { $_.GetPlaybackInfo().PlaybackStatus -eq 'Playing' })
  if ($on.Count) { $on[0] } elseif ($all.Count) { $all[0] } else { $null } }
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $out = @{}; $skipErr = ''
  try {
    $s = Pick
    if ($s) {
      if ($line -like 'seek *') {
        $sec = [double]::Parse($line.Substring(5), $inv)
        Await ($s.TryChangePlaybackPositionAsync([long]($sec * 10000000))) ([bool]) | Out-Null
      } else {
        switch ($line) {
          'play_pause' { Await ($s.TryTogglePlayPauseAsync()) ([bool]) | Out-Null }
          'next'       { # Chrome may say "done" yet do nothing (single video), so check the
                         # title really changed before giving up on Windows' own skip.
                         $t = (Await ($s.TryGetMediaPropertiesAsync()) $PropsType).Title
                         $ok = $false
                         if ($s.GetPlaybackInfo().Controls.IsNextEnabled -and (Await ($s.TrySkipNextAsync()) ([bool]))) {
                           for ($i = 0; $i -lt 8 -and -not $ok; $i++) {
                             Start-Sleep -Milliseconds 250
                             $ok = (Await ($s.TryGetMediaPropertiesAsync()) $PropsType).Title -ne $t } }
                         if (-not $ok -and $t) { $skipErr = [TTWin]::Skip($t, $true) } }
          'prev'       { if ($s.GetPlaybackInfo().Controls.IsPreviousEnabled) {
                           Await ($s.TrySkipPreviousAsync()) ([bool]) | Out-Null
                         } else {  # Shorts: Up arrow; single video: start it over
                           $t = (Await ($s.TryGetMediaPropertiesAsync()) $PropsType).Title
                           $r = if ($t) { [TTWin]::Skip($t, $false) } else { 'restart' }
                           if ($r -eq 'restart') { Await ($s.TryChangePlaybackPositionAsync([long]0)) ([bool]) | Out-Null } } }
        }
      }
      if ($line -ne 'poll') { Start-Sleep -Milliseconds 300 }
      $props = Await ($s.TryGetMediaPropertiesAsync()) $PropsType
      $info = $s.GetPlaybackInfo()
      $playing = $info.PlaybackStatus -eq 'Playing'
      $tl = $s.GetTimelineProperties()
      $pos = $tl.Position.TotalSeconds
      if ($playing -and $tl.LastUpdatedTime.Year -gt 2000) { $pos += ([DateTimeOffset]::Now - $tl.LastUpdatedTime).TotalSeconds }
      $out = @{ title = $props.Title; artist = $props.Artist; playing = $playing;
                pos = [Math]::Round($pos, 2); end = [Math]::Round($tl.EndTime.TotalSeconds, 2);
                can_next = [bool]$info.Controls.IsNextEnabled; can_prev = [bool]$info.Controls.IsPreviousEnabled }
      if ($skipErr) { $out.error = $skipErr }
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
_enabled = True      # Preferences > Show Media Controls (set on the main thread)
_drag = (0.0, -1.0)  # (time of the last drag, seconds) so the bar follows the mouse
_loading = None      # (time of a next/prev press, title then) until the new song shows
LOADING_TIMEOUT = 15.0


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
    # The script is too long for -EncodedCommand (Windows' 32,767-character command
    # line limit), so it runs from a file in the temp folder.
    script = os.path.join(tempfile.gettempdir(), "thundertiel_media.ps1")
    while not _stop.is_set():
        if not _enabled:                 # controls hidden: no helper, no polling
            if proc:
                try: proc.kill()
                except Exception: pass
                proc = None
            _stop.wait(1.0)
            continue
        try:
            if proc is None or proc.poll() is not None:
                with open(script, "w", encoding="utf-8-sig") as f:
                    f.write(_PS)
                proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                     "-File", script],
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
    if _loading is not None:     # "Loading..." shows an empty bar
        return 0.0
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
        global _loading
        with _lock:
            # all buttons (and their shortcuts) do nothing while "Loading..." shows, so
            # quick repeated clicks don't flip the browser's focus over and over
            if _loading is not None and time.time() - _loading[0] < LOADING_TIMEOUT:
                return {'CANCELLED'}
        if self.action in ("next", "prev"):
            with _lock:
                _loading = (time.time(), _state.get("title") or "")
        _cmds.put(self.action)
        return {'FINISHED'}


def _is_loading():
    """True from a next/prev press until the browser reports the new song: a different
    title, or the same title starting over (prev restarts the song). Gives up after 15 s."""
    global _loading
    with _lock:
        if _loading is None:
            return False
        pressed, old = _loading
        s, got = dict(_state), _got
        now = time.time()
        done = now - pressed > LOADING_TIMEOUT
        if not done and got > pressed + 0.5 and s.get("title"):
            done = s["title"] != old or (now - pressed > 1.5 and float(s.get("pos") or 0) < 3)
        if done:
            _loading = None
        return not done


class WM_OT_thundertiel_yt_play_pause(_YTOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_play_pause"
    bl_label = "Media Play / Pause"
    bl_description = "Play or pause the song or clip playing in the browser"
    action = "play_pause"


class WM_OT_thundertiel_yt_prev(_YTOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_prev"
    bl_label = "Media Previous"
    bl_description = "Go to the previous song or clip in the browser"
    action = "prev"


class WM_OT_thundertiel_yt_next(_YTOp, bpy.types.Operator):
    bl_idname = "wm.thundertiel_yt_next"
    bl_label = "Media Next"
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
    loading = _is_loading()
    if loading:
        pos, end = 0.0, 0.0

    # timeline bar (drag to seek) with the scrolling clip name inside
    bar = layout.row(align=True)
    bar.ui_units_x = BAR_UNITS
    bar.enabled = SUPPORTED and end > 0
    name = "Loading..." if loading else _marquee(_song_name() or "Nothing playing", _name_px())
    bar.prop(bpy.context.window_manager, "thundertiel_yt_pos", slider=True, text=name)

    # the time sits right after the bar's %, in a box of fixed width so it never moves
    tm = layout.row()
    long_clip = end >= 3600
    tm.ui_units_x = 3.9 if long_clip else 2.7
    tm.label(text="%s/%s" % (_fmt(pos, long_clip), _fmt(end, long_clip)) if end else "")

    r = layout.row(align=True)
    r.enabled = not loading     # greyed out until the new song shows
    r.operator(WM_OT_thundertiel_yt_prev.bl_idname, text="", icon='REW')
    r.operator(WM_OT_thundertiel_yt_play_pause.bl_idname, text="", icon='PAUSE' if s.get("playing") else 'PLAY')
    r.operator(WM_OT_thundertiel_yt_next.bl_idname, text="", icon='FF')

    if err:
        layout.separator(factor=1.5)
        e = layout.row()
        e.ui_units_x = 9
        e.alert = True
        e.label(text=err)


# The controls sit at the right of the 3D Viewport header, right before the
# right-side buttons (visibility / gizmos / overlays / shading). Blender's header
# draw goes: ... transform settings, spacer, right-side buttons. Python can't hook
# that spacer directly, so the header draw gets a stand-in layout that draws the
# controls just after the first spacer that follows the transform settings.
# Modes without those settings there (sculpt, paint) show no controls, as before.
# If a Blender version has no draw_xform_template, they go at the right end instead.
#
# Another add-on can take the header draw over after us (put its own copy of Blender's
# draw on the class, wrap it in a way that skips ours, or re-register the header).
# Then the transform settings get the plain layout and the controls vanished. Now:
# that draw shows the controls right after the transform settings instead, and the
# timer hooks the header again (a few times at most), so they go back to the right.
_orig_xform = None
_base_xform = None   # Blender's own draw_xform_template, from the first hook
_in_xform = False
_hooks = []          # [(owner, wrapper, orig)]: where each draw wrapper was put (see _hook_draw)
_hooked_cls = None   # the VIEW3D_HT_header class that got the hooks
_unhooked = False    # a header draw just went past our wrapper (set while drawing)
_rehooks = 0
MAX_REHOOKS = 3
_active = False      # wrappers left behind after unregister just call through
_pin_button = None   # draws ThunderTiel's Pin button right before the controls (set by register)


def _draw_spot(layout, context):
    """Everything ThunderTiel puts at this spot: Pin button, then the media controls."""
    drew = bool(_pin_button is not None and _pin_button(layout, context))
    if _enabled:
        draw_controls(layout)
        drew = True
    return drew

def set_enabled(on):
    global _enabled
    _enabled = bool(on)
    wm = getattr(bpy.context, "window_manager", None)
    for w in (wm.windows if wm else ()):
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()


class _LayoutProxy:
    """The header's layout, but the next separator_spacer() after arm() draws the controls."""
    __slots__ = ("_l", "_armed")

    def __init__(self, layout):
        object.__setattr__(self, "_l", layout)
        object.__setattr__(self, "_armed", False)

    def __getattr__(self, name):
        return getattr(self._l, name)

    def __setattr__(self, name, value):
        setattr(self._l, name, value)

    def arm(self):
        object.__setattr__(self, "_armed", True)

    def separator_spacer(self):
        self._l.separator_spacer()
        if self._armed:
            object.__setattr__(self, "_armed", False)
            if _draw_spot(self._l, bpy.context):
                self._l.separator(factor=2)


class _HeaderProxy:
    """The header itself, handing out the stand-in layout."""
    __slots__ = ("_h", "layout")

    def __init__(self, header):
        object.__setattr__(self, "_h", header)
        object.__setattr__(self, "layout", _LayoutProxy(header.layout))

    def __getattr__(self, name):
        return getattr(self._h, name)


def _make_draw(orig):
    def _draw_with_controls(self, context):
        if (_active and not isinstance(self, _HeaderProxy)
                and context.region and context.region.type == 'HEADER'):
            orig(_HeaderProxy(self), context)
        else:
            orig(self, context)
    _draw_with_controls._thundertiel = True
    return _draw_with_controls

def _xform_with_controls(layout, context):
    global _unhooked, _in_xform
    if _in_xform:   # another add-on's wrapper around ours called back into us
        _base_xform(layout, context)
        return
    proxy = isinstance(layout, _LayoutProxy)
    _in_xform = True
    try:
        _orig_xform(layout._l if proxy else layout, context)
    finally:
        _in_xform = False
    if proxy:
        layout.arm()
    elif _active:
        # This header draw doesn't go through our wrapper: show the controls here
        # rather than not at all, and let the timer hook the header again.
        _unhooked = True
        layout.separator(factor=2)
        _draw_spot(layout, context)
_xform_with_controls._thundertiel = True

def _header_fallback(self, context):
    if _orig_xform is None:
        _draw_spot(self.layout, context)


def _hook_draw(H):
    """Wrap the header's draw. If other add-ons appended to the header, H.draw is
    Blender's wrapper and the real draw is the first entry of its _draw_funcs list."""
    funcs = getattr(H.draw, "_draw_funcs", None)
    if funcs:
        w = _make_draw(funcs[0])
        _hooks.append((funcs, w, funcs[0]))
        funcs[0] = w
    else:
        w = _make_draw(H.draw)
        _hooks.append((H, w, H.draw))
        H.draw = w

def _hook_header():
    global _orig_xform, _base_xform, _hooked_cls
    H = bpy.types.VIEW3D_HT_header
    _hooked_cls = H
    _orig_xform = H.draw_xform_template
    if _base_xform is None:
        _base_xform = _orig_xform
    H.draw_xform_template = staticmethod(_xform_with_controls)
    _hook_draw(H)

def _check_hooks():
    """Hook the header again if another add-on took its draw over after us."""
    global _unhooked, _rehooks
    if _orig_xform is None or _rehooks >= MAX_REHOOKS:
        return
    H = bpy.types.VIEW3D_HT_header
    if H is not _hooked_cls or not getattr(H.draw_xform_template, "_thundertiel", False):
        why = "header hook was replaced"
    elif _unhooked:
        why = "header draw was taken over"
    else:
        return
    _unhooked = False
    _rehooks += 1
    print("ThunderTiel: 3D Viewport %s by another add-on, hooking the media controls again (%d/%d)"
          % (why, _rehooks, MAX_REHOOKS))
    try:
        if H is not _hooked_cls or not getattr(H.draw_xform_template, "_thundertiel", False):
            _hook_header()
        else:
            _hook_draw(H)
    except Exception as e:
        print("ThunderTiel: could not hook the 3D Viewport header:", e)


def _tick():
    """Redraw the 3D Viewport headers on news, while playing, and while the name scrolls."""
    global _changed
    _check_hooks()
    if not _enabled:
        return 0.5
    with _lock:
        dirty = _changed or bool(_state.get("playing")) or _loading is not None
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


classes = [WM_OT_thundertiel_yt_prev, WM_OT_thundertiel_yt_play_pause, WM_OT_thundertiel_yt_next]


def register(pin_button=None):
    global _thread, _pin_button, _active, _rehooks, _unhooked
    _pin_button = pin_button
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.thundertiel_yt_pos = bpy.props.FloatProperty(
        name="Position", description="Song position: drag to jump to another time",
        subtype='PERCENTAGE', min=0.0, max=100.0, precision=0, get=_get_pct, set=_set_pct)
    _active, _rehooks, _unhooked = True, 0, False
    if callable(getattr(bpy.types.VIEW3D_HT_header, "draw_xform_template", None)):
        _hook_header()
    else:
        bpy.types.VIEW3D_HT_header.append(_header_fallback)
    if SUPPORTED:
        _stop.clear()
        _thread = threading.Thread(target=_worker, daemon=True)
        _thread.start()
        bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)


def _unhook_draw(owner, w, orig):
    if isinstance(owner, list):
        if w in owner:
            owner[owner.index(w)] = orig
            return
    elif owner.draw is w:
        owner.draw = orig
        return
    # another add-on appended after us: owner.draw is now its wrapper around ours
    f = getattr(owner.draw, "_draw_funcs", None) if not isinstance(owner, list) else None
    if f and w in f:
        f[f.index(w)] = orig
    # else: someone wraps ours; it stays but just calls through (_active is False)


def unregister():
    global _orig_xform, _base_xform, _hooked_cls, _pin_button, _active
    _pin_button = None
    _active = False
    if _orig_xform is not None:
        H = _hooked_cls
        if getattr(H.draw_xform_template, "_thundertiel", False):
            H.draw_xform_template = staticmethod(_orig_xform)
        for owner, w, orig in reversed(_hooks):
            _unhook_draw(owner, w, orig)
        _hooks.clear()
        _orig_xform = _base_xform = _hooked_cls = None
    else:
        bpy.types.VIEW3D_HT_header.remove(_header_fallback)
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _stop.set()
    del bpy.types.WindowManager.thundertiel_yt_pos
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

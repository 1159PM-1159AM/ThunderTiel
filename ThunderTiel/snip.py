"""F1 screenshots with Snipaste while ThunderTiel is on.

ThunderTiel hides Blender from screen capture (WDA_EXCLUDEFROMCAPTURE), and
Snipaste grabs the screen the moment F1 is pressed, so its screenshot only
shows what is behind Blender.

A small helper process (PowerShell running C#, compiled on first start; no
install) holds F1 back while ThunderTiel is on:

  1. helper: F1 pressed -> swallow it, tell Blender ("F1"),
  2. Blender: pause the background capture (viewports keep their last frame),
     show its windows to capture again, wait a moment, answer "GO",
  3. helper: press F1 again for Snipaste (an injected key it lets through),
  4. Blender: hide its windows again once Snipaste's snip overlay is up.

The helper runs outside Blender, so its keyboard hook keeps answering Windows
at once even while Blender is busy (a hook inside Blender's Python was timed
out by Windows). If Blender does not answer within 0.7 s, the helper passes F1
on anyway, so F1 is never lost. When ThunderTiel is off, F1 is left alone.

The same helper also watches the control-behind toggle key (hold.py): pressed
while Blender is in front and ThunderTiel is on, it tells Blender "HOLD 1";
pressed again (wherever the focus has gone meanwhile) "HOLD 0". The key, its
repeats and its release are swallowed.
"""

import bpy, os, sys, time, base64, threading, subprocess, collections

WAIT_SHOW = 0.1      # s after showing Blender before Snipaste gets F1
WAIT_AFTER = 0.25    # s after Snipaste's overlay appears before hiding Blender again
TIMEOUT = 4.0        # s: hide Blender again even if no overlay was seen
POLL = 0.03          # s between main-thread checks

_CS = r"""
using System;
using System.Runtime.InteropServices;
using System.Threading;
public static class ThunderTielF1 {
    delegate IntPtr HookProc(int n, IntPtr w, IntPtr l);
    [DllImport("user32.dll", SetLastError = true)] static extern IntPtr SetWindowsHookEx(int id, HookProc fn, IntPtr mod, uint tid);
    [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h, int n, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern int GetMessage(out MSG m, IntPtr h, uint a, uint b);
    [DllImport("kernel32.dll")] static extern IntPtr GetModuleHandle(string n);
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [StructLayout(LayoutKind.Sequential)] struct MSG { public IntPtr h; public uint m; public IntPtr w; public IntPtr l; public uint t; public int x; public int y; }
    [StructLayout(LayoutKind.Sequential)] struct KB { public uint vk; public uint scan; public uint flags; public uint time; public IntPtr extra; }
    const uint VK_F1 = 0x70, LLKHF_INJECTED = 0x10;
    static readonly HookProc proc = Hook;   // kept alive: Windows calls it
    static IntPtr hook;
    static volatile bool armed, busy;
    static bool held;
    static volatile uint holdVk, blenderPid;   // hold-to-control key (0 = none) and Blender's process id
    static bool holding, keyDown;   // toggled on / the key is down from a press we used
    static readonly AutoResetEvent go = new AutoResetEvent(false);

    static IntPtr Hook(int n, IntPtr w, IntPtr l) {
        if (n >= 0) {
            KB k = (KB)Marshal.PtrToStructure(l, typeof(KB));
            if (holdVk != 0 && k.vk == holdVk && (k.flags & LLKHF_INJECTED) == 0) {
                int msg = w.ToInt32();
                bool down = msg == 0x100 || msg == 0x104;
                if (keyDown) {                 // repeats and the release of a press used below
                    if (!down) keyDown = false;
                    return (IntPtr)1;
                }
                if (down && holding) {         // 2nd press, wherever the focus is now: back to Blender
                    holding = false; keyDown = true;
                    Say("HOLD 0");
                    return (IntPtr)1;
                }
                if (down && armed && BlenderInFront()) {   // 1st press: control the window behind
                    holding = true; keyDown = true;
                    Say("HOLD 1");
                    return (IntPtr)1;
                }
            }
            if (k.vk == VK_F1 && (k.flags & LLKHF_INJECTED) == 0) {
                int msg = w.ToInt32();
                bool down = msg == 0x100 || msg == 0x104;
                bool wasHeld = held;
                held = down;
                if (down && !wasHeld && armed && !busy) {
                    busy = true;
                    ThreadPool.QueueUserWorkItem(Fire);
                    return (IntPtr)1;
                }
                if (busy || (wasHeld && armed)) return (IntPtr)1;   // repeats / release of a held-back F1
            }
        }
        return CallNextHookEx(hook, n, w, l);
    }

    static bool BlenderInFront() {
        uint pid;
        GetWindowThreadProcessId(GetForegroundWindow(), out pid);
        return pid != 0 && pid == blenderPid;
    }

    static void Say(string s) { lock (go) { Console.Out.WriteLine(s); Console.Out.Flush(); } }

    static void Fire(object o) {
        go.Reset();
        Say("F1");
        go.WaitOne(700);                      // Blender shows itself, or give up and pass F1 on
        keybd_event((byte)VK_F1, 0, 0, UIntPtr.Zero);
        keybd_event((byte)VK_F1, 0, 2, UIntPtr.Zero);
        busy = false;
    }

    static void Loop() {
        hook = SetWindowsHookEx(13, proc, GetModuleHandle(null), 0);   // WH_KEYBOARD_LL
        Console.Out.WriteLine(hook == IntPtr.Zero ? "FAIL " + Marshal.GetLastWin32Error() : "READY");
        Console.Out.Flush();
        MSG m;
        while (GetMessage(out m, IntPtr.Zero, 0, 0) > 0) { }
    }

    public static void Start() { Thread t = new Thread(Loop); t.IsBackground = true; t.Start(); }
    public static void Arm(bool on) { armed = on; if (!on) holding = false; }
    public static void Go() { go.Set(); }
    public static void Hold(uint vk, uint pid) { holdVk = vk; blenderPid = pid; holding = false; }
}
"""

_PS = """
$ErrorActionPreference = 'Stop'
try { Add-Type -TypeDefinition @'
%s
'@ } catch { [Console]::Out.WriteLine('FAIL ' + $_.Exception.Message.Split("`n")[0]); [Console]::Out.Flush(); exit 1 }
[ThunderTielF1]::Start()
while ($null -ne ($l = [Console]::In.ReadLine())) {
    if ($l -eq 'GO') { [ThunderTielF1]::Go() }
    elseif ($l -eq 'ARM 1') { [ThunderTielF1]::Arm($true) }
    elseif ($l -eq 'ARM 0') { [ThunderTielF1]::Arm($false) }
    elseif ($l.StartsWith('HOLD ')) { $a = $l.Split(' '); [ThunderTielF1]::Hold([uint32]$a[1], [uint32]$a[2]) }
}
""" % _CS

_s = {"proc": None, "reader": None, "ready": False, "error": "", "pressed": False,
      "armed": None, "job": None, "state": None, "set_excluded": None,
      "starts": 0, "next_start": 0.0, "lock": threading.Lock(),
      "hold_vk": 0, "hold_sent": None, "on_hold": None, "holding": False,
      "hold_events": collections.deque()}

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as wt

    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    u32.GetForegroundWindow.restype = ctypes.c_void_p
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]

    def snipaste_in_front():
        """True if the foreground window belongs to Snipaste.exe (its snip overlay)."""
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), ctypes.byref(pid))
        h = k32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
            ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
            return bool(ok) and buf.value.lower().endswith("\\snipaste.exe")
        finally:
            k32.CloseHandle(h)
else:
    def snipaste_in_front():
        return False


def error():
    return _s["error"]


def _send(line):
    p = _s["proc"]
    if p is None or p.poll() is not None:
        return
    try:
        with _s["lock"]:
            p.stdin.write(line + "\n")
            p.stdin.flush()
    except Exception:
        pass


def _read(proc):
    """Helper's stdout: READY / FAIL <why> / F1."""
    for line in proc.stdout:
        line = line.strip()
        if line == "F1":
            _s["pressed"] = True
        elif line in ("HOLD 1", "HOLD 0"):
            _s["hold_events"].append(line == "HOLD 1")
        elif line == "READY":
            _s["ready"], _s["error"] = True, ""
            print("ThunderTiel: F1 helper ready")
        elif line.startswith("FAIL"):
            _s["error"] = line[4:].strip() or "could not start"
            print("ThunderTiel: F1 helper failed:", _s["error"])
    _s["ready"] = False


def _start_helper():
    _s["starts"] += 1
    _s["armed"] = None   # resend
    _s["hold_sent"] = None
    enc = base64.b64encode(_PS.encode("utf-16-le")).decode()
    try:
        p = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
            encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:
        _s["error"] = "could not start PowerShell: %s" % e
        return
    _s["proc"] = p
    t = threading.Thread(target=_read, args=(p,), daemon=True, name="ThunderTielF1")
    _s["reader"] = t
    t.start()


def _poll():
    """Main thread: keep the helper running and armed, handle F1 presses."""
    state, set_excluded = _s["state"], _s["set_excluded"]
    if state is None:
        return None
    now = time.monotonic()
    p = _s["proc"]
    armed = bool(state["excluded"])
    if armed and (p is None or p.poll() is not None) and _s["starts"] < 3 and now >= _s["next_start"]:
        _s["next_start"] = now + 10.0          # at most every 10 s, 3 times
        _start_helper()   # started the first time ThunderTiel is switched on
    if armed != _s["armed"]:
        _s["armed"] = armed
        _send("ARM 1" if armed else "ARM 0")
    if _s["hold_vk"] != _s["hold_sent"] and p is not None and p.poll() is None:
        _s["hold_sent"] = _s["hold_vk"]
        _send("HOLD %d %d" % (_s["hold_vk"], os.getpid()))
    _hold_events(p)

    job = _s["job"]
    if job is None:
        if _s["pressed"]:
            _s["pressed"] = False
            hwnds = list(state["excluded"])
            if not hwnds:
                _send("GO")                    # ThunderTiel went off meanwhile: Blender is visible
                return POLL
            state["paused"] = True
            for h in hwnds:
                set_excluded(h, False)
            _s["job"] = {"hwnds": hwnds, "t0": now, "sent": False, "seen": None}
        return POLL
    if not job["sent"]:
        if now - job["t0"] >= WAIT_SHOW:
            job["sent"], job["t0"] = True, now
            _send("GO")
        return POLL
    if job["seen"] is None and snipaste_in_front():
        job["seen"] = now                      # overlay is up: the screen has been grabbed
    if (job["seen"] is not None and now - job["seen"] >= WAIT_AFTER) or now - job["t0"] >= TIMEOUT:
        _finish()
    return POLL


def _hold_events(p):
    """Pass hold key presses / releases on to hold.py, in order."""
    ev = _s["hold_events"]
    while ev:
        _set_holding(ev.popleft())
    if _s["holding"] and (p is None or p.poll() is not None):
        _set_holding(False)                    # helper gone: never stay stuck in hold mode


def _set_holding(on):
    if on == _s["holding"]:
        return
    _s["holding"] = on
    if _s["on_hold"] is not None:
        try:
            _s["on_hold"](on)
        except Exception as e:
            print("ThunderTiel: hold key:", e)


def set_hold_key(vk):
    """Virtual-key code of the hold-to-control key, 0 = none."""
    _s["hold_vk"] = int(vk)


def _finish():
    job, state = _s["job"], _s["state"]
    _s["job"] = None
    _s["pressed"] = False
    if job and state is not None:
        for h in job["hwnds"]:
            if h in state["excluded"]:         # ThunderTiel still on: hide again
                _s["set_excluded"](h, True)
        state["paused"] = False


def register(state, set_excluded, on_hold=None):
    _s.update(state=state, set_excluded=set_excluded, pressed=False, job=None,
              starts=0, next_start=0.0, error="", on_hold=on_hold, holding=False)
    _s["hold_events"].clear()
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=POLL, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    _finish()
    _s["hold_events"].clear()
    _set_holding(False)
    p = _s["proc"]
    if p is not None:
        try:
            p.stdin.close()                    # helper's read loop ends, hook goes away
            p.wait(timeout=1.0)
        except Exception:
            try: p.kill()
            except Exception: pass
    _s.update(proc=None, reader=None, ready=False, state=None, set_excluded=None)

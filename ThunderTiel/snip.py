"""Take a Snipaste screenshot while ThunderTiel is on.

ThunderTiel hides Blender from screen capture (WDA_EXCLUDEFROMCAPTURE), so a
Snipaste screenshot only shows what is behind Blender. Here Blender itself
starts the screenshot: it pauses the background capture (the viewport keeps
the last frame), shows its windows to capture again, tells Snipaste to start
a snip with its command line ("Snipaste.exe snip"), and hides the windows
again once Snipaste's snip overlay is up (Snipaste grabs the screen first).

No keyboard hooks: the shortcut is a normal Blender shortcut, so it only works
while Blender has focus.
"""

import bpy, os, sys, time, subprocess

WAIT_SHOW = 0.12     # s after un-hiding Blender before Snipaste grabs the screen
WAIT_AFTER = 0.25    # s after Snipaste's overlay appears before hiding Blender again
TIMEOUT = 4.0        # s: hide Blender again even if no overlay was seen

_job = {}

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as wt

    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                    ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    u32.GetForegroundWindow.restype = ctypes.c_void_p
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]

    def snipaste_processes():
        """[(pid, exe path or '')] of every running Snipaste.exe."""
        out = []
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
        if not snap or snap == wt.HANDLE(-1).value:
            return out
        try:
            e = PROCESSENTRY32W()
            e.dwSize = ctypes.sizeof(e)
            ok = k32.Process32FirstW(snap, ctypes.byref(e))
            while ok:
                if e.szExeFile.lower() == "snipaste.exe":
                    out.append((e.th32ProcessID, _image_path(e.th32ProcessID)))
                ok = k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            k32.CloseHandle(snap)
        return out

    def _image_path(pid):
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
            return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        finally:
            k32.CloseHandle(h)

    def foreground_pid():
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), ctypes.byref(pid))
        return pid.value
else:
    def snipaste_processes():
        return []

    def foreground_pid():
        return 0


def find_snipaste():
    a = bpy.context.preferences.addons.get(__package__)
    path = bpy.path.abspath(a.preferences.snipaste_path) if a and a.preferences.snipaste_path else ""
    if path and os.path.isfile(path):
        return path
    for _, p in snipaste_processes():
        if p and os.path.isfile(p):
            return p
    return ""


def _run(exe):
    subprocess.Popen([exe, "snip"], close_fds=True,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def start(state, set_excluded):
    """Start a snip. Returns an error message, or '' on success."""
    exe = find_snipaste()
    if not exe:
        return "Snipaste not found: start Snipaste, or set its path in ThunderTiel preferences"
    if _job:
        return ""                     # one already in progress
    hidden = [h for h in state["excluded"]]
    if not hidden:                    # ThunderTiel is off: Blender is already visible
        _run(exe)
        return ""
    state["paused"] = True
    for h in hidden:
        set_excluded(h, False)
    _job.update(state=state, set_excluded=set_excluded, exe=exe, hwnds=hidden,
                t0=time.monotonic(), seen=None, launched=False)
    bpy.app.timers.register(_tick, first_interval=WAIT_SHOW)
    return ""


def _tick():
    if not _job:
        return None
    now = time.monotonic()
    if not _job["launched"]:
        _job["launched"] = True
        _job["t0"] = now
        try:
            _run(_job["exe"])
        except Exception as e:
            print("ThunderTiel: could not start Snipaste:", e)
            _finish()
            return None
        return 0.05
    if _job["seen"] is None:
        pids = {pid for pid, _ in snipaste_processes()}
        if foreground_pid() in pids:
            _job["seen"] = now        # overlay is up: the screen has been grabbed
    if (_job["seen"] is not None and now - _job["seen"] >= WAIT_AFTER) or now - _job["t0"] >= TIMEOUT:
        _finish()
        return None
    return 0.05


def _finish():
    state, set_excluded = _job["state"], _job["set_excluded"]
    for h in _job["hwnds"]:
        if h in state["excluded"]:    # still on: hide again
            set_excluded(h, True)
    state["paused"] = False
    _job.clear()


def cancel(state, set_excluded):
    if _job:
        _finish()
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)

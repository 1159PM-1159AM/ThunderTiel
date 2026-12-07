"""F1 screenshots with Snipaste while ThunderTiel is on.

ThunderTiel hides Blender from screen capture (WDA_EXCLUDEFROMCAPTURE), and
Snipaste grabs the screen the moment its hotkey is pressed, so a plain F1 only
shows what is behind Blender. Instead ThunderTiel owns F1 (RegisterHotKey, a
normal system hotkey, not a keyboard hook) and Snipaste's Snip hotkey is moved
to Ctrl+Shift+F1. On F1:

  1. pause the background capture (viewports keep their last frame),
  2. show Blender's windows to capture again,
  3. after a short wait press Ctrl+Shift+F1 for Snipaste,
  4. hide Blender again once Snipaste's snip overlay is up.

The screenshot shows Blender exactly as seen, see-through background included.
When ThunderTiel is off, F1 just presses Ctrl+Shift+F1 at once.
"""

import bpy, sys, time, threading

VK_F1 = 0x70
SNIPASTE_KEYS = (0x11, 0x10, VK_F1)   # Ctrl+Shift+F1, Snipaste's Snip hotkey
WAIT_SHOW = 0.1      # s after showing Blender before Snipaste grabs the screen
WAIT_AFTER = 0.25    # s after Snipaste's overlay appears before hiding Blender again
TIMEOUT = 4.0        # s: hide Blender again even if no overlay was seen
POLL = 0.03          # s between main-thread checks for an F1 press

_s = {"thread": None, "tid": 0, "ok": False, "pressed": False, "job": None,
      "state": None, "set_excluded": None}

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as wt

    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    u32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    u32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_size_t]
    u32.GetForegroundWindow.restype = ctypes.c_void_p
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD)]
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]

    WM_HOTKEY, WM_QUIT, MOD_NOREPEAT, KEYEVENTF_KEYUP = 0x0312, 0x0012, 0x4000, 0x2
    HOTKEY_ID = 0x7154

    def press_snipaste_key():
        for vk in SNIPASTE_KEYS:
            u32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(SNIPASTE_KEYS):
            u32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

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

    def _hotkey_thread(ready):
        _s["tid"] = k32.GetCurrentThreadId()
        _s["ok"] = bool(u32.RegisterHotKey(None, HOTKEY_ID, MOD_NOREPEAT, VK_F1))
        ready.set()
        if not _s["ok"]:
            print("ThunderTiel: F1 is already taken by another program (Snipaste on F1?); "
                  "set Snipaste's Snip hotkey to Ctrl+Shift+F1 and restart Blender")
            return
        msg = wt.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    state = _s["state"]
                    if state is not None and state["excluded"]:
                        _s["pressed"] = True     # main thread shows Blender first
                    else:
                        press_snipaste_key()     # Blender is visible already
        finally:
            u32.UnregisterHotKey(None, HOTKEY_ID)


def active():
    return _s["ok"]


def _poll():
    """Main thread: handle F1 presses and the snip in progress."""
    state, set_excluded = _s["state"], _s["set_excluded"]
    if state is None:
        return None
    job, now = _s["job"], time.monotonic()
    if job is None:
        if _s["pressed"]:
            _s["pressed"] = False
            hwnds = list(state["excluded"])
            if hwnds:
                state["paused"] = True
                for h in hwnds:
                    set_excluded(h, False)
                _s["job"] = {"hwnds": hwnds, "t0": now, "sent": False, "seen": None}
            else:
                press_snipaste_key()
        return POLL
    _s["pressed"] = False
    if not job["sent"]:
        if now - job["t0"] >= WAIT_SHOW:
            job["sent"], job["t0"] = True, now
            press_snipaste_key()
        return POLL
    if job["seen"] is None and snipaste_in_front():
        job["seen"] = now                # overlay is up: the screen has been grabbed
    if (job["seen"] is not None and now - job["seen"] >= WAIT_AFTER) or now - job["t0"] >= TIMEOUT:
        _finish()
    return POLL


def _finish():
    job, state = _s["job"], _s["state"]
    _s["job"] = None
    if job and state is not None:
        for h in job["hwnds"]:
            if h in state["excluded"]:   # ThunderTiel still on: hide again
                _s["set_excluded"](h, True)
        state["paused"] = False


def register(state, set_excluded):
    _s.update(state=state, set_excluded=set_excluded, pressed=False, job=None)
    ready = threading.Event()
    t = threading.Thread(target=_hotkey_thread, args=(ready,), daemon=True, name="ThunderTielF1")
    _s["thread"] = t
    t.start()
    ready.wait(1.0)
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=POLL, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    _finish()
    t = _s["thread"]
    if t is not None and t.is_alive() and _s["tid"]:
        u32.PostThreadMessageW(_s["tid"], WM_QUIT, 0, 0)
        t.join(timeout=1.0)
    _s.update(thread=None, tid=0, ok=False, state=None, set_excluded=None)

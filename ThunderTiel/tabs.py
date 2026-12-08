# Browser tabs for the Pin menu (Chrome, Edge, Brave, Opera, Vivaldi, Firefox).
#
# A browser only draws the tab that is showing, so a single background tab can't be
# captured. Pinning a tab therefore switches its browser window to that tab and pins
# the window: one window shows one tab at a time.
#
# Tabs are read and switched with UI Automation from a hidden PowerShell, in a
# background thread, so the menu never waits. The walk stops at each web page
# (Document), so it only reads the browser's own tab strip and doesn't make the
# browser build accessibility data for the pages.

import sys, json, base64, threading, subprocess, time

SUPPORTED = sys.platform == "win32"
BROWSER_CLASSES = {"Chrome_WidgetWin_1", "MozillaWindowClass"}
REFRESH = 2.0   # seconds a tab list is reused before it is read again

_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$CT = [System.Windows.Automation.ControlType]
$W = [System.Windows.Automation.TreeWalker]::ControlViewWalker
function Tabs($el, $depth, $list) {
  if ($depth -gt 14) { return }
  $c = $W.GetFirstChild($el)
  while ($c -ne $null) {
    $t = $c.Current.ControlType
    if ($t -eq $CT::TabItem) { $list.Add($c) | Out-Null }
    elseif ($t -ne $CT::Document) { Tabs $c ($depth + 1) $list }
    $c = $W.GetNextSibling($c)
  }
}
function TabsOf([int64]$h) {
  $list = New-Object System.Collections.ArrayList
  try { Tabs ($A::FromHandle([IntPtr]$h)) 0 $list } catch {}
  return ,$list
}
$job = ConvertFrom-Json ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__JOB__')))
if ($job.mode -eq 'list') {
  $out = New-Object System.Collections.ArrayList
  foreach ($h in $job.hwnds) {
    $i = 0
    foreach ($t in (TabsOf $h)) {
      $sel = $false
      try { $sel = $t.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected } catch {}
      $out.Add([pscustomobject]@{h = [int64]$h; i = $i; n = $t.Current.Name; s = $sel}) | Out-Null
      $i++
    }
  }
  ConvertTo-Json -Compress -InputObject @($out)
} else {
  $tabs = TabsOf $job.hwnd
  $pick = $null
  if ($job.index -lt $tabs.Count -and $tabs[$job.index].Current.Name -eq $job.name) { $pick = $tabs[$job.index] }
  if ($pick -eq $null) { foreach ($t in $tabs) { if ($t.Current.Name -eq $job.name) { $pick = $t; break } } }
  if ($pick -eq $null) { 'not found'; exit }
  try { $pick.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); 'ok'; exit } catch {}
  try { $pick.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); 'ok'; exit } catch {}
  'failed'
}
"""

_lock = threading.Lock()
_cache = {"time": 0.0, "busy": False, "loaded": False, "tabs": {}}   # tabs: hwnd -> [(index, name, selected)]


def _run(job, timeout=10):
    data = base64.b64encode(json.dumps(job).encode("utf-8")).decode()
    enc = base64.b64encode(_PS.replace("__JOB__", data).encode("utf-16-le")).decode()
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                       capture_output=True, timeout=timeout, creationflags=0x08000000,  # CREATE_NO_WINDOW
                       encoding="utf-8", errors="replace")
    return r.stdout.strip()


def _read_all(hwnds):
    tabs = {}
    try:
        out = _run({"mode": "list", "hwnds": hwnds})
        for t in json.loads(out or "[]"):
            tabs.setdefault(int(t["h"]), []).append((int(t["i"]), t["n"] or "", bool(t["s"])))
    except Exception as e:
        print("ThunderTiel: could not read browser tabs:", e)
    with _lock:
        _cache.update(time=time.monotonic(), busy=False, loaded=True, tabs=tabs)


def tabs_of(browser_hwnds):
    """Cached tabs per browser window {hwnd: [(index, name, selected)]}, or None
    while the first read is still running. Starts a fresh read in the background
    when the cache is old."""
    if not SUPPORTED:
        return {}
    with _lock:
        stale = time.monotonic() - _cache["time"] > REFRESH
        if stale and not _cache["busy"] and browser_hwnds:
            _cache["busy"] = True
            threading.Thread(target=_read_all, args=(list(browser_hwnds),), daemon=True,
                             name="ThunderTielTabs").start()
        if not _cache["loaded"]:
            return None
        return dict(_cache["tabs"])


def select(hwnd, index, name):
    """Switch browser window `hwnd` to a tab, in the background."""
    def work():
        try:
            res = _run({"mode": "select", "hwnd": hwnd, "index": index, "name": name})
            if res != "ok":
                print("ThunderTiel: could not switch to the tab:", res or "no answer")
        except Exception as e:
            print("ThunderTiel: could not switch to the tab:", e)
        with _lock:
            _cache["time"] = 0.0   # read the tabs again next time
    threading.Thread(target=work, daemon=True, name="ThunderTielTabSelect").start()

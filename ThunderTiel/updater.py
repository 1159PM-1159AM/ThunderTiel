# ThunderTiel updater: checks the public GitHub repo for a newer release
# and installs it over the current add-on folder.
#
# How to publish a release: raise "version" in bl_info, push to main, then create
# a GitHub Release with a tag like "v1.3.0" (or push that tag). The workflow in
# .github/workflows/release.yml attaches ThunderTiel_v1.3.0.zip, whose only top
# folder is ThunderTiel/ - the same zip works for Blender's "Install from Disk".
# The updater downloads that asset; without one it falls back to the tag's source zip.

import bpy, os, re, json, shutil, tempfile, threading, time, zipfile
import urllib.request

REPO = "1159PM-1159AM/ThunderTiel"
API = "https://api.github.com/repos/" + REPO
RELEASES_URL = API + "/releases?per_page=100"
TAGS_URL = API + "/tags?per_page=100"
DOWNLOAD_URL = "https://codeload.github.com/" + REPO + "/zip/refs/tags/{}"
ADDON_DIR = os.path.dirname(os.path.abspath(__file__))

# status: idle | latest | available | downloading | installed | error
# "checking" is separate so the last result stays on screen while a re-check runs.
state = {"status": "idle", "version": "", "url": "", "error": "", "checking": False}

REFRESH_GAP = 0.5     # popover not drawn for this long = it was closed, so the next draw is a fresh open
REFRESH_MIN = 5.0     # never ask GitHub more often than this (unauthenticated limit: 60 an hour)
_last_draw = 0.0
_last_check = 0.0


def current_version():
    from . import bl_info
    return tuple(bl_info["version"])


def vstr(v):
    return ".".join(str(x) for x in v)


def parse_ver(s):
    try:
        return tuple(int(x) for x in s.strip().lstrip("vV").split("."))
    except ValueError:
        return None


def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ThunderTiel-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _redraw():
    try:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == 'TOPBAR':
                    a.tag_redraw()
    except Exception:
        pass
    return None


def _set(**kw):
    # called from worker threads: only touch plain data here, the poll timer redraws
    state.update(kw)


def _poll():
    # main-thread timer: redraw the top bar until background work finishes
    _redraw()
    return 0.5 if state["checking"] or state["status"] == "downloading" else None


def _start_poll():
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=0.5)


def _releases():
    """Return [(version_tuple, zip_url)] for every published release on GitHub.
    Uses the release's attached .zip asset; falls back to the tag's source zip.
    With no releases at all, plain version tags are used."""
    out = []
    for r in json.loads(_get(RELEASES_URL).decode("utf-8")):
        if r.get("draft") or r.get("prerelease"):
            continue
        tag = r.get("tag_name", "")
        v = parse_ver(tag)
        if not v:
            continue
        assets = [a["browser_download_url"] for a in r.get("assets", [])
                  if a.get("name", "").lower().endswith(".zip")]
        out.append((v, assets[0] if assets else DOWNLOAD_URL.format(tag)))
    if out:
        return out
    for t in json.loads(_get(TAGS_URL).decode("utf-8")):
        v = parse_ver(t.get("name", ""))
        if v:
            out.append((v, DOWNLOAD_URL.format(t["name"])))
    return out


def _check_worker():
    try:
        rel = _releases()
        best = max(rel, default=None)
        if best and best[0] > current_version():
            _set(status="available", version=vstr(best[0]), url=best[1], error="", checking=False)
        else:
            _set(status="latest", version=vstr(current_version()), url="", error="", checking=False)
    except Exception as ex:
        print("ThunderTiel: update check failed:", ex)
        _set(status="error", error="Can't reach GitHub", checking=False)


def check_async():
    global _last_check
    if state["checking"] or state["status"] in ("downloading", "installed"):
        return
    state["checking"] = True
    _last_check = time.monotonic()
    threading.Thread(target=_check_worker, daemon=True).start()
    _start_poll()


def _install_worker(url, version):
    tmp = tempfile.mkdtemp(prefix="thundertiel_upd_")
    try:
        zpath = os.path.join(tmp, "update.zip")
        with open(zpath, "wb") as f:
            f.write(_get(url, timeout=120))
        if not zipfile.is_zipfile(zpath):
            raise RuntimeError("downloaded file is not a zip")
        out = os.path.join(tmp, "x")
        with zipfile.ZipFile(zpath) as z:
            root = os.path.realpath(out)
            for n in z.namelist():  # refuse paths that escape the folder
                if not os.path.realpath(os.path.join(out, n)).startswith(root + os.sep):
                    raise RuntimeError("bad path in zip: " + n)
            z.extractall(out)
        # the add-on root is the shallowest folder holding __init__.py
        src = None
        for d, _dirs, files in sorted(os.walk(out), key=lambda t: t[0].count(os.sep)):
            if "__init__.py" in files and "bl_info" in open(os.path.join(d, "__init__.py"), encoding="utf-8", errors="replace").read():
                src = d
                break
        if src is None:
            raise RuntimeError("no __init__.py in zip")
        shutil.copytree(src, ADDON_DIR, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        _set(status="installed", version=version, error="")
    except Exception as ex:
        print("ThunderTiel: update failed:", ex)
        _set(status="error", error="Update failed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- UI

class THUNDERTIEL_OT_update_install(bpy.types.Operator):
    bl_idname = "thundertiel.update_install"
    bl_label = "Update"
    bl_description = "Download and install the latest ThunderTiel from GitHub"

    def execute(self, context):
        if state["status"] != "available":
            return {'CANCELLED'}
        state["status"] = "downloading"
        threading.Thread(target=_install_worker, args=(state["url"], state["version"]), daemon=True).start()
        _start_poll()
        return {'FINISHED'}


class THUNDERTIEL_OT_update_check(bpy.types.Operator):
    bl_idname = "thundertiel.update_check"
    bl_label = "Check for Updates"
    bl_description = "Check GitHub for a newer ThunderTiel"

    def execute(self, context):
        check_async()
        return {'FINISHED'}


class THUNDERTIEL_PT_update(bpy.types.Panel):
    bl_label = "ThunderTiel Update"
    bl_space_type = 'TOPBAR'
    bl_region_type = 'HEADER'
    bl_ui_units_x = 8

    def draw(self, context):
        global _last_draw
        now = time.monotonic()
        if now - _last_draw > REFRESH_GAP and now - _last_check > REFRESH_MIN:
            check_async()          # the popover was just opened: always re-check GitHub
        _last_draw = now
        s = state["status"]
        busy = state["checking"]
        refresh = 'TIME' if busy else 'FILE_REFRESH'
        r = self.layout.row(align=True)
        if s == "available":
            r.label(text="v" + state["version"])
            r.operator(THUNDERTIEL_OT_update_install.bl_idname, text="Update", icon='IMPORT')
        elif s == "downloading":
            r.label(text="Updating v" + state["version"] + "...", icon='TIME')
        elif s == "installed":
            r.label(text="Restart Blender", icon='CHECKMARK')
        elif s == "idle":
            r.label(text="Checking...", icon='TIME')
        elif s == "error":
            r.label(text=state["error"], icon='ERROR')
            r.operator(THUNDERTIEL_OT_update_check.bl_idname, text="", icon=refresh)
        else:
            r.label(text="v" + vstr(current_version()) + " latest")
            r.operator(THUNDERTIEL_OT_update_check.bl_idname, text="", icon=refresh)


def has_update():
    return state["status"] in ("available", "downloading", "installed")


def draw_button(layout, icons):
    """Update icon drawn after the lock icon; red when a new version exists."""
    new = has_update()
    ic = icons.get("update_new" if new else "update") if icons else None
    sub = layout.row(align=True)
    sub.emboss = 'NONE'
    sub.ui_units_x = 1  # a popover reserves room for a dropdown arrow; keep it one icon wide
    if ic:
        sub.popover(THUNDERTIEL_PT_update.__name__, text="", icon_value=ic.icon_id)
    else:
        sub.alert = new
        sub.popover(THUNDERTIEL_PT_update.__name__, text="", icon='IMPORT')


classes = (THUNDERTIEL_OT_update_install, THUNDERTIEL_OT_update_check, THUNDERTIEL_PT_update)


def _startup_check():
    check_async()
    return None


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.app.timers.register(_startup_check, first_interval=3.0, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_startup_check):
        bpy.app.timers.unregister(_startup_check)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)

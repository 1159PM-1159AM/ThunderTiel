# ThunderTiel updater: checks the public GitHub repo for a newer version tag
# and installs it over the current add-on folder.
#
# How to publish a release: raise "version" in bl_info, commit, then push a tag
# named like "v1.3.0" (e.g. `git tag v1.3.0 && git push origin v1.3.0`, or create
# a Release with that tag on GitHub). The tag's source zip is downloaded and the
# ThunderTiel/ folder inside it is copied over this add-on.

import bpy, os, re, json, shutil, tempfile, threading, time, zipfile
import urllib.request

REPO = "1159PM-1159AM/ThunderTiel"
TAGS_URL = "https://api.github.com/repos/" + REPO + "/tags?per_page=100"
DOWNLOAD_URL = "https://codeload.github.com/" + REPO + "/zip/refs/tags/{}"
ADDON_DIR = os.path.dirname(os.path.abspath(__file__))

# status: idle | latest | available | downloading | installed | error
# "checking" is separate so the last result stays on screen while a re-check runs.
#
# Why the popover never shows a "busy" state: Blender builds a popover's contents
# once and only rebuilds them when the user clicks or hovers a button inside it.
# Redrawing the top bar does not rebuild an open popover, so a "Checking..." or
# "Updating..." label drawn there stays on screen long after the work is done.
# So the actions the user clicks (Update, refresh) run right inside the operator,
# and Blender rebuilds the popover with the final result as soon as they return.
# Only the silent background check (Blender start, popover open) uses a thread;
# it updates the top-bar icon, which does redraw.
state = {"status": "idle", "version": "", "tag": "", "error": "", "checking": False}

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
    """Return [(version_tuple, tag_name)] for every version tag on GitHub."""
    out = []
    for t in json.loads(_get(TAGS_URL).decode("utf-8")):
        name = t.get("name", "")
        v = parse_ver(name)
        if v:
            out.append((v, name))
    return out


def _check_now():
    """Ask GitHub for the newest tag and store the result. Blocks until done."""
    try:
        rel = _releases()
        best = max(rel, default=None)
        if state["status"] in ("downloading", "installed"):
            return  # an update ran meanwhile; keep its result
        if best and best[0] > current_version():
            _set(status="available", version=vstr(best[0]), tag=best[1], error="")
        else:
            _set(status="latest", version=vstr(current_version()), tag="", error="")
    except Exception as ex:
        print("ThunderTiel: update check failed:", ex)
        if state["status"] not in ("downloading", "installed"):
            _set(status="error", error="Can't reach GitHub")


def _check_worker():
    try:
        _check_now()
    finally:
        _set(checking=False)


def check_async():
    global _last_check
    if state["checking"] or state["status"] in ("downloading", "installed"):
        return
    state["checking"] = True
    _last_check = time.monotonic()
    threading.Thread(target=_check_worker, daemon=True).start()
    _start_poll()


def _install(tag, version):
    """Download the tag's zip and copy it over this add-on. Blocks until done."""
    tmp = tempfile.mkdtemp(prefix="thundertiel_upd_")
    try:
        zpath = os.path.join(tmp, "update.zip")
        with open(zpath, "wb") as f:
            f.write(_get(DOWNLOAD_URL.format(tag), timeout=30))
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

def _busy_cursor(context, on):
    try:
        if on:
            context.window.cursor_modal_set('WAIT')
        else:
            context.window.cursor_modal_restore()
    except Exception:
        pass


class THUNDERTIEL_OT_update_install(bpy.types.Operator):
    bl_idname = "thundertiel.update_install"
    bl_label = "Update"
    bl_description = "Download and install the latest ThunderTiel from GitHub"

    def execute(self, context):
        if state["status"] != "available":
            return {'CANCELLED'}
        state["status"] = "downloading"
        _busy_cursor(context, True)
        try:
            _install(state["tag"], state["version"])
        finally:
            _busy_cursor(context, False)
        _redraw()
        if state["status"] == "installed":
            self.report({'INFO'}, "ThunderTiel v" + state["version"] + " installed. Restart Blender to use it.")
            return {'FINISHED'}
        self.report({'ERROR'}, "ThunderTiel update failed, see the system console")
        return {'CANCELLED'}


class THUNDERTIEL_OT_update_check(bpy.types.Operator):
    bl_idname = "thundertiel.update_check"
    bl_label = "Check for Updates"
    bl_description = "Check GitHub for a newer ThunderTiel"

    def execute(self, context):
        global _last_check
        if state["status"] in ("downloading", "installed"):
            return {'CANCELLED'}
        _last_check = time.monotonic()
        _busy_cursor(context, True)
        try:
            _check_now()
        finally:
            _busy_cursor(context, False)
        _redraw()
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
        r = self.layout.row(align=True)
        if s == "available":
            r.label(text="v" + state["version"])
            r.operator(THUNDERTIEL_OT_update_install.bl_idname, text="Update", icon='IMPORT')
        elif s == "downloading":
            r.label(text="Updating v" + state["version"] + "...", icon='TIME')
        elif s == "installed":
            r.label(text="Restart Blender", icon='CHECKMARK')
        elif s == "error":
            r.label(text=state["error"], icon='ERROR')
            r.operator(THUNDERTIEL_OT_update_check.bl_idname, text="", icon='FILE_REFRESH')
        elif s == "latest":
            r.label(text="v" + vstr(current_version()) + " latest")
            r.operator(THUNDERTIEL_OT_update_check.bl_idname, text="", icon='FILE_REFRESH')
        else:  # idle: no answer from GitHub yet; never a label that waits on a redraw
            r.label(text="v" + vstr(current_version()))
            r.operator(THUNDERTIEL_OT_update_check.bl_idname, text="Check", icon='FILE_REFRESH')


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

# ThunderTiel updater: reads versions.json on Google Drive and installs a newer
# ThunderTiel_v<version>.zip over the current add-on folder.
#
# Same scheme as Spider Tools: versions.json is a list, newest first, of
#   {"filename": "ThunderTiel_v1.0.3", "file_id": "<Drive ID of the zip>", "version": "1.0.3"}
# and each zip holds one folder, ThunderTiel/, with __init__.py inside.
# Publish a release with @tools/release.bat or "Update Release.exe" (see @tools/RELEASE.md).

import bpy, os, io, re, ast, json, stat, shutil, tempfile, threading, time, zipfile
import urllib.request
from pathlib import PurePosixPath

# Release folder on Google Drive: versions.json and every ThunderTiel_v<version>.zip live here.
DRIVE_FOLDER = "https://drive.google.com/drive/folders/137bTzq-XxafA6-EEWFWcLlErdd6NpLxO"
# Google Drive file ID (or share link) of versions.json in DRIVE_FOLDER, shared as "Anyone with the link".
# https://drive.google.com/file/d/160wZXCMWNNf1XIv4gjCWfTk1U0SO-BWU/view
JSON_FILE_ID = "160wZXCMWNNf1XIv4gjCWfTk1U0SO-BWU"

ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
ADDON_NAME = "ThunderTiel"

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
state = {"status": "idle", "version": "", "file_id": "", "error": "", "checking": False}

REFRESH_GAP = 0.5     # popover not drawn for this long = it was closed, so the next draw is a fresh open
REFRESH_MIN = 5.0     # never ask Google Drive more often than this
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
    except (ValueError, AttributeError):
        return None


def drive_id(text):
    """File ID from a Drive share link (.../file/d/<id>/view, ...?id=<id>) or a bare ID."""
    text = (text or "").strip()
    for pattern in (r"/d/([\w-]{20,})", r"[?&]id=([\w-]{20,})", r"^([\w-]{20,})$"):
        m = re.search(pattern, text)
        if m:
            return m.group(1)
    return None


def _drive_get(file_id, timeout=15):
    """Download a public Drive file. Raises if every URL fails or Drive answers with a web page."""
    errors = []
    for url in ("https://drive.google.com/uc?export=download&id=" + file_id,
                "https://drive.usercontent.google.com/download?id=" + file_id + "&export=download&authuser=0"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ThunderTiel-updater",
                                                       "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            if not data or data.lstrip()[:1] == b"<":
                raise RuntimeError("got a web page, not the file (is it shared as Anyone with the link?)")
            return data
        except Exception as ex:
            errors.append(str(ex))
    raise RuntimeError("; ".join(errors))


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
    """Return [(version_tuple, file_id)] for every entry in versions.json on Google Drive."""
    json_id = drive_id(JSON_FILE_ID)
    if not json_id:
        raise RuntimeError("JSON_FILE_ID is not set")
    data = json.loads(_drive_get(json_id).decode("utf-8-sig"))
    if not isinstance(data, list):
        raise RuntimeError("versions.json is not a list")
    out = []
    for e in data:
        if not isinstance(e, dict) or not e.get("file_id"):
            continue
        v = parse_ver(e.get("version", ""))
        if v is None:  # fall back to the version in the file name: ThunderTiel_v1.0.3
            m = re.search(r"v(\d+(?:\.\d+)+)", e.get("filename", ""))
            v = parse_ver(m.group(1)) if m else None
        if v:
            out.append((v, e["file_id"]))
    return out


def _check_now():
    """Read versions.json and store whether a newer version exists. Blocks until done."""
    if not drive_id(JSON_FILE_ID):
        _set(status="error", error="Update link not set")
        return
    try:
        rel = _releases()
        best = max(rel, default=None)
        if state["status"] in ("downloading", "installed"):
            return  # an update ran meanwhile; keep its result
        if best and best[0] > current_version():
            _set(status="available", version=vstr(best[0]), file_id=best[1], error="")
        else:
            _set(status="latest", version=vstr(current_version()), file_id="", error="")
    except Exception as ex:
        print("ThunderTiel: update check failed:", ex)
        if state["status"] not in ("downloading", "installed"):
            _set(status="error", error="Can't reach Google Drive")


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


def _validate_update_zip(zip_data):
    """Check a release zip before anything is written. Returns {relative path: bytes}.

    @tools/release.py runs this same function on every zip it builds, so keep it using only
    zipfile, io, stat, ast and PurePosixPath."""
    with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
        bad = zf.testzip()
        if bad:
            raise RuntimeError("ZIP checksum failed: " + bad)
        files = {}
        for member in zf.infolist():
            name = member.filename.replace('\\', '/')
            if (name.startswith('/') or any(p in {'.', '..'} or ':' in p for p in name.split('/'))
                    or stat.S_ISLNK(member.external_attr >> 16)):
                raise RuntimeError("Unsafe ZIP path: " + name)
            if member.is_dir() or name.startswith('__MACOSX/'):
                continue
            files[name] = member
        # the add-on root is the folder whose __init__.py holds bl_info (ThunderTiel/ in a release zip)
        roots = [n[:-len('__init__.py')] for n in files
                 if PurePosixPath(n).name == '__init__.py'
                 and 'bl_info' in zf.read(files[n]).decode('utf-8-sig', 'replace')]
        if len(roots) != 1:
            raise RuntimeError("ZIP must contain exactly one add-on root")
        prefix = roots[0]
        payload = {}
        for name, member in files.items():
            if not name.startswith(prefix):
                raise RuntimeError("File outside add-on root: " + name)
            rel = name[len(prefix):]
            if '__pycache__' in rel.split('/') or rel.endswith('.pyc'):
                continue
            data = zf.read(member)
            if rel.endswith('.py'):
                compile(data, rel, 'exec')
            payload[rel] = data
        info = None
        for node in ast.parse(payload['__init__.py']).body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'bl_info' for t in node.targets):
                info = ast.literal_eval(node.value)
        if not isinstance(info, dict) or info.get('name') != 'ThunderTiel':
            raise RuntimeError("ZIP is not ThunderTiel")
        missing = {'__init__.py', 'updater.py'} - payload.keys()
        if missing:
            raise RuntimeError("Missing ZIP files: " + ', '.join(sorted(missing)))
        return payload


def _install(file_id, version):
    """Download the release zip from Drive and copy it over this add-on. Blocks until done."""
    backup = None
    try:
        payload = _validate_update_zip(_drive_get(file_id, timeout=60))
        addon = os.path.realpath(ADDON_DIR)
        # keep a copy outside the add-on folder, put back if any file can't be written
        backup = tempfile.mkdtemp(prefix="thundertiel_backup_")
        shutil.copytree(addon, os.path.join(backup, "addon"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        try:
            for rel, data in payload.items():
                target = os.path.realpath(os.path.join(addon, *rel.split('/')))
                if os.path.commonpath([addon, target]) != addon:
                    raise RuntimeError("bad path in zip: " + rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as f:
                    f.write(data)
        except Exception:
            shutil.copytree(os.path.join(backup, "addon"), addon, dirs_exist_ok=True)
            raise
        _set(status="installed", version=version, error="")
    except Exception as ex:
        print("ThunderTiel: update failed:", ex)
        _set(status="error", error="Update failed")
    finally:
        if backup:
            shutil.rmtree(backup, ignore_errors=True)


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
    bl_description = "Download and install the latest ThunderTiel from Google Drive"

    def execute(self, context):
        if state["status"] != "available":
            return {'CANCELLED'}
        state["status"] = "downloading"
        _busy_cursor(context, True)
        try:
            _install(state["file_id"], state["version"])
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
    bl_description = "Check Google Drive for a newer ThunderTiel"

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
            check_async()          # the popover was just opened: always re-check Google Drive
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
        else:  # idle: no answer from Google Drive yet; never a label that waits on a redraw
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

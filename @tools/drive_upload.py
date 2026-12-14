# -*- coding: utf-8 -*-
"""Upload straight to Google Drive through a small Google Apps Script web app that runs as the owner.

No Drive for desktop and no Google Cloud project needed: the owner pastes SCRIPT (with a key the
release window generates) into script.google.com once and deploys it as a web app. The window keeps
the web app URL and the key in Documents\\ThunderTiel releases\\release_config.json (never in the repo).

The script can only do these things, and only with the key: read a file's text, write a file's text
in place (same file ID, so the add-on updater keeps finding versions.json), add a zip to a folder
shared as "Anyone with the link" (script 3: by opening a Drive upload session that the window
sends the zip to directly, which is much faster than passing it through the script), and move an old "ThunderTiel_v*.zip" to Drive's Trash.
"""
import base64
import io
import json
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request

def _prefer_ipv4():
    """Try IPv4 addresses first. On some home networks IPv6 to Google is advertised but stalls,
    and Python then waits on it for the whole timeout before trying IPv4 (browsers don't)."""
    original = socket.getaddrinfo
    if getattr(original, "_thundertiel_ipv4_first", False):
        return

    def getaddrinfo(*args, **kwargs):
        return sorted(original(*args, **kwargs), key=lambda info: info[0] != socket.AF_INET)
    getaddrinfo._thundertiel_ipv4_first = True
    socket.getaddrinfo = getaddrinfo


_prefer_ipv4()

SCRIPT_TEMPLATE = r"""// ThunderTiel release uploader. Deploy > New deployment > Web app,
// Execute as: Me, Who has access: Anyone. Keep the URL private.
const KEY = '__KEY__';
const SCRIPT_VERSION = 3;
const ZIP_NAME = /^ThunderTiel_v[\d.]+\.zip$/;

function doPost(e) {
  try {
    const req = JSON.parse(e.postData.contents);
    if (req.key !== KEY) return reply({ok: false, error: 'wrong key'});
    if (req.action === 'ping') return reply({ok: true, version: SCRIPT_VERSION});
    if (req.action === 'trash') {
      // Only an old release zip of the same version, never versions.json or anything else.
      const old = DriveApp.getFileById(req.id);
      if (req.id === req.json_id || !ZIP_NAME.test(old.getName())) {
        return reply({ok: false, error: 'not a release zip: ' + old.getName()});
      }
      old.setTrashed(true);  // goes to Drive's Trash (restorable for 30 days)
      return reply({ok: true, name: old.getName()});
    }
    if (req.action === 'read') {
      return reply({ok: true, content: DriveApp.getFileById(req.id).getBlob().getDataAsString('UTF-8')});
    }
    if (req.action === 'write') {
      DriveApp.getFileById(req.id).setContent(req.content);  // same file, same ID
      return reply({ok: true});
    }
    if (req.action === 'begin') {
      // Open a Drive upload session; the window then sends the zip straight to Google's upload
      // servers (raw bytes, like a browser), instead of squeezing it through this script as text.
      if (!ZIP_NAME.test(req.name)) return reply({ok: false, error: 'not a release zip name: ' + req.name});
      const started = Date.now();
      const folder = req.folder || DriveApp.getFileById(req.json_id).getParents().next().getId();
      const res = UrlFetchApp.fetch(
        'https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&supportsAllDrives=true&fields=id', {
          method: 'post',
          contentType: 'application/json; charset=UTF-8',
          payload: JSON.stringify({name: req.name, parents: [folder], mimeType: 'application/zip'}),
          headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken(),
                    'X-Upload-Content-Type': 'application/zip',
                    'X-Upload-Content-Length': String(req.size)},
          muteHttpExceptions: true});
      const headers = res.getHeaders();
      const url = headers.Location || headers.location;
      if (!url) {
        return reply({ok: false, error: 'Drive upload session: HTTP ' + res.getResponseCode() + ' ' +
                      res.getContentText().slice(0, 300)});
      }
      return reply({ok: true, upload_url: url, folder: folder, ms: Date.now() - started});
    }
    if (req.action === 'share') {
      const started = Date.now();
      const file = DriveApp.getFileById(req.id);
      if (!ZIP_NAME.test(file.getName())) return reply({ok: false, error: 'not a release zip: ' + file.getName()});
      file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
      return reply({ok: true, ms: Date.now() - started});
    }
    if (req.action === 'upload') {  // the old way (script 2), kept so an older window still works
      const folder = req.folder ? DriveApp.getFolderById(req.folder)
                                : DriveApp.getFileById(req.json_id).getParents().next();
      const blob = Utilities.newBlob(Utilities.base64Decode(req.data), 'application/zip', req.name);
      const file = folder.createFile(blob);
      file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
      return reply({ok: true, id: file.getId()});
    }
    return reply({ok: false, error: 'unknown action'});
  } catch (err) {
    return reply({ok: false, error: String(err)});
  }
}

// Run this once from the editor (pick "authorize" above, then Run) if Google asks for permission:
// it lets the script use Drive and open Drive's upload page for the release window.
function authorize() {
  DriveApp.getRootFolder();
  UrlFetchApp.fetch('https://www.googleapis.com/discovery/v1/apis?name=drive', {muteHttpExceptions: true});
}

function reply(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
"""

SCRIPT_VERSION = 3  # bump with SCRIPT_TEMPLATE; the window asks to update an older deployed script
URL_RE = re.compile(r"^https://script\.google\.com/(?:a/[^/]+/)?macros/s/[\w-]+/exec$")


def new_key():
    return secrets.token_urlsafe(24)


def script_for(key):
    return SCRIPT_TEMPLATE.replace("__KEY__", key)


def is_script_url(text):
    return bool(URL_RE.match((text or "").strip()))


def folder_id_from(text):
    """Folder ID from a pasted Drive folder link (https://drive.google.com/drive/folders/<id>...)."""
    m = re.search(r"/folders/([\w-]{20,})", text or "")
    return m.group(1) if m else None


def _fetch_with_deadline(request, timeout, who="Apps Script"):
    """urlopen + read, but give up after `timeout` seconds in total (not per network read)."""
    box = {}

    def worker():
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                box["data"] = response.read()
        except BaseException as error:  # noqa: BLE001 - handed back to the caller below
            box["error"] = error
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise TimeoutError(f"{who} ไม่ตอบภายใน {timeout} วินาที")
    if "error" in box:
        raise box["error"]
    return box["data"]


class _Progress(io.BytesIO):
    """The zip as a request body that reports how much has been sent."""
    def __init__(self, data, callback):
        super().__init__(data)
        self.total, self.callback = len(data), callback

    def read(self, size=-1):
        chunk = super().read(size if size and size > 0 else 256 * 1024)
        if self.callback:
            self.callback(self.tell(), self.total)
        return chunk


class OldScript(RuntimeError):
    """The deployed Apps Script is older than this window (no 'begin'/'share' actions)."""


class DirectFailed(RuntimeError):
    """Sending straight to Google didn't work and no file was made, so the old way can be used instead."""


class Uploader:
    def __init__(self, url, key, on_retry=None):
        self.url, self.key = url.strip(), key
        self.on_retry = on_retry  # told when a call got no answer and is sent again

    def _call(self, payload, timeout=180, tries=1):
        """Small calls are sent again when Google doesn't answer in time: now and then a request to
        Apps Script stalls with no answer at all, and the same request sent again answers in a second."""
        for attempt in range(1, tries + 1):
            try:
                return self._call_once(payload, timeout)
            except (TimeoutError, socket.timeout) as error:
                if attempt == tries:
                    raise TimeoutError(f"Apps Script ไม่ตอบ ลอง {tries} ครั้ง ครั้งละ {timeout} วินาที") from error
                if self.on_retry:
                    self.on_retry(f"Apps Script ไม่ตอบใน {timeout} วินาที ส่งใหม่ (ครั้งที่ {attempt + 1}/{tries}) ...")
            except urllib.error.URLError as error:
                if not isinstance(error.reason, (TimeoutError, socket.timeout)) or attempt == tries:
                    raise
                if self.on_retry:
                    self.on_retry(f"Apps Script ไม่ตอบใน {timeout} วินาที ส่งใหม่ (ครั้งที่ {attempt + 1}/{tries}) ...")

    def _call_once(self, payload, timeout):
        body = json.dumps(dict(payload, key=self.key)).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        # Apps Script answers with a redirect; urllib follows it with a GET, which is what it expects.
        try:
            raw = _fetch_with_deadline(request, timeout)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise RuntimeError(
                    f"HTTP {error.code}: Google ไม่ยอมให้เรียก Web app นี้ แก้ที่ script.google.com > Deploy > "
                    "Manage deployments > แก้ (รูปดินสอ) ให้ Execute as: Me และ Who has access: Anyone "
                    "(ไม่ใช่ 'Anyone with Google account') > Deploy แล้วใช้ URL ที่ลงท้าย /exec "
                    "(ถ้าเป็นบัญชีบริษัท/โรงเรียน ผู้ดูแลอาจปิดตัวเลือก Anyone ไว้)") from None
            if error.code == 404:
                raise RuntimeError("HTTP 404: ไม่พบ Web app นี้ ตรวจว่าคัดลอก URL ครบ และยัง deploy อยู่") from None
            raise
        try:
            result = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise RuntimeError("Apps Script ไม่ได้ตอบกลับมาเป็นข้อมูล ตรวจว่า deploy เป็น Web app และ "
                               "Who has access เป็น Anyone") from None
        if not result.get("ok"):
            raise RuntimeError(f"Apps Script: {result.get('error')}")
        return result

    def ping(self):
        """The deployed script's version (1 for the first script, which didn't report one)."""
        return int(self._call({"action": "ping"}, timeout=8, tries=3).get("version") or 1)

    def trash(self, file_id, json_id):
        return self._call({"action": "trash", "id": file_id, "json_id": json_id}, timeout=30, tries=2).get("name")

    def read_text(self, file_id, timeout=15):
        return self._call({"action": "read", "id": file_id}, timeout=timeout, tries=2)["content"]

    def write_text(self, file_id, data):
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        self._call({"action": "write", "id": file_id, "content": text}, timeout=30, tries=2)  # same content again is harmless

    def upload_direct(self, name, data, json_id, folder_id=None, progress=None, say=None):
        """Script 3: ask the script for a Drive upload session, PUT the raw zip to it, then share it.
        Returns (file_id, folder_id). `say` gets one line per step with its time."""
        say = say or (lambda text: None)
        started = time.time()
        payload = {"action": "begin", "name": name, "json_id": json_id, "size": len(data)}
        if folder_id:
            payload["folder"] = folder_id
        try:
            session = self._call(payload, timeout=15, tries=2)
        except RuntimeError as error:
            if "unknown action" in str(error):
                raise OldScript(str(error)) from None
            raise DirectFailed(f"ขอเปิดช่องอัปโหลดไม่ได้: {error}") from None
        except Exception as error:  # noqa: BLE001 - timeout or network
            raise DirectFailed(f"ขอเปิดช่องอัปโหลดไม่ได้: {error}") from None
        say(f"เปิดช่องอัปโหลดกับ Google ({time.time() - started:.1f} วินาที)")

        started = time.time()
        request = urllib.request.Request(
            session["upload_url"], data=_Progress(data, progress), method="PUT",
            headers={"Content-Type": "application/zip", "Content-Length": str(len(data))})
        try:
            raw = _fetch_with_deadline(request, 300, "Google Drive")
            result = json.loads(raw.decode("utf-8"))
        except Exception as error:  # noqa: BLE001 - an unfinished upload session leaves no file behind
            raise DirectFailed(f"ส่ง zip ไม่สำเร็จ: {error}") from None
        seconds = max(time.time() - started, 0.001)
        say(f"ส่ง {len(data) / 1024 / 1024:.2f} MB ถึง Google ({seconds:.1f} วินาที, "
            f"{len(data) / 1024 / 1024 / seconds:.2f} MB/s)")

        started = time.time()
        self._call({"action": "share", "id": result["id"]}, timeout=20, tries=3)
        say(f"แชร์แบบ Anyone with the link ({time.time() - started:.1f} วินาที)")
        return result["id"], session.get("folder")

    def upload_zip(self, name, data, json_id, folder_id=None):
        payload = {"action": "upload", "name": name, "json_id": json_id,
                   "data": base64.b64encode(data).decode("ascii")}
        if folder_id:
            payload["folder"] = folder_id
        return self._call(payload)["id"]

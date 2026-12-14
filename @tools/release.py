# -*- coding: utf-8 -*-
"""Build a ThunderTiel release zip and add it to versions.json on Google Drive.

Lives in the repo's @tools/ folder, next to the "ThunderTiel" add-on folder it zips:
double-click @tools/release.bat (or the Update Release.exe built by build_update_release_exe.bat).
Modeled on Spider-tools/@tools/release.py; versions.json has the same format:
    [{"filename": "ThunderTiel_v1.0.3", "file_id": "<Drive ID of the zip>", "version": "1.0.3"}, ...]
newest first. The zip holds one folder, ThunderTiel/, with __init__.py inside.
Any Python 3.8+ works (release.bat falls back to Blender's bundled Python).

    release.bat                  # interactive: version -> zip -> upload -> versions.json
    release.bat --build-only     # only build the zip
    release.bat --publish-only   # zip already uploaded: only add it to versions.json

See @tools/RELEASE.md for the full guide (Thai).
"""
import argparse
import ast
import fnmatch
import hashlib
import io
import json
import os
import re
import stat
import sys
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

def addon_next_to(folder):
    """The "ThunderTiel" add-on beside this @tools folder (repo layout)."""
    folder = Path(folder).resolve()
    for candidate in (folder.parent / "ThunderTiel", folder.parent):
        if (candidate / "__init__.py").is_file():
            return candidate
    return folder.parent / "ThunderTiel"


def documents_dir():
    """The real Documents folder, also when Windows moved it into OneDrive (e.g. OneDrive\\เอกสาร)."""
    if os.name == "nt":
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # CSIDL_PERSONAL
                return Path(buf.value)
        except Exception:  # noqa: BLE001
            pass
    return Path.home() / "Documents"


DEFAULT_SOURCE = addon_next_to(Path(__file__).resolve().parent)
# Working files stay outside the add-on folder so they never end up in a release zip.
DIST_DIR = documents_dir() / "ThunderTiel releases"
CONFIG_PATH = DIST_DIR / "release_config.json"
ADDON_ROOT = "ThunderTiel"  # folder name inside the zip (the updater requires one add-on root)
RELEASE_PREFIX = "ThunderTiel_v"

# Never shipped in a release zip.
EXCLUDE_DIRS = {"__pycache__", ".git", ".github", ".vscode", ".idea", ".pytest_cache"}
EXCLUDE_FILES = ["*.pyc", "*.pyo", "desktop.ini", "Thumbs.db", ".DS_Store", "FolderIcon-*.ico",
                 "*.blend1", "*.blend2", "AGENTS.md", ".gitignore", ".gitattributes", "*.orig", "*.rej",
                 "*.exe", "*.spec"]
EXCLUDE_PATHS = ["release.py", "release.bat", "tools"]  # release tools live in the repo's @tools/ folder

# bl_info "version": (1, 0, 2); any number of parts.
VERSION_RE = re.compile(r'("version"\s*:\s*\()([\d\s,]*\d[\d\s,]*)(\))')


# ---------------------------------------------------------------- helpers

def say(text=""):
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"), flush=True)


def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        answer = ""
    return answer or default


def fail(text):
    say(f"\n[ผิดพลาด] {text}")
    sys.exit(1)


def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(config):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def parse_version(text):
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+){2,3})\s*", text or "")
    if not m:
        fail(f"เวอร์ชันต้องเป็นรูปแบบ 1.0.3 (ได้ '{text}')")
    return tuple(int(x) for x in m.group(1).split("."))


def version_tuple(match):
    return tuple(int(x) for x in match.group(2).replace(" ", "").strip(",").split(","))


def vstr(version):
    return ".".join(str(x) for x in version)


def next_version(current, published):
    """The next patch version after the newer of bl_info and the newest published one: 1.0.2 -> 1.0.3."""
    known = [current] + [tuple(int(x) for x in v.split(".")) for v in published if re.fullmatch(r"\d+(\.\d+)*", v)]
    base = list(max(known))
    while len(base) < 3:
        base.append(0)
    base[-1] += 1
    while vstr(base) in published:
        base[-1] += 1
    return tuple(base)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- source / version

def read_version(source):
    text = (source / "__init__.py").read_text(encoding="utf-8-sig")
    m = VERSION_RE.search(text)
    if not m:
        fail(f'หา "version": (...) ใน bl_info ของ {source / "__init__.py"} ไม่เจอ')
    return version_tuple(m)


def write_version(source, version):
    path = source / "__init__.py"
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")  # bytes decode keeps CRLF/LF exactly as they are
    new_text, count = VERSION_RE.subn(
        lambda m: m.group(1) + ", ".join(str(x) for x in version) + m.group(3), text, count=1)
    if count != 1:
        fail("แก้เลขเวอร์ชันใน bl_info ไม่ได้")
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + new_text.encode("utf-8"))


def read_json_file_id(source, required=True):
    """The Drive ID of versions.json the add-on's updater reads (JSON_FILE_ID in ThunderTiel/updater.py)."""
    text = (source / "updater.py").read_text(encoding="utf-8-sig")
    m = re.search(r'^JSON_FILE_ID\s*=\s*["\']([\w-]*)["\']', text, re.M)
    if not m:
        fail("หา JSON_FILE_ID ใน updater.py ไม่เจอ")
    if not drive_id_from(m.group(1)):
        if not required:
            return None
        fail("ยังไม่ได้ใส่ JSON_FILE_ID ใน ThunderTiel/updater.py\n"
             "  ใส่ file ID ของ versions.json บน Google Drive (แชร์แบบ Anyone with the link) ก่อน")
    return drive_id_from(m.group(1))


# ---------------------------------------------------------------- zip

def is_excluded(rel):
    parts = PurePosixPath(rel).parts
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return True
    low = rel.casefold()
    if any(low == p or low.startswith(p + "/") for p in EXCLUDE_PATHS):
        return True
    return any(fnmatch.fnmatch(parts[-1].casefold(), pat.casefold()) for pat in EXCLUDE_FILES)


def collect_files(source):
    files = []
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for name in sorted(filenames):
            full = Path(dirpath) / name
            rel = full.relative_to(source).as_posix()
            if not is_excluded(rel) and full.is_file() and not full.is_symlink():
                files.append((rel, full))
    return files


def build_zip(source, zip_path):
    files = collect_files(source)
    if not any(rel == "__init__.py" for rel, _ in files):
        fail(f"ไม่พบ __init__.py ใน {source}")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel, full in files:
            mtime = time.localtime(max(full.stat().st_mtime, 315532800))  # zip can't store < 1980
            info = zipfile.ZipInfo(f"{ADDON_ROOT}/{rel}", date_time=mtime[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(info, full.read_bytes())
    data = buffer.getvalue()
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    zip_path.write_bytes(data)
    return data, len(files)


def load_updater_validator(source):
    """Run the very same check the add-on runs before installing an update."""
    text = (source / "updater.py").read_text(encoding="utf-8-sig")
    tree = ast.parse(text)
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_validate_update_zip"]
    if not funcs:
        return None
    module = ast.Module(body=funcs, type_ignores=[])
    scope = {"zipfile": zipfile, "io": io, "stat": stat, "ast": ast, "PurePosixPath": PurePosixPath,
             "RuntimeError": RuntimeError}
    exec(compile(module, "updater.py", "exec"), scope)
    return scope["_validate_update_zip"]


def validate_zip(source, data, version):
    validator = load_updater_validator(source)
    if validator is None:
        say("  (ไม่พบ _validate_update_zip ใน updater.py ข้ามการตรวจแบบ updater)")
    else:
        try:
            validator(data)
        except Exception as error:  # noqa: BLE001 - show any reason the updater would reject it
            fail(f"zip ไม่ผ่านการตรวจของ updater: {error}")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        init = zf.read(f"{ADDON_ROOT}/__init__.py").decode("utf-8-sig")
        m = VERSION_RE.search(init)
        found = version_tuple(m) if m else None
        if found != version:
            fail(f"เวอร์ชันใน zip ({found}) ไม่ตรงกับ {vstr(version)}")
        bad = [n for n in zf.namelist() if is_excluded(n[len(ADDON_ROOT) + 1:])]
        if bad:
            fail("มีไฟล์ที่ไม่ควรอยู่ใน zip: " + ", ".join(bad))


# ---------------------------------------------------------------- Google Drive

def drive_id_from(text):
    text = (text or "").strip()
    for pattern in (r"/d/([\w-]{20,})", r"[?&]id=([\w-]{20,})", r"^([\w-]{20,})$"):
        m = re.search(pattern, text)
        if m:
            return m.group(1)
    return None


def download_drive_file(file_id, timeout=60):
    """Download a public 'anyone with the link' file the same way the add-on does."""
    errors = []
    for url in (f"https://drive.google.com/uc?export=download&id={file_id}",
                f"https://drive.usercontent.google.com/download?id={file_id}&export=download&authuser=0"):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except Exception as error:  # noqa: BLE001
            errors.append(f"{url}: {error}")
    raise RuntimeError("; ".join(errors))


def parse_versions(raw):
    data = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw)
    if not isinstance(data, list) or any(
            not isinstance(e, dict) or any(not isinstance(e.get(k), str) or not e[k]
                                           for k in ("filename", "file_id", "version"))
            for e in data):
        raise ValueError("versions.json ต้องเป็น list ของ {filename, file_id, version}")
    return data


def dump_versions(entries):
    return (json.dumps(entries, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_in_place(path, data):
    """Overwrite the same file (no delete / rename) so Google Drive keeps its file ID."""
    with open(path, "r+b") as handle:
        handle.seek(0)
        handle.write(data)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())


# ---------------------------------------------------------------- steps

def find_drive_dir():
    """Look for the 'ThunderTiel' folder of Google Drive for desktop (usually G:\\My Drive)."""
    roots = [Path.home() / "My Drive", Path.home() / "Google Drive"]
    if os.name == "nt":
        for letter in "GHIJKLMNOPQRSTUVWXYZDEF":
            for name in ("My Drive", "ไดรฟ์ของฉัน"):
                roots.append(Path(f"{letter}:\\") / name)
    for root in roots:
        try:
            for folder in (root / "ThunderTiel", root / "thundertiel"):
                if (folder / "versions.json").is_file():
                    return folder
        except OSError:
            continue
    return None


def resolve_drive_dir(args, config):
    if args.drive_dir is not None:
        value = args.drive_dir.strip()
        config["drive_dir"] = str(Path(value).expanduser().resolve()) if value else ""
        save_config(config)
    elif "drive_dir" in config:
        value = config["drive_dir"]
    else:
        found = find_drive_dir()
        value = str(found) if found else ""
        if found:
            say(f"  เจอโฟลเดอร์ Google Drive: {found}")
            config["drive_dir"] = value
            save_config(config)
    if not value:
        return None
    path = Path(value).expanduser().resolve()
    if not path.is_dir():
        fail(f"ไม่พบโฟลเดอร์ Drive: {path}\n  (แก้ด้วย --drive-dir \"G:\\My Drive\\ThunderTiel\" หรือ --drive-dir \"\" เพื่อเลิกใช้)")
    return path


def load_current_versions(drive_dir, json_id):
    if drive_dir and (drive_dir / "versions.json").is_file():
        local = drive_dir / "versions.json"
        say(f"  อ่าน versions.json จาก {local}")
        return parse_versions(local.read_bytes())
    say("  ดาวน์โหลด versions.json จาก Google Drive ...")
    try:
        return parse_versions(download_drive_file(json_id, timeout=20))
    except Exception as error:  # noqa: BLE001
        fail(f"โหลด versions.json ไม่ได้: {error}")


def choose_version(args, source, versions):
    current = read_version(source)
    published = {e["version"].strip() for e in versions}
    if args.version:
        target = parse_version(args.version)
    elif args.publish_only:
        target = current
    else:
        default = next_version(current, published)
        if args.yes:
            target = default
        else:
            say(f"\nเวอร์ชันใน bl_info ตอนนี้: {vstr(current)}"
                + ("  (มีใน versions.json แล้ว)" if vstr(current) in published else ""))
            target = parse_version(ask("เวอร์ชันที่จะออก", vstr(default)))
    if vstr(target) in published and not args.publish_only:
        if args.yes or ask(f"{vstr(target)} มีใน versions.json แล้ว จะออกซ้ำแทนของเดิมไหม? (y/n)", "n").lower() != "y":
            fail(f"เวอร์ชัน {vstr(target)} ออกไปแล้ว ใช้ --version เพื่อตั้งเลขอื่น")
    if target != current:
        if args.publish_only:
            fail(f"--publish-only ใช้เวอร์ชันใน bl_info ({vstr(current)}) เท่านั้น")
        write_version(source, target)
        say(f"  แก้ bl_info version: {vstr(current)} -> {vstr(target)}")
    return target, target != current


def get_uploaded_id(args, zip_name, drive_dir):
    if args.file_id:
        file_id = drive_id_from(args.file_id)
        if not file_id:
            fail(f"อ่าน file ID จาก '{args.file_id}' ไม่ได้")
        return file_id
    say("")
    if drive_dir:
        say(f"ไฟล์ {zip_name} อยู่ในโฟลเดอร์ Drive แล้ว รอให้ Google Drive sync ขึ้นเสร็จ (ไอคอนติ๊กเขียว)")
        say("จากนั้นคลิกขวาที่ไฟล์ > Share > Copy link")
    else:
        say(f"อัปโหลด {zip_name} เข้าโฟลเดอร์ 'ThunderTiel' ใน Google Drive")
        say("จากนั้นคลิกขวาที่ไฟล์ > Share > Copy link")
    while True:
        file_id = drive_id_from(ask("วางลิงก์หรือ file ID ของ zip ที่อัปโหลด (ว่าง = ยกเลิก)"))
        if file_id:
            return file_id
        if ask("ไม่ได้ใส่ลิงก์ ยกเลิกเลยไหม? (y/n)", "y").lower() == "y":
            fail("ยกเลิก zip สร้างแล้วแต่ยังไม่ได้แก้ versions.json (รันใหม่ด้วย --publish-only)")


def verify_upload(args, file_id, zip_data):
    if args.skip_verify:
        say("  ข้ามการตรวจดาวน์โหลด (--skip-verify)")
        return
    expected = sha256(zip_data)
    while True:
        say("  ตรวจว่าดาวน์โหลด zip จากลิงก์ได้แบบเดียวกับที่ updater ทำ ...")
        try:
            remote = download_drive_file(file_id)
            if sha256(remote) == expected:
                say("  ดาวน์โหลดได้ และเป็นไฟล์เดียวกับที่ build ✔")
                return
            problem = ("ได้หน้าเว็บแทนไฟล์ (ไฟล์อาจยังไม่ได้แชร์แบบ Anyone with the link)"
                       if remote.lstrip()[:1] == b"<" else "ไฟล์บน Drive ไม่ตรงกับ zip ที่เพิ่ง build")
        except Exception as error:  # noqa: BLE001
            problem = f"ดาวน์โหลดไม่ได้: {error}"
        say(f"  [!] {problem}")
        choice = ask("ลองใหม่ (r) / ข้ามแล้วไปต่อ (s) / ยกเลิก (q)", "r").lower()
        if choice == "s":
            return
        if choice == "q" or args.yes:
            fail("ยกเลิก ยังไม่ได้แก้ versions.json")


def publish(versions, version, file_id, drive_dir, json_id, remote_write=None):
    """Put the new entry on top of versions.json. remote_write(data) updates it straight on Drive."""
    filename = f"{RELEASE_PREFIX}{vstr(version)}"
    entry = {"filename": filename, "file_id": file_id, "version": vstr(version)}
    entries = [e for e in versions if e["version"].strip() != vstr(version)]
    entries.insert(0, entry)
    data = dump_versions(entries)
    parse_versions(data)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (DIST_DIR / f"versions.backup-{stamp}.json").write_bytes(dump_versions(versions))
    (DIST_DIR / "versions.json").write_bytes(data)

    if remote_write:
        remote_write(data)
        say("  อัปเดต versions.json บน Drive แล้ว (เขียนทับไฟล์เดิม file ID จึงไม่เปลี่ยน)")
        return True
    target = drive_dir / "versions.json" if drive_dir else None
    if target and target.is_file():
        write_in_place(target, data)
        say(f"  อัปเดต {target} แล้ว (เขียนทับไฟล์เดิม file ID บน Drive จึงไม่เปลี่ยน)")
        return True
    say("")
    say(f"  versions.json ใหม่อยู่ที่ {DIST_DIR / 'versions.json'}")
    say("  ขั้นต่อไป (ห้ามลบแล้วอัปโหลดใหม่ เพราะ file ID จะเปลี่ยนและ updater จะหาไฟล์ไม่เจอ):")
    say("    1. เปิด Google Drive > โฟลเดอร์ ThunderTiel > คลิกขวา versions.json")
    say("    2. File information > Manage versions > Upload new version")
    say(f"    3. เลือกไฟล์ {DIST_DIR / 'versions.json'}")
    say(f"    (ไฟล์ที่ต้องแทนคือ https://drive.google.com/file/d/{json_id}/view)")
    return False


def verify_feed(args, json_id, version, synced):
    if args.skip_verify:
        return
    if not synced:
        ask("\nอัปโหลด versions.json เสร็จแล้วกด Enter เพื่อตรวจ (หรือ Ctrl+C เพื่อจบ)")
    while True:
        say("  ตรวจ versions.json บน Drive (สิ่งที่ add-on จะเห็น) ...")
        try:
            online = parse_versions(download_drive_file(json_id, timeout=20))
            if any(e["version"].strip() == vstr(version) for e in online):
                say(f"  updater เห็นเวอร์ชัน {vstr(version)} แล้ว ✔")
                return
            say("  [!] ยังไม่เห็นเวอร์ชันใหม่ (Drive อาจยัง sync ไม่เสร็จ)")
        except Exception as error:  # noqa: BLE001
            say(f"  [!] ตรวจไม่ได้: {error}")
        if args.yes or ask("ลองใหม่ (r) / จบ (q)", "r").lower() != "r":
            say("  ข้ามได้ ลองกด ปุ่มอัปเดต (ไอคอนลูกศร) ใน Top Bar ของ Blender ภายหลัง")
            return
        time.sleep(5)


# ---------------------------------------------------------------- main

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="Build and publish a ThunderTiel release to Google Drive.")
    parser.add_argument("--source", help="โฟลเดอร์ add-on ที่จะ zip (ค่าเริ่มต้น: โฟลเดอร์ ThunderTiel ข้างโฟลเดอร์ Tools นี้)")
    parser.add_argument("--drive-dir", help="โฟลเดอร์ 'ThunderTiel' ของ Google Drive for desktop "
                                            "(หาเองอัตโนมัติ; ใส่ \"\" เพื่อเลิกใช้)")
    parser.add_argument("--version", help="ตั้งเวอร์ชันเอง เช่น 1.0.3 (ค่าเริ่มต้น: เลขท้ายของเวอร์ชันล่าสุด +1)")
    parser.add_argument("--file-id", help="ลิงก์หรือ file ID ของ zip ที่อัปโหลดแล้ว (ไม่ต้องถาม)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build-only", action="store_true", help="สร้าง zip อย่างเดียว ไม่แตะ versions.json")
    mode.add_argument("--publish-only", action="store_true", help="ไม่ build ใหม่ ใช้ zip ที่สร้างไว้แล้ว")
    parser.add_argument("--skip-verify", action="store_true", help="ไม่ตรวจดาวน์โหลดจาก Drive")
    parser.add_argument("-y", "--yes", action="store_true", help="ไม่ถามคำถาม (ใช้ค่าเริ่มต้น)")
    args = parser.parse_args(argv)

    config = load_config()
    # The add-on beside this script wins, so a moved/copied @tools folder just works.
    fallback = DEFAULT_SOURCE if (DEFAULT_SOURCE / "__init__.py").is_file() else config.get("source") or DEFAULT_SOURCE
    source = Path(args.source or fallback).expanduser().resolve()
    if args.source:
        config["source"] = str(source)
        save_config(config)
    if not (source / "__init__.py").is_file():
        fail(f"ไม่พบ add-on ที่ {source}")
    drive_dir = resolve_drive_dir(args, config)
    json_id = read_json_file_id(source, required=not args.build_only)

    say(f"ThunderTiel release\n  source : {source}\n  Drive  : {drive_dir or '(อัปโหลดเองผ่านเว็บ)'}")
    versions = load_current_versions(drive_dir, json_id) if json_id else []
    version, bumped = choose_version(args, source, versions)
    zip_name = f"{RELEASE_PREFIX}{vstr(version)}.zip"
    out_dir = drive_dir or DIST_DIR

    if args.publish_only:
        zip_path = next((p for p in (out_dir / zip_name, DIST_DIR / zip_name) if p.is_file()), None)
        if not zip_path:
            fail(f"ไม่พบ {zip_name} ใน {out_dir}")
        zip_data = zip_path.read_bytes()
        validate_zip(source, zip_data, version)
        say(f"\nใช้ zip เดิม: {zip_path}")
    else:
        zip_path = out_dir / zip_name
        if zip_path.exists() and not args.yes and drive_dir and \
                ask(f"{zip_path} มีอยู่แล้ว เขียนทับไหม? (y/n)", "n").lower() != "y":
            fail("ยกเลิก")
        say(f"\nสร้าง {zip_name} ...")
        zip_data, count = build_zip(source, zip_path)
        validate_zip(source, zip_data, version)
        say(f"  {count} ไฟล์, {len(zip_data) / 1024 / 1024:.2f} MB -> {zip_path}  ✔ ผ่านการตรวจของ updater")

    if args.build_only:
        say("\nเสร็จ (--build-only) ยังไม่ได้แก้ versions.json")
    else:
        file_id = get_uploaded_id(args, zip_name, drive_dir)
        verify_upload(args, file_id, zip_data)
        synced = publish(versions, version, file_id, drive_dir, json_id)
        verify_feed(args, json_id, version, synced)
        say(f"\nออก ThunderTiel {vstr(version)} เรียบร้อย")

    if bumped:
        say(f"\nแก้เลขเวอร์ชันใน {source / '__init__.py'} เป็น {vstr(version)} แล้ว (รีสตาร์ท Blender เพื่อให้เห็นเลขใหม่)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("\nยกเลิก")
        sys.exit(1)

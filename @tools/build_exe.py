# -*- coding: utf-8 -*-
"""Build the portable "Update Release.exe" (the window version of release.bat) into this @tools folder.

Run through build_update_release_exe.bat. Building needs a normal Windows Python 3.8+ with tkinter (python.org);
PyInstaller is installed for the current user if missing. The finished .exe needs no Python:
it finds the add-on in the "ThunderTiel" folder next to this @tools folder, wherever it is.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
TARGETS = {
    "release": ("Update Release", "release_gui.py", "ดับเบิลคลิก '{exe}' ในโฟลเดอร์ @tools เพื่อออก release (ไม่ต้องมี Python)"),
}

BUSY = "\n'{exe}' ยังเปิดอยู่ ปิดหน้าต่างโปรแกรมนี้ก่อน แล้วดับเบิลคลิกไฟล์ bat อีกครั้ง"


def in_use(exe):
    """True when the old .exe is still running (Windows locks a running .exe against writing)."""
    if not exe.exists():
        return False
    try:
        with open(exe, "r+b"):
            return False
    except PermissionError:
        return True


def main():
    name, script, hint = TARGETS["release"]
    if sys.platform != "win32":
        sys.exit("ต้องรันบน Windows")
    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.exit("Python ตัวนี้ไม่มี tkinter ติดตั้ง Python จาก python.org (ติ๊ก tcl/tk) แล้วลองใหม่")
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("ติดตั้ง PyInstaller ...", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "--upgrade", "pyinstaller"])

    # Build in a temp folder (not in OneDrive / the repo), then copy only the .exe back here.
    target = TOOLS / f"{name}.exe"
    if in_use(target):
        sys.exit(BUSY.format(exe=target.name))
    work = Path(tempfile.mkdtemp(prefix="thundertiel_exe_"))
    try:
        print("สร้าง .exe (ใช้เวลาประมาณ 1 นาที) ...", flush=True)
        subprocess.check_call([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", name,
            "--paths", str(TOOLS), "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
            "--specpath", str(work), str(TOOLS / script)])
        try:
            shutil.copy2(work / "dist" / target.name, target)
        except PermissionError:
            sys.exit(BUSY.format(exe=target.name))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\nเสร็จ: {target}")
    print(hint.format(exe=target.name))


if __name__ == "__main__":
    main()

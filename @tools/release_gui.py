# -*- coding: utf-8 -*-
"""Window version of release.bat: build a ThunderTiel release zip and publish it to versions.json.

Uses the same steps as release.py (same zip rules, same updater check, same versions.json
handling). Run it directly with Python, or build "Update Release.exe" with build_update_release_exe.bat.
Portable: the .exe finds the add-on in the "ThunderTiel" folder next to its own @tools folder.
"""
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))

import release as rel  # noqa: E402
import drive_upload as du  # noqa: E402

FROZEN = getattr(sys, "frozen", False)
TITLE = "Update Release"
# One tab per add-on that can be released from this window (same window as Spider-tools/@tools).
PROJECTS = ("ThunderTiel",)


THEMES = {
    "light": {"bg": "#eef0f4", "card": "#ffffff", "field": "#f6f7f9", "button": "#eceef2", "hover": "#e0e3e9",
              "border": "#dde1e8", "fg": "#1d2129", "muted": "#6b7280", "accent": "#2563eb",
              "accent_hover": "#1d4ed8", "accent_fg": "#ffffff", "ok": "#15803d", "err": "#dc2626", "warn": "#a16207"},
    "dark": {"bg": "#16171b", "card": "#202228", "field": "#292c33", "button": "#2f323a", "hover": "#3a3e48",
             "border": "#33363f", "fg": "#e6e8ee", "muted": "#9aa0ad", "accent": "#4f8cff",
             "accent_hover": "#6a9dff", "accent_fg": "#ffffff", "ok": "#4ade80", "err": "#f87171", "warn": "#facc15"},
}
FONT = "Leelawadee UI"  # Windows' Thai UI font; Tk falls back to another font elsewhere


def windows_dark_mode():
    """Follow Windows' app theme the first time (Settings > Personalization > Colors)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except Exception:  # noqa: BLE001
        return False


class ReleaseError(Exception):
    pass


def _fail(text):
    raise ReleaseError(text)


rel.fail = _fail  # release.py calls fail() for every problem; show it in the window instead of exiting


def default_source(config):
    # The add-on beside the .exe / script first, so the @tools folder can be moved or copied anywhere.
    here = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
    for value in (rel.addon_next_to(here), config.get("source")):
        if value and (Path(value) / "__init__.py").is_file():
            return Path(value)
    return None


def open_url(url):
    """Open a link in the default browser. webbrowser can silently do nothing inside a windowed .exe."""
    if os.name == "nt":
        try:
            os.startfile(url)  # noqa: S606 - same as clicking the link in Explorer
            return True
        except OSError:
            pass
        try:
            subprocess.Popen(["rundll32", "url.dll,FileProtocolHandler", url])
            return True
        except OSError:
            pass
    try:
        import webbrowser
        return webbrowser.open(url)
    except Exception:  # noqa: BLE001
        return False


def open_in_explorer(path):
    path = Path(path)
    if os.name == "nt":
        if path.is_file():
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))  # noqa: S606


class App:
    def __init__(self, root):
        self.root = root
        self.queue = queue.Queue()
        self.busy = False
        self.config = rel.load_config()
        self.versions = []
        self.json_id = None
        self.zip_data = None
        self.zip_version = None
        self.zip_path = None
        self.published_version = None
        self.uploaded = {}  # version -> Drive file ID uploaded in this window (never upload twice)
        self.zip_folder = None  # Drive folder of versions.json, learnt on the first upload
        self.script_version = None  # version of the script deployed on script.google.com
        self.progress = ""

        root.title(TITLE)
        root.minsize(760, 680)
        root.geometry("860x820")
        for name in ("TkDefaultFont", "TkTextFont", "TkFixedFont", "TkMenuFont"):
            try:
                tk.font.nametofont(name).configure(family=FONT, size=10)
            except Exception:  # noqa: BLE001
                pass

        self.source_var = tk.StringVar(value=str(default_source(self.config) or ""))
        self.version_var = tk.StringVar()
        self.current_var = tk.StringVar(value="-")
        self.latest_var = tk.StringVar(value="-")
        self.link_var = tk.StringVar()
        self.skip_verify = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="")
        self.upload_var = tk.StringVar()
        self.step2_hint = tk.StringVar()
        self.step2_title = tk.StringVar()
        self.dark = tk.BooleanVar(value=self.config.get("dark", windows_dark_mode()))
        project = self.config.get("project")
        self.project = project if project in PROJECTS else PROJECTS[0]
        self.tabs = {}
        self.style = ttk.Style(self.root)

        self._build_ui()
        self.apply_theme()
        self.update_mode()
        self.root.after(100, self._poll)
        self.reload(startup=True)

    # ------------------------------------------------------------ layout
    def _card(self, parent, row, title, badge=None, action=None):
        """A rounded-looking panel with a header (optional step number and a button on the right)."""
        card = ttk.Frame(parent, style="Card.TFrame", padding=(16, 12, 16, 14))
        card.grid(row=row, column=0, sticky="nsew", pady=(0, 10))
        card.columnconfigure(0, weight=1)
        head = ttk.Frame(card)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        if badge:
            ttk.Label(head, text=badge, style="Badge.TLabel", width=2, anchor="center").pack(side="left", padx=(0, 10))
        if isinstance(title, tk.StringVar):
            ttk.Label(head, textvariable=title, style="CardTitle.TLabel").pack(side="left")
        else:
            ttk.Label(head, text=title, style="CardTitle.TLabel").pack(side="left")
        if action:
            ttk.Button(head, text=action[0], command=action[1], style="Small.TButton").pack(side="right")
        body = ttk.Frame(card)
        body.grid(row=1, column=0, sticky="nsew")
        card.rowconfigure(1, weight=1)
        return body

    def _tile(self, parent, column, caption, variable):
        tile = ttk.Frame(parent, style="Tile.TFrame", padding=(12, 8))
        tile.grid(row=0, column=column, sticky="ew", padx=(0, 10) if column == 0 else 0)
        ttk.Label(tile, text=caption, style="TileCap.TLabel").pack(anchor="w")
        ttk.Label(tile, textvariable=variable, style="TileVal.TLabel").pack(anchor="w")

    def _build_ui(self):
        main = ttk.Frame(self.root, style="App.TFrame", padding=(18, 14, 18, 10))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)

        header = ttk.Frame(main, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        titles = ttk.Frame(header, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text=TITLE, style="Title.TLabel").pack(anchor="w")
        tabs = ttk.Frame(titles, style="App.TFrame")
        tabs.pack(anchor="w", pady=(6, 0))
        for name in PROJECTS:
            tab = ttk.Button(tabs, text=name, command=lambda n=name: self.select_project(n))
            tab.pack(side="left", padx=(0, 6))
            self.tabs[name] = tab
        ttk.Checkbutton(header, text="Dark mode", variable=self.dark, command=self.toggle_theme,
                        style="App.TCheckbutton").pack(side="right", anchor="n", pady=(6, 0))

        paths = self._card(main, 1, "ตั้งค่า")
        paths.columnconfigure(1, weight=1)
        ttk.Label(paths, text="Add-on Path", style="Field.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Entry(paths, textvariable=self.source_var).grid(row=0, column=1, sticky="ew", padx=10)
        ttk.Button(paths, text="เลือก...", command=self.pick_source).grid(row=0, column=2, sticky="ew")
        ttk.Label(paths, text="Google Drive", style="Field.TLabel").grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.upload_label = ttk.Label(paths, textvariable=self.upload_var)
        self.upload_label.grid(row=1, column=1, sticky="w", padx=10, pady=(10, 0))
        ttk.Button(paths, text="ตั้งค่า...", command=self.setup_upload).grid(row=1, column=2, sticky="ew", pady=(10, 0))

        step1 = self._card(main, 2, "สร้าง zip", badge="1")
        step1.columnconfigure(0, weight=1)
        tiles = ttk.Frame(step1)
        tiles.grid(row=0, column=0, sticky="ew")
        tiles.columnconfigure((0, 1), weight=1, uniform="tile")
        self._tile(tiles, 0, "เวอร์ชันใน add-on ตอนนี้", self.current_var)
        self._tile(tiles, 1, "ล่าสุดใน versions.json", self.latest_var)
        row = ttk.Frame(step1)
        row.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        ttk.Label(row, text="เวอร์ชันที่จะออก", style="Field.TLabel").pack(side="left")
        ttk.Entry(row, textvariable=self.version_var, width=16, font=(FONT, 11)).pack(side="left", padx=10)
        self.build_btn = ttk.Button(row, text="สร้าง zip", command=self.build, style="Accent.TButton")
        self.build_btn.pack(side="right")
        self.open_btn = ttk.Button(row, text="เปิดโฟลเดอร์ zip", command=self.open_zip, state="disabled")
        self.open_btn.pack(side="right", padx=(0, 8))
        ttk.Button(row, text="โหลดใหม่", command=self.reload).pack(side="right", padx=(0, 8))

        self.step2 = step2 = self._card(main, 3, self.step2_title, badge="2")
        step2.columnconfigure(0, weight=1)
        ttk.Label(step2, textvariable=self.step2_hint, style="Hint.TLabel").grid(row=0, column=0, sticky="w")
        self.link_entry = ttk.Entry(step2, textvariable=self.link_var)
        self.link_entry.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        row = ttk.Frame(step2)
        row.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ttk.Checkbutton(row, text="ไม่ต้องตรวจดาวน์โหลดจาก Drive", variable=self.skip_verify).pack(side="left")
        self.publish_btn = ttk.Button(row, text="เผยแพร่", command=self.publish, style="Accent.TButton")
        self.publish_btn.pack(side="right")
        self.check_btn = ttk.Button(row, text="ตรวจ versions.json บน Drive อีกครั้ง",
                                    command=self.check_feed, state="disabled")
        self.check_btn.pack(side="right", padx=(0, 8))

        logf = self._card(main, 4, "บันทึก", action=("Clear Log", self.clear_log))
        main.rowconfigure(4, weight=1)
        logf.rowconfigure(0, weight=1)
        logf.columnconfigure(0, weight=1)
        self.log_box = ttk.Frame(logf, style="Log.TFrame", padding=1)
        self.log_box.grid(row=0, column=0, sticky="nsew")
        self.log = tk.Text(self.log_box, height=10, wrap="word", state="disabled", font=(FONT, 10),
                           padx=12, pady=10, spacing1=2, spacing3=2, relief="flat")
        scroll = ttk.Scrollbar(self.log_box, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        bottom = ttk.Frame(main, style="App.TFrame")
        bottom.grid(row=5, column=0, sticky="ew")
        self.busy_bar = ttk.Progressbar(bottom, mode="indeterminate", length=120, style="Busy.Horizontal.TProgressbar")
        ttk.Label(bottom, textvariable=self.status_var, style="Status.TLabel").pack(side="left")

    def select_project(self, name):
        """Switch the tab at the top. Each tab is one add-on to release."""
        if self.busy or name == self.project:
            return
        self.project = name
        self.config["project"] = name
        rel.save_config(self.config)
        self._style_tabs()
        self.reload()

    def _style_tabs(self):
        for name, tab in self.tabs.items():
            tab.configure(style="TabOn.TButton" if name == self.project else "Tab.TButton")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def toggle_theme(self):
        self.config["dark"] = self.dark.get()
        rel.save_config(self.config)
        self.apply_theme()

    def apply_theme(self):
        c = THEMES["dark" if self.dark.get() else "light"]
        self.root._thundertiel_dark = self.dark.get()  # right-click menu colours
        st = self.style
        st.theme_use("clam")
        # Most widgets sit on a card; the window background shows between the cards.
        st.configure(".", background=c["card"], foreground=c["fg"], fieldbackground=c["field"],
                     bordercolor=c["border"], lightcolor=c["card"], darkcolor=c["card"], troughcolor=c["field"],
                     selectbackground=c["accent"], selectforeground=c["accent_fg"], insertcolor=c["fg"],
                     focuscolor=c["accent"], font=(FONT, 10))
        st.configure("App.TFrame", background=c["bg"])
        st.configure("Card.TFrame", background=c["card"], bordercolor=c["border"], relief="solid", borderwidth=1)
        st.configure("Tile.TFrame", background=c["field"])
        st.configure("Log.TFrame", background=c["border"])
        st.configure("Title.TLabel", background=c["bg"], foreground=c["fg"], font=(FONT, 17, "bold"))
        st.configure("Subtitle.TLabel", background=c["bg"], foreground=c["muted"], font=(FONT, 10))
        st.configure("Status.TLabel", background=c["bg"], foreground=c["muted"], font=(FONT, 9))
        st.configure("CardTitle.TLabel", font=(FONT, 11, "bold"))
        st.configure("Badge.TLabel", background=c["accent"], foreground=c["accent_fg"], font=(FONT, 10, "bold"),
                     padding=(2, 0))
        st.configure("Field.TLabel", foreground=c["muted"])
        st.configure("TileCap.TLabel", background=c["field"], foreground=c["muted"], font=(FONT, 9))
        st.configure("TileVal.TLabel", background=c["field"], foreground=c["fg"], font=(FONT, 14, "bold"))
        st.configure("Hint.TLabel", foreground=c["muted"])
        st.configure("Ok.TLabel", foreground=c["ok"], font=(FONT, 10, "bold"))

        st.configure("TButton", background=c["button"], foreground=c["fg"], padding=(14, 6),
                     bordercolor=c["border"], lightcolor=c["button"], darkcolor=c["button"], relief="flat",
                     focusthickness=0)
        st.map("TButton", background=[("disabled", c["card"]), ("pressed", c["border"]), ("active", c["hover"])],
               lightcolor=[("disabled", c["card"]), ("active", c["hover"])],
               darkcolor=[("disabled", c["card"]), ("active", c["hover"])],
               foreground=[("disabled", c["muted"])])
        st.configure("Accent.TButton", background=c["accent"], foreground=c["accent_fg"], bordercolor=c["accent"],
                     lightcolor=c["accent"], darkcolor=c["accent"], font=(FONT, 10, "bold"), padding=(18, 6))
        st.map("Accent.TButton",
               background=[("disabled", c["field"]), ("pressed", c["accent_hover"]), ("active", c["accent_hover"])],
               lightcolor=[("disabled", c["field"]), ("active", c["accent_hover"])],
               darkcolor=[("disabled", c["field"]), ("active", c["accent_hover"])],
               bordercolor=[("disabled", c["border"])],
               foreground=[("disabled", c["muted"])])
        st.configure("Small.TButton", padding=(10, 2), font=(FONT, 9))
        st.configure("Tab.TButton", background=c["bg"], foreground=c["muted"], bordercolor=c["border"],
                     lightcolor=c["bg"], darkcolor=c["bg"], relief="solid", borderwidth=1, padding=(14, 4))
        st.map("Tab.TButton", background=[("active", c["hover"])], lightcolor=[("active", c["hover"])],
               darkcolor=[("active", c["hover"])], foreground=[("active", c["fg"])])
        st.configure("TabOn.TButton", background=c["accent"], foreground=c["accent_fg"], bordercolor=c["accent"],
                     lightcolor=c["accent"], darkcolor=c["accent"], font=(FONT, 10, "bold"), padding=(14, 4))
        st.map("TabOn.TButton", background=[("active", c["accent_hover"])],
               lightcolor=[("active", c["accent_hover"])], darkcolor=[("active", c["accent_hover"])])
        self._style_tabs()

        st.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"], insertcolor=c["fg"], padding=(8, 5),
                     bordercolor=c["border"], lightcolor=c["field"], darkcolor=c["field"])
        st.map("TEntry", bordercolor=[("focus", c["accent"])], lightcolor=[("focus", c["accent"])],
               fieldbackground=[("disabled", c["card"])], foreground=[("disabled", c["muted"])])
        for name, back in (("TCheckbutton", c["card"]), ("App.TCheckbutton", c["bg"])):
            st.configure(name, background=back, foreground=c["fg"], indicatorbackground=c["field"],
                         indicatorforeground=c["accent_fg"], upperbordercolor=c["border"],
                         lowerbordercolor=c["border"], focusthickness=0, indicatorsize=15,
                         indicatormargin=(0, 0, 8, 0))
            st.map(name, background=[("active", back)],
                   indicatorbackground=[("selected", c["accent"]), ("active", c["hover"])])
        st.configure("Vertical.TScrollbar", background=c["button"], troughcolor=c["field"], arrowcolor=c["muted"],
                     bordercolor=c["field"], lightcolor=c["button"], darkcolor=c["button"], gripcount=0)
        st.map("Vertical.TScrollbar", background=[("active", c["hover"])])
        st.configure("Busy.Horizontal.TProgressbar", background=c["accent"], troughcolor=c["border"],
                     bordercolor=c["bg"], lightcolor=c["accent"], darkcolor=c["accent"], thickness=4)

        self.root.configure(background=c["bg"])
        self.log.configure(background=c["field"], foreground=c["fg"], insertbackground=c["fg"],
                           selectbackground=c["accent"], selectforeground=c["accent_fg"],
                           highlightthickness=0, borderwidth=0)
        self.log.tag_configure("err", foreground=c["err"])
        self.log.tag_configure("ok", foreground=c["ok"])
        self.log.tag_configure("warn", foreground=c["warn"])

    # ------------------------------------------------------------ helpers
    def say(self, text="", tag=None):
        self.queue.put(("log", str(text), tag))

    def _poll(self):
        try:
            while True:
                kind, *payload = self.queue.get_nowait()
                if kind == "log":
                    text, tag = payload
                    self.log.configure(state="normal")
                    self.log.insert("end", text + "\n", tag or ())
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "call":
                    payload[0]()
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def ui(self, func):
        """Run func on the window thread."""
        self.queue.put(("call", func))

    def run(self, label, work):
        if self.busy:
            return
        self.busy = True
        self.progress = ""
        started = time.time()

        def tick():
            if self.busy:
                self.status_var.set(f"{label} ... {int(time.time() - started)} วินาที{self.progress}")
                self.root.after(1000, tick)
        tick()
        self.busy_bar.pack(side="right", pady=4)
        self.busy_bar.start(12)
        for b in (self.build_btn, self.publish_btn):
            b.configure(state="disabled")

        def target():
            rel.say = self.say
            try:
                work()
            except ReleaseError as error:
                self.say(f"[ผิดพลาด] {error}", "err")
                self.ui(lambda e=error: messagebox.showerror(TITLE, str(e)))
            except Exception as error:  # noqa: BLE001
                self.say(f"[ผิดพลาด] {type(error).__name__}: {error}", "err")
                self.ui(lambda e=error: messagebox.showerror(TITLE, f"{type(e).__name__}: {e}"))
            finally:
                def done():
                    self.busy = False
                    self.status_var.set("")
                    self.busy_bar.stop()
                    self.busy_bar.pack_forget()
                    for b in (self.build_btn, self.publish_btn):
                        b.configure(state="normal")
                self.ui(done)

        threading.Thread(target=target, daemon=True).start()

    def source(self):
        value = self.source_var.get().strip()
        if not value or not (Path(value) / "__init__.py").is_file():
            raise ReleaseError("เลือกโฟลเดอร์ add-on (โฟลเดอร์ที่มี __init__.py ของ ThunderTiel)")
        return Path(value).resolve()

    def drive_dir(self):
        return None  # the window uploads straight to Drive, or the zip is dragged into Drive by hand

    def remember(self):
        self.config["source"] = self.source_var.get().strip()
        rel.save_config(self.config)

    def uploader(self):
        """Direct upload (Apps Script) when it is set up and no Drive for desktop folder is given."""
        url, key = self.config.get("upload_url"), self.config.get("upload_key")
        if url and key:
            return du.Uploader(url, key, on_retry=self.say)
        return None

    def _check_script_version(self, uploader):
        try:
            started = time.time()
            version = uploader.ping()
            self.script_version = version
            self.say(f"สคริปต์บน script.google.com รุ่น {version} ({time.time() - started:.1f} วินาที)")
        except Exception:  # noqa: BLE001 - only a hint; reading/publishing report their own errors
            pass

    def update_mode(self):
        ready = bool(self.config.get("upload_url") and self.config.get("upload_key"))
        self.upload_var.set("✔ ตั้งค่าแล้ว อัปโหลดขึ้น Drive ให้เอง" if ready
                            else "ยังไม่ได้ตั้งค่า (ลาก zip ใส่ Drive เอง แล้ววางลิงก์ในข้อ 2)")
        self.upload_label.configure(style="Ok.TLabel" if ready else "Hint.TLabel")
        if ready:
            self.link_entry.grid_remove()  # no link to paste: the window uploads by itself
        else:
            self.link_entry.grid()
        if ready:
            self.step2_title.set("อัปโหลดขึ้น Drive แล้วเผยแพร่")
            self.step2_hint.set("กดปุ่มเดียว: อัปโหลด zip, แชร์แบบ Anyone with the link และอัปเดต versions.json ให้เอง")
            self.publish_btn.configure(text="อัปโหลดและเผยแพร่")
        else:
            self.step2_title.set("วางลิงก์ zip บน Drive แล้วเผยแพร่")
            self.step2_hint.set("ลาก zip ใส่โฟลเดอร์ ThunderTiel บนเว็บ Drive > คลิกขวา > Share > Copy link แล้ววางที่นี่ (Ctrl+V)")
            self.publish_btn.configure(text="เผยแพร่")

    def published(self):
        return {e["version"].strip() for e in self.versions}

    # ------------------------------------------------------------ actions
    def pick_source(self):
        path = filedialog.askdirectory(title="เลือกโฟลเดอร์ add-on ThunderTiel", initialdir=self.source_var.get() or None)
        if path:
            self.source_var.set(path)
            self.reload()

    def open_zip(self):
        if self.zip_path:
            open_in_explorer(self.zip_path)

    def reload(self, startup=False):
        self.update_mode()
        if startup and not self.source_var.get().strip():
            self.say("หาโฟลเดอร์ add-on ไม่เจอ กด 'เลือก...' ข้าง Add-on แล้วเลือกโฟลเดอร์ ThunderTiel (จำไว้ให้ครั้งต่อไป)")
            return

        def work():
            source, drive = self.source(), self.drive_dir()
            self.ui(self.remember)
            json_id = rel.read_json_file_id(source, required=False)
            uploader = self.uploader()
            if not json_id:
                versions = []
                self.say("ยังไม่ได้ใส่ JSON_FILE_ID (ลิงก์ versions.json) ใน ThunderTiel/updater.py "
                         "สร้าง zip ได้ แต่ยังเผยแพร่ไม่ได้", "warn")
            elif uploader:
                self.say("อ่าน versions.json ผ่านอัปโหลดตรง ...")
                started = time.time()
                try:
                    versions = rel.parse_versions(uploader.read_text(json_id, timeout=10))
                    self.say(f"อ่านแล้ว ({time.time() - started:.1f} วินาที)")
                except Exception as error:  # noqa: BLE001
                    self.say(f"อ่านผ่าน Apps Script ไม่ได้ ({error}) ใช้ versions.json สาธารณะบน Drive แทน", "err")
                    versions = rel.load_current_versions(None, json_id)
                threading.Thread(target=self._check_script_version, args=(uploader,), daemon=True).start()
            else:
                versions = rel.load_current_versions(drive, json_id)
            current = rel.read_version(source)
            self.json_id, self.versions = json_id, versions
            suggested = rel.vstr(rel.next_version(current, self.published()))
            latest = versions[0]["version"] if versions else "-"

            def show():
                self.current_var.set(rel.vstr(current))
                self.latest_var.set(latest)
                self.version_var.set(suggested)
            self.ui(show)
            mode = "(อัปโหลดตรง)" if uploader else "(ลาก zip ใส่เว็บ Drive เอง)"
            self.say(f"พร้อม  add-on: {source}  |  Drive: {mode}")
        self.run("กำลังอ่านข้อมูล", work)

    def build(self):
        try:
            version = rel.parse_version(self.version_var.get())
        except ReleaseError as error:
            messagebox.showerror(TITLE, str(error))
            return
        if rel.vstr(version) in self.published() and not messagebox.askyesno(
                TITLE, f"{rel.vstr(version)} มีใน versions.json แล้ว จะออกซ้ำแทนของเดิมไหม?"):
            return
        try:
            out_dir = self.drive_dir() or rel.DIST_DIR
        except ReleaseError as error:
            messagebox.showerror(TITLE, str(error))
            return
        zip_path = out_dir / f"{rel.RELEASE_PREFIX}{rel.vstr(version)}.zip"
        if zip_path.exists() and not messagebox.askyesno(TITLE, f"{zip_path.name} มีอยู่แล้ว เขียนทับไหม?"):
            return

        def work():
            source = self.source()
            current = rel.read_version(source)
            if version != current:
                rel.write_version(source, version)
                self.say(f"แก้ bl_info version: {rel.vstr(current)} -> {rel.vstr(version)}")
                self.ui(lambda: self.current_var.set(rel.vstr(version)))
            self.say(f"สร้าง {zip_path.name} ...")
            data, count = rel.build_zip(source, zip_path)
            rel.validate_zip(source, data, version)
            self.zip_data, self.zip_version, self.zip_path = data, version, zip_path
            self.say(f"{count} ไฟล์, {len(data) / 1024 / 1024:.2f} MB -> {zip_path}  ✔ ผ่านการตรวจของ updater")
            if self.uploader():
                self.say("ขั้นต่อไป: กด 'อัปโหลดและเผยแพร่' ในข้อ 2", "warn")
            elif self.drive_dir():
                self.say("ขั้นต่อไป: รอ Drive sync zip ขึ้นเสร็จ (ติ๊กเขียว) > คลิกขวา > Share > Copy link แล้ววางในช่องข้อ 2", "warn")
            else:
                self.say("ขั้นต่อไป: อัปโหลด zip เข้าโฟลเดอร์ ThunderTiel บนเว็บ Drive > Copy link แล้ววางในช่องข้อ 2", "warn")
            self.ui(lambda: self.open_btn.configure(state="normal"))
        self.run("กำลังสร้าง zip", work)

    def _zip_for_publish(self, source, drive):
        """The zip built in this window, or an existing zip for the version typed in (publish-only)."""
        version = rel.parse_version(self.version_var.get())
        if self.zip_data is not None and self.zip_version == version:
            return version, self.zip_data
        if rel.read_version(source) != version:
            raise ReleaseError(f"ยังไม่ได้สร้าง zip ของ {rel.vstr(version)} กด 'สร้าง zip' ก่อน")
        name = f"{rel.RELEASE_PREFIX}{rel.vstr(version)}.zip"
        path = next((p for p in ((drive or rel.DIST_DIR) / name, rel.DIST_DIR / name) if p.is_file()), None)
        if not path:
            raise ReleaseError(f"ไม่พบ {name} กด 'สร้าง zip' ก่อน")
        data = path.read_bytes()
        rel.validate_zip(source, data, version)
        self.say(f"ใช้ zip เดิม: {path}")
        self.zip_data, self.zip_version, self.zip_path = data, version, path
        return version, data

    def publish(self):
        if not self.json_id:
            messagebox.showerror(TITLE, "ใส่ JSON_FILE_ID (ลิงก์ versions.json บน Drive) ใน ThunderTiel/updater.py "
                                        "แล้วกดโหลดใหม่ก่อน")
            return
        uploader = self.uploader()
        file_id = None if uploader else rel.drive_id_from(self.link_var.get())
        if not uploader and not file_id:
            messagebox.showerror(TITLE, "วางลิงก์ Share ของ zip บน Drive ก่อน (หรือกด 'ตั้งค่า...' ข้างอัปโหลดตรง)")
            return
        skip = self.skip_verify.get()

        def work():
            nonlocal file_id
            begun = time.time()
            source, drive = self.source(), self.drive_dir()
            version, data = self._zip_for_publish(source, drive)
            if uploader and self.uploaded.get(version, (None, None))[1] == rel.sha256(data):
                file_id = self.uploaded[version][0]
                self.say(f"ใช้ zip ที่อัปโหลดไปแล้ว: https://drive.google.com/file/d/{file_id}/view")
            elif uploader:
                name = f"{rel.RELEASE_PREFIX}{rel.vstr(version)}.zip"
                self.say(f"อัปโหลด {name} ขึ้น Google Drive ...")
                file_id = self._upload(uploader, name, data)
                self.progress = ""
                self.uploaded[version] = (file_id, rel.sha256(data))
                self.say(f"อัปโหลดแล้ว แชร์แบบ Anyone with the link: https://drive.google.com/file/d/{file_id}/view")
                self.ui(lambda: self.link_var.set(f"https://drive.google.com/file/d/{file_id}/view"))
            if not skip:
                self.say("ตรวจว่าดาวน์โหลด zip จากลิงก์ได้แบบเดียวกับที่ updater ทำ ...")
                started = time.time()
                remote, error = b"", None
                for attempt in range(6 if uploader else 1):
                    try:
                        remote = rel.download_drive_file(file_id)
                        error = None
                        if rel.sha256(remote) == rel.sha256(data):
                            break
                    except Exception as exc:  # noqa: BLE001
                        error = exc
                    if uploader and attempt < 5:
                        time.sleep(3)  # a brand-new file can take a few seconds to be public
                if error is not None:
                    raise ReleaseError(f"ดาวน์โหลดจากลิงก์ไม่ได้: {error}\n(ลองใหม่อีกครั้ง หรือติ๊ก 'ไม่ต้องตรวจ')")
                if rel.sha256(remote) != rel.sha256(data):
                    if remote.lstrip()[:1] == b"<":
                        raise ReleaseError("ได้หน้าเว็บแทนไฟล์: ตั้งแชร์ zip เป็น 'Anyone with the link' แล้วกดเผยแพร่อีกครั้ง")
                    raise ReleaseError("ไฟล์บน Drive ไม่ตรงกับ zip ที่เพิ่งสร้าง (Drive อาจยัง sync ไม่เสร็จ) รอแล้วกดเผยแพร่อีกครั้ง")
                self.say(f"ดาวน์โหลดได้ และเป็นไฟล์เดียวกับที่สร้าง ✔ ({time.time() - started:.1f} วินาที)")
            # The zip(s) this version pointed to before; removed once versions.json points to the new one.
            old_ids = [e["file_id"] for e in self.versions
                       if e["version"].strip() == rel.vstr(version) and e["file_id"] != file_id]
            remote_write = (lambda text: uploader.write_text(self.json_id, text)) if uploader else None
            started = time.time()
            synced = rel.publish(self.versions, version, file_id, drive, self.json_id, remote_write)
            if uploader:
                self.say(f"เขียน versions.json แล้ว ({time.time() - started:.1f} วินาที)")
            self.versions = [e for e in self.versions if e["version"].strip() != rel.vstr(version)]
            self.versions.insert(0, {"filename": f"{rel.RELEASE_PREFIX}{rel.vstr(version)}",
                                     "file_id": file_id, "version": rel.vstr(version)})
            self.published_version = version
            self._remove_old(uploader, old_ids)
            self.ui(lambda: (self.latest_var.set(rel.vstr(version)), self.check_btn.configure(state="normal")))
            if synced and not skip and uploader:
                self._confirm_feed(uploader, version)
            elif synced and not skip:
                self._wait_feed(version, tries=12, tag=None)
            elif not synced:
                self.say("อัปโหลด versions.json แทนตัวเดิมแล้ว กด 'ตรวจ versions.json บน Drive อีกครั้ง'")
            self.say(f"ออก ThunderTiel {rel.vstr(version)} เรียบร้อย (รวม {time.time() - begun:.1f} วินาที)")
            self.say("Completed", "ok")
        self.run("กำลังเผยแพร่", work)

    UPDATE_SCRIPT = ("กด ตั้งค่า... > คัดลอกโค้ด > วางทับทั้งหมดใน script.google.com > Save > Deploy > Manage deployments > "
                     "รูปดินสอ > Version: New version > Deploy (URL เดิม) แล้วในหน้าแก้โค้ด เลือกฟังก์ชัน authorize "
                     "ด้านบน > Run > Allow")

    def _upload(self, uploader, name, data):
        """Upload the zip through the Apps Script (the zip goes through the script as text).
        The direct-to-Google upload is not used: it needs extra script permissions and only printed errors."""
        started = time.time()
        file_id = uploader.upload_zip(name, data, self.json_id, self.zip_folder)
        self.say(f"อัปโหลดเสร็จ ({time.time() - started:.1f} วินาที)")
        return file_id

    def _remove_old(self, uploader, old_ids):
        """Same version released again: move the zip(s) of the previous release to Drive's Trash."""
        for old in old_ids:
            link = f"https://drive.google.com/file/d/{old}/view"
            if not uploader:
                self.say(f"เวอร์ชันนี้เคยออกแล้ว ลบ zip เก่าบน Drive เองได้ที่ {link}")
                continue
            try:
                started = time.time()
                name = uploader.trash(old, self.json_id)
                self.say(f"ลบ zip เก่า {name} (ย้ายไปถังขยะของ Drive กู้คืนได้ 30 วัน) ✔ "
                         f"({time.time() - started:.1f} วินาที)")
            except Exception as error:  # noqa: BLE001
                if "unknown action" in str(error):
                    self.say(f"สคริปต์บน script.google.com เป็นรุ่นเก่า: {self.UPDATE_SCRIPT}", "err")
                self.say(f"ลบ zip เก่าไม่ได้ ({error}) ลบเองได้ที่ {link}", "err")

    def _confirm_feed(self, uploader, version):
        """Direct upload: read versions.json back through the script (instant), then one public check.
        The public copy that Blender downloads can lag a few minutes behind; no need to sit and wait for it."""
        try:
            online = rel.parse_versions(uploader.read_text(self.json_id))
            if any(e["version"].strip() == rel.vstr(version) for e in online):
                self.say(f"versions.json บน Drive มี {rel.vstr(version)} แล้ว ✔")
        except Exception as error:  # noqa: BLE001
            self.say(f"อ่าน versions.json กลับมาตรวจไม่ได้: {error}", "err")
        if not self._wait_feed(version, tries=1, quiet=True, tag=None):
            self.say("Blender อาจยังไม่เห็นเวอร์ชันใหม่ประมาณ 1-5 นาที (Google cache) ไม่ต้องรอ "
                     "กด ปุ่มอัปเดต (ไอคอนลูกศร) ใน Top Bar ของ Blender ภายหลังได้")

    def _wait_feed(self, version, tries, quiet=False, tag="ok"):
        for attempt in range(tries):
            self.say("ตรวจ versions.json บน Drive (สิ่งที่ add-on จะเห็น) ...")
            try:
                online = rel.parse_versions(rel.download_drive_file(self.json_id, timeout=20))
                if any(e["version"].strip() == rel.vstr(version) for e in online):
                    self.say(f"updater เห็นเวอร์ชัน {rel.vstr(version)} แล้ว ✔", tag)
                    return True
                self.say("ยังไม่เห็นเวอร์ชันใหม่ (Drive อาจยัง sync ไม่เสร็จ)")
            except Exception as error:  # noqa: BLE001
                self.say(f"ตรวจไม่ได้: {error}")
            if attempt + 1 < tries:
                time.sleep(10)
        if not quiet:
            self.say("ยังไม่เห็น ลองกด 'ตรวจ versions.json บน Drive อีกครั้ง' หรือ ปุ่มอัปเดต (ไอคอนลูกศร) ใน Top Bar ของ Blender ภายหลัง")
        return False

    def setup_upload(self):
        """One-time setup of direct upload: paste the generated script into script.google.com, deploy, paste the URL."""
        key = self.config.get("upload_key") or du.new_key()
        win = tk.Toplevel(self.root)
        win.title("ตั้งค่าอัปโหลดตรงขึ้น Google Drive")
        win.transient(self.root)
        win.configure(background=THEMES["dark" if self.dark.get() else "light"]["card"])
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        steps = (
            "ทำครั้งเดียว ใช้บัญชี Google ที่เป็นเจ้าของโฟลเดอร์ ThunderTiel (ฟรี ไม่ต้องสร้าง Google Cloud project)\n\n"
            "1. กด 'คัดลอกโค้ด' แล้วกด 'เปิด script.google.com' > New project\n"
            "2. ลบโค้ดเดิมในหน้าแก้โค้ดทั้งหมด วางโค้ดที่คัดลอก แล้วกด Save (รูปแผ่นดิสก์)\n"
            "3. Deploy > New deployment > รูปเฟือง > Web app\n"
            "    Execute as: Me   |   Who has access: Anyone   > Deploy\n"
            "4. กด Authorize access > เลือกบัญชี > ถ้าขึ้น 'Google hasn't verified this app' กด Advanced > Go to ... (unsafe) > Allow\n"
            "    (เป็นสคริปต์ของเราเอง Google แค่ยังไม่ได้ตรวจ)\n"
            "5. คัดลอก Web app URL (ลงท้าย /exec) มาวางด้านล่าง แล้วกด 'ทดสอบและบันทึก'\n\n"
            "เคยตั้งค่าแล้วและต้องอัปเดตโค้ด: คัดลอกโค้ด > วางทับใน script.google.com > Save > Deploy > "
            "Manage deployments > รูปดินสอ > Version: New version > Deploy (URL เดิม ไม่ต้องวางใหม่)\n"
            "แล้วในหน้าแก้โค้ด เลือกฟังก์ชัน authorize ที่แถบด้านบน > Run > Allow (ให้สิทธิ์เปิดช่องอัปโหลดของ Drive)\n\n"
            "เก็บ URL นี้ไว้คนเดียว โค้ดมีรหัสลับที่สร้างเฉพาะเครื่องนี้ ใช้ได้แค่อัปโหลด zip และแก้ versions.json")
        ttk.Label(frame, text=steps, justify="left").pack(anchor="w")
        buttons = ttk.Frame(frame)
        buttons.pack(anchor="w", pady=8)

        def copy_code():
            self.root.clipboard_clear()
            self.root.clipboard_append(du.script_for(key))
            copied.set("คัดลอกโค้ดแล้ว ✔")
        copied = tk.StringVar()
        ttk.Button(buttons, text="คัดลอกโค้ด", command=copy_code).pack(side="left")
        def open_script():
            url = "https://script.google.com/home/projects/create"
            if open_url(url):
                copied.set("เปิดเบราว์เซอร์แล้ว ✔")
            else:
                self.root.clipboard_clear()
                self.root.clipboard_append(url)
                copied.set("เปิดเบราว์เซอร์ไม่ได้ คัดลอกลิงก์ไว้แล้ว วางในเบราว์เซอร์ได้เลย")
        ttk.Button(buttons, text="เปิด script.google.com", command=open_script).pack(side="left", padx=6)
        ttk.Label(buttons, textvariable=copied, style="Ok.TLabel").pack(side="left", padx=6)
        url_var = tk.StringVar(value=self.config.get("upload_url", ""))
        row = ttk.Frame(frame)
        row.pack(fill="x")
        ttk.Label(row, text="Web app URL").pack(side="left")
        ttk.Entry(row, textvariable=url_var, width=70).pack(side="left", fill="x", expand=True, padx=6)
        result = tk.StringVar()
        ttk.Label(frame, textvariable=result, wraplength=640).pack(anchor="w", pady=(6, 0))

        def save():
            url = url_var.get().strip()
            if not du.is_script_url(url):
                result.set("URL ต้องเป็นแบบ https://script.google.com/macros/s/.../exec")
                return
            result.set("กำลังทดสอบ ...")
            win.update_idletasks()

            def test():
                try:
                    du.Uploader(url, key).ping()
                except Exception as error:  # noqa: BLE001
                    self.ui(lambda e=error: result.set(f"ยังใช้ไม่ได้: {e}"))
                    return

                def ok():
                    self.config["upload_url"], self.config["upload_key"] = url, key
                    rel.save_config(self.config)
                    self.say("ตั้งค่าอัปโหลดตรงเรียบร้อย ✔", "ok")
                    win.destroy()
                    self.reload()
                self.ui(ok)
            threading.Thread(target=test, daemon=True).start()
        bottom = ttk.Frame(frame)
        bottom.pack(fill="x", pady=(8, 0))
        ttk.Button(bottom, text="ทดสอบและบันทึก", command=save, style="Accent.TButton").pack(side="right")
        if self.config.get("upload_url"):
            def remove():
                if messagebox.askyesno(TITLE, "เลิกใช้อัปโหลดตรง?", parent=win):
                    self.config.pop("upload_url", None)
                    rel.save_config(self.config)
                    win.destroy()
                    self.reload()
            ttk.Button(bottom, text="เลิกใช้", command=remove).pack(side="right", padx=6)
        if "upload_key" not in self.config:  # keep the key even before the URL is saved, so the copied code stays valid
            self.config["upload_key"] = key
            rel.save_config(self.config)

    def check_feed(self):
        version = self.published_version
        if version:
            self.run("กำลังตรวจ versions.json", lambda: self._wait_feed(version, tries=1))


# Windows virtual-key codes, so the shortcuts also work with a Thai (or any non-English) keyboard layout,
# where Tk sees a Thai keysym instead of "v" and its built-in Ctrl+V does nothing.
_VK = {65: "all", 67: "copy", 86: "paste", 88: "cut"}
_KEYSYM = {"a": "all", "c": "copy", "v": "paste", "x": "cut"}


def _edit(widget, action):
    is_text = isinstance(widget, tk.Text)
    try:
        has_sel = bool(widget.tag_ranges("sel")) if is_text else widget.selection_present()
    except tk.TclError:
        has_sel = False
    readonly = is_text and str(widget.cget("state")) == "disabled"
    try:
        if action == "all":
            if is_text:
                widget.tag_add("sel", "1.0", "end-1c")
            else:
                widget.select_range(0, "end")
                widget.icursor("end")
        elif action in ("copy", "cut") and has_sel:
            text = widget.get("sel.first", "sel.last") if is_text else widget.selection_get()
            widget.clipboard_clear()
            widget.clipboard_append(text)
            if action == "cut" and not readonly:
                widget.delete("sel.first", "sel.last")
        elif action == "paste" and not readonly and str(widget.cget("state")) != "disabled":
            text = widget.clipboard_get()
            if has_sel:
                widget.delete("sel.first", "sel.last")
            widget.insert("insert", text.strip() if not is_text else text)
    except tk.TclError:  # empty clipboard / nothing selected
        pass
    return "break"


def _on_ctrl_key(event):
    action = _VK.get(event.keycode) if os.name == "nt" else None
    action = action or _KEYSYM.get((event.keysym or "").lower())
    return _edit(event.widget, action) if action else None


def _popup(event, root):
    widget = event.widget
    widget.focus_set()
    theme = THEMES["dark" if getattr(root, "_thundertiel_dark", False) else "light"]
    menu = tk.Menu(root, tearoff=0, background=theme["field"], foreground=theme["fg"],
                   activebackground=theme["accent"], activeforeground="#ffffff")
    for label, action in (("ตัด (Cut)", "cut"), ("คัดลอก (Copy)", "copy"), ("วาง (Paste)", "paste"),
                          (None, None), ("เลือกทั้งหมด (Select all)", "all")):
        if label is None:
            menu.add_separator()
        else:
            menu.add_command(label=label, command=lambda a=action: _edit(widget, a))
    menu.tk_popup(event.x_root, event.y_root)
    return "break"


def install_edit_bindings(root):
    """Ctrl+A/C/V/X, Shift+Insert, Ctrl+Insert and a right-click menu for every entry and the log."""
    for cls in ("TEntry", "Entry", "Text"):
        root.bind_class(cls, "<Control-KeyPress>", _on_ctrl_key, add=False)  # any layout (keycode)
        for letter, action in _KEYSYM.items():  # beat Tk's own <<Paste>> etc. so all paths behave the same
            for key in (letter, letter.upper()):
                root.bind_class(cls, f"<Control-Key-{key}>", lambda e, a=action: _edit(e.widget, a))
        root.bind_class(cls, "<Shift-Insert>", lambda e: _edit(e.widget, "paste"))
        root.bind_class(cls, "<Control-Insert>", lambda e: _edit(e.widget, "copy"))
        root.bind_class(cls, "<Button-3>", lambda e: _popup(e, root))


def main():
    root = tk.Tk()
    install_edit_bindings(root)
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

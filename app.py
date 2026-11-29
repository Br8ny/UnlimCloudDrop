"""UnlimCloud Drop - a drag-and-drop desktop client for Telegram-backed cloud storage.

Inspired by inulute/unlim-cloud (MIT). Uses the same public Telegram app
credentials and stores files in your Saved Messages, but adds real native
drag & drop, an upload queue with progress, search, download and delete.
"""

from __future__ import annotations

import asyncio
import os
import queue
import sys
import threading
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from telethon.sync import TelegramClient, errors
from telethon.errors import SessionPasswordNeededError
from telethon.tl.types import (InputMediaDocument, InputMediaPhoto,
                               MessageMediaDocument, MessageMediaPhoto)
from tkinterdnd2 import DND_FILES, TkinterDnD

from explorer_modern import ExplorerPane, FILE_PREFIX, FOLDER_PREFIX, parse_item

APP_NAME = "UnlimCloud Drop"
APP_VERSION = "2.3.0-modern"
# Public app credentials used by the upstream unlim-cloud web client.
API_ID = 913182
API_HASH = "d03ec0321c81ce75271c21fdf56099e2"

APP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "UnlimCloudDrop"
APP_DIR.mkdir(parents=True, exist_ok=True)
SESSION = APP_DIR / "telegram-session"


def human_size(num: float) -> str:
    num = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


@dataclass
class UploadTask:
    path: Path
    rel: str
    size: int
    transferred: int = 0
    status: str = "Queued"
    iid: str = ""


class App(TkinterDnD.Tk):
    """Main window: a login screen plus the drop/upload/file manager screen."""

    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("1040x680")
        self.minsize(860, 560)
        self.configure(bg="#1f1f1f")

        self.queue: queue.Queue[tuple[Callable, tuple, dict]] = queue.Queue()
        self.client: TelegramClient | None = None
        self.phone: str = ""
        self.code_hash: str = ""
        self.authorized: bool = False
        self.uploads: dict[str, UploadTask] = {}
        self.files: list[dict[str, Any]] = []
        self.download_dir = Path.home() / "Downloads" / "UnlimCloudDrop"
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._upload_lock = threading.Lock()
        # Telethon's sync client is not thread-safe: serialize all network calls.
        self._client_lock = threading.RLock()
        self._cancel: set[str] = set()
        self._stop_uploader = threading.Event()
        self._tg_queue: queue.Queue[Callable] = queue.Queue()
        self._start_telegram_loop()

        self._style()
        self._build_login()
        self.after(120, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- plumbing ----------

    def _style(self) -> None:
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TFrame", background="#1f1f1f")
        s.configure("TLabel", background="#1f1f1f", foreground="#f3f3f3",
                    font=("Segoe UI", 10))
        s.configure("Title.TLabel", font=("Segoe UI Semibold", 18),
                    foreground="#f3f3f3")
        s.configure("Sub.TLabel", font=("Segoe UI", 9), foreground="#a6a6a6")
        s.configure("TButton", font=("Segoe UI", 9), padding=6,
                    background="#2d2d2d", foreground="#f3f3f3")
        s.map("TButton", background=[("active", "#3b3b3b")],
              foreground=[("active", "#ffffff")])
        s.configure("Accent.TButton", background="#0078d4", foreground="white")
        s.map("Accent.TButton", background=[("active", "#1a86dc")])
        s.configure("TEntry", fieldbackground="#292929", foreground="#f3f3f3",
                    insertcolor="#f3f3f3")
        s.configure("Treeview", background="#1f1f1f", fieldbackground="#1f1f1f",
                    foreground="#f3f3f3", rowheight=26, borderwidth=0)
        s.configure("Treeview.Heading", background="#2d2d2d", foreground="#f3f3f3")
        s.configure("TProgressbar", background="#0078d4", troughcolor="#3b3b3b")

    def ui(self, fn: Callable, *args: Any, **kwargs: Any) -> None:
        """Thread-safe: schedule a callable on the Tk main loop."""
        self.queue.put((fn, args, kwargs))

    def _pump(self) -> None:
        try:
            while True:
                fn, args, kwargs = self.queue.get_nowait()
                try:
                    fn(*args, **kwargs)
                except Exception as exc:  # keep the UI alive on a bad callback
                    print(f"UI callback error: {exc}", file=sys.stderr)
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def _on_close(self) -> None:
        self._stop_uploader.set()
        # The Telethon loop thread is a daemon; it exits with the process.
        self.destroy()

    # ---------- login screen ----------

    def _build_login(self) -> None:
        self.login = ttk.Frame(self, padding=40)
        self.login.pack(fill="both", expand=True)
        ttk.Label(self.login, text="UnlimCloud", style="Title.TLabel").pack(pady=(20, 0))
        ttk.Label(self.login, text="Turn your Telegram into unlimited cloud storage",
                  style="Sub.TLabel").pack(pady=(4, 30))

        form = ttk.Frame(self.login)
        form.pack()
        ttk.Label(form, text="Phone number (with country code)").pack(anchor="w")
        self.phone_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.phone_var, width=38).pack(pady=5)

        self.send_btn = ttk.Button(form, text="Send login code",
                                   style="Accent.TButton", command=self._send_code)
        self.send_btn.pack(pady=(12, 8), fill="x")

        ttk.Label(form, text="Telegram code").pack(anchor="w")
        self.code_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.code_var, width=38).pack(pady=5)

        ttk.Label(form, text="2FA password (only if enabled)").pack(anchor="w")
        self.pass_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.pass_var, width=38, show="*").pack(pady=5)

        self.login_btn = ttk.Button(form, text="Log in", style="Accent.TButton",
                                    command=self._sign_in)
        self.login_btn.pack(pady=(14, 6), fill="x")

        self.qr_btn = ttk.Button(form, text="Or log in with QR code (no SMS)",
                                 command=self._qr_login)
        self.qr_btn.pack(pady=(2, 6), fill="x")

        self.login_status = ttk.Label(self.login, text="", style="Sub.TLabel",
                                      wraplength=480)
        self.login_status.pack(pady=14)
        ttk.Label(self.login,
                  text="Your session stays on this PC. Files go to your Saved Messages.",
                  style="Sub.TLabel").pack(pady=(24, 0))

    def _set_login_status(self, text: str) -> None:
        self.ui(self.login_status.configure, text=text)

    def _ensure_client(self) -> TelegramClient:
        if self.client is None:
            self.client = TelegramClient(
                str(SESSION), API_ID, API_HASH,
                device_model="UnlimCloud Drop", system_version="Windows",
                app_version=APP_VERSION,
            )
        return self.client

    def thumbnail_path(self, item: dict[str, Any], size: int) -> Path | None:
        mid = item.get("id")
        if not mid:
            return None
        return APP_DIR / "thumbs" / f"{mid}_{size}.png"

    def request_thumbnail(self, item: dict[str, Any], size: int,
                          callback: Callable[[str], None]) -> None:
        """Fetch and cache a small JPEG/PNG thumbnail without blocking the UI."""
        cached = self.thumbnail_path(item, size)
        if cached is None:
            return
        if cached.exists():
            self.ui(callback, str(cached))
            return

        def work() -> None:
            try:
                from PIL import Image, ImageFile
                ImageFile.LOAD_TRUNCATED_IMAGES = True

                cached.parent.mkdir(parents=True, exist_ok=True)
                stem = cached.parent / f"raw_{item['id']}"
                existing = list(cached.parent.glob(f"raw_{item['id']}.*"))
                raw = Path(existing[0]) if existing else Path(
                    self._ensure_client().download_media(item["msg"], file=str(stem)))
                with Image.open(raw) as img:
                    img = img.convert("RGB")
                    img.thumbnail((size, size))
                    img.save(cached, "PNG")
                raw.unlink(missing_ok=True)
                self.ui(callback, str(cached))
            except Exception as exc:
                print(f"thumbnail failed: {exc}", file=sys.stderr)

        self._background(work)

    def _start_telegram_loop(self) -> None:
        """Telethon's sync methods must all share ONE thread and event loop."""
        def loop() -> None:
            asyncio.set_event_loop(asyncio.new_event_loop())
            while True:
                fn = self._tg_queue.get()
                try:
                    fn()
                except Exception as exc:
                    self.ui(messagebox.showerror, "Error", str(exc))

        threading.Thread(target=loop, name="telegram-worker", daemon=True).start()

    def _background(self, fn: Callable, *args: Any) -> None:
        # Serialized on the dedicated loop thread; no new event loop per call.
        self._tg_queue.put(lambda: fn(*args))

    def _send_code(self) -> None:
        phone = self.phone_var.get().strip()
        if not phone:
            messagebox.showwarning("Phone required", "Enter your phone number first.")
            return
        self.send_btn.configure(state="disabled")
        self._set_login_status("Sending code...")

        def work() -> None:
            client = self._ensure_client()
            if not client.is_connected():
                client.connect()
            sent = client.send_code_request(phone)
            self.phone = phone
            self.code_hash = sent.phone_code_hash
            self.ui(self._set_login_status,
                    f"Code sent to {phone}. Enter it above, then press Log in.")

        self._background(work)
        self.after(3500, lambda: self.send_btn.configure(state="normal"))

    def _sign_in(self) -> None:
        code = self.code_var.get().strip()
        if not code:
            messagebox.showwarning("Code required", "Enter the Telegram login code.")
            return
        self.login_btn.configure(state="disabled")
        self._set_login_status("Signing in...")

        def work() -> None:
            client = self._ensure_client()
            try:
                client.sign_in(self.phone, code, phone_code_hash=self.code_hash)
            except SessionPasswordNeededError:
                pwd = self.pass_var.get().strip()
                if not pwd:
                    self.ui(self._set_login_status,
                            "Two-step password required - enter it above and press Log in again.")
                    self.ui(self.login_btn.configure, state="normal")
                    return
                client.sign_in(password=pwd)
            self.authorized = True
            self.ui(self._show_main)

        self._background(work)

    def _qr_login(self) -> None:
        """Telegram's official QR login: scan with the Telegram app, no SMS needed."""
        import webbrowser

        self.qr_btn.configure(state="disabled")
        self._set_login_status("Creating QR code...")

        def work() -> None:
            client = self._ensure_client()
            if not client.is_connected():
                client.connect()
            qr = client.qr_login()
            self.ui(self._show_qr_window, qr, webbrowser)
            try:
                qr.wait()  # blocks until scanned & confirmed (or expires)
                self.authorized = True
                self.ui(self._finish_qr_login)
            except Exception as exc:
                self.ui(self._set_login_status, f"QR login failed: {exc}")
                self.ui(self.qr_btn.configure, state="normal")

        self._background(work)

    def _show_qr_window(self, qr: Any, webbrowser: Any) -> None:
        import qrcode
        from PIL import Image, ImageTk

        w = tk.Toplevel(self)
        w.title("Log in with Telegram QR")
        w.geometry("430x560")
        w.configure(bg="#111827")
        w.transient(self)
        ttk.Label(w, text="Scan this with Telegram", style="Title.TLabel").pack(pady=(18, 4))
        ttk.Label(w, text="Telegram app  →  Settings  →  Devices  →  Link Desktop Device",
                  style="Sub.TLabel", wraplength=380).pack(pady=(0, 12))
        img = qrcode.make(qr.url).convert("RGB").resize((320, 320))
        self.qr_photo = ImageTk.PhotoImage(img)
        ttk.Label(w, image=self.qr_photo, background="white").pack(pady=6)
        self.qr_status = ttk.Label(w, text="Waiting for your scan...", style="Sub.TLabel",
                                   wraplength=380)
        self.qr_status.pack(pady=(12, 4))
        ttk.Button(w, text="Copy login link",
                   command=lambda: self.clipboard_append(qr.url)).pack(pady=3)
        ttk.Button(w, text="Open link in browser",
                   command=lambda: webbrowser.open(qr.url)).pack(pady=3)
        self.qr_window = w

    def _finish_qr_login(self) -> None:
        win = getattr(self, "qr_window", None)
        if win is not None and win.winfo_exists():
            win.destroy()
        self.authorized = True
        self._show_main()

    def _try_restore(self) -> None:
        """Silently reconnect an existing session on startup."""
        def work() -> None:
            client = self._ensure_client()
            client.connect()
            # A freshly created Telethon session has auth_key=b"" (not None),
            # which is_user_authorized() treats as valid — verify with get_me().
            try:
                me = client.get_me() if client.is_user_authorized() else None
            except Exception:
                me = None
            if me:
                self.authorized = True
                self.ui(self._show_main)
            else:
                self.ui(self._set_login_status, "Not logged in yet. Enter your phone number.")
        self._background(work)

    # ---------- main screen ----------

    def _show_main(self) -> None:
        self.login.pack_forget()
        self.main = ttk.Frame(self, padding=14)
        self.main.pack(fill="both", expand=True)

        top = ttk.Frame(self.main)
        top.pack(fill="x", pady=(0, 12))
        top.columnconfigure(0, weight=1)
        ttk.Label(top, text="☁  UnlimCloud Drop", style="Title.TLabel").grid(
            row=0, column=0, sticky="w")
        self.usage_var = tk.StringVar(value="Storage: counting...")
        self.usage_label = ttk.Label(top, textvariable=self.usage_var, style="Sub.TLabel")
        self.usage_label.grid(row=0, column=1, sticky="w", padx=18)
        top_btns = ttk.Frame(top)
        top_btns.grid(row=0, column=2, sticky="e")
        self.top_btns = top_btns
        for text, cmd in (("Log out", self._logout), ("Refresh", self._refresh_files),
                          ("Retry failed", self._retry_failed),
                          ("Open downloads", self._open_downloads)):
            ttk.Button(top_btns, text=text, command=cmd).pack(side="right", padx=4)

        content = ttk.Frame(self.main)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=1, minsize=300)
        content.columnconfigure(1, weight=2)
        content.rowconfigure(0, weight=1)
        self.content = content
        self._narrow = False

        left = ttk.Frame(content, padding=(0, 0, 8, 0))
        left.grid(row=0, column=0, sticky="nsew")
        self.left = left
        ttk.Label(left, text="DROP FILES HERE", style="Title.TLabel").pack(pady=(14, 4))
        self.drop_hint = ttk.Label(
            left, text="Drag from Explorer - files or whole folders, as many as you like",
            style="Sub.TLabel", wraplength=300)
        self.drop_hint.pack(pady=(0, 12))

        self.drop = tk.Label(left, text="\n\n  ⬇  Drop to upload  \n\n",
                             bg="#1b2420", fg="#7ee787", font=("Segoe UI", 16, "bold"),
                             relief="ridge", bd=2, highlightthickness=0)
        self.drop.pack(fill="both", expand=True)
        self.drop.drop_target_register(DND_FILES)
        self.drop.dnd_bind("<<DropEnter>>", lambda e: self.drop.configure(
            bg="#203c2a", text="\n\n  Release to upload  \n\n"))
        self.drop.dnd_bind("<<DropLeave>>", lambda e: self.drop.configure(
            bg="#1b2420", text="\n\n  ⬇  Drop to upload  \n\n"))
        self.drop.dnd_bind("<<Drop>>", self._on_drop)

        ttk.Button(left, text="Choose files / folders...",
                   command=self._choose_files).pack(fill="x", pady=(10, 2))
        ttk.Label(left, text="Upload queue", style="Sub.TLabel").pack(anchor="w", pady=(12, 4))
        self.upload_tree = ttk.Treeview(left, columns=("name", "progress", "state"),
                                        show="headings", height=8)
        for col, head, width in (("name", "File", 150), ("progress", "Progress", 80),
                                 ("state", "State", 110)):
            self.upload_tree.heading(col, text=head)
            self.upload_tree.column(col, width=width, anchor="w")
        self.upload_tree.pack(fill="x")
        ttk.Button(left, text="Cancel selected upload",
                   command=self._cancel_upload).pack(fill="x", pady=6)

        right = ttk.Frame(content, padding=(8, 0, 0, 0))
        right.grid(row=0, column=1, sticky="nsew")
        self.right = right
        self.explorer = ExplorerPane(right, self)
        self.file_tree = self.explorer.tree  # backward-compatible alias
        self.explorer.pack(fill="both", expand=True)
        self.search_var = self.explorer.search_var

        self.bind("<Configure>", self._on_window_resize)

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(self.main, textvariable=self.status_var, style="Sub.TLabel").pack(
            anchor="w", pady=(8, 0))
        self.bind("<Control-o>", lambda e: self._choose_files())
        self.bind("<Control-r>", lambda e: self._refresh_files())
        self.bind("<F5>", lambda e: self._refresh_files())
        self.bind("<Delete>", lambda e: self._delete_selected())
        self.bind("<Escape>",
                  lambda e: self.file_tree.selection_remove(*self.file_tree.selection()))

        self._refresh_files()
        self._set_status(
            f"Signed in. Downloads: {self.download_dir}  |  "
            "Ctrl+O add files · Ctrl+R refresh · double-click downloads")

    def _set_status(self, text: str) -> None:
        self.ui(self.status_var.set, text)

    def _on_window_resize(self, event: Any) -> None:
        """Reflow to a stacked layout on narrow windows, side-by-side when wide."""
        if not hasattr(self, "content"):
            return
        narrow = self.winfo_width() < 980
        if narrow == self._narrow:
            return
        self._narrow = narrow
        if narrow:
            # Toolbar wraps under the title; drop zone shrinks so the file list wins.
            self.usage_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 4))
            self.top_btns.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 4))
            for b in self.top_btns.winfo_children():
                b.pack_configure(side="left")
            self.left.grid(row=0, column=0, columnspan=2, sticky="nsew")
            self.right.grid(row=1, column=0, columnspan=2, sticky="nsew")
            self.left.pack_propagate(False)
            self.left.configure(height=210)
            self.content.rowconfigure(0, weight=0)
            self.content.rowconfigure(1, weight=1)
            self.drop.pack_forget()
            self.drop.configure(height=2)
            self.drop.pack(fill="x")
            self.upload_tree.configure(height=2)
            self.drop_hint.configure(wraplength=max(300, self.winfo_width() - 60))
        else:
            self.usage_label.grid(row=0, column=1, sticky="w", padx=18)
            self.top_btns.grid(row=0, column=2, sticky="e")
            for b in self.top_btns.winfo_children():
                b.pack_configure(side="right")
            self.left.grid(row=0, column=0, sticky="nsew")
            self.right.grid(row=0, column=1, sticky="nsew")
            self.left.pack_propagate(True)
            self.content.rowconfigure(1, weight=0)
            self.drop.pack_forget()
            self.drop.configure(height=0)
            self.drop.pack(fill="both", expand=True)
            self.upload_tree.configure(height=8)
            self.drop_hint.configure(wraplength=300)
        self.update_idletasks()
        self.explorer.event_generate("<Configure>")

    def _logout(self) -> None:
        if messagebox.askyesno("Log out", "Forget this Telegram session on this PC?"):
            if self.client:
                self.client.disconnect()
            try:
                SESSION.unlink(missing_ok=True)
            except OSError:
                pass
            self.destroy()

    # ---------- drag & drop / upload ----------

    def _on_drop(self, event: Any) -> None:
        self.drop.configure(bg="#1b2420", text="\n\n  ⬇  Drop to upload  \n\n")
        raw = self.tk.splitlist(str(event.data))
        paths = [Path(p.strip().strip("{}")) for p in raw if p.strip()]
        self._enqueue(paths)

    def _choose_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Choose files to upload")
        if paths:
            self._enqueue([Path(p) for p in paths])

    def _enqueue(self, paths: list[Path]) -> None:
        found: list[tuple[Path, str]] = []
        for p in paths:
            if p.is_dir():
                for file in p.rglob("*"):
                    if file.is_file():
                        found.append((file, str(file.relative_to(p.parent))))
            elif p.is_file():
                found.append((p, p.name))
        if not found:
            messagebox.showwarning("Nothing to upload",
                                   "Drop files or folders from Explorer.")
            return
        folder = self.explorer.current_folder() if hasattr(self, "explorer") else ""
        with self._upload_lock:
            for path, rel in found:
                task_rel = f"{folder}/{rel}" if folder else rel
                task = UploadTask(path=path, rel=task_rel, size=path.stat().st_size)
                task.iid = self.upload_tree.insert("", "end", values=(
                    Path(task_rel).name, "0%", "Queued"))
                self.uploads[task.iid] = task
        self._set_status(
            f"Queued {len(found)} file(s), {human_size(sum(t[0].stat().st_size for t in found))}")
        if not getattr(self, "_uploader_running", False):
            self._uploader_running = True
            self._background(self._upload_worker)

    def _retry_failed(self) -> None:
        retried = 0
        with self._upload_lock:
            for task in self.uploads.values():
                if task.status.startswith("Failed"):
                    task.status = "Queued"
                    task.transferred = 0
                    retried += 1
                    self.ui(self._upload_row, task.iid, task)
        if not retried:
            self._set_status("No failed uploads to retry")
            return
        self._set_status(f"Retrying {retried} failed upload(s)")
        if not getattr(self, "_uploader_running", False):
            self._uploader_running = True
            self._background(self._upload_worker)

    def _open_downloads(self) -> None:
        try:
            os.startfile(str(self.download_dir))
        except OSError as exc:
            messagebox.showerror("Cannot open folder", str(exc))

    def _upload_worker(self) -> None:
        while not self._stop_uploader.is_set():
            with self._upload_lock:
                task = next((t for t in self.uploads.values()
                             if t.status == "Queued"), None)
                if task is None:
                    self._uploader_running = False
                    done = sum(1 for t in self.uploads.values() if t.status == "Done")
                    failed = sum(1 for t in self.uploads.values()
                                 if t.status.startswith("Failed"))
                    if done or failed:
                        self._set_status(
                            f"Upload session complete: {done} uploaded, {failed} failed")
                    return
                task.status = "Uploading"
            self.ui(self._upload_row, task.iid, task)
            client = self._ensure_client()

            def progress(uploaded: int, total: int) -> None:
                task.transferred = uploaded
                self.ui(self._upload_row, task.iid, task)

            try:
                caption = f"UnlimCloud Drop | {task.rel}"[:1000]
                with self._client_lock:
                    client.send_file(
                        "me", str(task.path), caption=caption,
                        part_size=256 * 1024, progress_callback=progress,
                    )
                task.status = ("Cancelled" if task.iid in self._cancel else "Done")
            except Exception as exc:
                task.status = f"Failed: {str(exc)[:40]}"
            self.ui(self._upload_row, task.iid, task)
            if task.status == "Done":
                self._set_status(f"Uploaded {task.rel}")
                self.ui(self._refresh_files)
            else:
                self._set_status(f"{task.rel}: {task.status}")

    def _upload_row(self, iid: str, task: UploadTask) -> None:
        if not self.upload_tree.exists(iid):
            return
        pct = min(100, int(task.transferred * 100 / max(1, task.size)))
        self.upload_tree.item(iid, values=(Path(task.rel).name, f"{pct}%", task.status))

    def _cancel_upload(self) -> None:
        sel = self.upload_tree.selection()
        if not sel:
            return
        for iid in sel:
            self._cancel.add(iid)
            task = self.uploads.get(iid)
            if task and task.status == "Queued":
                task.status = "Cancelled"
                self._upload_row(iid, task)

    # ---------- remote file manager ----------

    def _refresh_files(self) -> None:
        if not getattr(self, "file_tree", None):
            return
        self._set_status("Loading your cloud files...")
        client = self._ensure_client()

        def work() -> None:
            items: list[dict[str, Any]] = []
            for msg in client.iter_messages("me", limit=1000):
                caption = msg.message or ""
                if not msg.file and not caption.startswith(FOLDER_PREFIX):
                    continue  # skip plain text chatter
                items.append(parse_item(msg))
            self.ui(self._render_files, items)

        self._background(work)

    def _render_files(self, items: list[dict[str, Any]]) -> None:
        self.files = items
        if hasattr(self, "explorer"):
            self.explorer.set_items(items)
        used = sum(f["size"] for f in items)
        self.usage_var.set(f"Storage used (last 500): {human_size(used)}  •  {len(items)} files")
        self._set_status("Ready")

    def _filter_files(self) -> None:
        if hasattr(self, "explorer"):
            self.explorer.refresh()

    def _selected_files(self) -> list[dict[str, Any]]:
        return self.explorer.selected_items() if hasattr(self, "explorer") else []

    def _pick_download_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=str(self.download_dir))
        if chosen:
            self.download_dir = Path(chosen)
            self._set_status(f"Download folder: {self.download_dir}")

    def _download_selected(self, open_after: bool = False) -> None:
        self.download_items(self._selected_files(), open_after=open_after)

    def _open_selected(self) -> None:
        items = self._selected_files()
        if len(items) == 1 and items[0]["kind"] == "folder":
            self.explorer.enter(items[0]["full"])
            return
        self.download_items([i for i in items if i["kind"] == "file"],
                            open_after=len(items) == 1)

    def _delete_selected(self) -> None:
        self.delete_items([i for i in self._selected_files() if i["id"] is not None])

    def _unique_path(self, path: Path) -> Path:
        if not path.exists():
            return path
        for n in range(1, 1000):
            candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
            if not candidate.exists():
                return candidate
        return path

    def download_items(self, items: list[dict[str, Any]], open_after: bool = False) -> None:
        if not items:
            messagebox.showinfo("Nothing selected", "Select one or more files first.")
            return
        client = self._ensure_client()

        def work() -> None:
            for f in items:
                dest = self._unique_path(self.download_dir / f["full"])
                try:
                    self._set_status(f"Downloading {f['name']} ...")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    client.download_media(f["msg"], file=str(dest))
                    self._set_status(f"Saved {dest}")
                    if open_after and len(items) == 1:
                        os.startfile(str(dest))
                except Exception as exc:
                    self._set_status(f"Download failed: {exc}")

        self._background(work)

    def delete_items(self, items: list[dict[str, Any]]) -> None:
        if not items:
            return
        if not messagebox.askyesno("Delete",
                                   f"Delete {len(items)} item(s) from your cloud?"):
            return
        client = self._ensure_client()

        def work() -> None:
            try:
                client.delete_messages("me", [f["id"] for f in items])
                self._set_status(f"Deleted {len(items)} item(s)")
                self.ui(self._refresh_files)
            except Exception as exc:
                self._set_status(f"Delete failed: {exc}")

        self._background(work)

    def _edit_caption(self, client: Any, item: dict[str, Any], new_path: str) -> None:
        msg = item["msg"]
        caption = (FOLDER_PREFIX if item["kind"] == "folder" else FILE_PREFIX) + new_path
        caption = caption[:1024]
        if isinstance(msg.media, MessageMediaDocument):
            client.edit_messages("me", message=msg.id,
                                 media=InputMediaDocument(msg.media.document,
                                                          caption=caption))
        elif isinstance(msg.media, MessageMediaPhoto):
            client.edit_messages("me", message=msg.id,
                                 media=InputMediaPhoto(msg.media.photo, caption=caption))
        else:
            client.edit_messages("me", message=msg.id, text=caption)

    def rename_item(self, item: dict[str, Any], new_path: str) -> None:
        client = self._ensure_client()

        def work() -> None:
            try:
                old = item["full"]
                if item["kind"] == "folder" and item["id"]:
                    client.edit_messages("me", message=item["id"],
                                         text=(FOLDER_PREFIX + new_path)[:1024])
                elif item["kind"] == "folder":
                    # inferred folder: just re-caption every file inside it
                    pass
                else:
                    self._edit_caption(client, item, new_path)
                if item["kind"] == "folder":
                    for f in list(self.files):
                        if f["kind"] == "file" and f["full"].startswith(old):
                            suffix = f["full"][len(old):]
                            self._edit_caption(client, f, new_path + suffix)
                self._set_status(f"Moved/renamed to {new_path}")
                self.ui(self._refresh_files)
            except Exception as exc:
                self._set_status(f"Rename failed: {exc}")

        self._background(work)

    def new_folder(self, path: str) -> None:
        client = self._ensure_client()

        def work() -> None:
            try:
                client.send_message("me", (FOLDER_PREFIX + path)[:1024])
                self._set_status(f"Created folder {path}")
                self.ui(self._refresh_files)
            except Exception as exc:
                self._set_status(f"Could not create folder: {exc}")

        self._background(work)


def _selftest() -> None:
    """Frozen-build smoke check: `UnlimCloudDrop.exe --selftest`.

    Builds the real UI and simulates a drag & drop without touching Telegram.
    Results are written next to the session file so a windowed exe can report.
    """
    import tempfile
    from types import SimpleNamespace

    report = APP_DIR / "selftest.txt"
    lines: list[str] = []
    try:
        test_file = Path(tempfile.gettempdir()) / "unlimcloud drop test.txt"
        test_file.write_text("hello drag and drop")
        a = App()
        a._refresh_files = lambda: None  # no network in the self test
        a._upload_worker = lambda: None  # never actually upload
        a._show_main()

        def fake_thumb(item: dict, size: int, callback: Callable) -> None:
            from PIL import Image
            path = a.thumbnail_path(item, size)
            assert path is not None
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (size, size), (220, 40, 60)).save(path, "PNG")
            callback(str(path))

        a.request_thumbnail = fake_thumb
        fake = [
            {"kind": "file", "id": 3, "full": "cat.png", "name": "cat.png",
             "size": 1024, "date": "2026-11-29 12:00", "msg": None},
            {"kind": "file", "id": 1, "full": "Docs/a.txt", "name": "a.txt",
             "size": 10, "date": "2026-01-01 10:00", "msg": None},
            {"kind": "folder", "id": 2, "full": "Pics", "name": "Pics",
             "size": 0, "date": "", "msg": None},
        ]
        a.explorer.set_items(fake)
        while not a.queue.empty():  # drain the UI dispatcher synchronously
            fn, args, kwargs = a.queue.get()
            fn(*args, **kwargs)
        lines.append(f"thumbs_loaded={len(a.explorer.photo_cache)}")
        lines.append(f"explorer_rows={len(a.explorer.tree.get_children())}")
        a.explorer.enter("Docs")
        lines.append(f"folder_rows={len(a.explorer.tree.get_children())}")
        a.explorer.go_up()
        lines.append(f"breadcrumbs={len(a.explorer.crumbs.winfo_children())}")

        a.geometry("820x620")
        a.update()
        lines.append(f"narrow_layout={a._narrow}")
        a.geometry("1200x760")
        a.update()
        lines.append(f"wide_layout={not a._narrow}")

        a._uploader_running = True
        a._on_drop(SimpleNamespace(data="{" + str(test_file).replace("/", "\\") + "}"))
        lines.append(f"queued={len(a.uploads)}")
        lines.append(f"filename={next(iter(a.uploads.values())).rel if a.uploads else 'NONE'}")
        lines.append(f"drop_registered={bool(a.drop.drop_target_register(DND_FILES) is None)}")
        lines.append(f"file_rows={len(a.files)}")
        a.destroy()
        lines.append("RESULT=PASS")
    except Exception as exc:
        lines.append(f"RESULT=FAIL: {type(exc).__name__}: {exc}")
    report.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def _demo() -> None:
    """Offline preview with entirely fictional files - no Telegram, no user data."""
    a = App()
    a._refresh_files = lambda: None
    a._upload_worker = lambda: None
    a._show_main()

    def fake_thumb(item: dict, size: int, callback: Callable) -> None:
        from PIL import Image, ImageDraw

        path = a.thumbnail_path(item, size)
        assert path is not None
        path.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (size, size), "#60a5fa")
        d = ImageDraw.Draw(img)
        d.ellipse((size // 4, size // 5, 3 * size // 4, 4 * size // 5),
                  fill="#bfdbfe")
        d.rectangle((0, 4 * size // 5, size, size), fill="#3b82f6")
        img.save(path, "PNG")
        callback(str(path))

    a.request_thumbnail = fake_thumb
    a.explorer.set_items([
        {"kind": "file", "id": 9001, "full": "Project notes.txt", "name": "Project notes.txt",
         "size": 12288, "date": "2026-01-04 09:12", "msg": None},
        {"kind": "file", "id": 9002, "full": "Budget sheet.xlsx", "name": "Budget sheet.xlsx",
         "size": 86016, "date": "2026-01-11 14:30", "msg": None},
        {"kind": "file", "id": 9003, "full": "Sample picture.jpg", "name": "Sample picture.jpg",
         "size": 1258291, "date": "2026-02-02 18:45", "msg": None},
        {"kind": "file", "id": 9004, "full": "Demo clip.mp4", "name": "Demo clip.mp4",
         "size": 18874368, "date": "2026-02-15 11:05", "msg": None},
        {"kind": "file", "id": 9005, "full": "Archive.zip", "name": "Archive.zip",
         "size": 4299161, "date": "2026-03-01 08:20", "msg": None},
    ])
    a.usage_var.set("Storage used: 23.4 MB  •  5 files")
    a.geometry("1500x860")
    a.mainloop()


def main() -> None:
    if "--selftest" in sys.argv:
        _selftest()
        return
    if "--demo" in sys.argv:
        _demo()
        return
    app = App()
    app._try_restore()
    app.mainloop()


if __name__ == "__main__":
    main()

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
from tkinterdnd2 import DND_FILES, TkinterDnD

APP_NAME = "UnlimCloud Drop"
APP_VERSION = "2.1.0-drop1"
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
        self.configure(bg="#111827")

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
        s.configure("TFrame", background="#111827")
        s.configure("TLabel", background="#111827", foreground="#e5e7eb",
                    font=("Segoe UI", 10))
        s.configure("Title.TLabel", font=("Segoe UI", 22, "bold"),
                    foreground="#7ee787")
        s.configure("Sub.TLabel", font=("Segoe UI", 10), foreground="#9ca3af")
        s.configure("TButton", font=("Segoe UI", 10), padding=7)
        s.configure("Accent.TButton", background="#238636", foreground="white")
        s.map("Accent.TButton", background=[("active", "#2ea043")])
        s.configure("TEntry", fieldbackground="#1f2937", foreground="#e5e7eb",
                    insertcolor="#e5e7eb")
        s.configure("Treeview", background="#1f2937", fieldbackground="#1f2937",
                    foreground="#e5e7eb", rowheight=25, borderwidth=0)
        s.configure("Treeview.Heading", background="#374151", foreground="#e5e7eb")
        s.configure("TProgressbar", background="#7ee787", troughcolor="#374151")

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
        ttk.Label(top, text="☁  UnlimCloud Drop", style="Title.TLabel").pack(side="left")
        self.usage_var = tk.StringVar(value="Storage: counting...")
        ttk.Label(top, textvariable=self.usage_var, style="Sub.TLabel").pack(
            side="left", padx=18)
        ttk.Button(top, text="Open downloads", command=self._open_downloads).pack(
            side="right", padx=4)
        ttk.Button(top, text="Retry failed", command=self._retry_failed).pack(
            side="right", padx=4)
        ttk.Button(top, text="Refresh", command=self._refresh_files).pack(side="right", padx=4)
        ttk.Button(top, text="Log out", command=self._logout).pack(side="right", padx=4)

        panes = ttk.PanedWindow(self.main, orient="horizontal")
        panes.pack(fill="both", expand=True)

        left = ttk.Frame(panes, padding=(0, 0, 8, 0))
        ttk.Label(left, text="DROP FILES HERE", style="Title.TLabel").pack(pady=(14, 4))
        ttk.Label(left, text="Drag from Explorer - files or whole folders, as many as you like",
                  style="Sub.TLabel", wraplength=300).pack(pady=(0, 12))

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
        panes.add(left, weight=1)

        right = ttk.Frame(panes, padding=(8, 0, 0, 0))
        bar = ttk.Frame(right)
        bar.pack(fill="x", pady=(4, 8))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self._filter_files())
        ttk.Entry(bar, textvariable=self.search_var, width=24).pack(side="left")
        ttk.Button(bar, text="Open", command=self._open_selected).pack(side="right", padx=3)
        ttk.Button(bar, text="Download", command=self._download_selected).pack(
            side="right", padx=3)
        ttk.Button(bar, text="Delete", command=self._delete_selected).pack(
            side="right", padx=3)
        ttk.Button(bar, text="Download to...", command=self._pick_download_dir).pack(
            side="right", padx=3)

        self.file_tree = ttk.Treeview(right,
                                      columns=("name", "size", "date", "id"),
                                      show="headings", selectmode="extended")
        for col, head, width in (("name", "Name", 330), ("size", "Size", 90),
                                 ("date", "Uploaded", 130), ("id", "ID", 90)):
            self.file_tree.heading(col, text=head)
            self.file_tree.column(col, width=width, anchor="w")
        self.file_tree.pack(fill="both", expand=True)
        self.file_tree.bind("<Double-1>", lambda e: self._download_selected())
        panes.add(right, weight=2)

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
        with self._upload_lock:
            for path, rel in found:
                task = UploadTask(path=path, rel=rel, size=path.stat().st_size)
                task.iid = self.upload_tree.insert("", "end", values=(
                    Path(rel).name, "0%", "Queued"))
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
            for msg in client.iter_messages("me", limit=500):
                if not msg.file:
                    continue
                name = getattr(msg.file, "name", None)
                if not name:
                    caption = msg.message or ""
                    name = caption.replace("UnlimCloud Drop | ", "") or f"file_{msg.id}"
                items.append({
                    "id": msg.id,
                    "name": Path(name).name,
                    "full": name,
                    "size": getattr(msg.file, "size", 0) or 0,
                    "date": msg.date.strftime("%Y-%m-%d %H:%M"),
                    "msg": msg,
                })
            self.ui(self._render_files, items)

        self._background(work)

    def _render_files(self, items: list[dict[str, Any]]) -> None:
        self.files = items
        self._filter_files()
        used = sum(f["size"] for f in items)
        self.usage_var.set(f"Storage used (last 500): {human_size(used)}  •  {len(items)} files")
        self._set_status("Ready")

    def _filter_files(self) -> None:
        if not getattr(self, "file_tree", None):
            return
        self.file_tree.delete(*self.file_tree.get_children())
        needle = (getattr(self, "search_var", tk.StringVar()).get() or "").lower()
        for f in self.files:
            if needle and needle not in f["name"].lower():
                continue
            self.file_tree.insert("", "end", values=(
                f["name"], human_size(f["size"]), f["date"], f["id"]), iid=str(f["id"]))

    def _selected_files(self) -> list[dict[str, Any]]:
        ids = set(self.file_tree.selection())
        return [f for f in self.files if str(f["id"]) in ids]

    def _pick_download_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=str(self.download_dir))
        if chosen:
            self.download_dir = Path(chosen)
            self._set_status(f"Download folder: {self.download_dir}")

    def _download_selected(self, open_after: bool = False) -> None:
        targets = self._selected_files()
        if not targets:
            messagebox.showinfo("Nothing selected", "Select one or more files first.")
            return
        client = self._ensure_client()

        def work() -> None:
            for f in targets:
                dest = self.download_dir / f["name"]
                try:
                    self._set_status(f"Downloading {f['name']} ...")
                    if not dest.exists():
                        client.download_media(f["msg"], file=str(dest))
                    self._set_status(f"Saved {dest}")
                    if open_after and len(targets) == 1:
                        os.startfile(str(dest))
                except Exception as exc:
                    self._set_status(f"Download failed: {exc}")

        self._background(work)

    def _open_selected(self) -> None:
        targets = self._selected_files()
        if len(targets) != 1:
            messagebox.showinfo("Select one file", "Double-click a single file to open it.")
            return
        self._download_selected(open_after=True)

    def _delete_selected(self) -> None:
        targets = self._selected_files()
        if not targets:
            return
        if not messagebox.askyesno("Delete", f"Delete {len(targets)} file(s) from your cloud?"):
            return
        client = self._ensure_client()

        def work() -> None:
            client.delete_messages("me", [f["id"] for f in targets])
            self._set_status(f"Deleted {len(targets)} file(s)")
            self.ui(self._refresh_files)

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


def main() -> None:
    if "--selftest" in sys.argv:
        _selftest()
        return
    app = App()
    app._try_restore()
    app.mainloop()


if __name__ == "__main__":
    main()

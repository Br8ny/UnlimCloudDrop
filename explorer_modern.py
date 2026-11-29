"""Windows 11 Explorer-style file pane for UnlimCloud Drop.

Public surface used by app.py: tree, search_var, crumbs, refresh(), set_items(),
selected_items(), enter(), go_up(), current_folder(), photo_cache and <<Configure>>.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
import tkinter as tk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

FILE_PREFIX = "UnlimCloud Drop | "
FOLDER_PREFIX = "UnlimCloud Folder | "
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".webm"}


def is_image(name: str) -> bool:
    return Path(name).suffix.lower() in IMAGE_EXT


def parse_item(msg: Any) -> dict[str, Any]:
    caption = msg.message or ""
    if caption.startswith(FOLDER_PREFIX):
        full = caption[len(FOLDER_PREFIX):].strip().strip("/")
        return {"kind": "folder", "id": msg.id, "full": full,
                "name": full.split("/")[-1] or full, "size": 0,
                "date": msg.date.strftime("%Y-%m-%d %H:%M"), "msg": msg}
    if caption.startswith(FILE_PREFIX):
        full = caption[len(FILE_PREFIX):].strip().strip("/")
    else:
        full = getattr(msg.file, "name", None) or f"file_{msg.id}"
    return {"kind": "file", "id": msg.id, "full": full,
            "name": Path(full).name, "size": getattr(msg.file, "size", 0) or 0,
            "date": msg.date.strftime("%Y-%m-%d %H:%M"), "msg": msg}


def file_type(name: str) -> str:
    ext = Path(name).suffix.lower()
    known = {".txt": "Text Document", ".py": "Python File", ".pdf": "PDF Document",
             ".png": "PNG Image", ".jpg": "JPEG Image", ".jpeg": "JPEG Image",
             ".mp4": "MP4 Video", ".zip": "ZIP Archive", ".doc": "Word Document",
             ".docx": "Word Document", ".xls": "Excel Sheet", ".xlsx": "Excel Sheet"}
    if ext in known:
        return known[ext]
    return (mimetypes.guess_type(name)[0] or "application/octet-stream").split("/")[-1].upper()


def human_size(num: float) -> str:
    num = float(num or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


class ExplorerPane(ttk.Frame):
    """Command bar + address bar + navigation pane + details view + preview pane."""

    BG = "#1f1f1f"
    SURFACE = "#292929"
    SURFACE_2 = "#2d2d2d"
    TEXT = "#f3f3f3"
    ACCENT = "#0078d4"

    def __init__(self, master: Any, app: Any, **kwargs: Any) -> None:
        super().__init__(master, **kwargs)
        self.app = app
        self.items: list[dict[str, Any]] = []
        self.path: list[str] = []
        self.history: list[list[str]] = []
        self.sort_key = "name"
        self.sort_reverse = False
        self.row_items: dict[str, dict[str, Any]] = {}
        self.photo_cache: dict[tuple[str, int], ImageTk.PhotoImage] = {}
        self._thumb_pending: set[tuple[int, int]] = set()
        self._nav_updating = False
        self._preview_visible = True
        self._make_icons()
        self._style_widgets()
        self._build()
        self.bind("<Configure>", self._on_configure)

    # ---------- icons & styles ----------

    def _icon(self, color: str, glyph: str = "") -> ImageTk.PhotoImage:
        img = Image.new("RGB", (28, 28), self.SURFACE)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((3, 3, 24, 24), radius=4, fill=color, outline="#111")
        if glyph:
            d.text((8, 6), glyph, fill="#101010")
        return ImageTk.PhotoImage(img)

    def _make_icons(self) -> None:
        self.icon_folder = self._icon("#f7d774")
        self.icon_image = self._icon("#60a5fa", "▣")
        self.icon_video = self._icon("#c084fc", "▶")
        self.icon_doc = self._icon("#f87171", "▤")
        self.icon_zip = self._icon("#fbbf24", "▧")
        self.icon_code = self._icon("#7ee787", "<>")
        self.icon_file = self._icon("#9ca3af", "·")
        ph = Image.new("RGB", (170, 170), "#333333")
        pd = ImageDraw.Draw(ph)
        pd.rounded_rectangle((1, 1, 168, 168), radius=6, outline="#4a4a4a")
        pd.text((48, 80), "[image preview]", fill="#a6a6a6")
        self.preview_placeholder = ImageTk.PhotoImage(ph)

    def _icon_for(self, item: dict[str, Any]) -> ImageTk.PhotoImage:
        if item["kind"] == "folder":
            return self.icon_folder
        name = item["name"].lower()
        if is_image(name):
            return self.icon_image
        if Path(name).suffix.lower() in VIDEO_EXT:
            return self.icon_video
        if name.endswith((".zip", ".rar", ".7z", ".tar", ".gz")):
            return self.icon_zip
        if name.endswith((".py", ".js", ".ts", ".html", ".css", ".json", ".cpp", ".c", ".java")):
            return self.icon_code
        if name.endswith((".doc", ".docx", ".pdf", ".txt", ".xls", ".xlsx")):
            return self.icon_doc
        return self.icon_file

    def _style_widgets(self) -> None:
        s = ttk.Style(self)
        s.configure("Modern.Treeview", background=self.BG, fieldbackground=self.BG,
                    foreground=self.TEXT, rowheight=30, borderwidth=0)
        s.map("Modern.Treeview", background=[("selected", "#094771")],
              foreground=[("selected", "#ffffff")])
        s.configure("Modern.Treeview.Heading", background=self.SURFACE_2,
                    foreground=self.TEXT, relief="flat", padding=(8, 6))
        s.configure("Command.TButton", padding=(8, 5), font=("Segoe UI", 9),
                    background="#2d2d2d", foreground="#f3f3f3", relief="flat")
        s.map("Command.TButton", background=[("active", "#3b3b3b")],
              foreground=[("active", "#ffffff")])
        s.configure("Nav.Treeview", background=self.SURFACE, fieldbackground=self.SURFACE,
                    foreground=self.TEXT, rowheight=28, borderwidth=0)
        s.map("Nav.Treeview", background=[("selected", "#094771")])
        s.configure("Card.TFrame", background=self.SURFACE)
        s.configure("Card.TLabel", background=self.SURFACE, foreground=self.TEXT)

    # ---------- build ----------

    def _build(self) -> None:
        self.configure(style="Card.TFrame")
        cmd = ttk.Frame(self, style="Card.TFrame", padding=(8, 6))
        cmd.grid(row=0, column=0, columnspan=4, sticky="ew")
        for i, (label, action) in enumerate((
            ("📁 New folder", self.new_folder),
            ("⬆ Upload", self.app._choose_files),
            ("⬇ Download", self._download_selected),
            ("✏ Rename", self._rename_selected),
            ("🗑 Delete", self._delete_selected),
            ("🔄 Refresh", self.app._refresh_files),
            ("👁 Preview", self._toggle_preview),
        )):
            ttk.Button(cmd, text=label, style="Command.TButton",
                       command=action).grid(row=0, column=i, padx=(0, 4))
        self.cmd_bar = cmd

        addr = ttk.Frame(self, style="Card.TFrame", padding=(8, 4))
        addr.grid(row=1, column=0, columnspan=4, sticky="ew")
        ttk.Button(addr, text="←", width=3, command=self.go_back).pack(side="left", padx=(0, 2))
        ttk.Button(addr, text="↑", width=3, command=self.go_up).pack(side="left", padx=2)
        ttk.Label(addr, text="📍", style="Card.TLabel").pack(side="left", padx=(6, 2))
        self.crumbs = ttk.Frame(addr, style="Card.TFrame")
        self.crumbs.pack(side="left", fill="x", expand=True)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self.refresh())
        ttk.Entry(addr, textvariable=self.search_var, width=22).pack(side="right", padx=4)

        nav = ttk.Frame(self, padding=(6, 6, 4, 6), style="Card.TFrame")
        nav.grid(row=2, column=0, sticky="nsew")
        self.nav = nav
        ttk.Label(nav, text="Navigation", style="Card.TLabel").pack(anchor="w", padx=6,
                                                                   pady=(0, 4))
        self.nav_tree = ttk.Treeview(nav, show="tree", style="Nav.Treeview")
        self.nav_tree.pack(fill="both", expand=True)
        self.nav_tree.bind("<<TreeviewSelect>>", self._on_nav_select)

        self.tree = ttk.Treeview(
            self, columns=("name", "type", "size", "date"),
            show="tree headings", style="Modern.Treeview", selectmode="extended")
        self.tree.column("#0", width=34, stretch=False)
        self.tree.grid(row=2, column=1, sticky="nsew")
        for col, head, width in (("name", "Name", 300), ("type", "Type", 120),
                                 ("size", "Size", 90), ("date", "Date modified", 140)):
            self.tree.heading(col, text=head + ("  ↑" if col == "name" else ""),
                              command=lambda c=col: self.sort_by(c))
            self.tree.column(col, width=width, anchor="w")
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        sb.grid(row=2, column=2, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("altrow", background="#252525")

        prev = ttk.Frame(self, padding=(8, 6), style="Card.TFrame", width=210)
        prev.grid(row=2, column=3, sticky="nsew")
        self.preview = prev
        ttk.Label(prev, text="Preview", style="Card.TLabel",
                  font=("Segoe UI Semibold", 12)).pack(anchor="w", pady=(2, 4))
        self.preview_label = ttk.Label(prev, style="Card.TLabel",
                                       image=self.preview_placeholder)
        self.preview_label.pack(pady=(0, 10))
        self.preview_info = ttk.Label(prev, text="Select a file to preview",
                                      style="Card.TLabel", wraplength=190, justify="left")
        self.preview_info.pack(anchor="nw")

        status = ttk.Frame(self, style="Card.TFrame", padding=(8, 4))
        status.grid(row=3, column=0, columnspan=4, sticky="ew")
        self.status_var = tk.StringVar(value="0 items")
        ttk.Label(status, textvariable=self.status_var, style="Card.TLabel").pack(side="left")

        self.menu = tk.Menu(self, tearoff=0, bg=self.SURFACE, fg=self.TEXT,
                            activebackground=self.ACCENT)
        for label, command in (("Open", self._open_selected),
                               ("Download", self._download_selected),
                               ("Rename...", self._rename_selected),
                               ("Move to folder...", self._move_selected),
                               ("Copy name", self._copy_name),
                               ("Copy cloud path", self._copy_path),
                               ("Properties", self._properties),
                               ("Delete", self._delete_selected)):
            self.menu.add_command(label=label, command=command)

        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Return>", lambda e: self._open_selected())
        self.tree.bind("<BackSpace>", lambda e: self.go_up())
        self.tree.bind("<Delete>", lambda e: self._delete_selected())
        self.tree.bind("<F2>", lambda e: self._rename_selected())
        self.tree.bind("<<TreeviewSelect>>",
                       lambda e: (self._update_status(), self._show_preview()))

        self.rowconfigure(2, weight=1)
        for c, w in ((0, 0), (1, 1), (2, 0), (3, 0)):
            self.columnconfigure(c, weight=w)
        self._build_crumbs()
        self._build_nav()

    def _on_configure(self, event: Any) -> None:
        width = max(420, self.winfo_width())
        if width < 780:
            self.nav.grid_remove()
        else:
            self.nav.grid()
        show_preview = width >= 860 and self._preview_visible
        if show_preview:
            self.preview.grid()
        else:
            self.preview.grid_remove()
        name_w = max(150, width - 380 - (210 if show_preview else 0)
                     - (180 if width >= 780 else 0))
        self.tree.column("name", width=name_w)
        self.tree.column("type", width=115)
        self.tree.column("size", width=90)
        self.tree.column("date", width=140)
        self._build_crumbs()

    def _toggle_preview(self) -> None:
        self._preview_visible = not self._preview_visible
        self.event_generate("<Configure>")

    def _build_crumbs(self) -> None:
        if not hasattr(self, "crumbs"):
            return
        for child in self.crumbs.winfo_children():
            child.destroy()
        parts = ["Cloud"] + self.path
        width = self.crumbs.winfo_width() or 420
        if len(parts) > 4 and width < 460:
            parts = parts[:2] + ["…"] + parts[-1:]
        for i, part in enumerate(parts):
            ttk.Button(self.crumbs, text=part, style="Command.TButton",
                       command=lambda idx=i: self._crumb_click(idx)).pack(side="left", padx=1)

    def _crumb_click(self, index: int) -> None:
        target = self.path[:index] if index <= len(self.path) else []
        if target != self.path:
            self.history.append(list(self.path))
            self.path = target
            self.refresh()

    def _build_nav(self) -> None:
        self._nav_updating = True
        self.nav_tree.delete(*self.nav_tree.get_children())
        self.nav_tree.insert("", "end", iid="home", text="🏠  Home")
        self.nav_tree.insert("", "end", iid="quick", text="⭐  Quick access")
        self.nav_tree.insert("", "end", iid="downloads", text="⬇  Downloads")
        self.nav_tree.insert("", "end", iid="cloud", text="☁  My Cloud", open=True)
        folders: set[str] = set()
        for item in self.items:
            full = item.get("full", "")
            if not full:
                continue
            parts = full.split("/")
            for i in range(len(parts) - (0 if item["kind"] == "folder" else 1)):
                folders.add("/".join(parts[:i + 1]))
        self.nav_paths: dict[str, str] = {"home": "", "quick": "", "downloads": "", "cloud": ""}
        for folder in sorted(folders):
            iid = "dir:" + folder
            parent = "cloud" if "/" not in folder else "dir:" + folder.rsplit("/", 1)[0]
            if parent != "cloud" and parent not in self.nav_tree.get_children():
                parent = "cloud"
            self.nav_paths[iid] = folder
            self.nav_tree.insert(parent, "end", iid=iid,
                                 text="📁  " + folder.split("/")[-1], open=False)
        self._nav_updating = False

    def _on_nav_select(self, event: Any) -> None:
        if self._nav_updating:
            return
        sel = self.nav_tree.selection()
        if not sel:
            return
        iid = sel[0]
        if iid == "downloads":
            self.app._open_downloads()
            self.nav_tree.selection_remove(iid)
            return
        target = self.nav_paths.get(iid, "")
        if target != self.current_folder():
            self.history.append(list(self.path))
            self.path = [p for p in target.split("/") if p]
            self.refresh()

    # ---------- navigation ----------

    def current_folder(self) -> str:
        return "/".join(self.path)

    def go_up(self) -> None:
        if self.path:
            self.history.append(list(self.path))
            self.path.pop()
            self.refresh()

    def go_back(self) -> None:
        if self.history:
            self.path = self.history.pop()
            self.refresh()

    def enter(self, folder: str) -> None:
        if not folder:
            return
        self.history.append(list(self.path))
        self.path = [p for p in folder.split("/") if p]
        self.refresh()

    def new_folder(self) -> None:
        name = simpledialog.askstring("New folder", "Folder name:", parent=self)
        if not name or "/" in name or "\\" in name:
            return
        self.app.new_folder("/".join(self.path + [name.strip()]))

    # ---------- data ----------

    def set_items(self, items: list[dict[str, Any]]) -> None:
        self.items = [parse_item(i["msg"]) if "msg" in i and "kind" not in i else i
                      for i in items]
        self.photo_cache.clear()
        self._thumb_pending.clear()
        self.refresh()
        self._build_nav()

    def _relative(self, full: str) -> str | None:
        prefix = self.current_folder()
        if not prefix:
            return full.strip("/")
        if full == prefix:
            return None
        if full.startswith(prefix + "/"):
            return full[len(prefix) + 1:]
        return None

    def refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.row_items.clear()
        needle = (self.search_var.get() or "").lower() if hasattr(self, "search_var") else ""
        folders: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        for item in self.items:
            if item["kind"] == "folder":
                rel = self._relative(item["full"])
                if rel and "/" not in rel and (not needle or needle in item["name"].lower()):
                    folders.append(item)
            else:
                rel = self._relative(item["full"])
                if needle:
                    if needle in item["name"].lower() or needle in item["full"].lower():
                        files.append(item)
                elif rel and "/" not in rel:
                    files.append(item)
                elif rel and "/" in rel:
                    child = rel.split("/")[0]
                    folders.append({"kind": "folder", "id": None, "name": child,
                                    "full": "/".join(self.path + [child]),
                                    "size": 0, "date": "", "msg": None})
        seen: set[str] = set()
        folders = [f for f in folders if not (f["full"] in seen or seen.add(f["full"]))]

        def key(d: dict[str, Any]) -> Any:
            if self.sort_key == "size":
                return d.get("size", 0)
            if self.sort_key == "date":
                return d.get("date", "")
            return d.get("name", "").lower()

        folders.sort(key=key, reverse=self.sort_reverse)
        files.sort(key=key, reverse=self.sort_reverse)
        thumb_count = 0
        for idx, d in enumerate(folders + files):
            iid = d["full"] if d["id"] is None else f"id:{d['id']}"
            self.row_items[iid] = d
            self.tree.insert("", "end", iid=iid, image=self._icon_for(d),
                             tags=("altrow",) if idx % 2 else (), values=(
                ("📁 " if d["kind"] == "folder" else "📄 ") + d["name"],
                "File folder" if d["kind"] == "folder" else file_type(d["name"]),
                "" if d["kind"] == "folder" else human_size(d["size"]),
                d.get("date", "")))
            if d["kind"] == "file" and is_image(d["name"]) and thumb_count < 40:
                thumb_count += 1
                self._request_thumb(d, iid, 28)
        self._build_crumbs()
        self._update_status()

    def sort_by(self, column: str) -> None:
        if self.sort_key == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_key = column
            self.sort_reverse = False
        arrow = "↓" if self.sort_reverse else "↑"
        for col in ("name", "type", "size", "date"):
            self.tree.heading(col, text=col.capitalize() +
                              (f"  {arrow}" if col == self.sort_key else ""),
                              command=lambda c=col: self.sort_by(c))
        self.refresh()

    def _update_status(self) -> None:
        selected = self.tree.selection()
        total = sum(d.get("size", 0) for d in self.selected_items())
        self.status_var.set(
            f"{len(self.tree.get_children())} items"
            + (f"  •  {len(selected)} selected  •  {human_size(total)}" if selected else "")
            + (f"  •  {self.current_folder()}" if self.path else "  •  Cloud root"))

    def selected_items(self) -> list[dict[str, Any]]:
        return [self.row_items[i] for i in self.tree.selection() if i in self.row_items]

    # ---------- thumbnails / preview ----------

    def _request_thumb(self, item: dict[str, Any], iid: str, size: int,
                       preview: bool = False) -> None:
        if item["kind"] != "file" or not is_image(item["name"]) or not item.get("id"):
            return
        key = (int(item["id"]), size)
        cached = self.app.thumbnail_path(item, size)
        if cached and cached.exists():
            self._thumb_ready(iid, size, str(cached), preview)
            return
        if key in self._thumb_pending:
            return
        self._thumb_pending.add(key)
        self.app.request_thumbnail(
            item, size, lambda path: self._thumb_ready(iid, size, path, preview))

    def _thumb_ready(self, iid: str, size: int, path: str, preview: bool) -> None:
        try:
            img = Image.open(path).convert("RGB")
            if size > 32:
                img.thumbnail((190, 200))
            photo = ImageTk.PhotoImage(img)
            self.photo_cache[(iid, size)] = photo
            if size <= 32 and self.tree.exists(iid):
                self.tree.item(iid, image=photo)
            if preview:
                self.preview_photo = photo
                self.preview_label.configure(image=photo)
        except Exception:
            pass

    def _show_preview(self) -> None:
        items = self.selected_items()
        if len(items) != 1:
            self.preview_label.configure(image=self.preview_placeholder)
            self.preview_info.configure(text="Select a file to preview")
            return
        item = items[0]
        self.preview_info.configure(
            text=f"{item['name']}\n{file_type(item['name'])}\n{human_size(item['size'])}\n"
                 f"{item.get('date', '')}\nCloud: {item['full']}")
        if item["kind"] == "file" and is_image(item["name"]):
            small = self.app.thumbnail_path(item, 28)
            if small and small.exists():
                try:
                    img = Image.open(small).convert("RGB")
                    img.thumbnail((190, 200))
                    self.preview_photo = ImageTk.PhotoImage(img)
                    self.preview_label.configure(image=self.preview_photo)
                except Exception:
                    pass
            iid = next((k for k, v in self.row_items.items() if v is item), None)
            if iid:
                self._request_thumb(item, iid, 180, preview=True)
        else:
            self.preview_label.configure(image=self.preview_placeholder)

    # ---------- actions ----------

    def _on_double(self, event: Any) -> None:
        iid = self.tree.identify_row(event.y)
        item = self.row_items.get(iid)
        if not item:
            return
        if item["kind"] == "folder":
            self.enter(item["full"])
        else:
            self.app.download_items([item], open_after=True)

    def _on_right_click(self, event: Any) -> None:
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():
            self.tree.selection_set(iid)
        if self.tree.selection():
            self.menu.tk_popup(event.x_root, event.y_root)

    def _open_selected(self) -> None:
        items = self.selected_items()
        if not items:
            return
        if len(items) == 1 and items[0]["kind"] == "folder":
            self.enter(items[0]["full"])
        else:
            self.app.download_items([i for i in items if i["kind"] == "file"],
                                    open_after=len(items) == 1)

    def _download_selected(self) -> None:
        items = [i for i in self.selected_items() if i["kind"] == "file"]
        if items:
            self.app.download_items(items)

    def _delete_selected(self) -> None:
        items = [i for i in self.selected_items() if i["id"] is not None]
        if items:
            self.app.delete_items(items)

    def _rename_selected(self) -> None:
        items = self.selected_items()
        if len(items) != 1 or items[0]["id"] is None:
            messagebox.showinfo("Rename", "Select one item to rename.", parent=self)
            return
        item = items[0]
        new_path = simpledialog.askstring("Rename", "New name or cloud path:",
                                          initialvalue=item["full"], parent=self)
        if new_path and new_path.strip():
            self.app.rename_item(item, new_path.strip().strip("/"))

    def _move_selected(self) -> None:
        items = [i for i in self.selected_items() if i["id"] is not None]
        if not items:
            return
        folder = simpledialog.askstring("Move to folder", "Destination (blank = root):",
                                        initialvalue=self.current_folder(), parent=self)
        if folder is None:
            return
        folder = folder.strip().strip("/")
        for item in items:
            self.app.rename_item(item, f"{folder}/{item['name']}" if folder else item["name"])

    def _copy_name(self) -> None:
        items = self.selected_items()
        if items:
            self.clipboard_clear()
            self.clipboard_append("\n".join(i["name"] for i in items))

    def _copy_path(self) -> None:
        items = self.selected_items()
        if items:
            self.clipboard_clear()
            self.clipboard_append("\n".join(i["full"] for i in items))

    def _properties(self) -> None:
        items = self.selected_items()
        if len(items) != 1:
            return
        i = items[0]
        messagebox.showinfo("Properties",
                            f"Name: {i['name']}\nType: {file_type(i['name'])}\n"
                            f"Cloud path: {i['full']}\nSize: {human_size(i['size'])}\n"
                            f"Modified: {i.get('date', '')}\nTelegram ID: {i['id']}",
                            parent=self)

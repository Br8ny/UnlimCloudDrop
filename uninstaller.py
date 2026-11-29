"""Uninstaller for UnlimCloud Drop.

SCOPE - IMPORTANT:
  Removes only LOCAL files on this PC:
    * UnlimCloudDrop.exe / uninstaller.exe next to this program
    * %APPDATA%\\UnlimCloudDrop (login session, thumbnail cache, diagnostics)
  NEVER contacts Telegram and NEVER deletes anything stored in your Telegram
  Saved Messages. Telethon is intentionally not imported here.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from tkinter import messagebox, ttk
import tkinter as tk

APP_NAME = "UnlimCloud Drop"
APP_DATA = Path(os.environ.get("APPDATA", str(Path.home()))) / "UnlimCloudDrop"
REPORT = Path(tempfile.gettempdir()) / "ucd_uninstall_dryrun.txt"


def local_targets() -> tuple[list[Path], Path]:
    here = Path(sys.executable).parent if getattr(sys, "frozen", False) \
        else Path(__file__).resolve().parent
    candidates = [
        here / "UnlimCloudDrop.exe",
        Path.home() / "Desktop" / "UnlimCloudDrop.exe",
        here / "uninstaller.exe",
        here / "Uninstaller.exe",
    ]
    exes: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path).lower()
        if key not in seen and path.exists():
            seen.add(key)
            exes.append(path)
    return exes, APP_DATA


def write_batch(exes: list[Path], remove_data: bool) -> Path:
    """Batch survives the EXE exiting so it can delete the EXE itself."""
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "timeout /t 3 /nobreak >nul",
        'taskkill /IM UnlimCloudDrop.exe /F >nul 2>&1',
    ]
    for exe in exes:
        lines.append(f'del /F /Q "{exe}" >nul 2>&1')
    if remove_data:
        lines.append(f'rmdir /S /Q "{APP_DATA}" >nul 2>&1')
    lines.extend([
        'del /F /Q "%~f0" >nul 2>&1',
        "exit /b 0",
    ])
    batch = Path(tempfile.gettempdir()) / "ucd_uninstall_runner.bat"
    batch.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return batch


class Uninstaller(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"Uninstall {APP_NAME}")
        self.geometry("560x420")
        self.resizable(False, False)
        self.configure(bg="#1f1f1f")
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TFrame", background="#1f1f1f")
        s.configure("TLabel", background="#1f1f1f", foreground="#f3f3f3",
                    font=("Segoe UI", 10))
        s.configure("Title.TLabel", font=("Segoe UI Semibold", 16))
        s.configure("Muted.TLabel", foreground="#a6a6a6")
        s.configure("TButton", padding=7, background="#2d2d2d", foreground="#f3f3f3")
        s.map("TButton", background=[("active", "#3b3b3b")])
        s.configure("Danger.TButton", background="#c42b1c", foreground="white")
        s.map("Danger.TButton", background=[("active", "#e04334")])

        self.exes, self.app_data = local_targets()
        self.remove_data = tk.BooleanVar(value=True)
        self._build()

    def _build(self) -> None:
        ttk.Label(self, text=f"Uninstall {APP_NAME}", style="Title.TLabel").pack(
            anchor="w", padx=20, pady=(18, 4))
        ttk.Label(self, text="Removes this PC's app files and local data only.",
                  style="Muted.TLabel").pack(anchor="w", padx=20)

        info = ttk.Frame(self, padding=12)
        info.pack(fill="x", padx=20, pady=14)
        ttk.Label(info, text="✓ Will remove", foreground="#7ee787",
                  background="#292929").pack(anchor="w")
        for path in self.exes:
            ttk.Label(info, text="   " + str(path), style="Muted.TLabel").pack(anchor="w")
        ttk.Checkbutton(info, text="Remove local app data (login + thumbnails)",
                        variable=self.remove_data).pack(anchor="w", pady=(8, 0))
        ttk.Label(info, text=str(self.app_data), style="Muted.TLabel",
                  wraplength=500).pack(anchor="w")

        safe = ttk.Frame(self, padding=12)
        safe.pack(fill="x", padx=20, pady=(0, 10))
        ttk.Label(safe, text="✗ Will NOT touch", foreground="#60a5fa",
                  background="#292929").pack(anchor="w")
        ttk.Label(safe, text="   Your files in Telegram Saved Messages stay online.",
                  style="Muted.TLabel").pack(anchor="w")
        ttk.Label(safe, text="   This uninstaller makes no network calls.",
                  style="Muted.TLabel").pack(anchor="w")

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", padx=20, pady=(6, 18))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(buttons, text="Uninstall", style="Danger.TButton",
                   command=self._uninstall).pack(side="right")

    def _uninstall(self) -> None:
        if not self.exes and not self.remove_data.get():
            messagebox.showinfo("Nothing to do", "Nothing selected for removal.", parent=self)
            return
        if not messagebox.askyesno(
            "Confirm uninstall",
            "Remove the listed files from this PC?\n\n"
            "Your Telegram cloud files will NOT be deleted.",
            parent=self,
        ):
            return
        batch = write_batch(self.exes, self.remove_data.get())
        try:
            subprocess.Popen(["cmd", "/c", str(batch)],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            messagebox.showerror("Uninstall failed", str(exc), parent=self)
            return
        self.destroy()


def dry_run() -> None:
    exes, data = local_targets()
    lines = [
        "Uninstaller dry run - no files were deleted",
        "Telegram cloud data: NOT TOUCHED (no network calls, no Telethon import)",
        "Local EXE targets:",
        *["  " + str(p) for p in exes],
        "Local app data target: " + str(data),
        "App data exists: " + str(data.exists()),
    ]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    if "--dry-run" in sys.argv:
        dry_run()
        return
    Uninstaller().mainloop()


if __name__ == "__main__":
    main()

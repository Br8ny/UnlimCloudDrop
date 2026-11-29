# UnlimCloud Drop — Modern Explorer Edition (v1.2)

A native Windows desktop client for Telegram-backed "unlimited" cloud storage —
**with real drag & drop** and a **Windows Explorer-style file manager**.

![UnlimCloud Drop interface (illustrative mockup — no real user files)](docs/interface-preview.png)

Inspired by [inulute/unlim-cloud](https://github.com/inulute/unlim-cloud) (MIT license).
It uses the same public Telegram app credentials and puts your files in your own
**Saved Messages**, so only you can see them. No third-party server is involved.

![status](https://img.shields.io/badge/platform-Windows-0078D6) ![status](https://img.shields.io/badge/built%20with-PyInstaller-orange) ![license](https://img.shields.io/badge/license-MIT-green)

## Explorer-style file manager (v1.2)

- **Windows 11-inspired shell**: command bar, address bar with breadcrumbs,
  navigation pane (Home / Quick access / Downloads / My Cloud), detail list,
  status bar and a **preview pane**
- **Real thumbnails** for images, cached locally; selecting a picture shows a
  quick-look preview with metadata
- **Virtual folders** with breadcrumb navigation, Back / Up, double-click to enter
- **New folder**, **Rename (F2)** and **Move to folder** by editing Telegram captions
- Sortable **Details view** (Name / Type / Size / Date modified), folders first
- **Right-click menu**: Open, Download, Rename, Move, Copy name/path, Properties, Delete
- Downloads preserve folder structure and never overwrite existing files (`file (1).txt`)
- Search, selection status, item counts, keyboard shortcuts (`Ctrl+O`, `Ctrl+R`, `Delete`, `F2`, `Backspace`)
- **Responsive layout**: side-by-side on wide windows, stacked drop zone + file list on narrow ones

## Features

- **Drag & drop** files *or whole folders* from Explorer onto the window (multiple at once).
- **Upload queue** with live per-file progress, cancel button and automatic folder paths.
- **File manager** for your cloud files: search, download (double-click), delete, refresh.
- **Storage summary** and configurable download folder.
- **Telegram login**: phone + SMS code, 2FA, or **QR-code login** (scan with the
  Telegram app, no SMS). Session is stored locally in `%APPDATA%\UnlimCloudDrop`.
- **Failed-upload retry**, cancellation, upload summary, "open downloads folder".
- **Open after download** (double-click a file) and keyboard shortcuts:
  `Ctrl+O` add files, `Ctrl+R` refresh, `Delete` remove selected file.
- Single self-contained `UnlimCloudDrop.exe` — no Python install needed on your PC.

## Run the EXE

1. Download / copy `UnlimCloudDrop.exe` anywhere on your Windows PC.
2. Double-click it and enter your Telegram phone number with country code (e.g. `+919876543210`).
3. Enter the code Telegram sends you; add your 2FA password if you have one.
4. Drop files onto the window — they appear in the queue and then in your file list.

Diagnostics: `UnlimCloudDrop.exe --selftest` writes a drop/login-free check to
`%APPDATA%\UnlimCloudDrop\selftest.txt`. `UnlimCloudDrop.exe --demo` opens an
offline preview with entirely fictional files (no Telegram login, no real data).

## Uninstall

Run `uninstaller.exe`. It removes the app EXE, the uninstaller itself and the local
app data folder (`%APPDATA%\UnlimCloudDrop` — login session, thumbnails, diagnostics).
It makes **no network calls** and never deletes anything from your Telegram
Saved Messages. `uninstaller.exe --dry-run` prints exactly what it would remove.

## Build from source

```bat
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
build.bat
```

Output: `dist\UnlimCloudDrop.exe`.

## Notes

- Telegram limits individual files to 2 GB (4 GB with Premium) — storage itself is
  effectively unlimited because it is your own Saved Messages.
- The app reads/writes only your Telegram account and a local session file.
- Original upstream project is a launcher that redirects to a website; this build
  keeps the concept and branding but implements the desktop functionality locally.

## License

MIT — same as the upstream project. Original icons © inulute, used under MIT.

@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment missing. Run: uv venv --python 3.12 .venv
  exit /b 1
)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name UnlimCloudDrop --icon icon.ico ^
  --add-data "icon.ico;." ^
  --hidden-import tkinterdnd2 --hidden-import explorer_modern --collect-binaries tkinterdnd2 ^
  app.py
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name uninstaller --icon icon.ico uninstaller.py
echo.
echo Built: dist\UnlimCloudDrop.exe and dist\uninstaller.exe

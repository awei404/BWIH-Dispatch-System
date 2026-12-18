@echo off
setlocal
cd /d "%~dp0.."

python -m PyInstaller --noconfirm --clean --onedir --noconsole ^
  --name "BWIH Dispatch" ^
  --icon "packaging\assets\bwih-dispatch.ico" ^
  --add-data "templates;templates" ^
  --add-data "static;static" ^
  --add-data "data;data" ^
  --add-data "platform-tools;platform-tools" ^
  --add-data "scrcpy;scrcpy" ^
  --hidden-import openpyxl ^
  --hidden-import certifi ^
  --collect-data certifi ^
  desktop_app.py

echo.
echo === Build complete ===
echo Output: dist\BWIH Dispatch\
echo Run:    "dist\BWIH Dispatch\BWIH Dispatch.exe"
endlocal

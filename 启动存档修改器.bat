@echo off
rem Starts the save editor without a console window.
rem Copyright (c) 2026 DelayNooMore - SPDX-License-Identifier: CC-BY-NC-4.0
cd /d "%~dp0"
where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%~dp0save_editor.py"
    exit /b
)
where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%~dp0save_editor.py"
    exit /b
)
echo Python was not found on this PC. Install Python 3 (https://www.python.org/downloads/)
echo and make sure "Add python.exe to PATH" is ticked in its installer.
pause

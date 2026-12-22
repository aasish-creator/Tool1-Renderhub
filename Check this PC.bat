@echo off
title Render Hub
cd /d "%TEMP%"
set "PY="
for /d %%p in ("%LOCALAPPDATA%\RenderHub\python-*") do if exist "%%p\python.exe" set "PY=%%p\python.exe"
if not defined PY echo Install Render Hub on this PC first.
if defined PY "%PY%" "%~dp0run_check.py"
pause

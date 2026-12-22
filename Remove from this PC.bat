@echo off
title Render Hub
cd /d "%TEMP%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Remove & pause & exit

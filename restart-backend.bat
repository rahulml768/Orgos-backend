@echo off
REM One-clean-server restarter. Double-click or run: restart-backend
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0restart-backend.ps1"

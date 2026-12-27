@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0GenPulseSetup.ps1" -UserProfile "%USERPROFILE%" -AppData "%APPDATA%" -LocalAppData "%LOCALAPPDATA%"

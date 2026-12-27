REM Copyright (c) 2026 Mildred
REM SPDX-License-Identifier: MIT
@echo off
set ROOT=%~dp0..
set BUNDLE=%ROOT%\build\GenPulseOFX.ofx.bundle\Contents\Resources\bridge
if not exist "%BUNDLE%" (
  echo Run scripts\rebuild-and-sync.ps1 first so the bundle exists.
  exit /b 1
)
robocopy "%ROOT%\core" "%BUNDLE%\core" /MIR /XD __pycache__ /XF *.pyc
robocopy "%ROOT%\daemon" "%BUNDLE%\daemon" /MIR /XD __pycache__ /XF *.pyc
robocopy "%ROOT%\GenPulse" "%BUNDLE%\GenPulse" /MIR /XD __pycache__ /XF *.pyc
copy /Y "%ROOT%\requirements.txt" "%BUNDLE%\requirements.txt"
echo Synced bridge + GenPulse into bundle.
exit /b 0
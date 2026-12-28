@echo off
rem WhatsClaw installer for Windows: double-click this file, or run it from cmd or PowerShell in the WhatsClaw folder.
rem It starts install.ps1 for you with the execution-policy setting that one run needs, then reports what happened.
rem Options are the same as everywhere: --dry-run  --yes  --minimal  --skip-ai  --pin-claude  --help  (-DryRun etc. work too).
rem Plain commands only (no labels or goto), so it also works if a download left the line endings as Unix ones.
set "WC_SCRIPT=%~dp0install.ps1"
if not exist "%WC_SCRIPT%" echo I can't find install.ps1 next to this file. Run this from the WhatsClaw folder. & exit /b 1
set "WC_PS=powershell.exe"
if exist "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" set "WC_PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
"%WC_PS%" -NoProfile -ExecutionPolicy Bypass -File "%WC_SCRIPT%" %*
set "WC_CODE=%ERRORLEVEL%"
rem Started by a double-click (Explorer runs it with /c)? Keep the window open so the result can be read.
echo %cmdcmdline% | find /i "/c" > nul
if "%ERRORLEVEL%"=="0" if not defined WHATSCLAW_NO_PAUSE pause
exit /b %WC_CODE%

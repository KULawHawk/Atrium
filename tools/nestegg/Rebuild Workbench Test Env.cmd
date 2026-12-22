@echo off
rem Double-click: rebuilds the Workbench TEST environment (envs\workbench-test: pytest, pytest-qt, lingua, numpy, regex ...) from the hash-locked copies,
rem runs the Workbench tests in it, and LEAVES it in place for the PC test kit. Needs a finished install (phases 1 and 2: the code is in the install folder).
rem PowerShell 7 only (every 340 kit, PC-17): the pinned pwsh, or the one ADASTRA_PWSH names; never the stock Windows PowerShell 5.1.
if not defined ADASTRA_PWSH set ADASTRA_PWSH=C:\Users\jmlee\Desktop\AL\tools\pwsh-7.6.11\pwsh.exe
if not exist "%ADASTRA_PWSH%" goto missing
"%ADASTRA_PWSH%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Rebuild-WorkbenchTestEnv.ps1" %*
echo.
pause
exit /b

:missing
echo PowerShell 7 was not found at %ADASTRA_PWSH%. This kit runs only under that PowerShell 7.6.11; nothing was done.
pause
exit /b 1

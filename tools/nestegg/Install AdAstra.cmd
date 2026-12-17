@echo off
rem Double-click: installs the APEX suite in one go (Nestegg phases 1 to 4). Each Windows security box and sign-in is yours to answer.
rem PowerShell 7 only (every 340 kit, PC-17): the pinned pwsh, or the one ADASTRA_PWSH names; never the stock Windows PowerShell 5.1.
if not defined ADASTRA_PWSH set ADASTRA_PWSH=C:\Users\jmlee\Desktop\AL\tools\pwsh-7.6.11\pwsh.exe
if not exist "%ADASTRA_PWSH%" goto missing
"%ADASTRA_PWSH%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-AdAstra.ps1" %*
echo.
pause
exit /b

:missing
echo PowerShell 7 was not found at %ADASTRA_PWSH%. This kit runs only under that PowerShell 7.6.11; nothing was done.
pause
exit /b 1

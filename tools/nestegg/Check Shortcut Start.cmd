@echo off
rem Double-click: GUI-02. Opens the installed Desktop shortcut "Ad Astra Workbench" the way a click does, waits for the
rem Workbench window, then closes only the Workbench processes it opened. Prints GUI-02 PASS or GUI-02 FAIL: <why>.
rem Pass --which start to check the Start menu shortcut instead. Changes nothing else.
for %%I in ("%~dp0..\..\..\..") do set "ADASTRA_ROOT=%%~fI"
py -3.13 -I "%~dp0shortcut_start_check.py" --root "%ADASTRA_ROOT%" %*
echo.
pause

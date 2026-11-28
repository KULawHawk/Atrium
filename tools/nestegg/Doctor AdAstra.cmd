@echo off
rem Double-click: re-checks the Ad Astra install (read-only): the code at the release, every part, the reader record,
rem Settings, the shortcuts and a headless start of the Workbench. Changes nothing.
for %%I in ("%~dp0..\..\..\..") do set "ADASTRA_ROOT=%%~fI"
py -3.13 -I "%~dp0install_finish.py" doctor --root "%ADASTRA_ROOT%" %*
echo.
pause

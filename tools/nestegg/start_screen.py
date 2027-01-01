"""Start an installed screen that has no console script (Ad Astra Scorer), so that a failed start is never silent.

  pythonw -I start_screen.py --module integration_gui --log <file> [--check [--require-true NAME] [--require-none NAME]]

Run with the screen's own environment's pythonw.exe (no console). Normal mode runs the module as __main__; any
exception or non-zero exit appends the traceback to <file> and shows a message box naming the screen and the log
(off Windows: stderr). --check (the installer's headless start-up check): Qt offscreen, the event loop is replaced
by a few event turns, the module is imported and its main() called, and it passes only if a window was shown and no
--require flag fails (a screen can open and only show a banner that its engine did not load): --require-true NAME
fails when the module's NAME is False, --require-none NAME when it is not None; a module without NAME passes.
Standard library only (PySide6 is imported only by --check, from the screen's own environment).
"""

from __future__ import annotations

import argparse
import importlib
import os
import runpy
import sys
import traceback
from datetime import datetime
from pathlib import Path

SCREEN_NAMES = {"integration_gui": "Ad Astra Scorer"}
CHECK_EVENT_TURNS = 20


def message_box(title: str, text: str) -> None:
    """A Windows message box; off Windows, stderr. Replaced in tests."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # MB_ICONERROR
    else:
        print(f"{title}: {text}", file=sys.stderr)


def write_log(log: Path, module: str, text: str) -> str | None:
    """Append `text` with a time stamp; never overwrites. Returns why it could not, or None."""
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"---- {datetime.now().astimezone().isoformat(timespec='seconds')} start of {module} failed\n{text}\n")
        return None
    except OSError as exc:
        return str(exc)


def run(module: str) -> int:
    old = sys.argv
    sys.argv = [module]  # the screen must not see this launcher's own options
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        if exc.code not in (None, 0):
            raise
    finally:
        sys.argv = old
    return 0


def check(module: str, require_true: tuple[str, ...] = (), require_none: tuple[str, ...] = ()) -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication

    shown: list[bool] = []

    def look() -> None:
        shown.append(any(w.isVisible() for w in QApplication.topLevelWidgets()))

    def turns_instead_of_loop(*_args) -> int:  # looked at here: main()'s windows are gone once it has returned
        for _ in range(CHECK_EVENT_TURNS):
            QApplication.processEvents()
        look()
        return 0

    QApplication.exec = turns_instead_of_loop
    old = sys.argv
    sys.argv = [module]
    try:
        mod = importlib.import_module(module)  # not run as __main__: the module stays readable afterwards
        try:
            mod.main()
        except SystemExit as exc:
            if exc.code not in (None, 0):
                raise
    finally:
        sys.argv = old
    if not shown and QApplication.instance() is not None:
        look()
    if not any(shown):
        raise RuntimeError(f"{module} ran but showed no window")
    for name in require_true:
        if getattr(mod, name, None) is not True:
            raise RuntimeError(f"the window opened but {module}.{name} is {getattr(mod, name, 'missing')}, not True")
    for name in require_none:
        if getattr(mod, name, None) is not None:
            raise RuntimeError(f"the window opened but {module}.{name}: {getattr(mod, name)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Start an installed screen; a failed start is logged and shown")
    ap.add_argument("--module", required=True)
    ap.add_argument("--log", type=Path, required=True)
    ap.add_argument("--check", action="store_true", help="headless start-up check for the installer (no message box)")
    ap.add_argument("--require-true", action="append", default=[], metavar="NAME", help="--check: fail if the module's NAME is False")
    ap.add_argument("--require-none", action="append", default=[], metavar="NAME", help="--check: fail if the module's NAME is not None")
    a = ap.parse_args(argv)
    # pythonw has no console: a screen that writes to these must not die of it
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    if not a.check:  # an exception in a Qt callback after the event loop starts never reaches the except below
        def after_start(etype, value, tb) -> None:
            if issubclass(etype, KeyboardInterrupt):
                return sys.__excepthook__(etype, value, tb)
            problem = write_log(a.log, a.module, "".join(traceback.format_exception(etype, value, tb)))
            screen = SCREEN_NAMES.get(a.module, a.module)
            where = f"Details are in:\n{a.log}" if problem is None else f"The log {a.log} could not be written ({problem})."
            message_box(screen, f"{screen} hit an error.\n\n{where}")
        sys.excepthook = after_start
    try:
        return check(a.module, a.require_true, a.require_none) if a.check else run(a.module)
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # SystemExit included: a non-zero exit is a failed start
        code = exc.code if isinstance(exc, SystemExit) and isinstance(exc.code, int) else 1
        detail = traceback.format_exc()
        problem = write_log(a.log, a.module, detail)
        where = f"Details are in:\n{a.log}" if problem is None else f"The log {a.log} could not be written ({problem})."
        screen = SCREEN_NAMES.get(a.module, a.module)
        if a.check:  # one line for the installer's row; nobody is there to close a box
            print(f"{screen} did not start: {type(exc).__name__}: {' '.join(str(exc).split())[:300]}. {where}".replace("\n", " "),
                  file=sys.stderr)
        else:
            message_box(screen, f"{screen} could not start.\n\n{where}")
        return code or 1


def end_check(rc: int) -> None:
    """End --check with `rc` and no Qt teardown: a half-built window or a running thread must not change the answer.

    On Windows os._exit is not enough: it still unloads every DLL, and with the Scorer's web view alive that crashed
    (0xC0000005 in pyside6.abi3.dll) after the check had passed. TerminateProcess unloads nothing. A crash before
    this point still ends the process with its own code.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess(kernel32.GetCurrentProcess(), rc & 0xFFFFFFFF)
    os._exit(rc)  # other systems, and the fallback if TerminateProcess returned


if __name__ == "__main__":
    rc = main()
    if "--check" in sys.argv:
        end_check(rc)
    sys.exit(rc)

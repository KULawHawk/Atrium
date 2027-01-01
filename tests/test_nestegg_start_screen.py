"""Guards for tools/nestegg/start_screen.py: a failed start of a screen with no console is logged and shown."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "nestegg" / "start_screen.py"


def _mod():
    spec = importlib.util.spec_from_file_location("nestegg_start_screen_t", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def box(tmp_path, monkeypatch):
    m = _mod()
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(m, "message_box", lambda title, text: calls.append((title, text)))
    monkeypatch.syspath_prepend(str(tmp_path))
    return m, calls, tmp_path


@pytest.mark.parametrize("name,body,code,needle", [
    ("scr_raises", "raise ImportError('broken at import')\n", 1, "ImportError: broken at import"),
    ("scr_exits", "import sys\ndef main():\n    sys.exit(2)\nif __name__ == '__main__':\n    main()\n", 2, "SystemExit: 2"),
])
def test_a_broken_start_is_logged_appended_and_shown(box, name, body, code, needle) -> None:
    m, calls, tmp = box
    (tmp / f"{name}.py").write_text(body, encoding="utf-8")
    log = tmp / "logs" / "deeper" / "start.log"  # folders are made
    assert m.main(["--module", name, "--log", str(log)]) == code
    first = log.read_text(encoding="utf-8")
    assert "Traceback" in first and needle in first
    assert m.main(["--module", name, "--log", str(log)]) == code
    assert log.read_text(encoding="utf-8").startswith(first) and log.read_text(encoding="utf-8").count("Traceback") == 2
    assert len(calls) == 2 and str(log) in calls[0][1] and calls[0][0] == name


def test_the_box_names_the_scorer_and_an_unwritable_log_is_said(box) -> None:
    m, calls, tmp = box
    (tmp / "a_file").write_text("x", encoding="utf-8")
    assert m.main(["--module", "integration_gui_not_here", "--log", str(tmp / "a_file" / "x.log")]) == 1
    assert "could not be written" in calls[0][1]
    assert m.SCREEN_NAMES["integration_gui"] == "Ad Astra Scorer"


def test_a_clean_start_is_quiet_and_sees_only_its_own_argv(box) -> None:
    m, calls, tmp = box
    (tmp / "scr_ok.py").write_text("import sys\nif __name__ == '__main__':\n    assert sys.argv[1:] == []\n    sys.exit(0)\n",
                                   encoding="utf-8")
    log = tmp / "start.log"
    before = list(sys.argv)
    assert m.main(["--module", "scr_ok", "--log", str(log)]) == 0
    assert not log.exists() and calls == [] and sys.argv == before


# ---- --check, in a real child with real Qt ----
QT_SCREEN = """import sys
from PySide6.QtWidgets import QApplication, QWidget
def main():
    app = QApplication(sys.argv)
    w = QWidget()
    {show}
    sys.exit(app.exec())
if __name__ == "__main__":
    main()
"""


def _check(tmp: Path, name: str, body: str, *extra: str):
    (tmp / f"{name}.py").write_text(body, encoding="utf-8")
    log = tmp / f"{name}.log"
    code = ("import runpy,sys; sys.path.insert(0, sys.argv[1]); sys.argv=[sys.argv[2], *sys.argv[3:]]; "
            "runpy.run_path(sys.argv[0], run_name='__main__')")
    r = subprocess.run([sys.executable, "-c", code, str(tmp), str(SCRIPT), "--module", name, "--log", str(log), "--check", *extra],
                       capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONUTF8": "1"})
    return r, log


@pytest.fixture()
def qt():
    pytest.importorskip("PySide6.QtWidgets", reason="PySide6 (or a system library it needs) is not installed here")


def test_check_passes_a_screen_that_shows_a_window(tmp_path, qt) -> None:
    r, log = _check(tmp_path, "scr_shows", QT_SCREEN.format(show="w.show()"))
    assert r.returncode == 0, r.stderr
    assert not log.exists()


def test_check_fails_a_screen_that_shows_nothing(tmp_path, qt) -> None:
    r, log = _check(tmp_path, "scr_hidden", QT_SCREEN.format(show="pass"))
    assert r.returncode == 1 and "showed no window" in r.stderr, r.stderr
    assert "showed no window" in log.read_text(encoding="utf-8")


def test_check_logs_a_crash(tmp_path, qt) -> None:
    r, log = _check(tmp_path, "scr_crash", "raise RuntimeError('crash in check')\n")
    assert r.returncode == 1 and "crash in check" in r.stderr
    assert "Traceback" in log.read_text(encoding="utf-8")


REQUIRE = ("--require-true", "CONCLAVE_AVAILABLE", "--require-none", "CONCLAVE_LOAD_ERROR")


@pytest.mark.parametrize("name,flags,code,needle", [
    ("scr_flag_false", "CONCLAVE_AVAILABLE = False", 1, "CONCLAVE_AVAILABLE is False"),
    ("scr_error", "CONCLAVE_AVAILABLE = True\nCONCLAVE_LOAD_ERROR = 'no module named conclave'", 1, "no module named conclave"),
    ("scr_loaded", "CONCLAVE_AVAILABLE = True\nCONCLAVE_LOAD_ERROR = None", 0, ""),
    ("scr_without_flags", "", 1, "CONCLAVE_AVAILABLE is missing"),
])
def test_check_fails_a_window_over_an_engine_that_did_not_load(tmp_path, qt, name, flags, code, needle) -> None:
    r, log = _check(tmp_path, name, flags + "\n" + QT_SCREEN.format(show="w.show()"), *REQUIRE)
    assert r.returncode == code and needle in r.stderr, r.stderr
    assert log.exists() is bool(code)


def test_normal_mode_ignores_the_require_flags(box) -> None:
    m, calls, tmp = box
    (tmp / "scr_flagged.py").write_text("CONCLAVE_AVAILABLE = False\n", encoding="utf-8")
    assert m.main(["--module", "scr_flagged", "--log", str(tmp / "x.log"), *REQUIRE]) == 0
    assert calls == []


SCORER = ("--require-true", "CONCLAVE_AVAILABLE", "--require-true", "SEQUOIA_AVAILABLE")


@pytest.mark.parametrize("name,flags,needle", [
    ("scr_no_sequoia", "CONCLAVE_AVAILABLE = True", "SEQUOIA_AVAILABLE is missing"),
    ("scr_sequoia_false", "CONCLAVE_AVAILABLE = True\nSEQUOIA_AVAILABLE = False", "SEQUOIA_AVAILABLE is False"),
])
def test_check_fails_without_sequoia(tmp_path, qt, name, flags, needle) -> None:
    r, log = _check(tmp_path, name, flags + "\n" + QT_SCREEN.format(show="w.show()"), *SCORER)
    assert r.returncode == 1 and needle in r.stderr, r.stderr
    assert log.exists()


def test_check_passes_with_both_engines(tmp_path, qt) -> None:
    r, log = _check(tmp_path, "scr_both", "CONCLAVE_AVAILABLE = True\nSEQUOIA_AVAILABLE = True\n" + QT_SCREEN.format(show="w.show()"), *SCORER)
    assert r.returncode == 0 and not log.exists(), r.stderr


def test_an_error_after_the_screen_started_is_logged_and_shown(box, monkeypatch) -> None:
    """N3 (R3b #215): an exception in a Qt callback reaches sys.excepthook, not main()'s except."""
    m, calls, tmp = box
    (tmp / "scr_later.py").write_text("import sys\nif __name__ == '__main__':\n    sys.excepthook(ValueError, ValueError('late'), None)\n",
                                      encoding="utf-8")
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    log = tmp / "logs" / "s.log"
    assert m.main(["--module", "scr_later", "--log", str(log)]) == 0
    assert "ValueError: late" in log.read_text(encoding="utf-8")
    assert len(calls) == 1 and "hit an error" in calls[0][1] and str(log) in calls[0][1]


# ---- how --check ends ----
@pytest.mark.parametrize("os_name,expected", [("nt", ["terminate 3", "exit 3"]), ("posix", ["exit 3"])])
def test_check_ends_by_terminate_process_on_windows(monkeypatch, os_name, expected) -> None:
    """os._exit on Windows still unloads DLLs; that crashed after a passed check (Scorer web view alive)."""
    import ctypes
    import types

    m = _mod()
    calls: list[str] = []

    class Fn:
        def __init__(self, run):
            self.run = run

        def __call__(self, *a):
            return self.run(*a)

    kernel32 = types.SimpleNamespace(GetCurrentProcess=Fn(lambda: -1),
                                     TerminateProcess=Fn(lambda handle, rc: calls.append(f"terminate {rc}")))
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: kernel32, raising=False)
    monkeypatch.setattr(m, "os", types.SimpleNamespace(name=os_name, _exit=lambda rc: calls.append(f"exit {rc}")))
    m.end_check(3)
    assert calls == expected

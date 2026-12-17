"""pytest plugin the installer loads for every part's own tests (-p adastra_nohello): no test may open Windows Hello.

IN-11 v6c (12/16/2026): the Workbench's own suite ran on Jake's PC with nothing between it and the real Windows Hello
binding, and the run ended with its window gone (cause not established). A test run by the installer must never show
a Hello prompt or ask for a press. So, before any test is collected:

* ``obsidian.hello._WinNCrypt`` (the one place the real "Microsoft Passport Key Storage Provider" is opened) is replaced
  by a class that refuses to be built, with a fixed message. Tests that hand the module their own stand-in
  (``WindowsHello(root, ncrypt=fake)``) never reach it and run unchanged.
* ``fido2.client.windows.WindowsClient`` (the Windows WebAuthn API, which is how Windows shows a Hello prompt as a
  security key) is replaced the same way.

A test that does reach either now FAILS with that message: a finding to read, never a prompt. If neither package is
in the environment the guard says so in the pytest header. Nothing here writes a file, a setting or an environment
variable of the machine.
"""

from __future__ import annotations

MESSAGE = ("Windows Hello is switched off in the installer's test run (nestegg/guards/adastra_nohello.py): a test "
           "that needs the real Hello binding is run by hand on the PC, not by the installer")

_state: dict[str, str] = {}


REFUSALS: list[str] = []   # every time a test reached a Hello door; the run fails the test even if its code swallowed the error


class HelloRefused(BaseException):
    """Not an Exception: ``except Exception`` and obsidian's own RecoveryError handlers cannot swallow it. A bare
    ``except:`` or ``except BaseException`` still could, so the refusal is also recorded in REFUSALS and the test is failed
    after it runs (pytest_runtest_call below), whatever the code under test did with the error."""


class _Refused:
    def __init__(self, *args, **kwargs) -> None:
        REFUSALS.append(MESSAGE)
        raise HelloRefused(MESSAGE)


def install() -> dict[str, str]:
    """Apply the guard now; returns what was done per target (also used by the installer's own tests)."""
    try:
        import obsidian.hello as hello
    except ImportError:
        _state["obsidian.hello"] = "not installed in this environment"
    else:
        hello._WinNCrypt = _Refused
        _state["obsidian.hello"] = "_WinNCrypt refuses"
    try:
        import fido2.client.windows as fw
    except ImportError:
        _state["fido2 WindowsClient"] = "not installed in this environment"
    except Exception as exc:  # fido2 imports on any OS, but a missing OS piece must not stop the run
        _state["fido2 WindowsClient"] = f"not guarded ({type(exc).__name__}); it cannot load here"
    else:
        fw.WindowsClient = _Refused
        _state["fido2 WindowsClient"] = "WindowsClient refuses"
    return dict(_state)


def pytest_configure(config) -> None:
    install()


def pytest_report_header(config) -> list[str]:
    return ["NOHELLO guard active: " + "; ".join(f"{k}: {v}" for k, v in install().items())]


def pytest_runtest_call(item):
    """After each test body: a refusal that happened during it fails the test, even if the error was swallowed."""
    import pytest
    before = len(REFUSALS)
    outcome = yield
    if len(REFUSALS) > before and outcome.excinfo is None:
        pytest.fail(MESSAGE + " (the test reached the Windows Hello binding and its code swallowed the refusal)", pytrace=False)


pytest_runtest_call = __import__("pytest").hookimpl(hookwrapper=True)(pytest_runtest_call)

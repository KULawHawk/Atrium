"""CP-14 windows-sweep: a test that needs a symlink is skipped, loudly, where Windows refuses to make one.

Windows lets an account make a symlink only with Developer Mode or the symlink privilege; without it
``os.symlink`` raises ``OSError`` with ``winerror == 1314`` ("A required privilege is not held by the client").
That is a fact about the machine, not about Atrium, so the test is skipped with the reason shown (never passed,
never hidden). Any other error still fails. Atrium's own code makes no symlink; only test set-up is affected.
Where a symlink can be made (Linux, a PC with the privilege) nothing changes and the test runs in full."""

from __future__ import annotations

import pytest

REASON = ("CP-14 windows-sweep: Windows refused to create a symlink (WinError 1314: needs Developer Mode or the "
          "symlink privilege); the link refusal this test checks is NOT verified on this machine")


def guard(real):
    """``real`` (os.symlink) wrapped so WinError 1314 becomes a skip carrying REASON."""

    def symlink(src, dst, target_is_directory=False, *, dir_fd=None):
        try:
            return real(src, dst, target_is_directory, dir_fd=dir_fd)
        except OSError as e:
            if getattr(e, "winerror", None) == 1314:
                pytest.skip(REASON)
            raise

    return symlink


def install(monkeypatch, windows: bool | None = None) -> None:
    """Wrap ``os.symlink`` for this test on Windows (``windows`` overrides the OS check, for the test of this)."""
    import os
    if os.name == "nt" if windows is None else windows:
        monkeypatch.setattr(os, "symlink", guard(os.symlink))

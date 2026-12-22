"""CP-14 windows-sweep: the symlink guard turns exactly WinError 1314 into a loud skip and nothing else."""

from __future__ import annotations

import os

import pytest

import win_symlink_guard as g


def _refusing(winerror):
    def real(src, dst, target_is_directory=False, *, dir_fd=None):
        e = OSError(13, "refused")
        e.winerror = winerror  # the attribute exists only on Windows; set here so Linux can stand in
        raise e
    return real


def test_winerror_1314_is_a_skip_naming_the_reason(tmp_path) -> None:
    with pytest.raises(pytest.skip.Exception) as ei:
        g.guard(_refusing(1314))("a", str(tmp_path / "b"), True)
    assert str(ei.value).startswith("CP-14 windows-sweep:") and "1314" in str(ei.value)


def test_any_other_error_still_fails(tmp_path) -> None:
    with pytest.raises(OSError) as ei:
        g.guard(_refusing(5))("a", str(tmp_path / "b"))
    assert ei.value.winerror == 5
    with pytest.raises(FileExistsError):
        real = os.symlink
        (tmp_path / "x").write_text("x", encoding="utf-8")
        g.guard(real)("a", str(tmp_path / "x"))


def test_a_symlink_that_can_be_made_is_made(tmp_path) -> None:
    target = tmp_path / "t"
    target.write_text("hi", encoding="utf-8")
    g.guard(os.symlink)(str(target), str(tmp_path / "l"))
    assert (tmp_path / "l").read_text(encoding="utf-8") == "hi"


def test_install_wraps_os_symlink_on_windows_only(monkeypatch, tmp_path) -> None:
    """Wired the way conftest wires it: on a stand-in Windows a refused symlink is a skip; elsewhere os.symlink is untouched."""
    before = os.symlink
    g.install(monkeypatch, windows=False)
    assert os.symlink is before
    monkeypatch.setattr(os, "symlink", _refusing(1314))
    g.install(monkeypatch, windows=True)
    with pytest.raises(pytest.skip.Exception, match="CP-14 windows-sweep:"):
        (tmp_path / "l").symlink_to(tmp_path / "t", target_is_directory=True)

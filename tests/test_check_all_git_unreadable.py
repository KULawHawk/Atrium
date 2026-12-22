"""False-pass repro (2026-12-22): when git cannot be read (no .git, git missing, a failing command), check_all printed
`dirty=no` and omitted the 'not tied to the head sha' note, so an unreadable tree read as a clean one."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_all_git", ROOT / "scripts" / "check_all.py")
check_all = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_all)


def _drive(monkeypatch, capsys, tmp_path, git):
    repo = tmp_path / "locutus"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("", encoding="utf-8")

    class FakePopen:
        def __init__(self, *a, **k):
            self.stdout = iter(["5 passed in 0.1s\n"])

        def wait(self):
            return 0

    def fake_run(cmd, **k):
        if cmd[0] == "git":
            return git(cmd)
        return subprocess.CompletedProcess(cmd, 0, "ATRIUM-CHECK: PASS errors=0\n", "")

    monkeypatch.setattr(check_all.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(check_all.subprocess, "run", fake_run)
    monkeypatch.setattr(check_all, "_have", lambda k, n: True)
    rc = check_all.main(["--repo-dir", str(repo)])
    out = capsys.readouterr().out
    return rc, [l for l in out.splitlines() if l.startswith("CHECK-ALL:")][0], out


def _failing(cmd):
    raise subprocess.CalledProcessError(128, cmd)


def test_unreadable_git_is_not_reported_as_a_clean_tree(monkeypatch, capsys, tmp_path):
    rc, line, out = _drive(monkeypatch, capsys, tmp_path, _failing)
    assert "dirty=no" not in line, line
    assert "dirty=unknown" in line, line
    assert "NOTE:" in out and "not tied to the head sha" in out


def test_git_missing_is_not_reported_as_a_clean_tree(monkeypatch, capsys, tmp_path):
    def gone(cmd):
        raise FileNotFoundError("git")
    rc, line, out = _drive(monkeypatch, capsys, tmp_path, gone)
    assert "dirty=no" not in line, line


def test_a_clean_readable_tree_still_says_no(monkeypatch, capsys, tmp_path):
    rc, line, out = _drive(monkeypatch, capsys, tmp_path, lambda cmd: subprocess.CompletedProcess(cmd, 0, "", ""))
    assert rc == 0 and "dirty=no" in line and line.startswith("CHECK-ALL: PASS")


def test_a_dirty_tree_still_says_yes(monkeypatch, capsys, tmp_path):
    def git(cmd):
        return subprocess.CompletedProcess(cmd, 0, " M x.py\n" if "status" in cmd else "abc\n", "")
    rc, line, out = _drive(monkeypatch, capsys, tmp_path, git)
    assert "dirty=yes" in line and "uncommitted changes" in out

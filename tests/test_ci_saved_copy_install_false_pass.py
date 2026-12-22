"""ci_saved_copy_install must not print PASS having proved nothing (false-pass hunt, 2026-12-22)."""
from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
TOOL = NESTEGG / "ci_saved_copy_install.py"
sys.path.insert(0, str(NESTEGG))
import ci_saved_copy_install as csi  # noqa: E402


def _cli(mode: str, root: Path):
    return subprocess.run([sys.executable, "-I", str(TOOL), mode, "--root", str(root), "--lists", ""],
                          capture_output=True, text=True, timeout=60)


def test_install_with_no_lists_is_refused_not_pass_zero(tmp_path):
    r = _cli("install", tmp_path)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "PASS" not in r.stdout


def test_home_with_no_lists_is_refused(tmp_path):
    r = _cli("home", tmp_path)
    assert r.returncode != 0, r.stdout + r.stderr


def _fake_install(monkeypatch, tmp_path, log_line: str):
    py = tmp_path / "py"
    fake = types.SimpleNamespace(INSTALL_ROOT={}, env_python=lambda env: py)

    def locked_install(python, lines, lock, log):
        Path(log).write_text(log_line + "\n", encoding="utf-8")
        return 0
    fake.locked_install = locked_install
    monkeypatch.setattr(csi, "load", lambda path, name: fake)
    monkeypatch.setattr(csi, "lines_for", lambda ip, name: ["x==1"])
    monkeypatch.setattr(csi.venv.EnvBuilder, "create", lambda self, d: None)
    monkeypatch.setattr(csi.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="", stderr=""))


def test_a_file_built_for_another_python_taken_is_a_fail(monkeypatch, tmp_path, capsys):
    own = f"cp{sys.version_info[0]}{sys.version_info[1]}"
    other = "cp39" if own != "cp39" else "cp310"
    _fake_install(monkeypatch, tmp_path, f"saved copy: numpy-1.0-{other}-{other}-win_amd64.whl")
    rc = csi.install(tmp_path, tmp_path / "inst.py", ["demo"], "t")
    out = capsys.readouterr().out
    assert rc == 1, out
    assert "FAIL" in out


def test_clean_install_with_own_python_file_still_passes(monkeypatch, tmp_path, capsys):
    own = f"cp{sys.version_info[0]}{sys.version_info[1]}"
    _fake_install(monkeypatch, tmp_path, f"saved copy: numpy-1.0-{own}-{own}-win_amd64.whl")
    rc = csi.install(tmp_path, tmp_path / "inst.py", ["demo"], "t")
    assert rc == 0, capsys.readouterr().out

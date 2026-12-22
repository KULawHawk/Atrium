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


# ---- 12/22 back-check: a wrong list, root or installer must be a loud nonzero refusal, never "0 files added" / a traceback ----

def _run(*args: str):
    return subprocess.run([sys.executable, "-I", str(TOOL), *args], capture_output=True, text=True, timeout=120)


def test_home_with_a_list_that_does_not_exist_is_refused(tmp_path):
    r = _run("home", "--root", str(tmp_path / "AdAstra"), "--lists", "no_such_list_zz")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "no_such_list_zz" in r.stdout + r.stderr
    assert "HOME-COPY" not in r.stdout


def test_home_with_a_root_whose_parent_does_not_exist_is_refused(tmp_path):
    root = tmp_path / "missing_parent" / "AdAstra"
    r = _run("home", "--root", str(root), "--lists", "no_such_list_zz")
    assert r.returncode != 0, r.stdout + r.stderr
    assert "REFUSED" in r.stderr and not root.exists()


def test_home_may_create_its_own_root_when_the_parent_exists(tmp_path):
    """Negative control: the CI job passes a root that does not exist yet (RUNNER_TEMP/AdAstra); that must still work."""
    root = tmp_path / "AdAstra"
    r = _run("home", "--root", str(root), "--lists", "no_such_list_zz")
    assert "REFUSED" not in r.stderr  # refused for the list (above), not for the root


def test_install_with_a_root_that_does_not_exist_is_refused(tmp_path):
    r = _run("install", "--root", str(tmp_path / "nope"), "--lists", "workbench")
    assert r.returncode != 0 and "REFUSED" in r.stderr, r.stdout + r.stderr


def test_install_with_a_missing_installer_is_a_named_refusal_not_a_traceback(tmp_path):
    r = _run("install", "--root", str(tmp_path), "--installer", str(tmp_path / "none.py"), "--lists", "workbench")
    assert r.returncode != 0 and "REFUSED" in r.stderr and "Traceback" not in r.stderr, r.stdout + r.stderr

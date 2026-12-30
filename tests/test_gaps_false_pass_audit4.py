"""Pass 3 of the false-pass hunt: ci_saved_copy_install must not PASS when it took a wrong-Python file or ran nothing."""
import importlib.util
import re
import sys
from pathlib import Path

NEST = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _mod():
    spec = importlib.util.spec_from_file_location("ci_saved_copy_install_t", NEST / "ci_saved_copy_install.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class _IP:
    INSTALL_ROOT = {}

    def __init__(self, log_line):
        self.log_line = log_line

    def env_python(self, env):
        return Path(sys.executable)

    def locked_install(self, py, lines, lock, log):
        log.write_text(self.log_line + "\n", encoding="utf-8")
        return 0


def _run(monkeypatch, tmp_path, log_line, lists):
    m = _mod()
    ip = _IP(log_line)
    monkeypatch.setattr(m, "load", lambda p, n: ip)
    monkeypatch.setattr(m, "lines_for", lambda ip_, name: [])
    monkeypatch.setattr(m.venv, "EnvBuilder", lambda **k: type("B", (), {"create": lambda s, e: Path(e).mkdir(parents=True, exist_ok=True)})())
    return m.install(tmp_path, tmp_path / "x.py", lists, "t")


def test_wrong_python_file_taken_is_a_fail(monkeypatch, tmp_path, capsys):
    other = "cp311" if sys.version_info[:2] != (3, 11) else "cp310"
    rc = _run(monkeypatch, tmp_path, f"saved copy: numpy-1.0-{other}-{other}-win_amd64.whl", ["a"])
    out = capsys.readouterr().out
    assert rc == 1 and "SAVED-COPY-INSTALL: FAIL" in out, out


def test_no_lists_is_not_a_pass(monkeypatch, tmp_path, capsys):
    rc = _run(monkeypatch, tmp_path, "", [])
    out = capsys.readouterr().out
    assert rc == 1 and "PASS" not in out.splitlines()[-1], out


def test_control_clean_run_passes(monkeypatch, tmp_path, capsys):
    own = f"cp{sys.version_info[0]}{sys.version_info[1]}"
    rc = _run(monkeypatch, tmp_path, f"saved copy: numpy-1.0-{own}-{own}-win_amd64.whl", ["a"])
    assert rc == 0 and "SAVED-COPY-INSTALL: PASS 1" in capsys.readouterr().out


def _bsr():
    spec = importlib.util.spec_from_file_location("bsr_t", NEST / "build_saved_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_saved_release_with_no_files_is_not_a_pass(monkeypatch, capsys):
    m = _bsr()
    monkeypatch.setattr(m, "package_items", lambda: [])
    monkeypatch.setattr(m, "release_assets", lambda repo, tag: set())
    monkeypatch.setattr(m, "gh", lambda *a, **k: None)
    rc = m.main(["--repo", "o/n", "--kind", "packages"])
    out = capsys.readouterr().out
    assert rc == 1 and "SAVED-RELEASE: FAIL" in out.splitlines()[-1], out


def test_check_adastra_unreadable_disk_is_a_gap_not_an_info():
    """Static (no PowerShell in CI here): an unreadable free-space probe must not leave NESTEGG-CHECK: PASS."""
    text = (NEST / "Check-AdAstra.ps1").read_text(encoding="utf-8")
    assert "catch { Row 'GAP' 'Disk space'" in text
    assert "catch { Row 'INFO' 'Disk space'" not in text


def _own_tests(tmp_path, monkeypatch, summary):
    ip_spec = importlib.util.spec_from_file_location("install_parts_t4", NEST / "install_parts.py")
    m = importlib.util.module_from_spec(ip_spec)
    ip_spec.loader.exec_module(m)
    repo = tmp_path / "repo"
    (repo / "conclave_x" / "tests").mkdir(parents=True)
    (tmp_path / "locks" / "lists").mkdir(parents=True)
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    monkeypatch.setattr(m, "read_list", lambda p: {})
    monkeypatch.setattr(m, "load_sums", lambda w: {})
    monkeypatch.setattr(m, "lock_reqs", lambda *a, **k: ([], []))
    monkeypatch.setattr(m, "locked_install", lambda *a, **k: 0)

    def fake_run(cmd, log, **k):
        with Path(log).open("a", encoding="utf-8") as fh:
            fh.write(summary + "\n")
        return 0
    monkeypatch.setattr(m, "run", fake_run)
    rep = m.Report()
    envs = tmp_path / "envs"
    (envs / "_logs").mkdir(parents=True)
    m.own_tests(rep, {"name": "N", "roots": ["conclave_x"], "python": "3.13"}, repo, Path("py"), envs,
                tmp_path / "x.log", "done", "status")
    return rep


def test_own_tests_that_were_all_skipped_are_not_a_pass(tmp_path, monkeypatch):
    rep = _own_tests(tmp_path, monkeypatch, "======= 41 skipped in 0.30s =======")
    assert rep.passes == 0 and rep.fails == 1


def test_own_tests_control_passed_with_some_skips_still_pass(tmp_path, monkeypatch):
    rep = _own_tests(tmp_path, monkeypatch, "======= 40 passed, 1 skipped in 2.30s =======")
    assert rep.passes == 1 and rep.fails == 0


def _tess_branches():
    text = (NEST / "Check-AdAstra.ps1").read_text(encoding="utf-8")
    block = text.split("# --- Tesseract", 1)[1].split("function Find-FirstFile", 1)[0]
    exe_branch, rest = block.split("} elseif (Get-Command tesseract", 1)
    path_branch, missing = rest.split("} else { Row 'GAP' 'Tesseract' 'not found", 1)
    return exe_branch, path_branch, missing


def _guarded(branch: str, pass_row: str) -> None:
    """PASS exists only inside `if ($tv) { ... }`, and the GAP row exists only in the else of that same if."""
    guard = "if ($tv -match '^tesseract\\s+v?\\d+\\.\\d+') { " + pass_row
    assert branch.count(guard) == 1, branch
    assert branch.count("Row 'PASS' 'Tesseract'") == 1, "a second, unguarded PASS row"
    after = branch.split(guard, 1)[1]
    assert re.search(r"\}\s*\n\s*else \{ Row 'GAP' 'Tesseract'", after), "the else of the guard must be the GAP row"
    assert branch.index(guard) > branch.index("$tv = Try-Cmd"), "the version must be read before it is tested"


def test_tesseract_exe_branch_reads_its_own_version_and_guards_the_pass():
    exe_branch, _, _ = _tess_branches()
    assert "$tv = Try-Cmd $tessExe @('--version')" in exe_branch
    _guarded(exe_branch, "Row 'PASS' 'Tesseract' (\"{0} ({1})\" -f $tv, $tessExe)")
    assert "$tessExe is there" not in exe_branch and "is there but '--version' did not print a tesseract version line" in exe_branch


def test_tesseract_path_branch_reads_its_own_version_and_guards_the_pass():
    _, path_branch, _ = _tess_branches()
    assert "$tv = Try-Cmd 'tesseract' @('--version')" in path_branch
    _guarded(path_branch, "Row 'PASS' 'Tesseract' (\"{0} (on PATH: {1})\" -f $tv, (Get-Command tesseract).Source)")
    assert "did not print a tesseract version line to '--version'" in path_branch


def test_tesseract_not_found_stays_a_gap():
    _, _, missing = _tess_branches()
    assert "installer adds it" in missing


def test_the_tesseract_version_pattern_accepts_a_real_line_and_refuses_error_text():
    """The pattern the PS1 uses (-match, case-insensitive): a dead program that prints error text and exits 0 is not a version."""
    text = (NEST / "Check-AdAstra.ps1").read_text(encoding="utf-8")
    pat = re.search(r"\$tv -match '([^']+)'", text).group(1)
    for ok in ("tesseract 5.3.3", "tesseract v5.5.0.20241111", "tesseract 5.4.0-rc1"):
        assert re.match(pat, ok, re.I), ok
    for bad in ("The code execution cannot proceed because libtesseract-5.dll was not found. 5.3", "error: 2.38 not found", "5.3.3", "tesseract: command failed", ""):
        assert not re.match(pat, bad, re.I), bad
    assert text.count("$tv -match '" + pat + "'") == 2, "both branches use the same pattern"


def test_only_an_older_installer_may_skip_a_list_it_does_not_have_and_skipping_all_is_not_a_pass(tmp_path, capsys) -> None:
    """Atrium #218: the pre-#104 control stopped at a list added later, so it printed no result line at all."""
    csi = _mod()
    old = tmp_path / "old" / "install_parts.py"
    old.parent.mkdir()
    old.write_text("from pathlib import Path\nINSTALL_ROOT = {}\ndef env_python(e):\n    return e\n")
    assert csi.install(tmp_path, old, ["_test_env_workbench_share"], "t") == 1
    out = capsys.readouterr().out
    assert "SKIP  _test_env_workbench_share" in out and "SAVED-COPY-INSTALL: FAIL" in out and "PASS" not in out


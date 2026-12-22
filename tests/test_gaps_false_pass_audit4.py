"""Pass 3 of the false-pass hunt: ci_saved_copy_install must not PASS when it took a wrong-Python file or ran nothing."""
import importlib.util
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


def test_check_adastra_tesseract_that_gives_no_version_is_a_gap_not_a_pass():
    """Static (no PowerShell here): a tesseract.exe that is present but answers nothing to --version must not read PASS."""
    text = (NEST / "Check-AdAstra.ps1").read_text(encoding="utf-8")
    block = text.split("# --- Tesseract", 1)[1].split("function Find-FirstFile", 1)[0]
    assert "Row 'PASS' 'Tesseract' (\"{0} ({1})\" -f $tv, $tessExe)" in block
    assert "if ($tv) { Row 'PASS' 'Tesseract'" in block and "Row 'GAP' 'Tesseract'" in block
    assert block.count("Try-Cmd") >= 2, "the PATH branch must read the version too"

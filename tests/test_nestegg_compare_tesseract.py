"""compare_tesseract.py: the SET-11 comparison test for a Tesseract update (RC item IN-12).

Fake tesseract programs (small shell scripts) stand in for two installs, so these tests need no Tesseract.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="fake programs are POSIX shell scripts")


def _mod():
    spec = importlib.util.spec_from_file_location("compare_tesseract", NESTEGG / "compare_tesseract.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _fake(folder: Path, version: str = "tesseract 5.4.0", body: str = 'echo "text of $(basename "$1")"') -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "tesseract"
    exe.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "--version" ]; then echo "{version}"; exit 0; fi\n'
        f"{body}\n",
        encoding="utf-8",
    )
    exe.chmod(0o755)
    return folder


def test_inputs_are_fixed_and_checked() -> None:
    spec = json.loads((NESTEGG / "comparison" / "tesseract" / "inputs.json").read_text(encoding="utf-8"))
    m = _mod()
    assert len(spec["inputs"]) >= 3
    for pg in spec["inputs"]:
        assert m.sha256(NESTEGG / "comparison" / "tesseract" / pg["file"]) == pg["sha256"], pg["file"]


def test_same_text_is_pass(tmp_path: Path, capsys) -> None:
    m = _mod()
    rc = m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(_fake(tmp_path / "new", "tesseract 5.5.0"))])
    out = capsys.readouterr().out
    assert rc == 0 and out.strip().endswith("TESS-COMPARE: PASS 3"), out


def test_line_endings_and_trailing_spaces_do_not_count(tmp_path: Path, capsys) -> None:
    m = _mod()
    new = _fake(tmp_path / "new", body='printf "text of %s  \\r\\n\\r\\n" "$(basename "$1")"')
    assert m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(new)]) == 0, capsys.readouterr().out


def test_different_text_is_fail_with_the_difference(tmp_path: Path, capsys) -> None:
    m = _mod()
    new = _fake(tmp_path / "new", body='case "$1" in *page2*) echo "TOTAL 38 323 2O";; *) echo "text of $(basename "$1")";; esac')
    rc = m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(new)])
    out = capsys.readouterr().out
    assert rc == 1 and out.strip().endswith("TESS-COMPARE: FAIL 1"), out
    assert "+TOTAL 38 323 2O" in out and "stays in use" in out


def test_a_crash_or_missing_program_is_fail(tmp_path: Path, capsys) -> None:
    m = _mod()
    assert m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(_fake(tmp_path / "new", body="exit 3"))]) == 1
    assert "exit 3" in capsys.readouterr().out
    assert m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(tmp_path / "nothing")]) == 1
    assert "no tesseract.exe" in capsys.readouterr().out


def test_same_program_twice_is_fail(tmp_path: Path, capsys) -> None:
    m = _mod()
    old = _fake(tmp_path / "old")
    assert m.main(["--known", str(old), "--candidate", str(old)]) == 1
    assert "same program" in capsys.readouterr().out


def test_no_text_from_known_is_fail(tmp_path: Path, capsys) -> None:
    """Two installs that both read nothing agree, but that proves nothing (negative control for a vacuous PASS)."""
    m = _mod()
    blank = 'echo ""'
    rc = m.main(["--known", str(_fake(tmp_path / "old", body=blank)), "--candidate", str(_fake(tmp_path / "new", body=blank))])
    assert rc == 1 and "read no text" in capsys.readouterr().out


def test_unreadable_version_is_fail(tmp_path: Path, capsys) -> None:
    m = _mod()
    assert m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(_fake(tmp_path / "new", version="garbage"))]) == 1
    assert "no readable version" in capsys.readouterr().out


def test_a_changed_input_page_is_fail(tmp_path: Path, capsys) -> None:
    m = _mod()
    inputs = tmp_path / "in"
    shutil.copytree(NESTEGG / "comparison" / "tesseract", inputs)
    (inputs / "page1_prose.png").write_bytes(b"not the fixed page")
    rc = m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(_fake(tmp_path / "new")), "--inputs", str(inputs)])
    assert rc == 1 and "is not the fixed page" in capsys.readouterr().out


def test_script_only_reads_and_runs() -> None:
    src = (NESTEGG / "compare_tesseract.py").read_text(encoding="utf-8")
    for bad in ("unlink(", "rmtree", "os.remove", "shutil.move", "os.replace", "rename(", "pip install", "winget"):
        assert bad not in src, bad


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="no real Tesseract on this machine")
def test_real_tesseract_reads_the_fixed_pages(tmp_path: Path, capsys) -> None:
    """With a real Tesseract, a copy of the same program agrees with itself and reads the made-up words."""
    m = _mod()
    real = Path(shutil.which("tesseract")).resolve()
    copy = tmp_path / "copy"
    copy.mkdir()
    shutil.copy2(real, copy / "tesseract")
    rc = m.main(["--known", str(real.parent), "--candidate", str(copy)])
    out = capsys.readouterr().out
    assert rc == 0, out


def test_a_slow_page_that_keeps_printing_is_not_stopped_past_the_old_per_page_cap(tmp_path: Path, capsys, monkeypatch) -> None:
    """RUN-3: the 600 s number is a quiet period. Here it is 2 s and each page takes ~4 s but keeps writing."""
    m = _mod()
    monkeypatch.setattr(m, "RUN_GUARD_S", 2)
    slow = 'for i in 1 2 3 4 5 6 7 8; do echo tick >&2; sleep 0.5; done; echo "text of $(basename "$1")"'
    rc = m.main(["--known", str(_fake(tmp_path / "old", body=slow)), "--candidate", str(_fake(tmp_path / "new", "tesseract 5.5.0", body=slow))])
    out = capsys.readouterr().out
    assert rc == 0 and out.strip().endswith("TESS-COMPARE: PASS 3"), out


def test_a_silent_hung_page_is_still_a_loud_fail(tmp_path: Path, capsys, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "RUN_GUARD_S", 2)
    rc = m.main(["--known", str(_fake(tmp_path / "old")), "--candidate", str(_fake(tmp_path / "new", "tesseract 5.5.0", body="sleep 60"))])
    out = capsys.readouterr().out
    assert rc == 1 and "no progress for 2 s (hang guard)" in out and out.strip().endswith("TESS-COMPARE: FAIL 3"), out


def test_tesseract_runs_use_run_guard_s_as_the_quiet_period(tmp_path: Path, monkeypatch) -> None:
    """Pin the wiring: run() hands RUN_GUARD_S (600 s) to the guard as the quiet period, not another number."""
    from types import SimpleNamespace

    m = _mod()
    seen = {}

    def fake_run_guarded(argv, quiet_s, **kw):
        seen["quiet_s"] = quiet_s
        return SimpleNamespace(returncode=0, stdout="x", stderr="")

    monkeypatch.setattr(m, "_guard", lambda: SimpleNamespace(run_guarded=fake_run_guarded))
    m.run(tmp_path / "tesseract", ["--version"])
    assert m.RUN_GUARD_S == 600
    assert seen["quiet_s"] == m.RUN_GUARD_S

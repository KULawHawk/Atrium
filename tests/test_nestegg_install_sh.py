"""The Linux one-command install (Install-AdAstra.sh, Decision 262): same phases and result lines as the .ps1, phase 1
only checks, phase 4 is a named HOLD (Windows-only today), and no run ends PASS while that is so."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
SH = NESTEGG / "Install-AdAstra.sh"
pytestmark = pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="needs bash (Linux)")


def test_static_shape() -> None:
    code = SH.read_text(encoding="utf-8")
    assert code.isascii()
    run = "\n".join(ln for ln in code.splitlines() if not ln.lstrip().startswith("#"))  # the commands, not the header
    order = [code.index(s) for s in ('echo "=== phase 1', "fetch_code.py\" \"$@\"", "install_parts.py\" \"$@\"", 'echo "=== phase 4')]
    assert order == sorted(order)
    for banned in ("sudo", "apt-get", "apt ", "dnf ", "yum ", "pip install", "rm -", "curl ", "wget "):
        assert banned not in run, banned  # phase 1 checks; nothing is installed or deleted by this script
    assert "install_finish.py is Windows-only" in code and "NESTEGG-INSTALL: PASS" not in code.split("done_ ")[-1]
    assert subprocess.run(["bash", "-n", str(SH)]).returncode == 0


def _kit(tmp_path: Path, fetch_rc: int, parts_rc: int, tools=("git", "gh", "tesseract", "pdftoppm", "mutool", "python3.12")):
    kit = tmp_path / "kit"
    kit.mkdir(parents=True)
    shutil.copy(SH, kit / SH.name)
    shutil.copy(NESTEGG / "parts.json", kit / "parts.json")
    (kit / "fetch_code.py").write_text(f"import sys\nprint('FETCH', sys.argv[1:])\nsys.exit({fetch_rc})\n", encoding="utf-8")
    (kit / "install_parts.py").write_text(f"import sys\nprint('PARTS', sys.argv[1:])\nsys.exit({parts_rc})\n", encoding="utf-8")
    (kit / "saved_copies.py").write_text("print('0.0')\n", encoding="utf-8")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for t in tools:
        (bin_ / t).write_text("#!/bin/sh\necho 'stub 1.2.3'\nexit 0\n", encoding="utf-8")  # a program that runs prints a version
        (bin_ / t).chmod(0o755)
    (bin_ / "python3.13").symlink_to(sys.executable)
    for t in ("awk", "dirname", "uname", "head", "tr", "grep"):  # PATH is this folder only, so a program on the test machine cannot answer
        (bin_ / t).symlink_to(shutil.which(t))
    (bin_ / "df").write_text("#!/bin/sh\necho 'Filesystem 1024-blocks Used Available Capacity Mounted'\n"
                             "echo 'fake 999999999 1 524288000 1% /'\n", encoding="utf-8")  # 500 GB free
    (bin_ / "df").chmod(0o755)
    src = tmp_path / "src"
    for r in ("Conclave", "locutus", "sequoia", "obsidian", "atrium"):
        (src / r).mkdir(parents=True)
    return kit, bin_, src


def _run(kit: Path, bin_: Path, *args: str) -> tuple[int, list[str]]:
    env = {"PATH": str(bin_), "HOME": str(kit.parent)}
    r = subprocess.run([shutil.which("bash"), str(kit / SH.name), "--install-root", str(kit.parent / "root"), *args],
                       capture_output=True, text=True, env=env)
    return r.returncode, r.stdout.rstrip().splitlines()


def test_a_clean_run_still_ends_hold_for_the_windows_only_finish(tmp_path: Path) -> None:
    kit, bin_, src = _kit(tmp_path, 0, 0)
    rc, out = _run(kit, bin_, "--src", str(src))
    assert rc == 2 and "NESTEGG-PREREQS: PASS" in out and any(x.startswith("PARTS") for x in out)
    assert out[-1].startswith("NESTEGG-INSTALL: HOLD - installed, but phase 4 (finish, Windows-only today) ended HOLD")


def test_holds_are_named_and_a_phase3_fail_stops(tmp_path: Path) -> None:
    kit, bin_, src = _kit(tmp_path, 2, 2)
    rc, out = _run(kit, bin_, "--src", str(src))
    assert rc == 2 and "phase 2 (code), phase 3 (parts), phase 4 (finish, Windows-only today)" in out[-1]
    kit2, bin2, src2 = _kit(tmp_path / "b", 0, 1)
    rc, out = _run(kit2, bin2, "--src", str(src2))
    assert rc == 1 and out[-1] == "NESTEGG-INSTALL: FAIL - phase 3 exit 1 (see the FAIL rows above); phase 4 not started"


def test_a_missing_program_fails_phase_1_and_nothing_runs(tmp_path: Path) -> None:
    kit, bin_, src = _kit(tmp_path, 0, 0, tools=("git", "gh", "pdftoppm", "mutool", "python3.12"))
    rc, out = _run(kit, bin_, "--src", str(src))
    assert rc == 1 and any(x.startswith("FAIL  Tesseract OCR") for x in out) and "NESTEGG-PREREQS: FAIL 1" in out
    assert not any(x.startswith(("FETCH", "PARTS")) for x in out)
    assert out[-1] == "NESTEGG-INSTALL: FAIL - phase 1 ended 'NESTEGG-PREREQS: FAIL 1'; phase 2 not started"


def test_windows_only_options_are_refused(tmp_path: Path) -> None:
    kit, bin_, _ = _kit(tmp_path, 0, 0)
    rc, out = _run(kit, bin_, "--readers-on", "HtrQwen")
    assert rc == 1 and "Windows-only today; nothing installed" in out[-1]


def test_an_unreadable_parts_json_fails_phase_1(tmp_path: Path) -> None:
    """Reviewer 3, A1: a broken parts.json once left the Python-versions loop empty and phase 1 passed."""
    for i, body in enumerate(("{not json", '{"parts": [{"name": "x"}]}', None)):
        kit, bin_, src = _kit(tmp_path / str(i), 0, 0, tools=("git", "gh", "tesseract", "pdftoppm", "mutool"))  # no python3.12
        if body is None:
            (kit / "parts.json").unlink()
        else:
            (kit / "parts.json").write_text(body, encoding="utf-8")
        rc, out = _run(kit, bin_, "--src", str(src))
        assert rc == 1 and any(x.startswith("FAIL  parts.json") for x in out), (body, out)
        assert "NESTEGG-PREREQS: PASS" not in out and not any(x.startswith(("FETCH", "PARTS")) for x in out)


def test_a_program_on_path_that_cannot_run_fails_phase_1(tmp_path: Path) -> None:
    """Found on PATH is not working: a tesseract that dies on a missing shared library must not read PASS."""
    kit, bin_, src = _kit(tmp_path, 0, 0)
    (bin_ / "tesseract").write_text("#!/bin/sh\necho 'tesseract: error while loading shared libraries: libtesseract.so.5' >&2\nexit 127\n",
                                    encoding="utf-8")
    rc, out = _run(kit, bin_, "--src", str(src))
    assert rc == 1 and any(x.startswith("FAIL") and "Tesseract OCR" in x for x in out), out
    assert out[-1].startswith("NESTEGG-INSTALL: FAIL - phase 1 ended"), out
    assert not any(x.startswith("FETCH") or x.startswith("PARTS") for x in out)

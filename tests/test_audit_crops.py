"""Runs the CR-21 audit-crop kit tests (tools/audit_crops) under pytest.

Each kit test file prints a last line `TEST-...: PASS tests=N failed=0 SKIPPED=n`; this wrapper runs it in a
clean interpreter and fails on a non-zero exit or a missing PASS line. Skips (no PyMuPDF) are reported by the kit itself.
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "tools" / "audit_crops"
CASES = [("stage2", "test_cr21_overlap.py", "TEST-CR21: PASS"), ("stage1", "test_cr21_stage1.py", "TEST-CR21-S1: PASS")]


@pytest.mark.parametrize("folder,name,marker", CASES)
def test_kit_tests_pass(folder, name, marker):
    done = subprocess.run([sys.executable, "-I", "-B", str(ROOT / folder / name)], capture_output=True, text=True, timeout=300)
    last = (done.stdout.strip().splitlines() or [""])[-1]
    assert done.returncode == 0 and last.startswith(marker) and "failed=0" in last, done.stdout[-800:] + done.stderr[-800:]
    if "SKIPPED=0" not in last:  # a skip is not a pass: report it as a pytest skip so it is visible
        pytest.skip(f"kit tests skipped some cases (PyMuPDF missing?): {last}")

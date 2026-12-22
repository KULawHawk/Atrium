"""Comparison test for a Tesseract update (SET-11, RC item IN-12).

Jake 11/22 10:45 PM: "getting a version that we know is working, and then create a comparison test so we can
continually update, but also verify that the update is still working properly. But always keep a copy of the
last known working version, always."

The known-working Tesseract is locked in Install-Prereqs.ps1 ($TessVersion, its installer sha256 and the
tesseract.exe sha256 from Jake's working install). Before any other version becomes the one in use, run:

    python compare_tesseract.py --known <folder with the working tesseract> --candidate <folder with the new one>

Both are run on the same fixed synthetic pages (comparison/tesseract/, each checked against its sha256 first)
with the same arguments, and their text is compared. Last line:
    TESS-COMPARE: PASS n      every page gave the same text on both versions
    TESS-COMPARE: FAIL n      n problems; the differences are printed; keep the known-working version
Exit code 0 only on PASS.

This script only reads and runs the two programs on the fixed pages. It installs nothing, replaces nothing,
deletes nothing and changes no setting: switching versions stays the person's own step, and the kept installer
of the known-working version is never touched.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUTS = HERE / "comparison" / "tesseract"
RUN_GUARD_S = 600  # QUIET period per page (RUN-3): a page is stopped only after this long with no progress


def _guard():
    spec = importlib.util.spec_from_file_location("nestegg_progress_guard", HERE / "progress_guard.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def find_exe(folder: Path) -> Path | None:
    for name in ("tesseract.exe", "tesseract"):
        p = folder / name
        if p.is_file():
            return p
    return None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(exe: Path, args: list[str]) -> tuple[int, str, str]:
    env = dict(os.environ)
    env.pop("TESSDATA_PREFIX", None)  # each install reads its own language data, never a shared override
    p = _guard().run_guarded([str(exe), *args], RUN_GUARD_S, env=env, text=True, what="tesseract")
    return p.returncode, p.stdout, p.stderr


def version(exe: Path) -> str:
    rc, out, err = run(exe, ["--version"])
    for line in (out + "\n" + err).splitlines():
        line = line.strip()
        if line.lower().startswith("tesseract"):
            return line
    return ""


def normalise(text: str) -> list[str]:
    """Line endings and trailing spaces differ between builds without changing what was read."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--known", required=True, type=Path, help="folder holding the known-working tesseract")
    ap.add_argument("--candidate", required=True, type=Path, help="folder holding the version to compare")
    ap.add_argument("--inputs", type=Path, default=INPUTS, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    fails = 0

    def row(status: str, what: str, detail: str) -> None:
        nonlocal fails
        if status == "FAIL":
            fails += 1
        print(f"{status:<5} {what}  {detail}")

    exes = {}
    for label, folder in (("known", a.known), ("candidate", a.candidate)):
        exe = find_exe(folder)
        if exe is None:
            row("FAIL", label, f"no tesseract.exe in {folder}")
        else:
            exes[label] = exe
    if len(exes) == 2 and exes["known"].resolve() == exes["candidate"].resolve():
        row("FAIL", "candidate", "is the same program as known; a comparison needs two installs")
        exes.pop("candidate")

    try:
        spec = json.loads((a.inputs / "inputs.json").read_text(encoding="utf-8"))
        pages = spec["inputs"]
        args = [str(x) for x in spec["args"]]
        if not pages:
            raise ValueError("no pages listed")
    except (OSError, ValueError, KeyError, TypeError) as e:
        row("FAIL", "inputs", f"cannot read {a.inputs / 'inputs.json'}: {e}")
        pages, args = [], []
    for pg in pages:
        f = a.inputs / pg["file"]
        if not f.is_file():
            row("FAIL", pg["file"], "missing")
        elif sha256(f) != pg["sha256"]:
            row("FAIL", pg["file"], f"sha256 {sha256(f)} is not the fixed page's {pg['sha256']}")

    if fails:
        print(f"TESS-COMPARE: FAIL {fails}")
        return 1

    for label, exe in exes.items():
        v = version(exe)
        if v:
            row("INFO", label, f"{v} ({exe}, sha256 {sha256(exe)})")
        else:
            row("FAIL", label, f"{exe} gives no readable version")

    same = 0
    for pg in pages if not fails else []:
        f = a.inputs / pg["file"]
        texts = {}
        for label, exe in exes.items():
            try:
                rc, out, err = run(exe, [str(f), "stdout", *args])
            except subprocess.TimeoutExpired:
                row("FAIL", f"{pg['file']} ({label})", f"no progress for {RUN_GUARD_S} s (hang guard)")
                continue
            if rc != 0:
                row("FAIL", f"{pg['file']} ({label})", f"exit {rc}: {err.strip()[:300]}")
                continue
            texts[label] = normalise(out)
        if len(texts) != 2:
            continue
        if not any(texts["known"]):
            row("FAIL", pg["file"], "the known-working version read no text; the comparison cannot vouch for anything")
        elif texts["known"] == texts["candidate"]:
            same += 1
            row("PASS", pg["file"], f"same text on both ({len(texts['known'])} lines)")
        else:
            row("FAIL", pg["file"], "text differs:")
            for d in difflib.unified_diff(texts["known"], texts["candidate"], "known", "candidate", lineterm="", n=0):
                print("      " + d)

    if fails:
        print("The known-working version stays in use (SET-11); send the differences above to Jake.")
        print(f"TESS-COMPARE: FAIL {fails}")
        return 1
    print(f"TESS-COMPARE: PASS {same}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Proof on a real Windows disk of the option A home copy (IN-11, reviewer 3 conditions 1-6; run with python -I).

The coordinator, 11/28 11:14 PM CT: a 3-8 hour install started by Jake's Enter must not be the first test of new
code (P-9). This script runs in seconds, needs no network, installs nothing, and uses only a work folder you name
(it is created and left in place afterwards, a few KB; nothing is deleted, SEC-8). It runs the installer's own
saved_copies.py functions and the free-space lines of Install-AdAstra.ps1 against small fake files and needs:

  1  the home copy is a hard link: both names share the same bytes (same file id, link count 2)
  2  the read-only attribute is set and covers both names
  3  writing into the file in place is refused by name (PermissionError)
  4  replacing the file by rename still works, and the home name keeps the old, pinned bytes
  5  a second install from the home copy links again (a hard link to a read-only file)
  6  a refused link (another drive, FAT/exFAT, a share) makes a named separate copy
  7  no room for that copy is a named FAIL, and no INDEX entry claims the missing file
  8  a streamed release file (fake gh, no network) is joined once, checked, and linked
  9  the Doctor's report names each home file linked or separate
  10 the free-space lines of Install-AdAstra.ps1 (PowerShell 7, the only PowerShell a 340 kit runs under): PASS on a tiny need, a named FAIL that
     stops on a huge one, nothing in a dry run, and Held-GB counts linked bytes once
  11 a real refused link across drives, when --other-drive names a writable folder on another drive

  python -I ci_windows_proof.py --work <empty or new folder> [--other-drive <folder on another drive>]
Last line: NESTEGG-WINPROOF: PASS n | FAIL n (exit 0 / 1). On a system that is not Windows, the Windows-only
needs are SKIP rows (the script still runs its logic, as in the Atrium tests).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIN = os.name == "nt"


def _load_sc():
    spec = importlib.util.spec_from_file_location("nestegg_saved_copies_proof", HERE / "saved_copies.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Rows:
    def __init__(self) -> None:
        self.passes = self.fails = 0

    def row(self, status: str, what: str, detail: str) -> None:
        self.passes += status == "PASS"
        self.fails += status == "FAIL"
        print(f"{status:<5} {what:<34} {detail}", flush=True)

    def need(self, ok: bool, what: str, detail: str) -> bool:
        self.row("PASS" if ok else "FAIL", what, detail)
        return ok


def _read_only(path: Path) -> bool:
    st = os.stat(path)
    if WIN:
        return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
    return not (st.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _file(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def proof(work: Path, other: Path | None, r: Rows) -> None:
    sc = _load_sc()
    said: list[str] = []
    say = said.append

    # 1-4: link, read-only, in-place write refused, rename-replace keeps the home bytes
    home = work / "root" / "saved"
    dest = work / "placed" / "model.safetensors"
    old = b"pinned model bytes " * 64
    sha = _file(dest, old)
    sc._home_link(home, sha, dest, {"name": "model.safetensors", "bytes": len(old)}, say, "model.safetensors")
    h = home / sha
    linked = h.is_file() and os.path.samefile(h, dest) and os.stat(dest).st_nlink == 2
    r.need(linked, "1 hard link", f"{h} and {dest} are one file, link count {os.stat(dest).st_nlink if dest.exists() else 0}")
    r.need(_read_only(h) and _read_only(dest), "2 read-only, both names", "the attribute reads set on the home name and the placed name")
    if WIN or os.geteuid() != 0:
        try:
            with dest.open("r+b") as fh:
                fh.write(b"X")
            r.row("FAIL", "3 in-place write refused", "a write into the read-only file was ALLOWED; the backup would change")
        except PermissionError as exc:
            r.row("PASS", "3 in-place write refused", f"refused by name: {exc.__class__.__name__}: {exc.strerror or exc}")
    else:
        r.row("SKIP", "3 in-place write refused", "running as root on a system that is not Windows (root ignores the mode)")
    new = work / "placed" / "model.safetensors.new"
    _file(new, b"an updated model")
    try:
        sc._into_place(new, dest)
        ok = dest.read_bytes() == b"an updated model" and h.read_bytes() == old and sc.sha256_file(h) == sha
        kept = list(dest.parent.glob("model.safetensors.kept-*"))
        r.need(ok and len(kept) == 1, "4 rename-replace", f"the new file is in place, the home name still holds the pinned bytes, the old name is kept as {kept[0].name if kept else '?'}")
    except OSError as exc:
        r.row("FAIL", "4 rename-replace", f"replacing a read-only placed file failed: {exc}")

    # 5: a second install from the home copy links to the read-only home file
    cfg = {"locations": [{"name": "home copy", "kind": "folder", "path": str(home)}]}
    dest2 = work / "placed2" / "model.safetensors"
    got = sc.fetch(sha, len(old), "model.safetensors", dest2, cfg, work / "root", say=say)
    r.need(got == "home copy" and dest2.is_file() and os.path.samefile(dest2, h), "5 second install links",
           f"fetch said {got!r}; {dest2} {'is' if dest2.is_file() and os.path.samefile(dest2, h) else 'is NOT'} the home file")

    # 6-7: a refused link makes a named separate copy; no room makes a named FAIL
    real_link, real_usage = os.link, shutil.disk_usage

    def refuse(a, b):
        raise OSError(17, "The system cannot move the file to a different disk drive")
    home6 = work / "root6" / "saved"
    dest6 = work / "placed6" / "w.bin"
    sha6 = _file(dest6, b"six" * 100)
    said.clear()
    sc.os.link = refuse
    try:
        sc._home_link(home6, sha6, dest6, {"name": "w.bin", "bytes": 300}, say, "w.bin")
        sep = (home6 / sha6).is_file() and not os.path.samefile(home6 / sha6, dest6)
        r.need(sep and any("separate copy (hard link not possible" in s for s in said), "6 refused link: copy",
               f"separate copy made and named: {[s for s in said if 'home copy' in s][:1]}")
        home7 = work / "root7" / "saved"
        dest7 = work / "placed7" / "w.bin"
        sha7 = _file(dest7, b"seven" * 100)
        said.clear()
        sc.shutil.disk_usage = lambda p: namedtuple("U", "total used free")(100, 90, 10)
        sc._home_link(home7, sha7, dest7, {"name": "w.bin", "bytes": 500}, say, "w.bin")
        fail = any(s.startswith("FAIL") and "home copy: not made" in s for s in said)
        r.need(fail and not (home7 / sc.INDEX).exists(), "7 no room: named FAIL", f"{[s for s in said if s.startswith('FAIL')][:1]}")
    finally:
        sc.os.link, sc.shutil.disk_usage = real_link, real_usage

    # 8: a streamed release file (fake gh) joined once, checked, linked
    rel = work / "rel"
    big = work / "orig.bin"
    data = os.urandom(3000)
    big.write_bytes(data)
    e = sc.split(big, rel, 1000)

    def fake_stream(repo, tag, nm, write):
        b = (rel / nm).read_bytes()
        for i in range(0, len(b), 256):
            write(b[i:i + 256])
    sc._gh_ok, sc._gh_stream = (lambda: True), fake_stream
    sc._release_index = lambda repo, tag: json.loads((rel / sc.INDEX).read_text(encoding="utf-8"))
    cfg8 = {"locations": [{"name": "home copy", "kind": "folder", "path": "{install_root}/saved"},
                          {"name": "models release", "kind": "github_release", "repo": "o/r", "tag": "t"}]}
    dest8 = work / "placed8" / "big.bin"
    got = sc.fetch(e["sha256"], 3000, "big.bin", dest8, cfg8, work / "root8", say=say)
    h8 = work / "root8" / "saved" / e["sha256"]
    r.need(got == "models release" and dest8.read_bytes() == data and h8.is_file() and os.path.samefile(h8, dest8)
           and not list(dest8.parent.glob("*.joining-*")), "8 streamed join + link",
           f"3 pieces streamed into one file, checked, linked into the home copy (fetch said {got!r})")

    # 9: the Doctor's report
    rows9: list[str] = []
    counts = sc.home_report(home, say=rows9.append)
    r.need(counts == (1, 0, 0) and "linked" in rows9[0], "9 Doctor report", f"linked, separate, failed = {counts}")
    rows9.clear()
    counts6 = sc.home_report(home6, say=rows9.append)
    r.need(counts6 == (0, 1, 0) and "separate" in rows9[0], "9 Doctor report (copy)", f"linked, separate, failed = {counts6}")

    # 10: the free-space lines of Install-AdAstra.ps1, run as written, against small fake needs
    if WIN:
        ps_lines(work, r)
    else:
        r.row("SKIP", "10 free-space lines (PowerShell)", "not Windows: PowerShell 7 is not here")

    # 11: a real refused link across drives
    if other is None:
        r.row("SKIP", "11 real cross-drive refusal", "no --other-drive folder given")
    else:
        other.mkdir(parents=True, exist_ok=True)
        said.clear()
        dest11 = work / "placed11" / "x.bin"
        sha11 = _file(dest11, b"eleven" * 50)
        sc._home_link(other / "saved", sha11, dest11, {"name": "x.bin", "bytes": 300}, say, "x.bin")
        h11 = other / "saved" / sha11
        r.need(h11.is_file() and not os.path.samefile(h11, dest11) and any("separate copy" in s for s in said),
               "11 real cross-drive refusal", f"{h11}: {[s for s in said if 'home copy' in s][:1]}")


def ps_lines(work: Path, r: Rows) -> None:
    """Install-AdAstra.ps1's own Free-GB / Held-GB / Need-Free text, cut out of the file and run as written."""
    src = (HERE / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    m = re.search(r"(?ms)^\$Phase3WorstGB = \d+\n(.*?^function Need-Free.*?^\}\n)", src)
    if not m:
        r.row("FAIL", "10 free-space lines (PowerShell)", "could not find the functions in Install-AdAstra.ps1")
        return
    # Done and the result-file writer it calls, each whole to its closing brace (Done spans lines since v7c item 10;
    # Write-ResultFile catches its own errors, so a helper it lacks here only gives a WARN line, never a stop)
    done = "\n".join(re.search(rf"(?ms)^function {f}\b.*?^\}}$", src).group(0) for f in ("Write-ResultFile", "Done"))
    pwsh = os.environ.get("ADASTRA_PWSH") or shutil.which("pwsh")   # PowerShell 7 only (PC-17); never the stock 5.1
    if not pwsh:
        r.row("FAIL", "10 free-space lines (PowerShell)", "PowerShell 7 (pwsh) was not found; set ADASTRA_PWSH to it")
        return
    root = work / "psroot"
    root.mkdir(parents=True, exist_ok=True)
    (root / "a.bin").write_bytes(b"x" * 4096)
    os.link(root / "a.bin", root / "b.bin")

    def run(call: str, dry: bool) -> tuple[int, str]:
        script = work / "ps_proof.ps1"
        script.write_text("$ErrorActionPreference = 'Stop'\n"
                          f"$InstallRoot = '{root}'\n$here = '{HERE}'\n$DryRun = ${'true' if dry else 'false'}\n"
                          f"{done}\n{m.group(1)}\n{call}\n", encoding="utf-8")
        p = subprocess.run([pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                           capture_output=True, text=True)
        return p.returncode, (p.stdout + p.stderr).strip()
    rc, out = run("Need-Free 'phase 9' 0.001", False)
    r.need(rc == 0 and "PASS  free space before phase 9" in out, "10 tiny need: PASS", out.splitlines()[-1] if out else f"exit {rc}")
    rc, out = run("Need-Free 'phase 9' 999999; Write-Host 'NOT STOPPED'", False)
    r.need(rc == 1 and "NESTEGG-INSTALL: FAIL - phase 9 needs about 999999 GB free" in out and "NOT STOPPED" not in out,
           "10 huge need: named FAIL", out.splitlines()[-1] if out else f"exit {rc}")
    rc, out = run("Need-Free 'phase 9' 999999; Write-Host 'DRY GOES ON'", True)
    r.need(rc == 0 and "DRY GOES ON" in out and "FAIL" not in out, "10 dry run: no check", out.splitlines()[-1] if out else f"exit {rc}")
    rc, out = run("Write-Host ('HELD ' + (Held-GB))", False)
    r.need(rc == 0 and re.search(r"HELD 0(\.0)?\b", out) is not None, "10 Held-GB", f"{out.splitlines()[-1] if out else rc} (4 KB linked twice counts once, rounds to 0.0 GB)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--other-drive", type=Path, default=None)
    a = ap.parse_args(argv)
    if a.work.exists() and any(a.work.iterdir()):
        print(f"NESTEGG-WINPROOF: FAIL 1 ({a.work} is not empty; give a new folder, nothing is overwritten)")
        return 1
    a.work.mkdir(parents=True, exist_ok=True)
    r = Rows()
    try:
        proof(a.work, a.other_drive, r)
    except Exception as exc:  # any surprise is a named FAIL, never a quiet stop
        r.row("FAIL", "proof stopped", f"{type(exc).__name__}: {exc}")
    print(f"NESTEGG-WINPROOF: {'FAIL ' + str(r.fails) if r.fails else 'PASS ' + str(r.passes)}")
    return 1 if r.fails else 0


if __name__ == "__main__":
    sys.exit(main())

"""Nestegg phase 2: the code. Puts the five repos in <InstallRoot>\\src at the exact commits of one release.

Decision I2 = C (Jake, 11/20/2026): download from GitHub at one tested release by default (the person's own GitHub
sign-in, read access granted by Jake), and an offline bundle made on request for a computer without GitHub access.

  python -I fetch_code.py fetch  --src <InstallRoot>\\src [--pins release_pins.json] [--bundle <folder>] [--dry-run]
  python -I fetch_code.py verify --src <folder> [--pins release_pins.json]
  python -I fetch_code.py make-bundle --from <folder holding the five clones> --out <empty folder> [--pins ...]

The release is release_pins.json beside this file: one full 40-hex commit per repo and a status. Only a release
whose status is "tested" can end PASS; a "draft" release installs exactly the same way and ends HOLD, so an
untested set of commits never reads as a release (DEC-18). The pins are checked, never guessed: a missing,
short or malformed commit is a FAIL before anything is downloaded.

fetch, from GitHub: `git clone` over HTTPS with the person's `gh` sign-in given to git for that one command
(`-c credential.helper=!gh auth git-credential`), so no git or Windows setting is changed. From a bundle: each
bundle's sha256 must equal bundle_manifest.json before git reads it. Either way the new copy is built beside the
old one as <repo>.new-<time>, checked out detached at the pin, and must read back that exact HEAD with a clean
tree. Only then is an older copy at another commit renamed <repo>.kept-<time> (SET-11: the last working copy is
kept; nothing is ever deleted, SEC-8) and the new one moved into place. A copy already at the pin with a clean tree
is left exactly as it is. A copy with local changes is kept the same way and named as such in a WARN row.

verify never changes anything: it reports each repo's commit against the pin (used when the installer is pointed at
a developer's own clones with -Src, which it must never rewrite).

make-bundle reads the clones without changing them (each is copied to a temporary bare repository, and only there
is a ref made for the pinned commit) and writes one <repo>.bundle per repo plus bundle_manifest.json (commit and
sha256). Repos only: no manual, KB, key or patient material is ever put in a bundle (SEC-3, SEC-4).

Last line: NESTEGG-CODE: PASS n | HOLD n (...) | FAIL n. Exit 0 / 2 / 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _child_env_mod():
    """child_env.py, loaded by path (python -I keeps this folder off sys.path). One rule for every child's environment."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("nestegg_child_env", HERE / "child_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ce = _child_env_mod()
PINS = HERE / "release_pins.json"
REPO_DIRS = ("Conclave", "locutus", "sequoia", "obsidian", "atrium")  # the folder names Install-AdAstra.ps1 expects
GITHUB = "https://github.com"  # one place, so tests can point the fetch at local repos
SHA40 = re.compile(r"^[0-9a-f]{40}$")
OWNER_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
GH_CRED = "credential.helper=!gh auth git-credential"
STATUSES = ("tested", "draft")
# Files are checked out as committed (CI tested these bytes): a Windows git with core.autocrlf=true turned hashed JSON
# into CRLF and broke the Locutus pin check (Obsidian .gitattributes note, PC check of #49). Written into the new
# copy's own .git/config only; no global git setting changes. A repo's own .gitattributes eol= lines still apply
# (Conclave keeps its PowerShell files CRLF that way).
BYTE_EXACT = ("--config", "core.autocrlf=false", "--config", "core.eol=lf")


class Report:
    def __init__(self) -> None:
        self.fails = self.holds = self.passes = 0

    def row(self, verdict: str, what: str, detail: str) -> None:
        if verdict == "FAIL":
            self.fails += 1
        elif verdict == "HOLD":
            self.holds += 1
        elif verdict == "PASS":
            self.passes += 1
        print(f"{verdict:<5} {what}: {detail}", flush=True)

    def final(self) -> int:
        if self.fails:
            print(f"NESTEGG-CODE: FAIL {self.fails}, HOLD {self.holds}, PASS {self.passes}")
            return 1
        if self.holds:
            print(f"NESTEGG-CODE: HOLD {self.holds}, PASS {self.passes} (not a clean result: see the HOLD rows)")
            return 2
        print(f"NESTEGG-CODE: PASS {self.passes}")
        return 0


def load_pins(path: Path) -> tuple[dict | None, list[str]]:
    """(pins, problems). Every problem is named; a pins file with any problem is never used."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, [f"{path} could not be read as JSON ({type(exc).__name__}: {exc})"]
    probs = []
    if not isinstance(doc, dict) or doc.get("schema") != 1:
        return None, [f"{path}: schema must be 1"]
    if doc.get("status") not in STATUSES:
        probs.append(f"{path}: status must be one of {', '.join(STATUSES)} (got {doc.get('status')!r})")
    if not isinstance(doc.get("release"), str) or not doc["release"].strip():
        probs.append(f"{path}: release must name the release")
    repos = doc.get("repos")
    if not isinstance(repos, dict):
        return None, probs + [f"{path}: repos must be an object"]
    if set(repos) != set(REPO_DIRS):
        miss = sorted(set(REPO_DIRS) - set(repos))
        extra = sorted(set(repos) - set(REPO_DIRS))
        probs.append(f"{path}: repos must be exactly {', '.join(REPO_DIRS)}"
                     + (f"; missing {', '.join(miss)}" if miss else "") + (f"; unknown {', '.join(extra)}" if extra else ""))
    for name, r in repos.items():
        if not isinstance(r, dict):
            probs.append(f"{path}: repos.{name} must be an object")
            continue
        if not isinstance(r.get("repo"), str) or not OWNER_REPO.match(r["repo"]):
            probs.append(f"{path}: repos.{name}.repo must be OWNER/NAME (got {r.get('repo')!r})")
        if not isinstance(r.get("commit"), str) or not SHA40.match(r["commit"]):
            probs.append(f"{path}: repos.{name}.commit must be a full 40-character lower-case commit (got {r.get('commit')!r})")
    return (None if probs else doc), probs


def fs_name(path: Path) -> str | None:
    """The file-system name of the volume holding `path` ('NTFS', 'exFAT', ...); '' if Windows cannot say; None off Windows."""
    if os.name != "nt":
        return None
    import ctypes
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    buf = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, None, 0, None, None, None, buf, 64)
    return buf.value if ok else ""


def needs_safe_directory(path: Path) -> bool:
    """exFAT/FAT keep no file owner, so git calls every checkout there 'dubious ownership' and refuses it (the IN-11 v4 phase-2
    failure on E:). True on a Windows volume that is not NTFS (or whose type cannot be read)."""
    name = fs_name(path)
    return name is not None and name.upper() != "NTFS"


def git(args: list[str], cwd: Path | None = None, extra_c: list[str] | None = None) -> subprocess.CompletedProcess:
    cmd = ["git"]
    if cwd is not None and needs_safe_directory(cwd):
        # this one checkout only (the one the installer made), for this one command: nothing written to any git config
        cmd += ["-c", f"safe.directory={Path(cwd).resolve().as_posix()}"]
        # a reused checkout on such a volume is not proven ours: planted hooks and a file-system monitor must not run (R3b C1)
        cmd += ["-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}"]
    for c in extra_c or []:
        cmd += ["-c", c]
    cmd += args
    # Allow-list (child_env.py). Only a call that names gh as its credential helper (the clone and the fetch from GitHub)
    # gets the GitHub CLI's own credential names; every other git command (rev-parse, status, checkout, a clone from a
    # local bundle ...) gets none.
    tier = "github" if GH_CRED in (extra_c or []) else "local"
    env = ce.child_env(tier, dict(GIT_TERMINAL_PROMPT="0"))  # never a hidden password prompt; a missing sign-in is a FAIL row
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env)


def head_and_clean(d: Path) -> tuple[str | None, bool | None, str]:
    """(HEAD commit, tree clean?, problem). Untracked files count as changes: they are someone's work too."""
    if not (d / ".git").exists():
        return None, None, "not a git checkout"
    h = git(["rev-parse", "HEAD"], cwd=d)
    if h.returncode != 0:
        return None, None, f"git rev-parse failed: {h.stderr.strip()[-200:]}"
    s = git(["status", "--porcelain", "--untracked-files=normal"], cwd=d)
    if s.returncode != 0:
        return h.stdout.strip(), None, f"git status failed: {s.stderr.strip()[-200:]}"
    return h.stdout.strip(), s.stdout.strip() == "", ""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def free_name(base: Path, tag: str) -> Path:
    p = base.with_name(f"{base.name}.{tag}-{stamp()}")
    n = 1
    while p.exists():
        p = base.with_name(f"{base.name}.{tag}-{stamp()}-{n}")
        n += 1
    return p


def build_copy(name: str, pin: dict, new: Path, bundle: Path | None, manifest: dict | None) -> str | None:
    """Make a checkout of the pinned commit at `new`. Returns the problem, or None."""
    commit = pin["commit"]
    if bundle is not None:
        ent = (manifest or {}).get("repos", {}).get(name)
        f = bundle / f"{name}.bundle"
        if not isinstance(ent, dict) or ent.get("commit") != commit:
            return (f"the bundle manifest has no entry for {name} at {commit[:12]}"
                    + (f" (it has {str(ent.get('commit'))[:12]})" if isinstance(ent, dict) else ""))
        if not f.is_file():
            return f"{f} is missing"
        got = sha256(f)
        if got != ent.get("sha256"):
            return f"{f} sha256 {got[:16]}... does not match the manifest's {str(ent.get('sha256'))[:16]}...; not read"
        r = git(["clone", *BYTE_EXACT, "--no-checkout", "--quiet", str(f), str(new)])
    else:
        url = f"{GITHUB}/{pin['repo']}.git"
        r = git(["clone", *BYTE_EXACT, "--no-checkout", "--quiet", url, str(new)], extra_c=["credential.helper=", GH_CRED])
    if r.returncode != 0:
        tail = r.stderr.strip()[-300:]
        hint = "" if bundle is not None else (" (is GitHub signed in? run 'gh auth login' once, and ask Jake for read "
                                              "access to the repo)")
        return f"git clone failed{hint}: {tail}"
    if git(["cat-file", "-e", f"{commit}^{{commit}}"], cwd=new).returncode != 0:
        f2 = git(["fetch", "--quiet", "origin", commit], cwd=new,
                 extra_c=None if bundle is not None else ["credential.helper=", GH_CRED])
        if f2.returncode != 0 or git(["cat-file", "-e", f"{commit}^{{commit}}"], cwd=new).returncode != 0:
            return f"the pinned commit {commit} is not in {pin['repo']}" + (f": {f2.stderr.strip()[-200:]}" if f2.stderr else "")
    co = git(["checkout", "--quiet", "--detach", commit], cwd=new)
    if co.returncode != 0:
        return f"git checkout {commit[:12]} failed: {co.stderr.strip()[-300:]}"
    head, clean, prob = head_and_clean(new)
    if prob or head != commit or not clean:
        return f"the new copy does not read back as {commit[:12]} with a clean tree (HEAD {head}, clean {clean}{', ' + prob if prob else ''})"
    return None


def fetch(src: Path, pins: dict, bundle: Path | None, dry: bool, rep: Report) -> None:
    manifest = None
    if bundle is not None:
        try:
            manifest = json.loads((bundle / "bundle_manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            rep.row("FAIL", "offline bundle", f"{bundle / 'bundle_manifest.json'} could not be read ({type(exc).__name__}); nothing fetched")
            return
        if manifest.get("release") != pins["release"]:
            rep.row("FAIL", "offline bundle", f"the bundle is for release {manifest.get('release')!r}, the installer for "
                                              f"{pins['release']!r}; nothing fetched")
            return
    elif not dry and shutil.which("gh") is None:
        rep.row("FAIL", "GitHub CLI", "gh is not on PATH (phase 1 installs it); the repos cannot be downloaded")
        return
    if not dry:
        src.mkdir(parents=True, exist_ok=True)
    source = f"offline bundle {bundle}" if bundle is not None else "GitHub (your own gh sign-in)"
    for name in REPO_DIRS:
        pin = pins["repos"][name]
        commit = pin["commit"]
        dest = src / name
        head, clean, prob = head_and_clean(dest) if dest.exists() else (None, None, "")
        if dest.exists() and head == commit and clean:
            rep.row("PASS", name, f"already at {commit[:12]} with a clean tree; left as it is")
            continue
        if dry:
            what = "fetch" if not dest.exists() else f"fetch beside the copy at {(head or prob)[:12]}, then keep that copy as {name}.kept-<time>"
            rep.row("TODO", name, f"would {what}: {pin['repo']} at {commit[:12]} from {source}")
            continue
        new = free_name(dest, "new")
        problem = build_copy(name, pin, new, bundle, manifest)
        if problem:
            note = f"; the partial download is left at {new.name} (nothing deleted)" if new.exists() else ""
            rep.row("FAIL", name, problem + note + ("" if not dest.exists() else f"; the existing copy {dest} is untouched"))
            continue
        if dest.exists():
            kept = free_name(dest, "kept")
            try:
                dest.rename(kept)
            except OSError as exc:
                rep.row("FAIL", name, f"could not set the existing copy aside as {kept.name} ({exc.strerror or exc}; close any "
                                      f"program using it); the new copy is ready at {new.name}, the existing copy is untouched")
                continue
            if clean is False:
                rep.row("WARN", name, f"the copy that was here had local changes; it is kept whole at {kept.name}")
            else:
                rep.row("INFO", name, f"the copy that was here ({(head or prob)[:12]}) is kept at {kept.name}")
        try:
            new.rename(dest)
        except OSError as exc:
            rep.row("FAIL", name, f"could not move the new copy into place ({exc.strerror or exc}); it is at {new.name}")
            continue
        rep.row("PASS", name, f"{pin['repo']} at {commit[:12]} from {source}; HEAD read back, tree clean")


def verify(src: Path, pins: dict, rep: Report) -> None:
    for name in REPO_DIRS:
        commit = pins["repos"][name]["commit"]
        d = src / name
        if not d.is_dir():
            rep.row("FAIL", name, f"{d} is missing")
            continue
        head, clean, prob = head_and_clean(d)
        if prob:
            rep.row("FAIL", name, f"{d}: {prob}")
        elif head != commit:
            rep.row("HOLD", name, f"at {head[:12]}, not the release's {commit[:12]} (left as it is: this folder is not the installer's to change)")
        elif not clean:
            rep.row("HOLD", name, f"at {commit[:12]} but with local changes (left as they are)")
        else:
            rep.row("PASS", name, f"at {commit[:12]} with a clean tree")


def make_bundle(clones: Path, out: Path, pins: dict, rep: Report) -> None:
    if out.exists() and any(out.iterdir()):
        rep.row("FAIL", "offline bundle", f"{out} is not empty; choose an empty folder (nothing there is touched)")
        return
    out.mkdir(parents=True, exist_ok=True)
    man = {"schema": 1, "release": pins["release"], "status": pins["status"], "made_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "repos": {}}
    for name in REPO_DIRS:
        commit = pins["repos"][name]["commit"]
        d = clones / name
        if not (d / ".git").exists():
            rep.row("FAIL", name, f"{d} is not a git clone")
            continue
        if git(["cat-file", "-e", f"{commit}^{{commit}}"], cwd=d).returncode != 0:
            rep.row("FAIL", name, f"{d} does not hold the pinned commit {commit[:12]} (fetch it there first)")
            continue
        with tempfile.TemporaryDirectory(prefix="adastra-bundle-") as td:
            bare = Path(td) / "r.git"
            r = git(["clone", "--bare", "--no-local", "--quiet", str(d), str(bare)])
            if r.returncode != 0:
                rep.row("FAIL", name, f"could not copy {d} ({r.stderr.strip()[-200:]})")
                continue
            git(["update-ref", "refs/heads/adastra-release", commit], cwd=bare)
            f = out / f"{name}.bundle"
            b = git(["bundle", "create", str(f), "refs/heads/adastra-release"], cwd=bare)
            if b.returncode != 0 or not f.is_file():
                rep.row("FAIL", name, f"git bundle failed: {b.stderr.strip()[-200:]}")
                continue
        man["repos"][name] = {"repo": pins["repos"][name]["repo"], "commit": commit, "bundle": f.name,
                              "size_bytes": f.stat().st_size, "sha256": sha256(f)}
        rep.row("PASS", name, f"{f.name}: {commit[:12]}, {f.stat().st_size:,} bytes")
    if rep.fails:
        rep.row("FAIL", "offline bundle", "bundle_manifest.json not written (a bundle without every repo is not a release)")
        return
    (out / "bundle_manifest.json").write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
    rep.row("INFO", "offline bundle", f"{out / 'bundle_manifest.json'}: copy the whole folder; install with "
                                      f"Install AdAstra.cmd -Bundle <that folder>")


def main(argv: list[str] | None = None) -> int:
    ce.utf8_stdout()
    ap = argparse.ArgumentParser(description="Nestegg phase 2: the five repos at one release")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--src", type=Path, required=True)
    f.add_argument("--bundle", type=Path, default=None)
    f.add_argument("--dry-run", action="store_true")
    v = sub.add_parser("verify")
    v.add_argument("--src", type=Path, required=True)
    m = sub.add_parser("make-bundle")
    m.add_argument("--from", dest="clones", type=Path, required=True)
    m.add_argument("--out", type=Path, required=True)
    for p in (f, v, m):
        p.add_argument("--pins", type=Path, default=PINS)
    a = ap.parse_args(argv)
    rep = Report()
    pins, probs = load_pins(a.pins)
    for pr in probs:
        rep.row("FAIL", "release pins", pr)
    if pins is None:
        return rep.final()
    print(f"Nestegg phase 2 (code): release {pins['release']} ({pins['status']}){'  [DRY RUN]' if getattr(a, 'dry_run', False) else ''}")
    if a.cmd == "fetch":
        fetch(a.src, pins, a.bundle, a.dry_run, rep)
    elif a.cmd == "verify":
        verify(a.src, pins, rep)
    else:
        make_bundle(a.clones, a.out, pins, rep)
    if pins["status"] != "tested" and a.cmd != "make-bundle" and not rep.fails:
        done = "would be installed exactly" if getattr(a, "dry_run", False) else "the code matches it exactly"
        rep.row("HOLD", "release", f"{pins['release']} is a {pins['status']}, not a tested release: {done}, "
                                   "but it is not a release candidate until its commits are marked tested")
    return rep.final()


if __name__ == "__main__":
    sys.exit(main())

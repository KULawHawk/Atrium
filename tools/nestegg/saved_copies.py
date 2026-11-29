"""Saved copies of every package and model file (Jake 11/23 12:40 AM CT, Decision 30 A; run with python -I).

Two copies, both his: a private GitHub release built by a runner from our hash lists, and a home copy on his PC
pulled from that release. The installer looks in an ORDERED list of copy locations (saved_copies.json) and takes
the first copy whose bytes match the pinned sha256; the original site is the last resort. Every file is
hash-checked every time, whichever copy it came from. A changed file is refused by name, never used.

Layout (shared with the package accounting thread's packages half), content-addressed so names never collide:
  - a file of at most max_part_bytes is stored as  <sha256>
  - a larger one is stored as parts               <sha256>.p001, <sha256>.p002, ...   (GitHub: under 2 GiB each)
  - INDEX.json maps  sha256 -> {"name", "bytes", "parts": [{"sha256", "bytes"}, ...] or []}
A home or network folder holds the same names flat in one folder, with the same INDEX.json. Jake's home-network
drive (11/23 12:44 AM: a large external disk on his own network) becomes one more "folder" entry; no code change.

The release is private, so reading it uses the person's own `gh` sign-in (never a key in a file); without it that
location is skipped with a row saying so, and the next location is tried.

  python -I saved_copies.py split <file> <out-folder> [--max-part-bytes N]   (release build: add a file)
  python -I saved_copies.py check <folder>                                   (every file in INDEX.json, by hash)
  python -I saved_copies.py pull --to <home-folder> [--only sha,...]          (home copy from the release)
  python -I saved_copies.py fetch <sha256> <dest> --name N [--bytes B] [--root R]  (one file, saved copies only)
Last line of check/pull: SAVED-COPIES: PASS n | FAIL n. Of fetch: SAVED-COPY: PASS <from where> | FAIL
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "saved_copies.json"
GH_MAX_ASSET = 2 * 1024**3  # GitHub: each release file must be under 2 GiB
INDEX = "INDEX.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_config(path: Path = CONFIG) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    if int(cfg["max_part_bytes"]) >= GH_MAX_ASSET:
        raise ValueError(f"max_part_bytes {cfg['max_part_bytes']} must be under GitHub's 2 GiB limit")
    return cfg


def expand(path: str, install_root: Path) -> Path:
    return Path(os.path.expandvars(path.replace("{install_root}", str(install_root))))


# ---- adding a file (release build side) ---------------------------------------------------------------------------

def split(src: Path, out: Path, max_part_bytes: int, name: str | None = None) -> dict:
    """Store one file content-addressed in `out`, cut into parts if needed, and add it to out/INDEX.json."""
    out.mkdir(parents=True, exist_ok=True)
    whole = sha256_file(src)
    size = src.stat().st_size
    entry = {"name": name or src.name, "bytes": size, "parts": []}
    if size <= max_part_bytes:
        shutil.copyfile(src, out / whole)
    else:
        with src.open("rb") as fh:
            n = 0
            while True:
                chunk = fh.read(max_part_bytes)
                if not chunk:
                    break
                n += 1
                part = out / f"{whole}.p{n:03d}"
                part.write_bytes(chunk)
                entry["parts"].append({"sha256": hashlib.sha256(chunk).hexdigest(), "bytes": len(chunk)})
    idx_path = out / INDEX
    idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.exists() else {}
    old = idx.get(whole)
    if old and old["bytes"] != size:
        raise ValueError(f"{whole} already in the index with a different size")
    idx[whole] = entry
    tmp = idx_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(idx, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(idx_path)
    return {"sha256": whole, **entry}


NO_SPACE = "not enough disk: "  # prefix of a refusal for lack of free space (said as FAIL)
CHANGED = "copy changed: "  # prefix of a refusal where bytes WERE there but did not match the pin (said as WARN)


def asset_names(sha: str, entry: dict) -> list[str]:
    return [f"{sha}.p{i:03d}" for i in range(1, len(entry["parts"]) + 1)] if entry["parts"] else [sha]


# ---- getting a file (installer side) ------------------------------------------------------------------------------

def _unique(path: Path, tag: str) -> Path:
    """A name beside `path` that is not taken: <name>.<tag>-<time>[-n]. Nothing is ever overwritten or deleted (SEC-8)."""
    base = f"{path.name}.{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
    out, n = path.with_name(base), 1
    while out.exists():
        n += 1
        out = path.with_name(f"{base}-{n}")
    return out


def _into_place(tmp: Path, dest: Path) -> None:
    """Move a checked file to `dest`. A different file already at `dest` is set aside as .kept-<time>, never replaced."""
    if dest.exists():
        dest.rename(_unique(dest, "kept"))
    tmp.replace(dest)


def _join_verified(sha: str, entry: dict, getpart, dest: Path) -> str | None:
    """Assemble `dest` from its stored pieces; return None on success or the reason it was refused.

    Every piece is found and checked before anything is written, so a copy that lacks a piece leaves no file behind.
    A join that fails after writing began leaves its partial file under its own name, said in the reason; nothing is
    deleted (SEC-8: the installer removes only its own scratch test folders, Decision 50 A)."""
    pieces = []
    for i, nm in enumerate(asset_names(sha, entry)):
        piece = getpart(nm)
        if piece is None:
            return getattr(getpart, "why", {}).get(nm) or f"{nm} not in this copy"
        if entry["parts"]:
            want = entry["parts"][i]
            got = sha256_file(piece)
            if got != want["sha256"] or piece.stat().st_size != want["bytes"]:
                return f"{CHANGED}part {nm} changed (sha256 {got})"
        pieces.append(piece)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = _unique(dest, "joining")
    try:
        with tmp.open("wb") as out:
            for piece in pieces:
                with piece.open("rb") as fh:
                    shutil.copyfileobj(fh, out, 1 << 20)
        got = sha256_file(tmp)
        if got != sha or tmp.stat().st_size != entry["bytes"]:
            return f"{CHANGED}assembled file sha256 {got} is not the pinned {sha} (the joined file is left at {tmp}; nothing deleted)"
        _into_place(tmp, dest)
        return None
    except OSError as exc:
        left = f"; the partial file is left at {tmp}, nothing deleted" if tmp.exists() else ""
        return f"could not write {dest} ({exc.strerror or exc}){left}"


def _folder_get(loc: Path):
    return lambda nm: (loc / nm) if (loc / nm).is_file() else None


def _gh_ok() -> bool:
    gh = shutil.which("gh")
    if not gh:
        return False
    return subprocess.run([gh, "auth", "status"], capture_output=True).returncode == 0


def _release_get(repo: str, tag: str, scratch: Path):
    gh = shutil.which("gh")

    def get(nm: str) -> Path | None:
        p = scratch / nm
        if p.is_file():
            return p
        r = subprocess.run([gh, "release", "download", tag, "-R", repo, "-p", nm, "-D", str(scratch)],
                           capture_output=True, text=True)
        return p if r.returncode == 0 and p.is_file() else None
    return get


_RELEASE_INDEX: dict = {}


def _release_index(repo: str, tag: str) -> dict | None:
    """The release's INDEX.json, read once per run into its own new folder (left in place: nothing deleted)."""
    key = (repo, tag)
    if key not in _RELEASE_INDEX:
        got = _release_get(repo, tag, Path(tempfile.mkdtemp(prefix="saved_idx_")))(INDEX)
        _RELEASE_INDEX[key] = json.loads(got.read_text(encoding="utf-8")) if got else None
    return _RELEASE_INDEX[key]


def _gh_download(repo: str, tag: str, nm: str, out: Path) -> str | None:
    """Download one release asset to exactly `out`. None on success, else the reason with gh's own last words."""
    r = subprocess.run([shutil.which("gh"), "release", "download", tag, "-R", repo, "-p", nm, "-O", str(out)],
                       capture_output=True, text=True, check=False)
    if r.returncode == 0 and out.is_file():
        return None
    tail = (r.stderr or r.stdout or "").strip().replace("\n", " ")[-200:]
    return f"gh exit {r.returncode}" + (f": {tail}" if tail else "")


def _piece_getter(repo: str, tag: str, home: Path, sha: str, entry: dict):
    """Pieces of one file from the release, kept in the home copy under their final names. Each is downloaded to its
    own .download-<time> name, checked against its pin, and only then renamed; a piece already there that fails its
    check is set aside as .kept-<time> and downloaded fresh, so a stale or partial piece is never reused. Nothing is
    deleted: a refused download stays under its own name and the reason says where (SEC-8)."""
    names = asset_names(sha, entry)
    wants = {nm: (entry["parts"][i] if entry["parts"] else {"sha256": sha, "bytes": entry["bytes"]}) for i, nm in enumerate(names)}

    def ok(path: Path, want: dict) -> bool:
        return path.stat().st_size == want["bytes"] and sha256_file(path) == want["sha256"]

    def get(nm: str) -> Path | None:
        want, p = wants[nm], home / nm
        if p.is_file():
            if ok(p, want):
                return p
            p.rename(_unique(p, "kept"))  # a stale or partial piece from an earlier run: set aside, never reused
        tmp = _unique(p, "download")
        problem = _gh_download(repo, tag, nm, tmp)
        changed = problem is None and not ok(tmp, want)
        if changed:
            problem = f"the downloaded piece does not match its pinned sha256 {want['sha256'][:12]}..."
        if problem is not None:
            left = f"; the download is left at {tmp}, nothing deleted" if tmp.exists() else ""
            get.why[nm] = f"{CHANGED if changed else ''}{nm} could not be taken from release {repo}@{tag} ({problem}{left})"
            return None
        tmp.replace(p)
        return p
    get.why = {}
    return get


def _disk_short(folder: Path, need: int) -> str | None:
    """None when `folder`'s drive has `need` bytes free, else the refusal with GB needed and GB free."""
    probe = folder
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    if free >= need:
        return None
    return f"{NO_SPACE}needs about {need / 1e9:.1f} GB on {folder} (the pieces plus the joined file), {free / 1e9:.1f} GB free"


def home_folder(cfg: dict, install_root: Path) -> Path:
    """The home copy: the first 'folder' location (saved_copies.json), else <InstallRoot>/saved."""
    for loc in cfg["locations"]:
        if loc["kind"] == "folder":
            return expand(loc["path"], install_root)
    return install_root / "saved"


def _home_index_add(home: Path, sha: str, entry: dict) -> None:
    """Record a file whose pieces are now in the home copy, so the next install finds it there first."""
    idx_path = home / INDEX
    idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.is_file() else {}
    idx[sha] = entry
    tmp = _unique(idx_path, "writing")
    tmp.write_text(json.dumps(idx, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(idx_path)


def _release_exists(repo: str, tag: str) -> bool:
    """False only when GitHub says this release does not exist yet (a newly listed tag before its first publish)."""
    r = subprocess.run([shutil.which("gh"), "release", "view", tag, "-R", repo, "--json", "tagName"],
                       capture_output=True, text=True)
    return not (r.returncode != 0 and "release not found" in (r.stderr or "").lower())


def fetch(sha: str, size: int | None, name: str, dest: Path, cfg: dict, install_root: Path,
          origin_url: str | None = None, say=print) -> str | None:
    """Put the file with this sha256 at `dest`. Returns the location name it came from, or None (with rows said)."""
    if dest.is_file() and (size is None or dest.stat().st_size == size) and sha256_file(dest) == sha:
        return "already present"
    for loc in cfg["locations"]:
        kind, label = loc["kind"], loc["name"]
        if kind == "folder":
            folder = expand(loc["path"], install_root)
            idx_path = folder / INDEX
            if not idx_path.is_file():
                say(f"SKIP  {name:<28} {label}: no {INDEX} at {folder}")
                continue
            entry = json.loads(idx_path.read_text(encoding="utf-8")).get(sha)
            if not entry:
                say(f"SKIP  {name:<28} {label}: not in this copy")
                continue
            why = _join_verified(sha, entry, _folder_get(folder), dest)
        elif kind == "github_release":
            if not loc.get("repo"):
                say(f"SKIP  {name:<28} {label}: release repository not chosen yet (it must be private)")
                continue
            if not _gh_ok():
                say(f"SKIP  {name:<28} {label}: GitHub CLI not signed in (sign in with 'gh auth login'; your own step)")
                continue
            entry = (_release_index(loc["repo"], loc["tag"]) or {}).get(sha)
            if not entry:
                say(f"SKIP  {name:<28} {label}: not in release {loc['repo']}@{loc['tag']}")
                continue
            # the pieces are downloaded into the home copy and kept there (Decision 30 A home copy; SEC-8: never a
            # temporary folder that is deleted afterwards), so the next install finds them without GitHub
            home = home_folder(cfg, install_root)
            why = _disk_short(home, 2 * entry["bytes"])
            if why is None:
                home.mkdir(parents=True, exist_ok=True)
                why = _join_verified(sha, entry, _piece_getter(loc["repo"], loc["tag"], home, sha, entry), dest)
                if why is None:
                    _home_index_add(home, sha, entry)
        elif kind == "origin":
            if not origin_url:
                say(f"SKIP  {name:<28} {label}: no original address recorded")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = _unique(dest, "download")
            try:
                urllib.request.urlretrieve(origin_url, tmp)
                got = sha256_file(tmp)
                why = None if got == sha and size in (None, tmp.stat().st_size) else f"{CHANGED}original site sent sha256 {got}"
                if why is None:
                    _into_place(tmp, dest)
            except OSError as exc:
                why = f"download failed: {exc}"
            if why is not None and tmp.exists():
                why += f" (the downloaded file is left at {tmp}; nothing deleted)"
        else:
            say(f"FAIL  {name:<28} unknown copy kind {kind!r} in saved_copies.json")
            continue
        if why is None:
            return label
        if why.startswith(NO_SPACE):  # never a quiet skip: the next location would hit the same full disk
            say(f"FAIL  {name:<28} {label}: {why}")
        elif why.startswith(CHANGED):  # a copy that is there but not the pinned bytes is never a quiet skip
            say(f"WARN  {name:<28} {label}: {why}")
        else:
            say(f"SKIP  {name:<28} {label}: {why}")
    return None


def place_hf_snapshot(repo_id: str, revision: str, files: dict, hub_cache: Path, cfg: dict, install_root: Path,
                      say=print, ref: str = "main") -> Path | None:
    """Put a pinned Hugging Face snapshot into the standard hub cache from the saved copies (no origin here: the
    caller's own downloader is the original-site step). Files are written as plain files under
    snapshots/<revision>/ (as huggingface_hub itself does on Windows without symlinks), and refs/main points at the
    pinned revision (or `ref`, the tag the reader asks for). Returns the snapshot folder only when EVERY file matched its pin, else None."""
    locs = {"locations": [loc for loc in cfg["locations"] if loc["kind"] != "origin"]}
    if not usable(locs["locations"], install_root):
        return None
    repo_dir = hub_cache / ("models--" + repo_id.replace("/", "--"))
    snap = repo_dir / "snapshots" / revision
    for path, meta in sorted(files.items()):
        if not meta.get("sha256"):
            say(f"SKIP  {repo_id}/{path}: no pinned sha256, so not taken from a saved copy")
            return None
        if fetch(meta["sha256"], meta.get("bytes"), f"{repo_id}/{path}", snap / path, locs, install_root, say=say) is None:
            return None
    (repo_dir / "refs").mkdir(parents=True, exist_ok=True)
    (repo_dir / "refs" / ref).write_text(revision, encoding="utf-8")  # the name the reader asks for (main or a tag)
    return snap


def usable(locations: list[dict], install_root: Path) -> list[str]:
    """Names of the copy locations that can be read right now (a folder with an index, or a chosen, signed-in release)."""
    out = []
    for loc in locations:
        if loc["kind"] == "folder" and (expand(loc["path"], install_root) / INDEX).is_file():
            out.append(loc["name"])
        elif loc["kind"] == "github_release" and loc.get("repo") and _gh_ok():
            out.append(loc["name"])
    return out


# ---- commands -----------------------------------------------------------------------------------------------------

def check_folder(folder: Path, say=print) -> int:
    idx = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    fails = 0
    for sha, entry in sorted(idx.items()):
        with tempfile.TemporaryDirectory() as td:
            why = _join_verified(sha, entry, _folder_get(folder), Path(td) / "x")
        if why:
            fails += 1
            say(f"FAIL  {entry['name']:<28} {why}")
        else:
            say(f"PASS  {entry['name']:<28} {entry['bytes']:,} bytes")
    say(f"SAVED-COPIES: PASS {len(idx)}" if not fails else f"SAVED-COPIES: FAIL {fails}")
    return 1 if fails else 0


def pull(to: Path, cfg: dict, only: set[str] | None = None, say=print) -> int:
    """Fill a home folder from the release: same names, same INDEX.json, each piece hash-checked."""
    rels = [loc for loc in cfg["locations"] if loc["kind"] == "github_release" and loc.get("repo")]
    if not rels:
        say("SAVED-COPIES: FAIL 1 (no private release repository chosen in saved_copies.json yet)")
        return 1
    if not _gh_ok():
        say("SAVED-COPIES: FAIL 1 (GitHub CLI not signed in; run 'gh auth login' yourself, then this again)")
        return 1
    to.mkdir(parents=True, exist_ok=True)
    idx: dict = {}
    getters: dict = {}
    for rel in rels:  # one home folder and one merged INDEX.json for every release
        if not _release_exists(rel["repo"], rel["tag"]):
            if not rel.get("until_published"):  # a release that should be there and is not: never a quiet pass
                say(f"SAVED-COPIES: FAIL 1 (release {rel['repo']}@{rel['tag']} does not exist)")
                return 1
            # marked "until_published" in saved_copies.json: listed before its first publish (reviewer 3 on #114)
            say(f"SKIP  release {rel['repo']}@{rel['tag']} is not published yet (marked until_published); the other releases are pulled")
            continue
        get = _release_get(rel["repo"], rel["tag"], Path(tempfile.mkdtemp(prefix="saved_idx_")))
        idx_file = get(INDEX)
        if not idx_file:
            say(f"SAVED-COPIES: FAIL 1 (no {INDEX} in release {rel['repo']}@{rel['tag']})")
            return 1
        part = json.loads(idx_file.read_text(encoding="utf-8"))
        idx.update(part)
        getters.update({s: _release_get(rel["repo"], rel["tag"], to) for s in part})
    need = sum(e["bytes"] for s, e in idx.items() if not only or s in only)
    free = shutil.disk_usage(to).free
    if free < need + 2 * 1024**3:
        say(f"SAVED-COPIES: FAIL 1 (needs {need / 1e9:.1f} GB plus 2 GB spare on {to}; {free / 1e9:.1f} GB free)")
        return 1
    fails = 0
    ok: set[str] = set()
    for sha, entry in sorted(idx.items()):
        if only and sha not in only:
            continue
        for i, nm in enumerate(asset_names(sha, entry)):
            want = entry["parts"][i] if entry["parts"] else {"sha256": sha, "bytes": entry["bytes"]}
            p = to / nm
            if p.is_file() and p.stat().st_size == want["bytes"] and sha256_file(p) == want["sha256"]:
                continue
            got = getters[sha](nm)
            if not got or sha256_file(got) != want["sha256"]:
                fails += 1
                say(f"FAIL  {entry['name']:<28} {nm} missing or changed in the release")
                break
        else:
            ok.add(sha)
            say(f"PASS  {entry['name']:<28} {entry['bytes']:,} bytes")
    merged = to / INDEX
    old = json.loads(merged.read_text(encoding="utf-8")) if merged.is_file() else {}
    old.update({s: e for s, e in idx.items() if s in ok})
    merged.write_text(json.dumps(old, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    say("SAVED-COPIES: PASS" if not fails else f"SAVED-COPIES: FAIL {fails}")
    return 1 if fails else 0


def fetch_one(sha: str, size: int | None, name: str, dest: Path, cfg: dict, install_root: Path, say=print) -> int:
    """One pinned file from the saved copies only (never the original site); a file already at dest is never replaced."""
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        say(f"SAVED-COPY: FAIL {name}: {sha!r} is not a sha256")
        return 1
    if dest.exists() and not (dest.is_file() and sha256_file(dest) == sha):
        say(f"SAVED-COPY: FAIL {name}: {dest} already exists with other bytes; left untouched")
        return 1
    locs = {"locations": [loc for loc in cfg["locations"] if loc["kind"] != "origin"]}
    notes: list[str] = []
    src = fetch(sha, size, name, dest, locs, install_root, origin_url=None, say=notes.append)
    for w in notes:
        if src is None or w.startswith("WARN"):  # where it looked is shown only when it was not found; WARN always
            say(w)
    if src is None:
        say(f"SAVED-COPY: FAIL {name}: not found with sha256 {sha} in any saved copy")
        return 1
    say(f"SAVED-COPY: PASS {name} from {src} (sha256 checked) at {dest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("split")
    s.add_argument("file", type=Path)
    s.add_argument("out", type=Path)
    s.add_argument("--name")
    s.add_argument("--max-part-bytes", type=int)
    c = sub.add_parser("check")
    c.add_argument("folder", type=Path)
    p = sub.add_parser("pull")
    p.add_argument("--to", type=Path, required=True)
    p.add_argument("--only", default="")
    f = sub.add_parser("fetch")  # Install-Prereqs.ps1 (Decision 174 B): one pinned program from the saved copies only
    f.add_argument("sha256")
    f.add_argument("dest", type=Path)
    f.add_argument("--name", required=True)
    f.add_argument("--bytes", type=int, default=None)
    f.add_argument("--root", type=Path, default=Path.home() / "AdAstra")
    a = ap.parse_args(argv)
    cfg = load_config()
    if a.cmd == "split":
        e = split(a.file, a.out, a.max_part_bytes or int(cfg["max_part_bytes"]), a.name)
        print(json.dumps(e))
        return 0
    if a.cmd == "check":
        return check_folder(a.folder)
    if a.cmd == "fetch":
        return fetch_one(a.sha256.lower(), a.bytes, a.name, a.dest, cfg, a.root)
    return pull(a.to, cfg, {x for x in a.only.split(",") if x} or None)


if __name__ == "__main__":
    sys.exit(main())

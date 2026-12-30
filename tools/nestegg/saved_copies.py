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
  python -I saved_copies.py held <folder> [...]                              (GB held, linked bytes once)
  python -I saved_copies.py reusable <install_root>                          (model files already in place, by hash)
Last line of check/pull: SAVED-COPIES: PASS n | FAIL n. Of fetch: SAVED-COPY: PASS <from where> | FAIL
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent


# This file also runs on its own (the adastra-saved-copies repo carries a copy without its neighbours), so the GitHub
# CLI's environment is built here when child_env.py is not beside it. Same rule either way: an allow-list of NAMES, the
# GitHub CLI's own credential names and nothing else key-named. Values are never read, printed or logged.
_GH_ALLOW = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOMEDRIVE",
    "HOMEPATH", "HOME", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "USERNAME", "USER", "LOGNAME", "LANG", "XDG_CONFIG_HOME",
    "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE",
    "SSL_CERT_DIR", "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST", "GH_CONFIG_DIR", "GH_REPO"})


def gh_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for the GitHub CLI: an allow-list plus gh's own credential names, nothing else key-named.
    The shared rule (child_env.py, github tier) when that file is beside this one, else the short list above."""
    src = os.environ if environ is None else environ
    rule = HERE / "child_env.py"
    if rule.is_file():
        import importlib.util
        spec = importlib.util.spec_from_file_location("nestegg_child_env", rule)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.child_env("github", environ=src)
    return {k: v for k, v in src.items() if k.upper() in _GH_ALLOW}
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
    return subprocess.run([gh, "auth", "status"], env=gh_env(), capture_output=True).returncode == 0


def _release_get(repo: str, tag: str, scratch: Path):
    gh = shutil.which("gh")

    def get(nm: str) -> Path | None:
        p = scratch / nm
        if p.is_file():
            return p
        r = subprocess.run([gh, "release", "download", tag, "-R", repo, "-p", nm, "-D", str(scratch)],
                           env=gh_env(), capture_output=True, text=True)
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


def _gh_stream(repo: str, tag: str, nm: str, write) -> str | None:
    """Stream one release asset through `write(bytes)` (gh writes it to stdout with -O -), so a piece never needs a
    file of its own. None on success, else the reason with gh's own last words. gh's error text is read on its own
    thread, and a failed write (a full disk) stops gh at once, so neither pipe can leave this waiting forever."""
    import threading

    proc = subprocess.Popen([shutil.which("gh"), "release", "download", tag, "-R", repo, "-p", nm, "-O", "-"],
                            env=gh_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err: list[bytes] = []
    reader = threading.Thread(target=lambda: err.append(proc.stderr.read()), daemon=True)
    reader.start()
    failed = None
    try:
        for chunk in iter(lambda: proc.stdout.read(1 << 20), b""):
            write(chunk)
    except OSError as exc:
        failed = f"could not write the file ({exc.strerror or exc})"
        proc.kill()
    finally:
        proc.stdout.close()
        rc = proc.wait()
        reader.join()
    if failed:
        return failed
    if rc == 0:
        return None
    tail = b"".join(err).decode("utf-8", "replace").strip().replace("\n", " ")[-200:]
    return f"gh exit {rc}" + (f": {tail}" if tail else "")


def _stream_join(repo: str, tag: str, sha: str, entry: dict, dest: Path) -> str | None:
    """Option A (IN-11 disk): every piece is streamed straight into one .joining-<time> file beside `dest`, each
    piece and the whole file hashed on the way, so the bytes are on disk once. A refused file is left under its own
    name and the reason says where; nothing is deleted (SEC-8)."""
    names = asset_names(sha, entry)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = _unique(dest, "joining")
    whole = hashlib.sha256()
    try:
        with tmp.open("wb") as out:
            for i, nm in enumerate(names):
                want = entry["parts"][i] if entry["parts"] else {"sha256": sha, "bytes": entry["bytes"]}
                piece, size = hashlib.sha256(), [0]

                def write(b: bytes) -> None:
                    out.write(b)
                    piece.update(b)
                    whole.update(b)
                    size[0] += len(b)
                problem = _gh_stream(repo, tag, nm, write)
                if problem is not None:
                    return f"{nm} could not be taken from release {repo}@{tag} ({problem}; the partial file is left at {tmp}, nothing deleted)"
                if piece.hexdigest() != want["sha256"] or size[0] != want["bytes"]:
                    return (f"{CHANGED}part {nm} from release {repo}@{tag} does not match its pinned sha256 "
                            f"{want['sha256'][:12]}... (the partial file is left at {tmp}, nothing deleted)")
        if whole.hexdigest() != sha or tmp.stat().st_size != entry["bytes"]:
            return f"{CHANGED}assembled file sha256 {whole.hexdigest()} is not the pinned {sha} (the joined file is left at {tmp}; nothing deleted)"
        _into_place(tmp, dest)
        return None
    except OSError as exc:
        left = f"; the partial file is left at {tmp}, nothing deleted" if tmp.exists() else ""
        return f"could not write {dest} ({exc.strerror or exc}){left}"


def _link_whole(src: Path, sha: str, entry: dict, dest: Path) -> str | None:
    """Place a home-copy file stored whole as a hard link (no second set of bytes), after checking its hash. None on
    success, else why not (the caller then copies). A different file at `dest` is set aside, never replaced."""
    if not src.is_file():
        return f"{src.name} not in this copy"
    got = sha256_file(src)
    if got != sha or src.stat().st_size != entry["bytes"]:
        return f"{CHANGED}the copy in this folder has sha256 {got}, not the pinned {sha}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = _unique(dest, "linking")
    try:
        os.link(src, tmp)
    except OSError as exc:
        return f"could not link ({exc.strerror or exc})"
    _into_place(tmp, dest)
    return None


def _read_only(path: Path) -> None:
    """Mark a file read-only. On Windows the attribute belongs to the file's bytes, not to one name, so the placed
    file and its home-copy link are both covered: a program that tries to write into it fails loudly instead of
    silently changing the backup. Renaming it (how this installer replaces a file) still works."""
    os.chmod(path, stat.S_IMODE(path.stat().st_mode) & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _home_link(home: Path, sha: str, dest: Path, entry: dict, say, name: str) -> None:
    """Keep the home copy of a checked file as a second name for the same bytes (a hard link, same drive), stored
    whole as <home>/<sha>. A different file already at that name is set aside as .kept-<time>. On another drive, or
    where links are refused, it is copied instead if the drive has room; otherwise a WARN row says the file has no
    home copy yet. Nothing is ever deleted (SEC-8)."""
    home.mkdir(parents=True, exist_ok=True)
    target = home / sha
    whole = {"name": entry.get("name", name), "bytes": entry["bytes"], "parts": []}
    if target.is_file():
        try:
            if os.path.samefile(target, dest):
                return _home_index_add(home, sha, whole)
        except OSError:
            pass
        if target.stat().st_size == entry["bytes"] and sha256_file(target) == sha:
            return _home_index_add(home, sha, whole)  # a real second copy is already there: keep it
        target.rename(_unique(target, "kept"))
    try:
        os.link(dest, target)
        how = "linked"
    except OSError as exc:
        short = _disk_short(home, entry["bytes"])
        if short:
            say(f"FAIL  {name:<28} home copy: not made (hard link not possible: {exc.strerror or exc}; {short}); the placed file is the only copy")
            return
        tmp = _unique(target, "copying")
        shutil.copyfile(dest, tmp)
        if sha256_file(tmp) != sha:
            say(f"FAIL  {name:<28} home copy: not made (the copy at {tmp} does not match its pin; left there, nothing deleted)")
            return
        tmp.replace(target)
        how = "copied"
        say(f"INFO  {name:<28} home copy: separate copy (hard link not possible: {exc.strerror or exc})")
    try:
        _read_only(target)
    except OSError as exc:
        say(f"WARN  {name:<28} home copy {how}, but could not be marked read-only ({exc.strerror or exc})")
    _home_index_add(home, sha, whole)


def _disk_short(folder: Path, need: int) -> str | None:
    """None when `folder`'s drive has `need` bytes free, else the refusal with GB needed and GB free."""
    probe = folder
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    if free >= need:
        return None
    return f"{NO_SPACE}needs about {need / 1e9:.1f} GB on {folder}, {free / 1e9:.1f} GB free"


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


PLACED = "PLACED.json"  # sha256 -> the places an install put that file; the Doctor checks each has its home copy


def _placed_add(home: Path, sha: str, dest: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    path = home / PLACED
    led = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    where = led.setdefault(sha, [])
    if str(dest) not in where:
        where.append(str(dest))
        tmp = _unique(path, "writing")
        tmp.write_text(json.dumps(led, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)


def _ensure_home(cfg: dict, install_root: Path, sha: str, dest: Path, name: str, say) -> None:
    """Every file an install uses has its home copy (HR14), however it got there, an earlier run's placed file
    included (reviewer 3 on #124: a re-run after "home copy: not made" must not pass silently)."""
    home = home_folder(cfg, install_root)
    idx_path = home / INDEX
    entry = json.loads(idx_path.read_text(encoding="utf-8")).get(sha) if idx_path.is_file() else None
    stored = entry and all((home / nm).is_file() for nm in asset_names(sha, entry))
    if not stored:
        _home_link(home, sha, dest, {"name": name, "bytes": dest.stat().st_size}, say, name)
    _placed_add(home, sha, dest)


def placed_report(home: Path, say=print) -> int:
    """Files an install placed whose home copy is missing from the home INDEX or its folder. Returns the count."""
    path = home / PLACED
    if not path.is_file():
        return 0
    idx = json.loads((home / INDEX).read_text(encoding="utf-8")) if (home / INDEX).is_file() else {}
    gaps = 0
    for sha, where in sorted(json.loads(path.read_text(encoding="utf-8")).items()):
        entry = idx.get(sha)
        if not entry or not all((home / nm).is_file() for nm in asset_names(sha, entry)):
            gaps += 1
            say(f"FAIL  {Path(where[0]).name:<28} placed at {where[0]} but has no home copy in {home}")
    return gaps


def _release_exists(repo: str, tag: str) -> bool:
    """False only when GitHub says this release does not exist yet (a newly listed tag before its first publish)."""
    r = subprocess.run([shutil.which("gh"), "release", "view", tag, "-R", repo, "--json", "tagName"],
                       env=gh_env(), capture_output=True, text=True)
    return not (r.returncode != 0 and "release not found" in (r.stderr or "").lower())


def fetch(sha: str, size: int | None, name: str, dest: Path, cfg: dict, install_root: Path,
          origin_url: str | None = None, say=print) -> str | None:
    """Put the file with this sha256 at `dest`. Returns the location name it came from, or None (with rows said).
    Whichever way the file arrived, it then has its home copy (option A), checked by the Doctor through PLACED.json."""
    got = _fetch_any(sha, size, name, dest, cfg, install_root, origin_url, say)
    if got is not None:
        _ensure_home(cfg, install_root, sha, dest, name, say)
    return got


def _fetch_any(sha: str, size: int | None, name: str, dest: Path, cfg: dict, install_root: Path,
               origin_url: str | None, say) -> str | None:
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
            why = _link_whole(folder / sha, sha, entry, dest) if not entry["parts"] else "stored in pieces"
            if why is not None and not why.startswith(CHANGED) and (folder / sha).is_file() or entry["parts"]:
                # pieces, another drive, or links refused: an ordinary checked copy
                why = _disk_short(dest.parent, entry["bytes"]) or _join_verified(sha, entry, _folder_get(folder), dest)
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
            # Option A (IN-11 disk, 11/28): pieces are streamed straight into the placed file, then the home copy is
            # kept as a hard link to the same bytes, so a file needs its size on disk once, not twice
            home = home_folder(cfg, install_root)
            why = _disk_short(dest.parent, entry["bytes"])
            if why is None:
                why = _stream_join(loc["repo"], loc["tag"], sha, entry, dest)
                if why is None:
                    _home_link(home, sha, dest, entry, say, name)
        elif kind == "origin":
            if not origin_url:
                say(f"SKIP  {name:<28} {label}: no original address recorded")
                continue
            why = _disk_short(dest.parent, size) if size else None  # a known size: never start what cannot fit
            if why is None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = _unique(dest, "download")
                try:
                    _download(origin_url, tmp, say)
                    got = sha256_file(tmp)
                    why = None if got == sha and size in (None, tmp.stat().st_size) else f"{CHANGED}original site sent sha256 {got}"
                    if why is None:
                        _into_place(tmp, dest)
                        _home_link(home_folder(cfg, install_root), sha, dest, {"name": name, "bytes": dest.stat().st_size}, say, name)
                except VerifierMissing as exc:
                    why = f"{VERIFIER_MISSING}{exc}; nothing was downloaded, and checking stays on"
                except OSError as exc:
                    why = f"download failed: {exc}"
                    if isinstance(getattr(exc, "reason", exc), ssl.SSLCertVerificationError):
                        why = (f"{TLS_REFUSED}host {getattr(exc, 'tls_host', None) or urllib.parse.urlsplit(origin_url).hostname} "
                               f"({getattr(exc, 'reason', exc)}); nothing was downloaded, and checking stays on")
                if why is not None and tmp.exists():
                    why += f" (the downloaded file is left at {tmp}; nothing deleted)"
        else:
            say(f"FAIL  {name:<28} unknown copy kind {kind!r} in saved_copies.json")
            continue
        if why is None:
            return label
        if why.startswith((TLS_REFUSED, VERIFIER_MISSING)):
            say(f"FAIL  {name:<28} {label}: {why}")
        elif why.startswith(NO_SPACE):  # never a quiet skip: the next location would hit the same full disk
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

def home_report(home: Path, say=print) -> tuple[int, int, int]:
    """The Doctor's home-copy check (reviewer 3, option A condition 1): every file in the home copy is hashed again
    and named as a link (a second name for bytes an install also uses) or a separate copy. Returns
    (linked, separate, failed); a missing or changed file is a FAIL row."""
    idx_path = home / INDEX
    if not idx_path.is_file():
        say(f"INFO  {'home copy':<28} no {INDEX} at {home} yet")
        return 0, 0, 0
    linked = separate = failed = 0
    for sha, entry in sorted(json.loads(idx_path.read_text(encoding="utf-8")).items()):
        for nm, want in zip(asset_names(sha, entry), entry["parts"] or [{"sha256": sha, "bytes": entry["bytes"]}]):
            f = home / nm
            if not f.is_file():
                failed += 1
                say(f"FAIL  {entry['name']:<28} home copy {nm} is missing")
            elif f.stat().st_size != want["bytes"] or sha256_file(f) != want["sha256"]:
                failed += 1
                say(f"FAIL  {entry['name']:<28} home copy {nm} does not match its pinned sha256 (take it again from the release)")
            elif f.stat().st_nlink > 1:
                linked += 1
                say(f"PASS  {entry['name']:<28} home copy linked (same bytes as the installed file; read-only)")
            else:
                separate += 1
                say(f"PASS  {entry['name']:<28} home copy separate (its own bytes)")
    return linked, separate, failed


def check_folder(folder: Path, say=print) -> int:
    idx = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    if not idx:  # an index that lists nothing proves nothing: never "PASS 0"
        say(f"SAVED-COPIES: FAIL 1 ({INDEX} in {folder} lists no files; nothing was checked)")
        return 1
    fails = 0
    for sha, entry in sorted(idx.items()):
        if not entry["parts"]:  # stored whole (any size, a linked home file included): hashed where it is, no copy
            f = folder / sha
            why = (f"{sha} not in this copy" if not f.is_file() else
                   None if f.stat().st_size == entry["bytes"] and sha256_file(f) == sha else f"{CHANGED}{sha} changed")
        else:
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
    wanted = [s for s in idx if not only or s in only]
    if not wanted or (only and only - set(idx)):  # nothing to pull, or a named file no release lists: never a quiet PASS
        missing = ", ".join(sorted(only - set(idx))) if only else "none"
        say(f"SAVED-COPIES: FAIL 1 (nothing to pull: {len(idx)} files listed by the releases; named but not listed: {missing})")
        return 1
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


def held_bytes(folders: list[Path]) -> int:
    """Bytes the folders hold, each set of bytes counted once however many names (hard links) it has, so the
    per-phase free-space check is not misled by a home copy linked to the installed files."""
    seen, total = set(), 0
    for top in folders:
        for dirpath, _dirs, files in os.walk(top):
            for fn in files:
                try:
                    st = os.stat(os.path.join(dirpath, fn), follow_symlinks=False)
                except OSError:
                    continue
                key = (st.st_dev, st.st_ino)
                if st.st_ino and key in seen:
                    continue
                seen.add(key)
                total += st.st_size
    return total


# ---- model files already in place (B2): what the two phase-3 sized free-space gates may credit --------------------

def _sibling(stem: str):
    """A script beside this one, loaded by path (python -I does not put this folder on sys.path)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"nestegg_reusable_{stem}", HERE / f"{stem}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pinned_destinations(install_root: Path) -> list[tuple[Path, str, int]]:
    """(destination, sha256, bytes) of each pinned model file whose destination is known before anything is built,
    by the installer's own rules (install_parts._local_target, hf_hub_cache, _lock_conflict). Left out, so never
    credited: a folder that only a built environment can name (settings_dir, package_dir), a model the installer does
    not place, a folder with another lock, a reader that is not an installed part, a file without sha256 or size."""
    ip = _sibling("install_parts")
    parts = {p["name"] for p in json.loads((HERE / "parts.json").read_text(encoding="utf-8"))["parts"] if p.get("models")}
    readers = json.loads((HERE / "models_pinned.json").read_text(encoding="utf-8"))["readers"]
    hub = ip.hf_hub_cache()
    out: list[tuple[Path, str, int]] = []

    def add(folder: Path, files: dict) -> None:
        for path, meta in sorted(files.items()):
            if meta.get("sha256") and meta.get("bytes") is not None:
                out.append((folder / path, meta["sha256"], meta["bytes"]))

    def snapshot(m: dict) -> Path:
        return hub / ("models--" + m["repo_id"].replace("/", "--")) / "snapshots" / m["revision"]

    for name, reader in readers.items():
        if name not in parts:
            continue
        for m in reader.get("models", {}).values():
            if m.get("source") not in ip.PLACEABLE or m.get("not_placed_reason") or m.get("unmeasured_reason") \
                    or m.get("unused_reason") or m.get("settings_dir") or m.get("package_dir"):
                continue
            if m.get("local_dir"):
                target = ip._local_target(m, install_root / "envs")
                if ip._lock_conflict(m, target):
                    continue
            elif m["source"] == "huggingface":
                target = snapshot(m)
            else:
                continue
            add(target, m.get("files") or {})
    if "HtrLens" in parts:
        htr = json.loads((HERE / "htrlens_models.json").read_text(encoding="utf-8"))
        add(snapshot(htr["trocr"]), htr["trocr"]["files"])
        k = htr["kraken"]  # where kraken looks: click.get_app_dir("kraken"), written out (click is not in the host Python)
        if os.name == "nt":
            app = Path(os.environ.get("APPDATA") or Path.home()) / "kraken"
        elif sys.platform == "darwin":
            app = Path.home() / "Library" / "Application Support" / "kraken"
        else:
            app = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kraken"
        add(app, {k["cache_name"]: k})
    return out


def _device(path: Path) -> int:
    """The drive (st_dev) of `path`, or of its nearest existing parent."""
    probe = Path(os.path.abspath(path))
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return os.stat(probe).st_dev


def _hard_links_possible(folder: Path) -> bool:
    """False when the install drive cannot hold the home copy as a second name (then it is a copy that needs space).
    On Windows only NTFS counts; a volume that cannot be asked counts as not possible. Nothing is written."""
    if not _windows():
        return True
    import ctypes
    fs = ctypes.create_unicode_buffer(64)
    drive = os.path.splitdrive(os.path.abspath(folder))[0] + "\\"
    ok = ctypes.windll.kernel32.GetVolumeInformationW(drive, None, 0, None, None, None, fs, len(fs))
    return bool(ok) and fs.value.upper() == "NTFS"


def reusable(install_root: Path) -> tuple[int, int]:
    """(bytes, files): pinned model files already in place OUTSIDE the install folder, on its drive, with the pinned
    size and sha256 (the test _fetch_any uses for "already present": nothing is written for such a file). Each sha256
    counts once. 0 for a file that is missing, differs or cannot be read, and for bytes the install folder already
    has a name for (Held-GB counts those) or a home copy of. Read only. _fetch_any hashes each file again at use."""
    if not _hard_links_possible(install_root):
        return 0, 0
    drive = _device(install_root)
    root = os.path.normcase(os.path.realpath(install_root))
    inside: set[tuple[int, int]] = set()
    for dirpath, _dirs, files in os.walk(install_root):
        for fn in files:
            try:
                st = os.stat(os.path.join(dirpath, fn))
            except OSError:
                continue
            inside.add((st.st_dev, st.st_ino))
    home = home_folder(load_config(), install_root)
    counted: set[str] = set()
    total = 0
    for dest, sha, size in pinned_destinations(install_root):
        if sha in counted:
            continue
        try:
            st = os.stat(dest)
            if not stat.S_ISREG(st.st_mode) or st.st_size != size or st.st_dev != drive:
                continue
            if os.path.normcase(os.path.realpath(dest)).startswith(root + os.sep) or (st.st_dev, st.st_ino) in inside:
                continue
            if (home / sha).is_file() or sha256_file(dest) != sha:
                continue
        except OSError:
            continue
        counted.add(sha)
        total += size
    return total, len(counted)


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
    h = sub.add_parser("held")  # Install-AdAstra.ps1: GB already held, each set of bytes once
    h.add_argument("folders", type=Path, nargs="+")
    r = sub.add_parser("reusable")  # the free-space gates: pinned model files already in place, hash-checked
    r.add_argument("install_root", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "reusable":
        sys.dont_write_bytecode = True  # read only: no __pycache__ beside the kit
        size, files = reusable(a.install_root)
        print(f"REUSABLE {size} {files}")
        return 0
    if a.cmd == "held":
        print(f"{held_bytes([x for x in a.folders if x.is_dir()]) / 1024**3:.1f}")
        return 0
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


USER_AGENT = "AdAstra-nestegg/1 (saved copies; +https://github.com/KULawHawk/Atrium)"


# The host Python gets no packages installed into it, so the one it needs for TLS ships in the kit as a wheel
# (pure Python, imported straight from the file) and is used only when its bytes match this pin.
TRUSTSTORE_WHEEL = HERE / "wheels" / "truststore-0.10.5-py3-none-any.whl"
TRUSTSTORE_SHA256 = "9aaaedaefaf06d8b206278cf8b5012bc897f485a874503501e12d776df78951c"  # as locks/SHA256SUMS_*.txt
TLS_REFUSED = "certificate not verified: "  # prefix of a refusal by the certificate verifier (said as FAIL)
VERIFIER_MISSING = "certificate verifier not loaded: "  # prefix when tls_context() cannot build it (said as FAIL)


class VerifierMissing(OSError):
    pass


def _windows() -> bool:
    return os.name == "nt"


def tls_context() -> tuple[ssl.SSLContext, str]:
    """The certificate-checking context for original-site downloads, and the verifier's name. On Windows it is the
    Windows certificate verifier (truststore, CryptoAPI): Python's own OpenSSL sees only the roots already in the
    Windows store, while Windows fetches a missing trusted root when a chain is built. Checking is never turned off:
    if the verifier cannot be loaded this raises and nothing is downloaded."""
    if not _windows():
        return ssl.create_default_context(), "Python's default certificate store"
    if not TRUSTSTORE_WHEEL.is_file() or sha256_file(TRUSTSTORE_WHEEL) != TRUSTSTORE_SHA256:
        raise VerifierMissing(f"the Windows certificate verifier could not be loaded: {TRUSTSTORE_WHEEL.name} is missing from "
                      "the kit or does not match its pin")
    sys.path.insert(0, str(TRUSTSTORE_WHEEL))
    try:
        import truststore
    except (ImportError, OSError) as exc:  # truststore loads crypt32 at import, which raises OSError
        raise VerifierMissing(f"the Windows certificate verifier could not be loaded ({exc})") from exc
    finally:
        sys.path.remove(str(TRUSTSTORE_WHEEL))
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), f"Windows certificate verifier (truststore {truststore.__version__})"


_SAID_VERIFIER: set[str] = set()


class _Https(urllib.request.HTTPSHandler):
    """Records which host was being opened when an open failed: after a redirect it is not the recorded origin."""

    def https_open(self, req):
        try:
            return super().https_open(req)
        except urllib.error.URLError as exc:
            exc.tls_host = urllib.parse.urlsplit(req.full_url).hostname  # not req.host: that is the proxy, if one is set
            raise


def _download(url: str, to: Path, say=lambda *_: None) -> None:
    """Fetch one original address into `to` (a name that does not exist yet) with a named User-Agent: some hosts refuse
    the Python default (kit-preflight L06). No other header is sent, so no key can ride a redirect."""
    context, verifier = tls_context()
    if verifier not in _SAID_VERIFIER:
        _SAID_VERIFIER.add(verifier)
        say(f"INFO  {'TLS verifier':<28} {verifier}")
    opener = urllib.request.build_opener(_Https(context=context))
    opener.addheaders = [("User-Agent", USER_AGENT)]
    urllib.request.install_opener(opener)
    urllib.request.urlretrieve(url, to)


if __name__ == "__main__":
    sys.exit(main())


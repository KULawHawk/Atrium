"""Build the private saved-copy release (Decision 30 A, Jake 11/23 12:40 AM CT). Runs on a GitHub runner INSIDE the
private saved-copies repository (its own GITHUB_TOKEN publishes; no key is stored anywhere). Run with python -I.

For each pinned file (packages: locks/SHA256SUMS_*.txt; models: models_pinned.json + htrlens_models.json; hashes there were transcribed from the Hub listing, so each is
recomputed here and a mismatch is a FAIL; programs: programs_pinned.json, the Windows installers, Decision 174 B) it downloads
from the original site, refuses anything whose sha256 is not the pin, stores it content-addressed through
saved_copies.split (parts under 2 GiB), uploads the pieces, then deletes its own local working copy so a runner's disk
holds one file at a time. Assets already in the release are not uploaded again, so a stopped run resumes.
INDEX.json is re-uploaded after every file. With --source, SOURCE.txt (the reviewed Atrium commit and the sha256 of
every tool file; checked by release/source_pin.py before this runs) is uploaded into the release first.

  python -I build_saved_release.py --repo OWNER/NAME --kind packages|models|programs [--tag packages-v1] [--limit N] [--dry-run]
                                   [--source nestegg/SOURCE.txt]
Last line: SAVED-RELEASE: PASS n | FAIL n (n files)
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCKS = HERE / "locks"


def _sc():
    spec = importlib.util.spec_from_file_location("nestegg_saved_copies", HERE / "saved_copies.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- what to save ---------------------------------------------------------------------------------------------------

def package_items() -> list[dict]:
    items = {}
    for f in sorted(LOCKS.glob("SHA256SUMS_*.txt")):
        for ln in f.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                h, fn = ln.split()
                items[h] = {"sha256": h, "name": fn, "bytes": None, "source": "pypi"}
    # Windows-only wheels the installer adds on top of the measured lists (parts.json lock.windows_extras, each with its
    # own sha256 and file name; an entry without them, such as colorama, is not saved). The accounting hash files stay as
    # they are, so these have to be listed here or the saved release would not hold them.
    for name, ex in json.loads((HERE / "parts.json").read_text(encoding="utf-8"))["lock"].get("windows_extras", {}).items():
        if ex.get("file") and ex.get("sha256"):
            for h in ex["sha256"]:
                items[h] = {"sha256": h, "name": ex["file"], "bytes": None, "source": "pypi"}
    return list(items.values())


def _valid_reason(r) -> bool:
    """A reason is a real sentence: a string of at least 20 characters once stripped (not "x", true, a list or blanks)."""
    return isinstance(r, str) and len(r.strip()) >= 20


def _model_files() -> list[tuple[Path, dict]]:
    out = []
    for mf in (HERE / "htrlens_models.json", HERE / "models_pinned.json"):
        if not mf.is_file():  # a missing list would silently drop its models from the saved copy
            raise SystemExit(f"SAVED-RELEASE: FAIL {mf.name} not found next to {Path(__file__).name}")
        out.append((mf, json.loads(mf.read_text(encoding="utf-8"))))
    return out


def contained_items() -> list[dict]:
    """Files with no download address of their own because they sit INSIDE a saved file: kept_files of a saved archive,
    and the files a package ships (source package_bundled, named by bundled_in). Each carries its parent so the build can
    PROVE it is inside (prove_contained), not just assume it."""
    out = []
    for mf, data in _model_files():
        stack = [data]
        while stack:
            node = stack.pop()
            if not isinstance(node, dict):
                continue
            if node.get("sha256") and node.get("url") and isinstance(node.get("kept_files"), dict):
                out.append({"kind": "archive", "in": mf.name, "parent": {"name": node.get("file_name") or node["url"].rsplit("/", 1)[-1],
                            "sha256": node["sha256"], "bytes": node.get("bytes"), "url": node["url"]},
                            "children": {n: m["sha256"] for n, m in node["kept_files"].items() if isinstance(m, dict) and m.get("sha256")}})
            elif node.get("source") == "package_bundled":
                bi = node.get("bundled_in") or {}
                if not (bi.get("wheel") and re.fullmatch(r"[0-9a-f]{64}", bi.get("sha256") or "")):
                    raise SystemExit(f"SAVED-RELEASE: FAIL {mf.name}: a package_bundled group must name its wheel and the wheel's sha256 in bundled_in")
                out.append({"kind": "wheel", "in": mf.name, "parent": {"name": bi["wheel"], "sha256": bi["sha256"], "bytes": None, "url": None},
                            "children": {n: m["sha256"] for n, m in (node.get("files") or {}).items() if isinstance(m, dict) and m.get("sha256")}})
            stack.extend(v for v in node.values() if isinstance(v, dict))
    return out


def prove_contained(items: list[dict], fetch=None) -> list[str]:
    """Download each parent once (refused unless it is the pinned bytes), hash every file inside it, and return one problem
    line per child whose sha256 is NOT among them. An empty list means every url-less entry really is inside a saved parent."""
    import tarfile
    import zipfile
    probs = []
    fetch = fetch or (lambda url, dest: urllib.request.urlretrieve(url, dest))
    for it in items:
        par = it["parent"]
        work = Path(tempfile.mkdtemp(prefix="prove_contained_"))
        try:
            url = par["url"] or package_url(par["name"])
            if not url:
                probs.append(f"{par['name']}: no download address found, so its contents cannot be proven")
                continue
            dl = work / "parent"
            fetch(url, dl)
            got = _sc().sha256_file(dl)
            if got != par["sha256"]:
                probs.append(f"{par['name']}: original site sent sha256 {got}, not the pin")
                continue
            inside: set[str] = set()
            if it["kind"] == "archive":
                with tarfile.open(dl) as tf:
                    for mem in tf:
                        if mem.isfile():
                            h = hashlib.sha256()
                            fh = tf.extractfile(mem)
                            for chunk in iter(lambda: fh.read(1 << 20), b""):
                                h.update(chunk)
                            inside.add(h.hexdigest())
            elif it["kind"] == "nsis":  # a Windows installer: 7-Zip opens NSIS setups without running them
                import subprocess
                sevenz = shutil.which("7z") or shutil.which("7zz") or shutil.which("7za")
                if not sevenz:
                    raise RuntimeError("7-Zip (7z) is not installed here, so the installer cannot be opened to prove its files")
                out = work / "x"
                subprocess.run([sevenz, "x", "-y", f"-o{out}", str(dl)], check=True, capture_output=True)
                for f in out.rglob("*"):
                    if f.is_file() and not f.is_symlink():
                        inside.add(_sc().sha256_file(f))
            else:
                with zipfile.ZipFile(dl) as zf:
                    for zi in zf.infolist():
                        if not zi.is_dir():
                            h = hashlib.sha256()
                            with zf.open(zi) as fh:
                                for chunk in iter(lambda: fh.read(1 << 20), b""):
                                    h.update(chunk)
                            inside.add(h.hexdigest())
            for cname, csha in it["children"].items():
                if csha not in inside:
                    probs.append(f"{it['in']}: {cname} (sha256 {csha[:12]}...) is not inside {par['name']}")
        except Exception as exc:  # unreadable parent = nothing proven
            probs.append(f"{par['name']}: could not be read to prove its contents ({exc})")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return probs


def proof_report(items: list[dict], fetch=None) -> tuple[list[str], str]:
    """Run prove_contained and say so out loud: returns (FAIL lines, one summary line). Zero contained files is a FAIL,
    never a quiet pass: the pinned lists hold archives and bundled files, so none found means the walk or the pins broke.
    A parent that cannot be proven at all (pin mismatch, no address, failed download) leaves EVERY child of it unproved,
    so the count never reads as a partial pass; parents are counted by distinct sha256, only when they were proven."""
    total = sum(len(it["children"]) for it in items)
    probs = prove_contained(items, fetch)  # every detail line the old code printed stays
    if total == 0:
        return (["no contained files found to prove (expected the kept files of the saved archives and the bundled "
                 "files of the saved wheel)"] + probs, "PROVED contained files: 0 of 0 in 0 parents")
    unproved = 0
    good_parents: set[str] = set()
    for it in items:
        pname = it["parent"]["name"]
        whole = any(p.startswith(f"{pname}:") and " is not inside " not in p for p in probs)  # the parent itself failed
        if whole:
            unproved += len(it["children"])
            continue
        unproved += sum(1 for cname in it["children"] if any(f": {cname} (sha256 " in p and p.endswith(f"is not inside {pname}") for p in probs))
        good_parents.add(it["parent"]["sha256"])
    return probs, (f"PROVED contained files: {total - unproved} of {total} in {len(good_parents)} parents"
                   + (f" ({unproved} unproved)" if unproved else ""))


def model_items() -> list[dict]:
    out: dict[str, dict] = {}
    contained = {sha for it in contained_items() for sha in it["children"].values()}

    def add_hf(repo: str, rev: str, files: dict) -> None:
        for path, meta in files.items():
            name = f"{repo}@{rev[:12]}/{path}"
            # a file with no pin yet (small non-LFS files) is measured here, at an immutable commit, and reported
            out[meta.get("sha256") or name] = {"sha256": meta.get("sha256"), "name": name, "bytes": meta.get("bytes"),
                                               "url": f"https://huggingface.co/{repo}/resolve/{rev}/{path}"}

    for mf, data in _model_files():
        stack = [data]
        while stack:  # walk nested groups (reader -> model) without caring about grouping depth
            node = stack.pop()
            if not isinstance(node, dict):
                continue
            if node.get("repo_id") and node.get("revision") and isinstance(node.get("files"), dict):
                add_hf(node["repo_id"], node["revision"], node["files"])
            elif node.get("sha256") and node.get("url"):
                url = node["url"]
                out[node["sha256"]] = {"sha256": node["sha256"], "name": node.get("file_name") or url.rsplit("/", 1)[-1],
                                       "bytes": node.get("bytes"), "url": url}
            elif node.get("sha256") and node["sha256"] not in out and node["sha256"] not in contained and not _valid_reason(node.get("no_saved_copy_reason")):
                # never a silent gap (12/22: the Kraken model had a doi and no url, so it was skipped)
                raise SystemExit(f"SAVED-RELEASE: FAIL {mf.name}: the entry {node.get('file_name') or node.get('doi') or node['sha256'][:12]} "
                                 f"(sha256 {node['sha256'][:12]}...) has no url and no saved parent (it is not listed inside a saved archive or package), so no saved copy "
                                 "would be made; give it a url, or say why it needs none in no_saved_copy_reason (a real sentence)")
            stack.extend(v for k, v in node.items() if isinstance(v, dict) and k != "bundled_in")  # bundled_in names a parent, it is not an entry
    # model wheels the installer itself fetches (parts.json "models": spaCy's en_core_web_sm), pinned there by sha256
    pf = HERE / "parts.json"
    if not pf.is_file():  # never a silent gap: the en_core_web_sm wheel would simply not be saved
        raise SystemExit(f"SAVED-RELEASE: FAIL {pf.name} not found next to {Path(__file__).name} (it names the model wheels to save)")
    stack = [json.loads(pf.read_text(encoding="utf-8"))]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if node.get("wheel") and node.get("wheel_sha256"):
                out[node["wheel_sha256"]] = {"sha256": node["wheel_sha256"], "name": node["wheel"].rsplit("/", 1)[-1],
                                             "bytes": node.get("wheel_bytes"), "url": node["wheel"]}
            stack.extend(node.values())
    return list(out.values())


def program_contained_items() -> list[dict]:
    """Files a pinned program installer carries (Tesseract's eng/osd language data): hashed at the pinned commit, and the
    programs build PROVES each is inside the saved installer (kind nsis), never assumes it."""
    pf = HERE / "programs_pinned.json"
    if not pf.is_file():
        raise SystemExit(f"SAVED-RELEASE: FAIL {pf.name} not found next to {Path(__file__).name}")
    out = []
    for key, p in sorted(json.loads(pf.read_text(encoding="utf-8"))["programs"].items()):
        cf = p.get("contained_files")
        if not cf:
            continue
        if not isinstance(cf, dict) or not all(isinstance(m, dict) and re.fullmatch(r"[0-9a-f]{64}", m.get("sha256") or "") for m in cf.values()):
            raise SystemExit(f"SAVED-RELEASE: FAIL programs_pinned.json {key}: contained_files needs a 64-hex sha256 for every file")
        out.append({"kind": "nsis", "in": pf.name, "parent": {"name": p["file_name"], "sha256": p["sha256"], "bytes": p.get("bytes"), "url": p["url"]},
                    "children": {n: m["sha256"] for n, m in cf.items()}})
    return out


def program_items() -> list[dict]:
    """The Windows program installers (Decision 174 B), each at winget's manifest sha256 for its pinned version."""
    pf = HERE / "programs_pinned.json"
    if not pf.is_file():  # never a silent gap: no program would be saved
        raise SystemExit(f"SAVED-RELEASE: FAIL {pf.name} not found next to {Path(__file__).name}")
    out = []
    for key, p in sorted(json.loads(pf.read_text(encoding="utf-8"))["programs"].items()):
        if not re.fullmatch(r"[0-9a-f]{64}", p.get("sha256") or "") or not str(p.get("url", "")).startswith("https://"):
            raise SystemExit(f"SAVED-RELEASE: FAIL programs_pinned.json {key}: no pinned sha256 or https url")
        out.append({"sha256": p["sha256"], "name": p["file_name"], "bytes": p.get("bytes"), "url": p["url"]})
    return out


# ---- where a package file comes from --------------------------------------------------------------------------------

class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs += [v for k, v in attrs if k == "href" and v]


def _dist(fn: str) -> tuple[str, str]:
    if fn.endswith(".whl"):
        d, v = fn.split("-")[:2]
    else:
        d, v = re.sub(r"\.(tar\.gz|zip)$", "", fn).rsplit("-", 1)
    return d, v


def package_url(fn: str) -> str | None:
    d, v = _dist(fn)
    m = re.search(r"\+(cu\d+)", v)
    if m:  # +cu124 builds live only on PyTorch's own index
        page = f"https://download.pytorch.org/whl/{m.group(1)}/{d.lower().replace('_', '-')}/"
        p = _Links()
        p.feed(urllib.request.urlopen(page, timeout=60).read().decode())
        for h in p.hrefs:
            if h.split("#")[0].rsplit("/", 1)[-1].replace("%2B", "+") == fn:
                return urllib.request.urljoin(page, h.split("#")[0])
        return None
    meta = json.loads(urllib.request.urlopen(f"https://pypi.org/pypi/{d}/{v}/json", timeout=60).read())
    for u in meta.get("urls", []):
        if u["filename"] == fn:
            return u["url"]
    return None


# ---- the release ----------------------------------------------------------------------------------------------------

# anything shaped like a credential is masked before gh's own error text is printed (reporting only)
_SECRET = re.compile(r"gh[opsur]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")
# a name holding token, key, secret, password or an auth word masks everything after it to the end of that line
# matched inside a longer name too (GH_TOKEN=, ACCESS_TOKEN=, api_key=, x-api-key:); over-masking is the safe side
_AFTER = re.compile(r"(?i)([A-Za-z0-9_-]*(?:authorization|bearer|basic|token|key|secret|passw(?:or)?d)[A-Za-z0-9_-]*)[\s:=].*$")
_USERINFO = re.compile(r"(://)[^/\s@]+@")  # https://user:token@host


def _gh_error(stderr: str) -> str:
    """gh's own words on a failure, so a FAIL row says why (run 45174686732 had 35 bare 'exit status 1' rows).
    Credential-shaped text is masked; at most the last 3 lines and 300 characters are kept."""
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()][-3:]
    lines = [_USERINFO.sub(r"\1[masked]@", _AFTER.sub(r"\1 [masked]", _SECRET.sub("[masked]", ln))) for ln in lines]
    text = " | ".join(lines)
    return (text[:300] + "...") if len(text) > 300 else (text or "no error text from gh")


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if check and r.returncode:
        raise RuntimeError(f"gh {' '.join(args)} failed (exit {r.returncode}): {_gh_error(r.stderr)}")
    return r


def release_assets(repo: str, tag: str) -> set[str]:
    if gh("release", "view", tag, "-R", repo, check=False).returncode != 0:
        gh("release", "create", tag, "-R", repo, "--title", tag, "--notes",
           "Saved copies of every pinned package and model file (Decision 30 A). Content-addressed; see INDEX.json.")
        return set()
    r = gh("release", "view", tag, "-R", repo, "--json", "assets")
    return {a["name"] for a in json.loads(r.stdout)["assets"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--kind", choices=["packages", "models", "programs"], required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--source", type=Path, default=None,
                    help="SOURCE.txt (Atrium commit + sha256 of every tool file); uploaded into the release first")
    a = ap.parse_args(argv)
    a.tag = a.tag or f"{a.kind}-v1"  # packages-v1 / models-v1 / programs-v1: each under GitHub's 1,000 files per release
    sc = _sc()
    cfg = sc.load_config()
    items = {"packages": package_items, "models": model_items, "programs": program_items}[a.kind]()
    if not items:  # nothing to save is not "saved": a missing or empty pin list must not read as PASS 0
        print(f"SAVED-RELEASE: FAIL no {a.kind} files are pinned, so nothing was examined")
        return 1
    total = sum(i["bytes"] or 0 for i in items)
    print(f"{len(items)} {a.kind} files, {total:,} bytes known", flush=True)
    if a.dry_run:
        for i in items[: a.limit or None]:
            print(f"TODO  {i['name']}")
        print(f"SAVED-RELEASE: DRY RUN ({len(items)} files)")
        return 0
    if a.kind in ("models", "programs"):  # every url-less entry must really sit inside a saved archive, package or installer: prove it, never assume
        probs, summary = proof_report(contained_items() if a.kind == "models" else program_contained_items())
        for pr in probs:
            print(f"FAIL  contained file  {pr}", flush=True)
        print(f"SAVED-RELEASE: {summary}", flush=True)
        if probs:  # a proof FAIL stops the run before anything is uploaded: nothing unproved goes into the release
            print(f"SAVED-RELEASE: FAIL {len(probs)} contained-file problem(s); nothing was uploaded", flush=True)
            return 1
    have = release_assets(a.repo, a.tag)
    if a.source:  # every release says which reviewed Atrium commit decided what is in it
        gh("release", "upload", a.tag, str(a.source), "-R", a.repo, "--clobber")
        print(f"SOURCE {a.source.name} uploaded to {a.tag}", flush=True)
    work = Path(tempfile.mkdtemp(prefix="saved_release_"))
    store = work / "store"
    store.mkdir()
    if "INDEX.json" in have:
        gh("release", "download", a.tag, "-R", a.repo, "-p", "INDEX.json", "-D", str(store), "--clobber")
    idx = json.loads((store / "INDEX.json").read_text()) if (store / "INDEX.json").exists() else {}
    fails = done = 0
    measured: dict[str, str] = {}
    by_name = {e["name"]: s for s, e in idx.items()}
    for i in items[: a.limit or None]:
        sha = i["sha256"] or by_name.get(i["name"])
        if sha and sha in idx and all(n in have for n in sc.asset_names(sha, idx[sha])):
            if not i["sha256"]:
                measured[i["name"]] = sha
            done += 1
            continue
        try:
            url = i.get("url") or package_url(i["name"])
            if not url:
                raise RuntimeError("no download address found")
            dl = work / "dl"
            urllib.request.urlretrieve(url, dl)
            got = sc.sha256_file(dl)
            if i["sha256"] is None:  # measured at the pinned commit; becomes a pin only by a reviewed commit
                measured[i["name"]] = sha = got
            elif got != sha:
                raise RuntimeError(f"original site sent sha256 {got}, not the pin")
            if i.get("bytes") and dl.stat().st_size != i["bytes"]:
                raise RuntimeError(f"original site sent {dl.stat().st_size} bytes, pinned {i['bytes']}")
            entry = sc.split(dl, store, int(cfg["max_part_bytes"]), i["name"])
            dl.unlink()
            for nm in sc.asset_names(sha, entry):
                gh("release", "upload", a.tag, str(store / nm), "-R", a.repo, "--clobber")
                (store / nm).unlink()  # our own working copy; the release now holds it
            gh("release", "upload", a.tag, str(store / "INDEX.json"), "-R", a.repo, "--clobber")
            done += 1
            print(f"PASS  {i['name']}  {entry['bytes']:,} bytes  {len(entry['parts']) or 1} piece(s)", flush=True)
        except Exception as exc:  # one bad file is a FAIL row; the rest still go
            fails += 1
            print(f"FAIL  {i['name']}  {exc}", flush=True)
    if measured:  # reported for a reviewed pin commit; the installer never trusts these until they are in the manifest
        mp = work / "measured_pins.json"
        mp.write_text(json.dumps(measured, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        gh("release", "upload", a.tag, str(mp), "-R", a.repo, "--clobber")
        print(f"MEASURED {len(measured)} files with no pin yet (release asset measured_pins.json)")
    shutil.rmtree(work, ignore_errors=True)  # the runner's temp folder only
    print(f"SAVED-RELEASE: PASS {done}" if not fails else f"SAVED-RELEASE: FAIL {fails} ({done} saved)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

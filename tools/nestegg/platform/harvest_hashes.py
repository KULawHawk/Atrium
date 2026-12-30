"""Harvest per-platform sha256 lines from PyPI for every exact pin in the installer's lists.
Read-only: it downloads nothing but PyPI's JSON index. Output: SHA256SUMS_<platform>.txt + a GAPS file.
A pin with no file for the platform is a named GAP (never silently skipped, DEC-18).
Usage: python -I harvest_hashes.py --lists <dir> --platform linux_aarch64 --glibc 2.39 --out <dir>
"""
import argparse, json, re, sys, urllib.request, concurrent.futures as cf
from pathlib import Path

PLAT = {  # wheel platform-tag pattern per matrix row
    "linux_aarch64": r"(manylinux|linux)_?(\d+)?_?(\d+)?.*aarch64|manylinux2014_sbsa",
    "linux_x86_64": r"(manylinux|linux)_?(\d+)?_?(\d+)?.*x86_64",
    "win_amd64": r"win_amd64",
}
def norm(n): return re.sub(r"[-_.]+", "-", n).lower()

def glibc_ok(pl, maxg):
    m = re.search(r"manylinux_(\d+)_(\d+)", pl)
    if m: return (int(m[1]), int(m[2])) <= maxg
    if "manylinux2014" in pl: return (2, 17) <= maxg
    if "manylinux1" in pl or "manylinux2010" in pl: return True
    return False  # a bare linux_* tag is never on PyPI; refuse rather than guess

def glibc_of(pl):
    m = re.search(r"manylinux_(\d+)_(\d+)", pl)
    if m: return (int(m[1]), int(m[2]))
    return {"manylinux2014": (2, 17), "manylinux2010": (2, 12), "manylinux1": (2, 5)}.get(re.sub(r"_(x86_64|aarch64|i686)$", "", pl), (0, 0))


def rank(fn, py, plat, maxg):
    """Higher is what pip itself prefers for this Python; None = pip would refuse the file here."""
    m = re.match(r".+-([^-]+)-([^-]+)-([^-]+)\.whl$", fn)
    if not m: return None
    pyt, abi, pl = m.groups()
    minor = int(py.split(".")[1]); cp = f"cp3{minor}"
    pys = pyt.split(".")
    if cp in pys and abi in (cp, "none", "abi3"): pr = 300
    elif abi == "abi3" and any(re.fullmatch(r"cp3\d+", t) and int(t[3:]) <= minor for t in pys):
        pr = 200 + max(int(t[3:]) for t in pys if re.fullmatch(r"cp3\d+", t) and int(t[3:]) <= minor)
    elif abi == "none" and any(re.fullmatch(r"py3\d+", t) and int(t[3:]) <= minor for t in pys):
        pr = 100 + max(int(t[3:]) for t in pys if re.fullmatch(r"py3\d+", t) and int(t[3:]) <= minor)  # py313 over py310
    elif abi == "none" and "py3" in pys: pr = 100
    else: return None  # py2-only and other-Python files are never taken (pip refuses them on Python 3)
    if pl == "any": return (0, pr, (0, 0))
    if not any(re.search(PLAT[plat], p) for p in pl.split(".")): return None
    if plat.startswith("linux") and not any(glibc_ok(p, maxg) for p in pl.split(".")): return None
    return (1, pr, max((glibc_of(p) for p in pl.split(".") if glibc_ok(p, maxg)), default=(0, 0)))  # pip takes the newest glibc tag

def pick(n, v, py, plat, maxg):
    base = v.split("+")[0]
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{n}/{base}/json", timeout=60) as r:
            urls = json.load(r)["urls"]
    except Exception as e:
        return ("GAP", f"{n}=={v} py{py}: PyPI lookup failed: {e}")
    cands = [(rank(u["filename"], py, plat, maxg), u) for u in urls if u["filename"].endswith(".whl")]
    cands = [c for c in cands if c[0]]
    if cands:
        u = max(cands, key=lambda c: c[0])[1]
        note = "" if "+" not in v else f" (local version {v}: PyPI file used; check build flavour)"
        return ("OK", f"{u['digests']['sha256']}  {u['filename']}", note)
    sd = [u for u in urls if u["filename"].endswith((".tar.gz", ".zip"))]
    if sd:
        return ("SDIST", f"{sd[0]['digests']['sha256']}  {sd[0]['filename']}")
    return ("GAP", f"{n}=={v} py{py}: no file for {plat}")

def main():
    a = argparse.ArgumentParser()
    a.add_argument("--lists", required=True); a.add_argument("--platform", required=True, choices=PLAT)
    a.add_argument("--glibc", default="2.39"); a.add_argument("--out", required=True)
    a.add_argument("--skip", default=r"^(nvidia-.*|cuda-.*|triton)$", help="names left to the torch build row ('' = skip none)")
    a.add_argument("--glob", default="*_py3.*.txt", help="which list files to read (candidate lists: --lists ../locks/candidates/torch215)")
    x = a.parse_args(); maxg = tuple(int(p) for p in x.glibc.split("."))
    pins = set()
    for f in Path(x.lists).glob(x.glob):
        py = re.search(r"_py(3\.\d+)\.txt$", f.name)[1]
        for ln in f.read_text(encoding="utf-8").splitlines():
            m = None if ln.lstrip().startswith("#") else re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", ln.strip())
            if m: pins.add((norm(m[1]), m[2], py))
    if not pins:  # no list matched: nothing was harvested, so never a PASS
        print(f"HARVEST {x.platform}: FAIL no exact pins found in {x.lists} matching {x.glob}")
        return 1
    skip = re.compile(x.skip or r"(?!)")
    work = sorted(p for p in pins if not skip.match(p[0]))
    if not work:  # nothing examined is never a PASS, and must never overwrite an existing hash list with an empty one
        print(f"HARVEST {x.platform}: FAIL no exact pins found by --glob {x.glob!r} in {x.lists} "
              f"({len(pins)} read, {len(pins) - len(work)} skipped); nothing written")
        return 1
    with cf.ThreadPoolExecutor(16) as ex:
        res = list(ex.map(lambda p: (p, pick(*p, x.platform, maxg)), work))
    out = Path(x.out); out.mkdir(parents=True, exist_ok=True)
    ok = sorted({r[1] for _, r in res if r[0] == "OK"}, key=lambda s: s.split("  ")[1].lower())
    sd = sorted({r[1] for _, r in res if r[0] == "SDIST"})
    gaps = sorted(r[1] for _, r in res if r[0] == "GAP")
    notes = sorted({f"{p[0]}=={p[1]}{r[2]}" for p, r in res if r[0] == "OK" and r[2]})
    (out / f"SHA256SUMS_{x.platform}.txt").write_text("\n".join(ok) + "\n", encoding="utf-8")
    (out / f"SDIST_{x.platform}.txt").write_text("\n".join(sd) + "\n", encoding="utf-8")
    (out / f"GAPS_{x.platform}.txt").write_text("\n".join(gaps + notes) + "\n", encoding="utf-8")
    skipped = sorted({f"{p[0]}=={p[1]}" for p in pins if skip.match(p[0])})
    verdict = "PASS" if not gaps else f"GAPS {len(gaps)}"
    print(f"HARVEST {x.platform}: {len(ok)} wheel lines, {len(sd)} source-only, {len(gaps)} gaps, "
          f"{len(skipped)} left to the torch build row; {verdict}")
    return 0 if not gaps else 3

if __name__ == "__main__":
    sys.exit(main())

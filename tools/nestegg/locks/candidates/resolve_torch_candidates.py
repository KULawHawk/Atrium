"""Candidate lists for a torch raise (Decision 262 A, Jake 11:42 AM CT 11/30/2026): one torch on the PC and the Dell.

For every list in ../lists that pins torch FROM_TORCH, write a candidate list with torch TO_TORCH (and torchvision
TO_VISION, only where the old list had torchvision). Every other pin is kept exactly. A pin is loosened only when uv
reports a conflict on it AND it is one of torch's own dependencies (TORCH_DEPS); any other conflict is a FAIL for a
person to look at, never a silent change. The old torch's CUDA 12 pieces (nvidia-*, triton, cuda-*) are replaced by
the new torch's own. The list is resolved for Linux x86_64 and then re-resolved, unchanged, for Linux aarch64 (the
Dell) and Windows (the PC): the report says whether each gives the same set (Windows leaves out Linux-only names).

A candidate is NOT in use. The installer reads only ../lists. A candidate replaces its list only after that reader
passes its comparison on the certified sheets (SET-11); the old list and its saved copies are kept (SET-10).
Read-only: it downloads nothing but PyPI's index metadata (uv). Run: python -I resolve_torch_candidates.py
"""
import importlib.util, json, re, subprocess, sys, tempfile
from pathlib import Path

FROM_TORCH, TO_TORCH, TO_VISION = "2.6.0", "2.15.0", "0.29.2"
HERE = Path(__file__).resolve().parent
QUIET_S = 900  # QUIET period for `uv pip compile` (RUN-3): stopped only after this long with no progress


def _guard():
    spec = importlib.util.spec_from_file_location("nestegg_progress_guard", HERE.parents[1] / "progress_guard.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
LISTS, OUT = HERE.parent / "lists", HERE / "torch215"
CUDA = re.compile(r"^(torch|torchvision|nvidia-.*|triton|cuda-.*)$")
TORCH_DEPS = {"sympy", "mpmath", "filelock", "networkx", "jinja2", "markupsafe", "fsspec", "typing-extensions", "setuptools"}
PLATS = {"linux_x86_64": "x86_64-manylinux_2_34", "linux_aarch64": "aarch64-manylinux_2_39", "win_amd64": "x86_64-pc-windows-msvc"}


def norm(n): return re.sub(r"[-_.]+", "-", n).lower()


def pins(text):
    return {norm(l.split("==")[0]): l.strip().split("==", 1)[1] for l in text.splitlines() if "==" in l and not l.lstrip().startswith("#")}


def compile_(reqs, plat, tmp):
    f = Path(tmp) / "in.txt"
    f.write_text("\n".join(reqs) + "\n", encoding="utf-8")
    r = _guard().run_guarded(["uv", "pip", "compile", str(f), "--python-version", "3.13", "--python-platform", PLATS[plat],
                              "--no-header", "--no-annotate", "-q"], QUIET_S, text=True, what="uv pip compile")
    return r.returncode, pins(r.stdout), r.stderr


def one(lf, tmp):
    old = pins(lf.read_text(encoding="utf-8"))
    keep = {n: v for n, v in old.items() if not CUDA.match(n)}
    top = [f"torch=={TO_TORCH}"] + ([f"torchvision=={TO_VISION}"] if "torchvision" in old else [])
    loose = []
    while True:
        rc, new, err = compile_(top + [n if n in loose else f"{n}=={v}" for n, v in sorted(keep.items())], "linux_x86_64", tmp)
        if rc == 0:
            break
        named = [n for n in keep if n not in loose and re.search(rf"\b{re.escape(n)}==", norm_err(err))]
        ok = [n for n in named if n in TORCH_DEPS]
        if not ok:
            return {"verdict": "FAIL", "why": "conflict outside torch's own dependencies", "uv": err[-1500:]}, None
        loose.append(ok[0])
    res = {"verdict": "OK", "loosened": {n: f"{old[n]} -> {new[n]}" for n in loose},
           "other_changes": {n: f"{old.get(n)} -> {new.get(n)}" for n in set(old) | set(new)
                             if not CUDA.match(n) and n not in loose and old.get(n) != new.get(n)}}
    for plat in ("linux_aarch64", "win_amd64"):
        reqs = [f"{n}=={v}" for n, v in sorted(new.items()) if plat != "win_amd64" or not re.match(r"^(nvidia-.*|triton|cuda-.*)$", n)]
        rc2, got, err2 = compile_(reqs, plat, tmp)
        want = {n: v for n, v in new.items() if plat != "win_amd64" or not re.match(r"^(nvidia-.*|triton|cuda-.*)$", n)}
        if rc2:
            res[plat] = "FAIL: " + err2[-600:]
        elif got == want:
            res[plat] = "same set" + (" (Linux-only CUDA names left out)" if plat == "win_amd64" else "")
        else:
            res[plat] = {"missing": sorted(set(want) - set(got)), "extra": sorted(set(got) - set(want)),
                         "version": sorted((n, want[n], got[n]) for n in got if n in want and got[n] != want[n])}
    return res, new


def norm_err(e): return re.sub(r"(?<=[a-z0-9])[_.](?=[a-z0-9])", "-", e.lower())


def main():
    OUT.mkdir(exist_ok=True)
    report = {"from": FROM_TORCH, "to": f"torch {TO_TORCH} + torchvision {TO_VISION}", "lists": {}}
    with tempfile.TemporaryDirectory() as tmp:
        for lf in sorted(LISTS.glob("*.txt")):
            if pins(lf.read_text(encoding="utf-8")).get("torch", "").split("+")[0] != FROM_TORCH:
                continue
            res, new = one(lf, tmp)
            report["lists"][lf.name] = res
            if new:
                (OUT / lf.name).write_text(
                    f"# CANDIDATE, NOT IN USE (torch {TO_TORCH}; Decision 262 A). Replaces ../../lists/{lf.name} only after this part passes\n"
                    f"# its comparison on the certified sheets (SET-11). The torch {FROM_TORCH} list and its saved copies stay (SET-10).\n"
                    + "".join(f"{n}=={new[n]}\n" for n in sorted(new)), encoding="utf-8")
            print(lf.name, res["verdict"], json.dumps({k: v for k, v in res.items() if k != "verdict"})[:300], flush=True)
    (HERE / "torch215_resolve_report.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if not report["lists"]:  # no list pinned torch FROM_TORCH: nothing was resolved, so never a PASS
        print(f"TORCH-CANDIDATES: FAIL no list in {LISTS} pins torch {FROM_TORCH}")
        return 1
    bad = [k for k, v in report["lists"].items() if v["verdict"] != "OK"]
    if not report["lists"]:
        # nothing was resolved: no list in ../lists pins torch FROM_TORCH (or the folder is empty), so this checked nothing
        print(f"TORCH-CANDIDATES: FAIL 0 of 0 lists resolved (no list in {LISTS} pins torch {FROM_TORCH})")
        return 1
    print(f"TORCH-CANDIDATES: {'PASS' if not bad else 'FAIL'} {len(report['lists']) - len(bad)} of {len(report['lists'])} lists resolved")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

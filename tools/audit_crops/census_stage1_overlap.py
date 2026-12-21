"""CR-21 stage 1 census (read-only): how many stage 1 items change plan under the overlap fix.
Usage: python3 -I -B census_stage1_overlap.py <assessments_dir> <kit_v2_crop_picked.py> <jobs_stage1.json> [<jobs_stage1_extra.json>]
Opens only the manuals named in the jobs, checks each sha256, writes NOTHING (prints only). Needs PyMuPDF.
Compares the old plan() (two strips that may overlap) with the v2 plan() on the same displayed boxes, as crop_picked.py maps them.
Last line: CENSUS-S1: PASS|FAIL items=N changed=N refused_as_union=N unchanged=N errors=N
"""
import hashlib, importlib.util, json, sys
from pathlib import Path

src, kit, *jobfiles = sys.argv[1:]
spec = importlib.util.spec_from_file_location("k2", kit); k2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(k2)
try:
    import pymupdf as fitz
except ImportError:
    import fitz


def old_plan(sa, sb, pw, ph):
    ra, va = k2.strip_for(sa, pw, ph); rb, vb = k2.strip_for(sb, pw, ph)
    if not va and not vb and max(ra[3], rb[3]) - min(ra[1], rb[1]) <= k2.JOIN_PT:
        return {"": [0.0, min(ra[1], rb[1]), pw, max(ra[3], rb[3])]}
    return {".a": ra, ".b": rb}


jobs = []
for jf in jobfiles:
    jobs += json.loads(Path(jf).read_text(encoding="utf-8"))["jobs"]
by_file = {}
for j in jobs:
    by_file.setdefault((j["file"], j["pdf_sha256"]), []).append(j)
changed, over, errors, n = [], [], [], 0
for (f, sha), js in sorted(by_file.items()):
    try:
        data = (Path(src) / f).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("sha256 does not match the job")
        doc = fitz.open(stream=data, filetype="pdf")
        try:
            for j in js:
                page = doc[j["page"] - 1]; shown = []
                for box in (j["box_a"], j["box_b"]):
                    r = fitz.Rect(*box) * page.rotation_matrix; r.normalize()
                    shown.append([round(r.x0, 3), round(r.y0, 3), round(r.x1, 3), round(r.y1, 3)])
                pw, ph = page.rect.width, page.rect.height
                a, b = old_plan(shown[0], shown[1], pw, ph), k2.plan(shown[0], shown[1], pw, ph)
                n += 1
                if a != b:
                    ss = k2.short_side(b.values())
                    changed.append(j["key"])
                    if ss > k2.MAX_SHORT_PT:
                        over.append(f"{j['key']} {ss:.1f}")
        finally:
            doc.close()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{f}: {type(exc).__name__}: {exc}"); print("ERROR", errors[-1])
for k in changed:
    print("CHANGED", k)
for k in over:
    print("OVER-CAP-AS-ONE", k)
print(f"CENSUS-S1: {'PASS' if not errors and n == len(jobs) else 'FAIL'} items={n} of {len(jobs)} changed={len(changed)} refused_as_union={len(over)} unchanged={n - len(changed)} errors={len(errors)}")

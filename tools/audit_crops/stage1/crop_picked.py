"""Stage 1 split-spot crops v2 (CR-21; PC side, read-only). Opens ONLY the manuals named in jobs_stage1.json.

For each job: open the named file under the Assessments folder (bytes only, never written), check its sha256
matches the job (refuse otherwise), and crop narrow strips around the two boxed lines (grayscale, 144 dpi, no marks).
Boxes come from the job (top-left CropBox points, y down) and are mapped to the displayed frame on turned (/Rotate)
pages first. A line set across the page gets a full-width strip of its own height plus 2 line heights above and below;
a line set sideways (box taller than wide) gets a narrow full-length strip 2 line widths each side. When both lines
are across the page and the whole span from the top of one to the bottom of the other is 200 pt or less, ONE strip
covers both (<key>.png); otherwise each line gets its own strip (<key>.a.png, <key>.b.png), never the gap between.
Hard cap: any item whose strip short side would exceed 150 pt (e.g. a box both wide and tall), or whose box lies off
the page, is refused: listed in geometry.json "refused" with the reason, never cropped. One refused item never stops
the other items of the same manual.
Writes only under <out_dir>: crops/*.png, geometry.json (per key: rotation, displayed boxes, each strip's rectangle
in points and pixels; NO page text), and zips/stage1_crops_partN.zip (each under 15 MiB).
No network, no keys, no installs.
v2 (CR-21): two strips of one item that overlap on the page (their rectangles share area, e.g. two sideways lines side by
side on a turned page) showed the same text twice. plan() now returns ONE union strip (<key>.png) when the two strips share
area; strips that only touch stay two. A union whose short side is over 150 pt is refused like any other. v2 also never writes
over anything: <out_dir> must be new or empty (else FAIL, nothing written), and the floor and zip name are options so one kit
serves the main run (607, stage1_crops) and the extra run (--min-cropped 30 --zip-prefix stage1_extra_crops).
Usage: python crop_picked.py <assessments_dir> <jobs.json> <out_dir> [--dry-run] [--min-cropped N] [--zip-prefix NAME]
  --dry-run  opens each named file only to check its sha256, renders nothing, writes nothing.
Last line: STAGE1-CROPS: PASS|FAIL|DRY ... (FAIL also when fewer than the floor (default 607) items were cropped)
"""
import hashlib, json, re, sys, zipfile
from pathlib import Path

SCALE, CONTEXT, JOIN_PT, CAP = 2.0, 2.0, 200.0, 15 * 1024 * 1024
#: Hard cap: an item whose any strip has a short side over this many points is refused (listed, never cropped).
MAX_SHORT_PT = 150.0
#: Floor: the run FAILS unless at least this many items were cropped (the 607 items both claims need).
MIN_CROPPED = 607


def strip_for(box, pw, ph):
    w, h = box[2] - box[0], box[3] - box[1]
    if h > 1.5 * max(w, 0.01):  # sideways line
        return [max(0.0, box[0] - CONTEXT * w), max(0.0, box[1] - CONTEXT * w), min(pw, box[2] + CONTEXT * w), min(ph, box[3] + CONTEXT * w)], True
    return [0.0, max(0.0, box[1] - CONTEXT * h), pw, min(ph, box[3] + CONTEXT * h)], False


def overlap_area(ra, rb):
    return max(0.0, min(ra[2], rb[2]) - max(ra[0], rb[0])) * max(0.0, min(ra[3], rb[3]) - max(ra[1], rb[1]))


def plan(sa, sb, pw, ph):
    ra, va = strip_for(sa, pw, ph)
    rb, vb = strip_for(sb, pw, ph)
    if not va and not vb and max(ra[3], rb[3]) - min(ra[1], rb[1]) <= JOIN_PT:
        return {"": [0.0, min(ra[1], rb[1]), pw, max(ra[3], rb[3])]}
    if overlap_area(ra, rb) > 0.0:  # CR-21: overlapping strips would show the same text twice, so one union picture
        return {"": [min(ra[0], rb[0]), min(ra[1], rb[1]), max(ra[2], rb[2]), max(ra[3], rb[3])]}
    return {".a": ra, ".b": rb}


def short_side(rects):
    return max(min(r[2] - r[0], r[3] - r[1]) for r in rects)


class UsageError(Exception):
    pass


def parse_args(argv):
    """Returns (dry, min_cropped, zip_prefix, [src, jobs, out]); a bad option is a usage error, never ignored."""
    dry, floor, prefix, pos, i = False, MIN_CROPPED, "stage1_crops", [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--dry-run":
            dry = True
        elif a.split("=", 1)[0] in ("--min-cropped", "--zip-prefix"):
            name = a.split("=", 1)[0]
            if "=" in a:
                v = a.split("=", 1)[1]
            else:
                i += 1
                v = argv[i] if i < len(argv) else ""
            if name == "--min-cropped":
                if not v.isdigit():
                    raise UsageError(f"--min-cropped needs a whole number 0 or more, got {v!r}")
                floor = int(v)
            else:
                if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", v):
                    raise UsageError(f"--zip-prefix needs letters, digits and _ only (1-40), got {v!r}")
                prefix = v
        elif a.startswith("--"):
            raise UsageError(f"unknown option {a}")
        else:
            pos.append(a)
        i += 1
    if len(pos) != 3:
        raise UsageError("usage: crop_picked.py <assessments_dir> <jobs.json> <out_dir> [--dry-run] [--min-cropped N] [--zip-prefix NAME]")
    return dry, floor, prefix, pos


def main(argv):
    dry, min_cropped, prefix, pos = parse_args(argv)
    src, jobs_path, out = (Path(a) for a in pos)
    jobs = json.loads(jobs_path.read_text(encoding="utf-8"))["jobs"]
    by_file = {}
    for j in jobs:
        by_file.setdefault((j["file"], j["pdf_sha256"]), []).append(j)
    bad = []
    if dry:
        for f, sha in sorted(by_file):
            p = src / f
            state = "MISSING" if not p.is_file() else ("OK" if hashlib.sha256(p.read_bytes()).hexdigest() == sha else "SHA256 MISMATCH")
            if state != "OK":
                bad.append(f)
            print(f"WOULD OPEN [{state}] {p}")
        print(f"WOULD WRITE strips for {len(jobs)} items + geometry.json under {out}, zipped in parts under 15 MiB")
        print(f"STAGE1-CROPS: DRY files={len(by_file)} items={len(jobs)} not_ok={len(bad)}")
        return 0 if not bad else 1
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            print("STAGE1-CROPS: FAIL PyMuPDF not importable (do not install; report back)")
            return 1
    if out.exists() and any(out.iterdir()):  # v2: never write over or among earlier output
        print(f"STAGE1-CROPS: FAIL out folder {out} is not empty; use a new folder (nothing written)")
        return 2
    (out / "crops").mkdir(parents=True, exist_ok=True)
    geo, errors, tallest, refused = {}, [], 0.0, {}
    for (f, sha), js in sorted(by_file.items()):
        try:
            data = (src / f).read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("sha256 does not match the job")
            doc = fitz.open(stream=data, filetype="pdf")
            try:
                for j in js:
                    page = doc[j["page"] - 1]
                    shown = []
                    for box in (j["box_a"], j["box_b"]):
                        r = fitz.Rect(*box) * page.rotation_matrix
                        r.normalize()
                        shown.append([round(r.x0, 3), round(r.y0, 3), round(r.x1, 3), round(r.y1, 3)])
                    pw, ph = page.rect.width, page.rect.height
                    strips = {}
                    planned = plan(shown[0], shown[1], pw, ph)
                    if any(r[3] <= r[1] or r[2] <= r[0] for r in planned.values()):
                        refused[j["key"]] = "box off the page (empty strip)"
                        continue
                    ss_ = short_side(planned.values())
                    if ss_ > MAX_SHORT_PT:
                        refused[j["key"]] = f"strip short side {ss_:.1f} pt over the cap"
                        continue
                    for suffix, rect in planned.items():
                        pix = page.get_pixmap(matrix=fitz.Matrix(SCALE, SCALE), clip=fitz.Rect(*rect), colorspace=fitz.csGRAY)
                        name = f"{j['key']}{suffix}.png"
                        pix.save(str(out / "crops" / name))
                        strips[name] = {"rect_pt": [round(v, 3) for v in rect], "px": [pix.width, pix.height]}
                        tallest = max(tallest, min(rect[2] - rect[0], rect[3] - rect[1]))
                    geo[j["key"]] = {"rotation": page.rotation, "shown_box_a": shown[0], "shown_box_b": shown[1],
                                     "scale": SCALE, "page_pt": [round(pw, 3), round(ph, 3)], "strips": strips}
            finally:
                doc.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{f}: {type(exc).__name__}: {exc}")
            print(f"ERROR {f}: {type(exc).__name__}: {exc}")
    (out / "geometry.json").write_text(json.dumps({"schema": "conclave.split_spot_crop_geometry/2",
                                                    "frame_in": "top-left page points from the CropBox, y down",
                                                    "max_short_pt": MAX_SHORT_PT, "spots": geo, "refused": refused, "errors": errors}, indent=1), encoding="utf-8")
    zdir = out / "zips"
    zdir.mkdir(exist_ok=True)
    parts, cur, size = [], None, 0
    for png in sorted((out / "crops").glob("*.png")):
        s = png.stat().st_size
        if cur is None or size + s > CAP:
            cur = zipfile.ZipFile(zdir / f"{prefix}_part{len(parts) + 1}.zip", "w", zipfile.ZIP_STORED)
            parts.append(cur); size = 0
            cur.write(out / "geometry.json", "geometry.json")
        cur.write(png, f"crops/{png.name}"); size += s
    for z in parts:
        z.close()
    total = sum(p.stat().st_size for p in zdir.glob("*.zip"))
    ok = not errors and len(geo) + len(refused) == len(jobs) and len(geo) >= min_cropped
    print(f"STAGE1-CROPS: {'PASS' if ok else 'FAIL'} files={len(by_file)} items={len(geo)} of {len(jobs)} pngs={sum(len(g['strips']) for g in geo.values())} "
          f"largest_short_side_pt={tallest:.0f} refused={len(refused)} min_cropped={min_cropped} zips={len(parts)} zip_bytes={total} errors={len(errors)}")
    return 0 if ok else 1


def run(argv):
    try:
        return main(argv)
    except UsageError as exc:
        print(f"STAGE1-CROPS: FAIL usage: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))

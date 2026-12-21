"""Stage 2 split-spot crops v5c (ranks 733-2560 of the stage 2 draw order, for the 99.5% test; PC side, read-only).
Opens ONLY the manuals named in jobs_stage2.json.

For each job: open the named file under the Assessments folder (bytes only, never written), check its sha256
matches the job (refuse otherwise), and crop narrow strips around the two boxed lines (grayscale, 144 dpi, no marks).
Boxes come from the job (top-left CropBox points, y down) and are mapped to the displayed frame on turned (/Rotate)
pages first. A line set across the page gets a full-width strip of its own height plus 2 line heights above and below;
a line set sideways (box taller than wide) gets a narrow full-length strip 2 line widths each side. When both lines
are across the page and the whole span from the top of one to the bottom of the other is 200 pt or less, ONE strip
covers both (<key>.png); otherwise each line gets its own strip (<key>.a.png, <key>.b.png), never the gap between.
CR-21 (v5): two strips of one item that overlap on the page (their rectangles share area, e.g. two sideways lines side by
side on a turned page, or a sideways line crossing an across-line strip) are drawn as ONE picture (<key>.png, the union of
the two rectangles), so no line or neighbour is shown twice. Strips that only touch keep their own pictures. A union whose
short side is over the cap is refused like any other item over the cap.
v5b (R3b CHANGES B1-B3, HARD STOP 4): nothing existing is ever written over. geometry.json already in the out folder is kept
and a new geometry_<UTC stamp>_<id>.json is written; a bad part goes to a FREE <part>.invalid / .invalid.2 name; every
temp file is a new unique name opened create-only (an old .tmp is left alone).
Hard cap: any item whose strip short side would exceed 150 pt (e.g. a box both wide and tall), or whose box lies off
the page, is refused: listed with the reason, never cropped. One refused item never stops the other items.

Written AS IT GOES (crash-safe, resumable): the items are cut into parts; a part is written as soon as it holds 10
manuals or would pass 14 MiB, as <out_dir>/zips/stage2_crops_partNNN.zip, first under a .tmp name and then renamed, so
a part file that exists is always complete. Each part is complete and checkable on its own: part.json inside it lists
its keys, geometry (rotation, displayed boxes, strip rectangles in points and pixels; NO page text), refusals, the
sha256 of every strip image in it, and the sha256 of the jobs file. On start, every existing part is checked (each
image against its sha256); its items are not cropped again. A part that fails the check is renamed .invalid (never
deleted) and its items are cropped again. A .tmp left by a crash is ignored and overwritten.
At the end, geometry.json (all parts merged) is written the same way. If any part or geometry.json cannot be
written, the whole run stops at once with STAGE2-CROPS: FAIL and exit code 2 (never logged as one file's error). No network, no keys, no installs.
Usage: python crop_picked.py <assessments_dir> <jobs.json> <out_dir> [--dry-run] [--min-cropped N]
  --min-cropped N  (v5c) the PASS floor for cropped items; default 1370 (the full stage 2 draw). A small re-crop run (e.g. the 94) passes
                   its own floor, printed as min_cropped= on the last line. All other checks (every job cropped or refused, no errors) still apply.
  --dry-run  opens each named file only to check its sha256, renders nothing, writes nothing.
Last line: STAGE2-CROPS: PASS|FAIL|DRY ... (FAIL also when fewer than the floor (MIN_CROPPED, or --min-cropped N) items were cropped)
"""
import datetime, hashlib, json, os, re, sys, uuid, zipfile
from pathlib import Path

SCALE, CONTEXT, JOIN_PT = 2.0, 2.0, 200.0
#: A part is written before its images would pass this many bytes (each zip stays well under the share's 16 MB).
CAP = 14 * 1024 * 1024
#: A part is also written after this many manuals.
PART_MANUALS = 10
#: Hard cap: an item whose any strip has a short side over this many points is refused (listed, never cropped).
MAX_SHORT_PT = 150.0
#: Floor: the run FAILS unless at least this many of the 1,828 items were cropped.
MIN_CROPPED = 1370
PART_RE = re.compile(r"^stage2_crops_part(\d{3})\.zip(\.invalid)?$")


def strip_for(box, pw, ph):
    w, h = box[2] - box[0], box[3] - box[1]
    if h > 1.5 * max(w, 0.01):  # sideways line
        return [max(0.0, box[0] - CONTEXT * w), max(0.0, box[1] - CONTEXT * w), min(pw, box[2] + CONTEXT * w), min(ph, box[3] + CONTEXT * w)], True
    return [0.0, max(0.0, box[1] - CONTEXT * h), pw, min(ph, box[3] + CONTEXT * h)], False


def overlap_area(ra, rb):
    """Area shared by two rectangles [x0, y0, x1, y1]; 0.0 when they only touch or are apart."""
    return max(0.0, min(ra[2], rb[2]) - max(ra[0], rb[0])) * max(0.0, min(ra[3], rb[3]) - max(ra[1], rb[1]))


def plan(sa, sb, pw, ph):
    ra, va = strip_for(sa, pw, ph)
    rb, vb = strip_for(sb, pw, ph)
    if not va and not vb and max(ra[3], rb[3]) - min(ra[1], rb[1]) <= JOIN_PT:
        return {"": [0.0, min(ra[1], rb[1]), pw, max(ra[3], rb[3])]}
    if overlap_area(ra, rb) > 0.0:  # CR-21: never draw the shared part twice
        return {"": [min(ra[0], rb[0]), min(ra[1], rb[1]), max(ra[2], rb[2]), max(ra[3], rb[3])]}
    return {".a": ra, ".b": rb}


def short_side(rects):
    return max(min(r[2] - r[0], r[3] - r[1]) for r in rects)


def check_part(path, jobs_sha):
    """Return the part's manifest if the part is complete and every image matches its sha256, else raise."""
    with zipfile.ZipFile(path) as zf:
        man = json.loads(zf.read("part.json"))
        if man.get("jobs_sha256") != jobs_sha:
            raise ValueError("made from another jobs file")
        names = set(zf.namelist()) - {"part.json"}
        want = {f"crops/{n}" for n in man["png_sha256"]}
        if names != want:
            raise ValueError("image list does not match part.json")
        for n, h in man["png_sha256"].items():
            if hashlib.sha256(zf.read(f"crops/{n}")).hexdigest() != h:
                raise ValueError(f"sha256 mismatch for {n}")
    return man


class PartWriteFailed(Exception):
    """A part (or geometry.json) could not be written: the whole run stops, never treated as one file's error."""


def claim_new(path):
    """Create <path> empty, create-only: raises FileExistsError if anything is there (never writes over a file)."""
    with open(path, "xb"):
        pass


def free_name(path, suffix):
    """A not-yet-existing sibling name path+suffix, path+suffix.2, path+suffix.3 ... claimed empty (create-only)."""
    n = 1
    while True:
        cand = path.with_name(path.name + suffix + ("" if n == 1 else f".{n}"))
        try:
            claim_new(cand)
            return cand
        except FileExistsError:
            n += 1


def write_atomic(path, write):
    """Write <path> through a new unique temp file; refuses (FileExistsError) if <path> already exists. v5b: no existing
    file is ever written over, replaced or reused as a temp (a .tmp left by a crash stays where it is)."""
    if path.exists():
        raise FileExistsError(f"{path} already exists (never written over)")
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:12]}.tmp")
    claim_new(tmp)
    write(tmp)
    with open(tmp, "r+b") as fh:  # Windows refuses fsync on a read-only handle
        os.fsync(fh.fileno())
    os.replace(tmp, path)  # path was checked absent; tmp is our own file


def parse_args(argv):
    """v5c: returns (dry, min_cropped, [src, jobs, out]). --min-cropped N (or =N) overrides the 1370 floor; a bad value is a usage error, never ignored."""
    dry, floor, pos, i = False, MIN_CROPPED, [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--dry-run":
            dry = True
        elif a == "--min-cropped" or a.startswith("--min-cropped="):
            if "=" in a:
                v = a.split("=", 1)[1]
            else:
                i += 1
                v = argv[i] if i < len(argv) else ""
            if not v.isdigit():
                raise UsageError(f"--min-cropped needs a whole number 0 or more, got {v!r}")
            floor = int(v)
        elif a.startswith("--"):
            raise UsageError(f"unknown option {a}")
        else:
            pos.append(a)
        i += 1
    if len(pos) != 3:
        raise UsageError("usage: crop_picked.py <assessments_dir> <jobs.json> <out_dir> [--dry-run] [--min-cropped N]")
    return dry, floor, pos


class UsageError(Exception):
    pass


def main(argv):
    dry, min_cropped, pos = parse_args(argv)
    src, jobs_path, out = (Path(a) for a in pos)
    jobs_bytes = jobs_path.read_bytes()
    jobs_sha = hashlib.sha256(jobs_bytes).hexdigest()
    jobs = json.loads(jobs_bytes.decode("utf-8"))["jobs"]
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
        print(f"WOULD WRITE strips for {len(jobs)} items in parts (10 manuals or 14 MiB each) under {out / 'zips'}")
        print(f"STAGE2-CROPS: DRY files={len(by_file)} items={len(jobs)} not_ok={len(bad)}")
        return 0 if not bad else 1
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            print("STAGE2-CROPS: FAIL PyMuPDF not importable (do not install; report back)")
            return 1
    zdir = out / "zips"
    zdir.mkdir(parents=True, exist_ok=True)
    geo, refused, errors, last_no, kept = {}, {}, [], 0, 0
    for p in sorted(zdir.iterdir()):
        m = PART_RE.match(p.name)
        if not m:
            continue
        last_no = max(last_no, int(m.group(1)))
        if m.group(2):
            continue
        try:
            man = check_part(p, jobs_sha)
        except Exception as exc:  # noqa: BLE001
            print(f"PART-INVALID {p.name}: {type(exc).__name__}: {exc} (renamed .invalid, items cropped again)")
            os.replace(p, free_name(p.with_name(p.name.removesuffix(".invalid")), ".invalid"))  # v5b: a free name, an earlier .invalid is never replaced
            continue
        geo.update(man["spots"]); refused.update(man["refused"]); kept += 1
    if kept:
        print(f"RESUME: {kept} complete parts kept, {len(geo) + len(refused)} of {len(jobs)} items already done")
    pend = {"spots": {}, "refused": {}, "png": {}, "files": [], "bytes": 0, "tallest": 0.0}

    def flush():
        nonlocal last_no
        if not pend["spots"] and not pend["refused"]:
            return
        last_no += 1
        path = zdir / f"stage2_crops_part{last_no:03d}.zip"
        man = {"schema": "conclave.split_spot_crop_part/1", "part": last_no, "jobs_sha256": jobs_sha,
               "frame_in": "top-left page points from the CropBox, y down", "max_short_pt": MAX_SHORT_PT,
               "files": pend["files"], "spots": pend["spots"], "refused": pend["refused"],
               "largest_short_side_pt": round(pend["tallest"], 1),
               "png_sha256": {n: hashlib.sha256(b).hexdigest() for n, b in sorted(pend["png"].items())}}

        def w(tmp):
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as zf:
                zf.writestr("part.json", json.dumps(man, indent=1))
                for n, b in sorted(pend["png"].items()):
                    zf.writestr(f"crops/{n}", b)
        try:
            write_atomic(path, w)
            check_part(path, jobs_sha)
        except Exception as exc:  # noqa: BLE001
            raise PartWriteFailed(f"{path.name}: {type(exc).__name__}: {exc}") from exc
        geo.update(pend["spots"]); refused.update(pend["refused"])
        print(f"PART {path.name}: items={len(pend['spots'])} refused={len(pend['refused'])} pngs={len(pend['png'])} "
              f"bytes={path.stat().st_size} sha256={hashlib.sha256(path.read_bytes()).hexdigest()}")
        pend.update({"spots": {}, "refused": {}, "png": {}, "files": [], "bytes": 0, "tallest": 0.0})

    for (f, sha), js in sorted(by_file.items()):
        js = [j for j in js if j["key"] not in geo and j["key"] not in refused]
        if not js:
            continue
        try:
            data = (src / f).read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("sha256 does not match the job")
            doc = fitz.open(stream=data, filetype="pdf")
            try:
                pend["files"].append(f)
                for j in js:
                    page = doc[j["page"] - 1]
                    shown = []
                    for box in (j["box_a"], j["box_b"]):
                        r = fitz.Rect(*box) * page.rotation_matrix
                        r.normalize()
                        shown.append([round(r.x0, 3), round(r.y0, 3), round(r.x1, 3), round(r.y1, 3)])
                    pw, ph = page.rect.width, page.rect.height
                    planned = plan(shown[0], shown[1], pw, ph)
                    if any(r[3] <= r[1] or r[2] <= r[0] for r in planned.values()):
                        pend["refused"][j["key"]] = "box off the page (empty strip)"
                        continue
                    ss_ = short_side(planned.values())
                    if ss_ > MAX_SHORT_PT:
                        pend["refused"][j["key"]] = f"strip short side {ss_:.1f} pt over the cap"
                        continue
                    strips, imgs = {}, {}
                    for suffix, rect in planned.items():
                        pix = page.get_pixmap(matrix=fitz.Matrix(SCALE, SCALE), clip=fitz.Rect(*rect), colorspace=fitz.csGRAY)
                        name = f"{j['key']}{suffix}.png"
                        imgs[name] = pix.tobytes("png") if hasattr(pix, "tobytes") else pix.getPNGData()  # older PyMuPDF
                        strips[name] = {"rect_pt": [round(v, 3) for v in rect], "px": [pix.width, pix.height]}
                        pend["tallest"] = max(pend["tallest"], min(rect[2] - rect[0], rect[3] - rect[1]))
                    size = sum(len(b) for b in imgs.values())
                    if pend["bytes"] + size > CAP:
                        flush()
                        pend["files"].append(f)
                    pend["png"].update(imgs); pend["bytes"] += size
                    pend["spots"][j["key"]] = {"rotation": page.rotation, "shown_box_a": shown[0], "shown_box_b": shown[1],
                                               "scale": SCALE, "page_pt": [round(pw, 3), round(ph, 3)], "strips": strips}
            finally:
                doc.close()
            if len(pend["files"]) >= PART_MANUALS:
                flush()
        except PartWriteFailed:
            raise
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{f}: {type(exc).__name__}: {exc}")
            print(f"ERROR {f}: {type(exc).__name__}: {exc}")
    flush()
    parts = sorted(p for p in zdir.glob("stage2_crops_part*.zip"))
    # Largest strip short side over EVERY part on disk (a running value would reset at a mid-file part).
    tallest = max([0.0] + [check_part(p, jobs_sha).get("largest_short_side_pt", 0.0) for p in parts])
    geo_path = out / "geometry.json"
    if geo_path.exists():  # v5b: a resume in a folder that already has one keeps it and writes a new stamped name
        geo_path = out / f"geometry_{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}_{uuid.uuid4().hex[:6]}.json"
        print(f"GEOMETRY: geometry.json already exists and is kept; writing {geo_path.name}")
    try:
        write_atomic(geo_path, lambda tmp: tmp.write_text(json.dumps(
            {"schema": "conclave.split_spot_crop_geometry/2", "frame_in": "top-left page points from the CropBox, y down",
             "max_short_pt": MAX_SHORT_PT, "jobs_sha256": jobs_sha, "spots": geo, "refused": refused, "errors": errors}, indent=1), encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise PartWriteFailed(f"{geo_path.name}: {type(exc).__name__}: {exc}") from exc
    total = sum(p.stat().st_size for p in parts)
    ok = not errors and len(geo) + len(refused) == len(jobs) and len(geo) >= min_cropped
    print(f"ZIPS: {zdir}")
    print(f"STAGE2-CROPS: {'PASS' if ok else 'FAIL'} files={len(by_file)} items={len(geo)} of {len(jobs)} pngs={sum(len(g['strips']) for g in geo.values())} "
          f"largest_short_side_pt={tallest:.0f} refused={len(refused)} min_cropped={min_cropped} zips={len(parts)} zip_bytes={total} errors={len(errors)}")
    return 0 if ok else 1


def run(argv):
    try:
        return main(argv)
    except UsageError as exc:
        print(f"STAGE2-CROPS: FAIL usage: {exc}")
        return 2
    except PartWriteFailed as exc:
        print(f"STAGE2-CROPS: FAIL could not write {exc}. The run STOPPED; parts already written are complete and kept. "
              f"Report this line; do not run again until the lane answers.")
        return 2


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))

"""CR-21 STAGE 1 kit v2 regression test: the two strips of one split-spot item must never overlap (the same text drawn twice).
Usage: python -I -B test_cr21_overlap.py [path to crop_picked.py]     (default: crop_picked.py next to this file)
       pytest also works (test_* functions). Stdlib only; the tests that render need PyMuPDF and are SKIPPED, not
       passed, when it is missing (pytest.skip under pytest; the last line says SKIPPED=n when run directly).
Cases 1-3 are real geometry copied from stage2_crops part files (BBHI2 p136 s2 is the sheet 2 #34 item Jake saw as
"3 boxes"). The end-to-end cases render a synthetic PDF through the kit's own run().
Last line: TEST-CR21: PASS|FAIL ... (SKIPPED=n when the end-to-end test could not run)
"""
import hashlib, importlib.util, json, random, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else HERE / "crop_picked.py"
_spec = importlib.util.spec_from_file_location("crop_under_test", KIT)
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)

# (key, box_a, box_b, page_pt) as shown on the page (top-left points, y down), copied from the recorded part.json files.
BBHI2_P136_S2 = ("75bbae17aee1.p136.s2", [187.09, 83.088, 196.266, 706.384], [199.97, 618.33, 207.915, 724.808], [596.76, 776.76])
BBHI2_P139_S9 = ("75bbae17aee1.p139.s9", [344.682, 83.305, 351.33, 706.488], [356.234, 83.088, 374.314, 724.887], [596.76, 776.76])
MIXED_OVER_CAP = ("71b4d640d6da.p200.s1", [472.64, 41.277, 478.408, 742.093], [46.127, 757.199, 557.821, 765.144], [603.0, 783.0])
TWO_ACROSS_FAR = ("synthetic.far", [100.0, 100.0, 500.0, 110.0], [100.0, 400.0, 500.0, 410.0], [612.0, 792.0])


def _overlap_area(ra, rb):
    """Area shared by two rectangles; the test's own copy, so an old kit without the helper fails on behaviour."""
    return max(0.0, min(ra[2], rb[2]) - max(ra[0], rb[0])) * max(0.0, min(ra[3], rb[3]) - max(ra[1], rb[1]))


def _contains(rect, box):
    return rect[0] <= box[0] and rect[1] <= box[1] and rect[2] >= box[2] and rect[3] >= box[3]


def _rects(planned):
    return list(planned.values())


def test_bbhi2_p136_s2_is_one_picture_holding_both_lines():
    _, a, b, (pw, ph) = BBHI2_P136_S2
    planned = cp.plan(a, b, pw, ph)
    assert list(planned) == [""], f"expected ONE strip, got {sorted(planned)}"
    assert _contains(planned[""], a) and _contains(planned[""], b)
    assert cp.short_side(_rects(planned)) <= cp.MAX_SHORT_PT


def test_bbhi2_p139_s9_is_one_picture_holding_both_lines():
    _, a, b, (pw, ph) = BBHI2_P139_S9
    planned = cp.plan(a, b, pw, ph)
    assert list(planned) == [""]
    assert _contains(planned[""], a) and _contains(planned[""], b)


def test_mixed_orientation_union_over_the_cap_is_refusable_not_overlapping():
    _, a, b, (pw, ph) = MIXED_OVER_CAP
    planned = cp.plan(a, b, pw, ph)
    assert list(planned) == [""], "overlapping strips must not stay as two pictures"
    assert cp.short_side(_rects(planned)) > cp.MAX_SHORT_PT, "this item's one picture is over the cap, so main() refuses it"


def test_far_apart_lines_keep_two_strips_that_do_not_touch():
    _, a, b, (pw, ph) = TWO_ACROSS_FAR
    planned = cp.plan(a, b, pw, ph)
    assert sorted(planned) == [".a", ".b"]
    assert _overlap_area(planned[".a"], planned[".b"]) == 0.0


def test_strips_that_only_touch_stay_two_pictures():
    ra, rb = [0.0, 0.0, 100.0, 50.0], [0.0, 50.0, 100.0, 90.0]
    assert _overlap_area(ra, rb) == 0.0
    assert _overlap_area([0.0, 0.0, 10.0, 10.0], [10.0, 0.0, 20.0, 10.0]) == 0.0
    assert _overlap_area([0.0, 0.0, 10.0, 10.0], [5.0, 5.0, 15.0, 15.0]) == 25.0


def test_fuzz_no_plan_ever_returns_two_overlapping_strips():
    rng = random.Random(21)
    pw, ph = 612.0, 792.0
    checked = merged = 0
    for _ in range(20000):
        boxes = []
        for _ in range(2):
            x0, y0 = rng.uniform(0, pw - 5), rng.uniform(0, ph - 5)
            if rng.random() < 0.5:  # across line
                w, h = rng.uniform(20, 500), rng.uniform(5, 14)
            else:  # sideways line
                w, h = rng.uniform(5, 14), rng.uniform(20, 700)
            boxes.append([x0, y0, min(pw, x0 + w), min(ph, y0 + h)])
        planned = cp.plan(boxes[0], boxes[1], pw, ph)
        rects = _rects(planned)
        checked += 1
        merged += len(rects) == 1
        if len(rects) == 2:
            assert _overlap_area(rects[0], rects[1]) == 0.0, (boxes, planned)
        for box in boxes:  # every line stays inside some strip
            assert any(_contains(r, box) or (box[3] > ph or box[2] > pw) for r in rects), (box, planned)
    assert checked == 20000 and merged > 0


class _Skip(Exception):
    """PyMuPDF is missing: the test is skipped, never passed."""


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            if "pytest" in sys.modules:
                import pytest
                pytest.skip("PyMuPDF is not installed here")
            raise _Skip("PyMuPDF is not installed here")
    return fitz


def _synthetic_job(tmp):
    fitz = _fitz()
    src = tmp / "src"
    src.mkdir()
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    for x, text in ((190.0, "LINE ONE 12 13 14 15"), (204.0, "LINE TWO 22 23 24 25")):
        page.insert_text((x + 8, 700.0), text, fontsize=9, rotate=90)
    pdf_bytes = doc.tobytes()
    doc.close()
    (src / "t.pdf").write_bytes(pdf_bytes)
    job = {"key": "synthetic.p1.s1", "file": "t.pdf", "pdf_sha256": hashlib.sha256(pdf_bytes).hexdigest(), "page": 1,
           "box_a": [187.0, 600.0, 197.0, 706.0], "box_b": [200.0, 560.0, 210.0, 704.0]}
    jobs = tmp / "jobs.json"
    jobs.write_text(json.dumps({"schema": "x", "jobs": [job]}), encoding="utf-8")
    return src, jobs


def _run(argv):
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cp.run([str(a) for a in argv])
    return rc, buf.getvalue().strip().splitlines()[-1]


def test_end_to_end_synthetic_turned_page_makes_one_picture():
    import zipfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        out = tmp / "out"
        rc, last = _run([src, jobs, out, "--min-cropped", "1"])
        assert rc == 0 and "STAGE1-CROPS: PASS" in last, last
        geo = json.loads((out / "geometry.json").read_text(encoding="utf-8"))
        assert list(geo["spots"]["synthetic.p1.s1"]["strips"]) == ["synthetic.p1.s1.png"]
        names = [n for z in (out / "zips").glob("*.zip") for n in zipfile.ZipFile(z).namelist() if n.endswith(".png")]
        assert names == ["crops/synthetic.p1.s1.png"], names


def test_floor_default_607_fails_small_run_and_zip_prefix_is_used():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        rc, last = _run([src, jobs, tmp / "o1"])
        assert rc == 1 and "STAGE1-CROPS: FAIL" in last and "min_cropped=607" in last, last
        rc, last = _run([src, jobs, tmp / "o2", "--min-cropped=1", "--zip-prefix", "stage1_extra_crops"])
        assert rc == 0 and "min_cropped=1" in last, last
        assert [p.name for p in (tmp / "o2" / "zips").glob("*.zip")] == ["stage1_extra_crops_part1.zip"]
        rc, last = _run([src, jobs, tmp / "o3", "--min-cropped", "1"])
        assert [p.name for p in (tmp / "o3" / "zips").glob("*.zip")] == ["stage1_crops_part1.zip"]


def test_non_empty_out_folder_is_refused_and_nothing_is_written():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        out = tmp / "out"
        out.mkdir()
        (out / "geometry.json").write_bytes(b"keep")
        rc, last = _run([src, jobs, out, "--min-cropped", "1"])
        assert rc == 2 and "not empty" in last, last
        assert sorted(p.name for p in out.iterdir()) == ["geometry.json"] and (out / "geometry.json").read_bytes() == b"keep"
        rc, last = _run([src, jobs, out, "--dry-run"])  # a dry run writes nothing, so it is allowed
        assert rc == 0, last


def test_parse_args_both_forms_and_bad_input_refused():
    assert cp.parse_args(["a", "b", "c"]) == (False, 607, "stage1_crops", ["a", "b", "c"])
    assert cp.parse_args(["a", "b", "c", "--dry-run", "--min-cropped", "30", "--zip-prefix=x_1"]) == (True, 30, "x_1", ["a", "b", "c"])
    for bad in (["a", "b", "c", "--min-cropped"], ["a", "b", "c", "--min-cropped", "x"], ["a", "b", "c", "--zip-prefix", "../x"],
                ["a", "b", "c", "--zip-prefix", ""], ["a", "b", "c", "--nope"], ["a", "b"], ["a", "b", "c", "d"]):
        try:
            cp.parse_args(bad)
        except cp.UsageError:
            continue
        raise AssertionError(f"accepted {bad}")
    rc, last = _run(["a", "b", "c", "--min-cropped", "x"])
    assert rc == 2 and last.startswith("STAGE1-CROPS: FAIL usage:"), last


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    fails, skipped = [], 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except _Skip as exc:
            skipped += 1
            print(f"SKIP {name}: {exc}")
        except Exception as exc:  # noqa: BLE001
            fails.append(name)
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"TEST-CR21-S1: {'FAIL' if fails else 'PASS'} tests={len(tests)} failed={len(fails)} SKIPPED={skipped} kit={KIT.name}")
    sys.exit(1 if fails else 0)

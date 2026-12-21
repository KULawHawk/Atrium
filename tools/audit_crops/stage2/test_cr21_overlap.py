"""CR-21 regression test: the two strips of one split-spot item must never overlap (the same text drawn twice).
Usage: python -I -B test_cr21_overlap.py [path to crop_picked.py]     (default: crop_picked.py next to this file)
       pytest also works (test_* functions). Stdlib only; the tests that render need PyMuPDF and are SKIPPED, not
       passed, when it is missing (pytest.skip under pytest; the last line says SKIPPED=n when run directly).
Cases 1-3 are real geometry copied from stage2_crops part files (BBHI2 p136 s2 is the sheet 2 #34 item Jake saw as
"3 boxes"). Case 5 renders a synthetic PDF through the kit's own main().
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
    """A synthetic turned-page PDF (two sideways lines side by side, BBHI2 p136 shape) and its one-item jobs file."""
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


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_end_to_end_synthetic_turned_page_makes_one_picture():
    import zipfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        out = tmp / "out"
        assert cp.run([str(src), str(jobs), str(out), "--min-cropped", "1"]) == 0, "kit run did not PASS"
        geo = json.loads((out / "geometry.json").read_text(encoding="utf-8"))
        strips = geo["spots"]["synthetic.p1.s1"]["strips"]
        assert list(strips) == ["synthetic.p1.s1.png"], f"expected ONE picture, got {sorted(strips)}"
        names = [n for z in (out / "zips").glob("*.zip") for n in zipfile.ZipFile(z).namelist() if n.endswith(".png")]
        assert names == ["crops/synthetic.p1.s1.png"], names


def test_b1_resume_keeps_an_existing_geometry_json_and_writes_a_new_name():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        out = tmp / "out"
        assert cp.run([str(src), str(jobs), str(out), "--min-cropped", "1"]) == 0
        before = _sha(out / "geometry.json")
        assert cp.run([str(src), str(jobs), str(out), "--min-cropped", "1"]) == 0  # resume in the same folder
        assert _sha(out / "geometry.json") == before, "geometry.json was written over"
        extra = sorted(p.name for p in out.glob("geometry_*.json"))
        assert len(extra) == 1, extra


def test_b2_a_bad_part_never_replaces_an_earlier_invalid_file():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        out = tmp / "out"
        assert cp.run([str(src), str(jobs), str(out), "--min-cropped", "1"]) == 0
        zdir = out / "zips"
        part = zdir / "stage2_crops_part001.zip"
        old_invalid = zdir / "stage2_crops_part001.zip.invalid"
        old_invalid.write_bytes(b"EARLIER INVALID EVIDENCE")
        part.write_bytes(b"not a zip")  # a bad part: the check fails, it is moved aside
        out2 = out  # same folder, resume
        (out2 / "geometry.json").rename(out2 / "geometry_kept.json")  # test setup only (own scratch)
        assert cp.run([str(src), str(jobs), str(out2), "--min-cropped", "1"]) == 0
        assert old_invalid.read_bytes() == b"EARLIER INVALID EVIDENCE", "an earlier .invalid was replaced"
        assert (zdir / "stage2_crops_part001.zip.invalid.2").read_bytes() == b"not a zip", "bad part not kept under a free name"


def test_b3_a_stale_tmp_file_is_left_alone_not_overwritten():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        out = tmp / "out"
        (out / "zips").mkdir(parents=True)
        stale = [out / "zips" / "stage2_crops_part001.zip.tmp", out / "geometry.json.tmp"]
        for f in stale:
            f.write_bytes(b"STALE CRASH LEFTOVER")
        assert cp.run([str(src), str(jobs), str(out), "--min-cropped", "1"]) == 0
        for f in stale:
            assert f.read_bytes() == b"STALE CRASH LEFTOVER", f"{f.name} was overwritten"


def test_write_atomic_refuses_an_existing_target():
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "x.json"
        target.write_bytes(b"keep")
        try:
            cp.write_atomic(target, lambda t: t.write_bytes(b"new"))
        except FileExistsError:
            pass
        else:
            raise AssertionError("write_atomic wrote over an existing file")
        assert target.read_bytes() == b"keep"


def test_v5c_parse_args_accepts_both_flag_forms_and_keeps_default():
    assert cp.parse_args(["a", "b", "c"]) == (False, cp.MIN_CROPPED, ["a", "b", "c"])
    assert cp.parse_args(["a", "b", "c", "--min-cropped", "94", "--dry-run"]) == (True, 94, ["a", "b", "c"])
    assert cp.parse_args(["--min-cropped=0", "a", "b", "c"]) == (False, 0, ["a", "b", "c"])
    assert cp.MIN_CROPPED == 1370, "the default floor for the full stage 2 draw must stay 1370"


def test_v5c_parse_args_refuses_bad_input_never_ignores_it():
    for bad in (["a", "b", "c", "--min-cropped"], ["a", "b", "c", "--min-cropped", "x"], ["a", "b", "c", "--min-cropped=-3"],
                ["a", "b", "c", "--min-cropped", "1.5"], ["a", "b", "c", "--min_cropped", "1"], ["a", "b"], ["a", "b", "c", "d"]):
        try:
            cp.parse_args(bad)
        except cp.UsageError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_v5c_usage_error_prints_fail_line_and_returns_2(capsys=None):
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cp.run(["a", "b", "c", "--min-cropped", "x"])
    assert rc == 2 and buf.getvalue().strip().startswith("STAGE2-CROPS: FAIL usage:"), buf.getvalue()


def test_v5c_floor_is_enforced_default_fails_small_run_and_flag_sets_it():
    import io, contextlib
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        src, jobs = _synthetic_job(tmp)
        for i, (extra, want_rc, want_text) in enumerate((([], 1, "STAGE2-CROPS: FAIL"), (["--min-cropped", "2"], 1, "min_cropped=2"),
                                                       (["--min-cropped=1"], 0, "STAGE2-CROPS: PASS"))):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cp.run([str(src), str(jobs), str(tmp / f"out{i}")] + extra)
            last = buf.getvalue().strip().splitlines()[-1]
            assert rc == want_rc and want_text in last, (extra, rc, last)
            assert ("min_cropped=%d" % ({0: 1370, 1: 2, 2: 1}[i])) in last, last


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
    print(f"TEST-CR21: {'FAIL' if fails else 'PASS'} tests={len(tests)} failed={len(fails)} SKIPPED={skipped} kit={KIT.name}")
    sys.exit(1 if fails else 0)

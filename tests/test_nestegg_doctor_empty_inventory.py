import json
from pathlib import Path
from test_nestegg_finish import inst, _mod  # noqa: F401  (fixture)


def _doctor_rows(m, lay, capsys):
    capsys.readouterr()
    m.main(["doctor", "--root", str(lay.root)])
    return capsys.readouterr().out.splitlines()


def test_doctor_fails_an_inventory_with_no_managed_touchpoints_and_says_so(inst, capsys):
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    assert inv["external_touchpoints"], "finish wrote touchpoints"
    ok_rows = _doctor_rows(m, lay, capsys)  # control: the untouched inventory is a PASS row
    assert any(r.startswith("PASS  install inventory") and "managed touchpoints present" in r for r in ok_rows), ok_rows
    inv["external_touchpoints"] = []            # synthetic: the list lost every shortcut/launcher entry
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    rows = _doctor_rows(m, lay, capsys)
    fail = [r for r in rows if r.startswith("FAIL  install inventory")]
    assert any("lists no managed touchpoints, so nothing was checked" in r for r in fail), rows
    assert not any(r.startswith("PASS  install inventory") for r in rows), rows


def _all_shortcuts_are_the_users_own(m, lay, shell):
    """finish once to learn the shortcut paths, then forget the inventory and put the user's own file at each one."""
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    made = list(shell.made)
    assert made
    lay.inventory.unlink()
    for p in made:
        p.write_text("the user's own shortcut\n", encoding="utf-8")
    return made


def test_shortcuts_that_were_already_the_users_own_are_not_a_false_doctor_fail(inst, capsys):
    """R3k: when every shortcut already exists and is not ours, finish makes none; zero managed touchpoints is then legitimate."""
    m, lay, settings, shell, tmp = inst
    made = _all_shortcuts_are_the_users_own(m, lay, shell)
    capsys.readouterr()
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    assert not any(t.get("managed") for t in inv["external_touchpoints"])
    assert {t["path"] for t in inv["external_touchpoints"] if t.get("left_untouched")} == {str(p) for p in made}
    rows = _doctor_rows(m, lay, capsys)
    assert not any(r.startswith("FAIL  install inventory") for r in rows), rows
    assert any(r.startswith("INFO  install inventory") and "left untouched" in r for r in rows), rows
    assert not any("0 managed touchpoints present" in r for r in rows), "a zero-count PASS line is the message that hid the problem"
    assert any(r.startswith("PASS  install inventory") and "left alone; finish made none" in r for r in rows), rows
    assert all(p.read_text(encoding="utf-8") == "the user's own shortcut\n" for p in made), "the user's files were not touched"


def test_an_inventory_with_only_unmanaged_entries_and_no_left_alone_shortcut_still_fails(inst, capsys):
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    inv["external_touchpoints"] = [t for t in inv["external_touchpoints"] if not t.get("managed")]
    assert inv["external_touchpoints"], "the python interpreter / key entries are unmanaged and remain"
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    rows = _doctor_rows(m, lay, capsys)
    assert any(r.startswith("FAIL  install inventory") for r in rows), rows


def test_a_left_alone_shortcut_that_has_since_vanished_is_not_a_reason_to_pass(inst, capsys):
    m, lay, settings, shell, tmp = inst
    made = _all_shortcuts_are_the_users_own(m, lay, shell)
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    for p in made:
        p.unlink()
    rows = _doctor_rows(m, lay, capsys)
    assert any(r.startswith("FAIL  install inventory") for r in rows), rows


def _left_alone_inventory(m, lay, shell):
    made = _all_shortcuts_are_the_users_own(m, lay, shell)
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    return made, json.loads(lay.inventory.read_text(encoding="utf-8"))


def _fails(rows):
    return [r for r in rows if r.startswith("FAIL")]


def test_one_left_alone_shortcut_left_does_not_excuse_the_others_that_vanished(inst, capsys):
    """R3k 1: 4 of 5 gone, 1 remains: every vanished one is reported, not just 'some record still exists'."""
    m, lay, settings, shell, tmp = inst
    made, inv = _left_alone_inventory(m, lay, shell)
    assert len(made) >= 2
    for p in made[1:]:
        p.unlink()
    rows = _doctor_rows(m, lay, capsys)
    missing = [r for r in _fails(rows) if "was left alone as the user's own and is now missing" in r]
    assert len(missing) == len(made) - 1, rows
    assert not any(r.startswith("PASS  install inventory") for r in rows), rows


def test_a_left_alone_record_with_no_path_is_a_fail_not_the_current_folder(inst, capsys):
    """R3k 2: Path('') is the current folder, which exists."""
    m, lay, settings, shell, tmp = inst
    made, inv = _left_alone_inventory(m, lay, shell)
    inv["external_touchpoints"] = [{"left_untouched": True}]
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    rows = _doctor_rows(m, lay, capsys)
    assert any("not well formed" in r for r in _fails(rows)), rows
    assert not any(r.startswith("PASS  install inventory") for r in rows), rows


def test_left_untouched_must_be_exactly_true(inst, capsys):
    """R3k 3: 'no', 1, 'false' are all truthy or not true."""
    m, lay, settings, shell, tmp = inst
    for bad in ("no", 1, "false", "true"):
        made, inv = _left_alone_inventory(m, lay, shell)
        for t in inv["external_touchpoints"]:
            if t.get("left_untouched"):
                t["left_untouched"] = bad
        lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
        rows = _doctor_rows(m, lay, capsys)
        assert any("not well formed" in r for r in _fails(rows)), (bad, rows)
        assert not any(r.startswith("PASS  install inventory") for r in rows), (bad, rows)


def test_a_forged_record_never_excuses_our_missing_shortcuts(inst, capsys):
    """R3k 4: managed rows stripped, a forged left-alone record naming any existing file, and all of our real shortcuts deleted."""
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    real = [t["path"] for t in inv["external_touchpoints"] if t.get("managed")]
    assert real and set(real) <= set(inv["expected_shortcuts"])
    for p in real:
        Path(p).unlink()
    some_file = tmp / "any_existing_file.txt"
    some_file.write_text("x", encoding="utf-8")
    inv["external_touchpoints"] = [t for t in inv["external_touchpoints"] if not t.get("managed")] + [
        {"kind": "start_menu_shortcut", "path": str(some_file), "managed": False, "left_untouched": True}]
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    rows = _doctor_rows(m, lay, capsys)
    assert len([r for r in _fails(rows) if "is an expected shortcut with no record of it" in r]) == len(real), rows
    assert not any(r.startswith("PASS  install inventory") for r in rows), rows


def test_a_mixed_inventory_checks_each_kind_on_its_own(inst, capsys):
    """One managed shortcut of ours present, one left-alone present: PASS with the managed count; delete either and it FAILs."""
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    managed = [t for t in inv["external_touchpoints"] if t.get("managed")]
    user_own = tmp / "users_own.lnk"
    user_own.write_text("theirs", encoding="utf-8")
    inv["external_touchpoints"].append({"kind": "desktop_shortcut", "path": str(user_own), "managed": False, "left_untouched": True})
    inv["expected_shortcuts"] = sorted(set(inv["expected_shortcuts"]) | {str(user_own)})
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    rows = _doctor_rows(m, lay, capsys)
    assert not _fails(rows) and any(r.startswith("PASS  install inventory") and f"{len(managed)} managed" in r for r in rows), rows
    user_own.unlink()
    assert any("now missing" in r for r in _fails(_doctor_rows(m, lay, capsys)))
    user_own.write_text("theirs", encoding="utf-8")
    Path(managed[0]["path"]).unlink()
    assert any("is missing" in r for r in _fails(_doctor_rows(m, lay, capsys)))


def test_an_all_users_own_inventory_with_the_expected_list_emptied_or_missing_is_a_fail(inst, capsys):
    """R3k: the zero-managed case may pass only when finish recorded which shortcuts it expected; emptied/missing/non-list is a FAIL."""
    m, lay, settings, shell, tmp = inst
    made, inv = _left_alone_inventory(m, lay, shell)
    assert inv["expected_shortcuts"] and not any(t.get("managed") for t in inv["external_touchpoints"])
    rows = _doctor_rows(m, lay, capsys)
    assert any(r.startswith("PASS  install inventory") for r in rows) and not _fails(rows), rows   # the genuine case
    for broken in ([], None, "x", {}):
        inv2 = dict(inv)
        if broken is None:
            inv2.pop("expected_shortcuts")
        else:
            inv2["expected_shortcuts"] = broken
        lay.inventory.write_text(json.dumps(inv2), encoding="utf-8")
        rows = _doctor_rows(m, lay, capsys)
        assert any("lists no managed touchpoints, so nothing was checked" in r for r in _fails(rows)), (broken, rows)
        assert not any(r.startswith("PASS  install inventory") for r in rows), (broken, rows)

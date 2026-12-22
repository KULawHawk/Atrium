import json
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
    assert len(fail) == 1 and "lists no managed touchpoints, so nothing was checked" in fail[0], rows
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
    assert all(p.read_text(encoding="utf-8") == "the user's own shortcut\n" for p in made), "the user's files were not touched"


def test_an_inventory_with_only_unmanaged_entries_and_no_left_alone_shortcut_still_fails(inst, capsys):
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    inv["external_touchpoints"] = [t for t in inv["external_touchpoints"] if not t.get("managed")]
    assert inv["external_touchpoints"], "the python interpreter / key entries are unmanaged and remain"
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    rows = _doctor_rows(m, lay, capsys)
    assert len([r for r in rows if r.startswith("FAIL  install inventory")]) == 1, rows


def test_a_left_alone_shortcut_that_has_since_vanished_is_not_a_reason_to_pass(inst, capsys):
    m, lay, settings, shell, tmp = inst
    made = _all_shortcuts_are_the_users_own(m, lay, shell)
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    for p in made:
        p.unlink()
    rows = _doctor_rows(m, lay, capsys)
    assert len([r for r in rows if r.startswith("FAIL  install inventory")]) == 1, rows

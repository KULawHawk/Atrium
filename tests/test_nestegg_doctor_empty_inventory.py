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

import json
from test_nestegg_finish import inst, _mod  # noqa: F401  (fixture)

def test_doctor_must_not_pass_an_inventory_with_no_managed_touchpoints(inst, capsys):
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    assert inv["external_touchpoints"], "finish wrote touchpoints"
    inv["external_touchpoints"] = []            # synthetic: the list lost every shortcut/launcher entry
    lay.inventory.write_text(json.dumps(inv), encoding="utf-8")
    capsys.readouterr()
    m.main(["doctor", "--root", str(lay.root)])
    out = capsys.readouterr().out
    assert "PASS  install inventory" not in out or "0 managed touchpoints" not in out, out

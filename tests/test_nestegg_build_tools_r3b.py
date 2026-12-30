# Tests written by reviewer R3b for PR #219 (survivor lines), file sha256 178e5673... as delivered 12/30.
from pathlib import Path
from test_nestegg_parts import PARTS, _mod, _paddle_spoke


def test_side_env_is_not_built_from_a_disagreeing_spoke_file(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    monkeypatch.setattr(m, "CFG_LOCK", PARTS)
    repo, part = _paddle_spoke(tmp_path)
    f = next(repo.rglob("engine_requirements.txt"))
    f.write_text(f.read_text(encoding="utf-8").replace("pillow==10.4.0", "pillow==1.0"), encoding="utf-8")
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append(cmd) or 1)
    rep = m.Report()
    m.build_runtime_side_env(rep, part, repo, m.runtime_side_env(repo, part) or (next(repo.rglob("*needs.toml")), {
        "python": "3.12", "requirements": "engine_requirements.txt", "worker": "side_env_worker.py",
        "default_dir": str(tmp_path / "side")}), tmp_path / "x.log")
    assert rep.fails == 1 and not calls and "not locked" in capsys.readouterr().out


def test_no_saved_side_list_is_a_problem(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path)
    req = tmp_path / "r.txt"
    req.write_text("a==1\n", encoding="utf-8")
    assert "no saved list" in (m.side_list_problem({"name": "OcrPaddle", "spoke_side_env": {"python": "3.12"}}, req, False) or "")


def test_build_tools_failure_fails_the_part(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "run", lambda *a, **k: 0)
    monkeypatch.setattr(m, "closure", lambda *a: [])
    monkeypatch.setattr(m, "install_with_source", lambda *a: ("tools", "boom"))
    monkeypatch.setattr(m, "model_wheels_before_check", lambda *a: False)
    rep = m.Report()
    ok = m._build_env(rep, {"name": "P", "python": "3.13", "roots": []}, tmp_path, tmp_path, tmp_path / "e",
                      tmp_path / "x.log", ["py"], [], tmp_path, set())
    assert ok is False and rep.fails == 2

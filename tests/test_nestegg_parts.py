"""Guards for tools/nestegg/install_parts.py + parts.json (Jake 11/22: everything used or
referenced is part of the build; nothing missing may pass quietly)."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
PARTS = json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _keep_process_env(monkeypatch):
    """main() now sets pip-cache/temp variables (scratch_env) and PATH (add_prereq_paths) for its own process; no test
    may leak them into the next."""
    for k in ("PIP_CACHE_DIR", "TEMP", "TMP", "TMPDIR", "PATH"):
        was = os.environ.get(k)
        monkeypatch.setenv(k, was or "x")          # recorded: whatever main() does to it, the original comes back
        if was is None:
            monkeypatch.delenv(k)


def _mod():
    spec = importlib.util.spec_from_file_location("install_parts", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_every_part_is_complete() -> None:
    names = [p["name"] for p in PARTS["parts"]]
    assert len(names) == len(set(names))
    for p in PARTS["parts"]:
        assert p["repo"] in {"Conclave", "locutus", "sequoia", "obsidian", "atrium"}, p
        assert p["roots"] and p["python"] in {"3.12", "3.13"}, p
        assert p.get("torch") in (None, *PARTS["torch"].keys()), p
        for m in p.get("models", []):
            assert m["step"] in {"unpinned", "htrlens_models", "spoke_script", "docling_download",
                                 "mineru_download", "spacy_model", "pinned_models", "spoke_pinned_folders"}, m
            if m["step"] == "pinned_models":  # every such reader has its files pinned in models_pinned.json
                man = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))["readers"][p["name"]]
                assert all(meta.get("sha256") for mm in man["models"].values()
                           if mm.get("source") in ("huggingface", "github_release", "datalab_cdn")
                           for meta in mm["files"].values()), p


def test_report_items_are_carried() -> None:
    """The package accounting's section A fixes are in the build list."""
    by = {p["name"]: p for p in PARTS["parts"]}
    assert by["HtrLens"]["python"] == "3.12" and by["HtrLens"]["torch"] == "htrlens"
    assert "torch==2.4.1" in PARTS["torch"]["htrlens"]["pins"]
    for r in ("HtrQwen", "GlmOcr", "GotOcrUnified", "VisionLocal", "FormFieldLens"):
        assert any(x.startswith("torchvision") for x in PARTS["torch"][by[r]["torch"]]["pins"]), r
    assert "accelerate" in by["GlmOcr"]["add"]
    assert by["MinerU"]["side_env"]["python"] == "3.12" and "six==1.17.0" in by["MinerU"]["add"]
    assert "six==1.17.0" in by["MarkerPdf"]["add"]
    assert by["OcrPaddle"]["spoke_side_env"]["python"] == "3.12"
    assert "sequoia" in by["sequoia_bridge"]["add_repos"]
    assert "keyring" in by["launcher"]["add"]
    assert any(m["step"] == "spacy_model" for m in by["obsidian"]["models"])
    assert any(m["step"] == "htrlens_models" for m in by["HtrLens"]["models"])


def test_dry_run_writes_nothing_and_never_passes_an_unlocked_part(tmp_path: Path, capsys) -> None:
    for r in ("Conclave", "locutus", "sequoia", "obsidian", "atrium"):
        (tmp_path / "src" / r).mkdir(parents=True)
    rc = _mod().main(["--src", str(tmp_path / "src"), "--envs", str(tmp_path / "envs"), "--dry-run"])
    assert not (tmp_path / "envs").exists()
    out = capsys.readouterr().out
    assert out.count("TODO ") == len(PARTS["parts"]) + 1 and "TODO  learning folders" in out  # the parts + the learning folders
    fails = [ln for ln in out.splitlines() if ln.startswith("FAIL ")]
    assert fails and all(" not locked " in ln for ln in fails)  # launcher + sequoia_bridge have no list yet
    assert rc == 1 and out.rstrip().endswith(f"NESTEGG-PARTS: FAIL {len(fails)}, HOLD 0, PASS 0")


def test_missing_source_and_unknown_part_fail_loudly(tmp_path: Path, capsys) -> None:
    rc = _mod().main(["--src", str(tmp_path), "--envs", str(tmp_path / "e"), "--only", "atrium,NoSuchPart"])
    out = capsys.readouterr().out
    assert rc == 1 and "source folder missing" in out and "not a part in parts.json" in out
    assert out.rstrip().endswith("NESTEGG-PARTS: FAIL 2, HOLD 0, PASS 0")


def test_holds_never_read_as_pass(capsys) -> None:
    m = _mod()
    rep = m.Report()
    rep.row("HOLD", "x", "waits on Jake")
    assert rep.holds == 1 and rep.fails == 0


def test_missing_program_is_a_return_code_not_a_crash(tmp_path: Path) -> None:
    assert _mod().run(["no-such-program-nestegg"], tmp_path / "l.log") == 127


def test_closure_follows_in_repo_dependencies(tmp_path: Path) -> None:
    for name, deps, opt in (("conclave_a", ["conclave-b"], {"x": ["conclave-c"]}), ("conclave_b", [], {}), ("conclave_c", [], {})):
        d = tmp_path / name
        d.mkdir()
        (d / "pyproject.toml").write_text(
            f'[project]\nname = "{name.replace("_", "-")}"\ndependencies = {json.dumps(deps)}\n'
            f'[project.optional-dependencies]\n' + "".join(f'{k} = {json.dumps(v)}\n' for k, v in opt.items()), encoding="utf-8")
    out = _mod().closure(tmp_path, ["conclave_a[x]"])
    assert out == ["-e", f"{tmp_path / 'conclave_a'}[x]", "-e", str(tmp_path / "conclave_b"), "-e", str(tmp_path / "conclave_c")]
    assert _mod().closure(tmp_path, ["conclave_a"]) == ["-e", str(tmp_path / "conclave_a"), "-e", str(tmp_path / "conclave_b")]


def test_scan_skips_tests_and_sibling_scripts(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("import requests\nimport helper\n", encoding="utf-8")
    (tmp_path / "helper.py").write_text("import os\n", encoding="utf-8")
    (tmp_path / "test_x.py").write_text("import pytest\n", encoding="utf-8")
    (tmp_path / "conftest.py").write_text("import pytest\n", encoding="utf-8")
    pkgs, third = _mod().scan_imports([tmp_path], set())
    assert pkgs == ["pkg"] and third == ["requests"]


def test_no_secret_reads() -> None:
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    for bad in ("keyring.get", "CredRead", "ANTHROPIC_API_KEY", "RUNPOD_API_KEY", "HF_TOKEN", "setx", "winreg"):
        assert bad not in src, bad


def _stub_build_tools(m, monkeypatch) -> None:
    """These cases use their own lock folders; the build tools' lock itself is tested at the end of this file."""
    monkeypatch.setattr(m, "build_tool_lines", lambda python: (["setuptools==1 --hash=sha256:ab"], []))


# ---------------------------------------------------------------- exact-version locks
LOCKS = NESTEGG / "locks"


def _source_rows(text: str) -> list[tuple[str, str]]:
    """Every line must be '<sha256> <path>'. A blank or malformed line is a FAIL, never skipped (it used to raise)."""
    rows = []
    for n, ln in enumerate(text.splitlines(), 1):
        parts = ln.split()
        assert len(parts) == 2 and len(parts[0]) == 64, f"SOURCE_SHA256.txt line {n} is not '<sha256> <path>': {ln!r}"
        rows.append((parts[0], parts[1]))
    return rows


def test_a_blank_or_malformed_source_line_is_a_fail_not_skipped() -> None:
    good = "a" * 64 + " lists/x.txt"
    assert _source_rows(good + "\n") == [("a" * 64, "lists/x.txt")]
    for bad in (good + "\n\n", "\n" + good, good + "\n   \n", good + "\nnot-a-hash lists/y.txt", good + "\n" + "b" * 64):
        try:
            _source_rows(bad)
        except AssertionError:
            continue
        raise AssertionError(f"accepted: {bad!r}")


def test_lock_copy_is_byte_identical_to_its_recorded_source() -> None:
    import hashlib
    rows = _source_rows((LOCKS / "SOURCE_SHA256.txt").read_text(encoding="utf-8"))
    assert rows, "SOURCE_SHA256.txt records nothing, so nothing was compared"
    for h, rel in rows:
        assert hashlib.sha256((LOCKS / rel).read_bytes()).hexdigest() == h, rel
    # a lock list with no recorded line is never compared: every .txt under locks/ must be recorded
    on_disk = {p.relative_to(LOCKS).as_posix() for p in LOCKS.rglob("*.txt") if p.name != "SOURCE_SHA256.txt"}
    assert on_disk <= {rel for _, rel in rows}, sorted(on_disk - {rel for _, rel in rows})


def test_every_list_belongs_to_a_part() -> None:
    names = {f"{p['name']}_py{p['python']}.txt" for p in PARTS["parts"]} | {"votingengine_beta_py3.13.txt", "_test_tools_py3.13.txt"}  # beta list kept by package accounting (equals votingengine since Conclave #2910); test tools for non-readers
    names |= {f"_{p['side_env']['name']}_cli_py{p['side_env']['python']}.txt" for p in PARTS["parts"] if p.get("side_env")}
    names |= {f"{p['name']}_side_py{p['spoke_side_env']['python']}.txt" for p in PARTS["parts"] if p.get("spoke_side_env")}
    names |= {p["test_env"]["list"] for p in PARTS["parts"] if p.get("test_env")}
    names |= {f"_build_tools_py{p['python']}.txt" for p in PARTS["parts"]}  # build tools for the parts' own source (SET-10/14)
    names |= {p["share_test_env"]["list"] for p in PARTS["parts"] if p.get("share_test_env")}
    names |= {f"_test_tools_py{p['python']}.txt" for p in PARTS["parts"]}  # one test-tools list per Python a part uses (3.12: HtrLens)
    for f in (LOCKS / "lists").iterdir():
        assert f.name in names, f.name


def _cfg():
    return {"lock": PARTS["lock"], "torch": {"t": {"pins": ["torch==2.6.0"]}},
            "gate3_constraints": {"file": "g.txt", "names": ["numpy", "timm"]}}


def _sums():
    return {("torch", "2.6.0"): ["aa"], ("click", "8.5.1"): ["bb"], ("colorama", "0.4.6"): ["cc"],
            ("nvidia-cublas-cu12", "12.4.5.8"): ["dd"], ("numpy", "2.4.4"): ["ee"]}


def _part(tmp_path, monkeypatch, body: str, **kw):
    m = _mod()
    (tmp_path / "lists").mkdir(exist_ok=True)
    (tmp_path / "lists" / "P_py3.13.txt").write_text(body, encoding="utf-8")
    for f in ("SHA256SUMS_linux_x86_64.txt", "SHA256SUMS_win_amd64.txt"):  # present: the hash list itself is not the case
        (tmp_path / f).touch()
    monkeypatch.setattr(m, "LOCKS", tmp_path)
    monkeypatch.setattr(m, "PLAT", "linux_x86_64")  # these cases are the PC and the x86 pod, whatever runs the tests
    return m, dict({"name": "P", "python": "3.13"}, **kw)


def test_lock_lines_carry_every_hash_and_linux_keeps_nvidia(tmp_path, monkeypatch) -> None:
    m, p = _part(tmp_path, monkeypatch, "torch==2.6.0\nclick==8.5.1\nnvidia-cublas-cu12==12.4.5.8\n", torch="t")
    lines, probs = m.part_lock(p, _cfg(), tmp_path, False, True, _sums())
    assert probs == [] and lines == ["click==8.5.1 --hash=sha256:bb", "nvidia-cublas-cu12==12.4.5.8 --hash=sha256:dd",
                                     "torch==2.6.0 --hash=sha256:aa"]


def test_windows_drops_linux_only_adds_colorama_and_refuses_cuda_torch(tmp_path, monkeypatch) -> None:
    m, p = _part(tmp_path, monkeypatch, "torch==2.6.0\nclick==8.5.1\nnvidia-cublas-cu12==12.4.5.8\n", torch="t")
    lines, probs = m.part_lock(p, _cfg(), tmp_path, True, False, _sums())
    assert probs == [] and [x.split()[0] for x in lines] == ["click==8.5.1", "colorama==0.4.6", "torch==2.6.0"]
    _, probs = m.part_lock(p, _cfg(), tmp_path, True, True, _sums())
    assert probs == ["CUDA torch for Windows has no measured hash yet (only the CPU build is measured)"]


def test_unlocked_cases_are_named(tmp_path, monkeypatch) -> None:
    m, p = _part(tmp_path, monkeypatch, "torch==2.5.0\nrequests==2.0\nnumpy==2.5.5\n", torch="t", add=["six==1.17.0"], gate3=True)
    (tmp_path / "g.txt").write_text("numpy==2.4.4\ntimm==1.0.27\n", encoding="utf-8")
    _, probs = m.part_lock(p, _cfg(), tmp_path, False, False, _sums())
    assert "parts.json adds six==1.17.0, the known-good list has nothing" in probs
    assert "parts.json pins torch==2.6.0, the known-good list has 2.5.0" in probs
    assert "gate-3 constraint numpy==2.4.4, the known-good list has 2.5.5" in probs
    assert not any("timm" in x for x in probs)  # a constraint for a package the part does not install is not a disagreement
    assert "requests==2.0 has no measured hash for Linux" in probs
    _, probs = m.part_lock(dict(p, name="Q"), _cfg(), tmp_path, False, False, _sums())
    assert probs == ["no known-good list measured yet (locks/lists/Q_py3.13.txt)"]


def test_unlocked_part_fails_and_is_never_installed(tmp_path: Path, capsys, monkeypatch) -> None:
    (tmp_path / "src" / "Conclave").mkdir(parents=True)
    m = _mod()
    (tmp_path / "locks" / "lists").mkdir(parents=True)
    for f in ("SHA256SUMS_win_amd64.txt", "SHA256SUMS_linux_x86_64.txt", "SHA256SUMS_sdist.txt"):
        (tmp_path / "locks" / f).write_text("", encoding="utf-8")
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")  # launcher has no list here
    rc = m.main(["--src", str(tmp_path / "src"), "--envs", str(tmp_path / "envs"), "--only", "launcher"])
    out = capsys.readouterr().out
    assert rc == 1 and "FAIL  launcher not locked" in out and not (tmp_path / "envs").exists()


def test_locked_install_uses_require_hashes_and_no_deps(tmp_path, monkeypatch) -> None:
    m = _mod()
    seen = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: seen.append([str(c) for c in cmd]) or 0)
    assert m.locked_install(Path("py"), [], tmp_path / "l.txt", tmp_path / "x.log") == 0 and seen == []
    m.locked_install(Path("py"), ["a==1 --hash=sha256:ff"], tmp_path / "l.txt", tmp_path / "x.log")
    assert seen[0][:6] == ["py", "-m", "pip", "install", "--require-hashes", "--no-deps"]
    assert (tmp_path / "l.txt").read_text(encoding="utf-8") == "a==1 --hash=sha256:ff\n"


# ---------------------------------------------------------------- reviewer 2: unpinned and broken never PASS
def _models(tmp_path, monkeypatch, model, rc=0):
    m = _mod()
    monkeypatch.setattr(m, "run", lambda *a, **k: rc)
    rep = m.Report()
    part = {"name": "P", "roots": ["spoke"], "models": [model]}
    m.models(rep, part, tmp_path, tmp_path, tmp_path / "envs", Path("py"), tmp_path / "x.log")
    return rep


def test_every_unpinned_model_step_fails(tmp_path, monkeypatch, capsys) -> None:
    for model in ({"step": "unpinned", "what": "w"}, {"step": "docling_download"}, {"step": "mineru_download"},
                  {"step": "spoke_script", "script": "s.py", "unpinned": "revision main"}, {"step": "nonsense"}):
        rep = _models(tmp_path, monkeypatch, model)
        assert rep.fails == 1, model
    assert "PASS" not in capsys.readouterr().out


def test_pinned_spoke_script_passes_only_when_it_works(tmp_path, monkeypatch) -> None:
    assert _models(tmp_path, monkeypatch, {"step": "spoke_script", "script": "s.py"}).fails == 0
    assert _models(tmp_path, monkeypatch, {"step": "spoke_script", "script": "s.py"}, rc=1).fails == 1
    assert _models(tmp_path, monkeypatch, {"step": "spoke_script", "script": "s.py", "expect": "missing.json"}).fails == 1


def _probe(tmp_path, monkeypatch, stdout):
    import subprocess
    m = _mod()
    monkeypatch.setattr(m, "scan_imports", lambda *a: (["pkg"], ["requests", "paddle"]))
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo / "spoke")])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout, ""))
    rep = m.Report()
    m.probe(rep, {"name": "P", "roots": ["spoke"], "probe_ignore": {"paddle": "why"}}, tmp_path, Path("py"), set(), tmp_path / "l")
    return rep


def test_probe_import_failures_are_fail_rows(tmp_path, monkeypatch, capsys) -> None:
    rep = _probe(tmp_path, monkeypatch, '{"requests": "ModuleNotFoundError: No module named requests"}\n')
    out = capsys.readouterr().out
    assert rep.fails == 1 and "FAIL  P import" in out and "requests" in out
    assert _probe(tmp_path, monkeypatch, "Traceback ...\n").fails == 1
    assert _probe(tmp_path, monkeypatch, "{}\n").fails == 0


def test_skipped_folders_and_uncalled_adapters_are_printed(tmp_path, monkeypatch, capsys) -> None:
    import subprocess
    m = _mod()
    seen = {}
    monkeypatch.setattr(m, "scan_imports", lambda d, l, skip=(), mods=(): (seen.setdefault("skip", skip), ([], []))[1])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "{}\n", ""))
    rep = m.Report()
    part = {"name": "P", "roots": ["."], "probe_skip": {"tools/": "runs elsewhere"}, "no_caller": ["conclave_x"]}
    m.probe(rep, part, tmp_path, Path("py"), set(), tmp_path / "l")
    out = capsys.readouterr().out
    assert seen["skip"] == ("tools/",)  # the folder really is skipped
    assert "INFO  P not probed" in out and "tools/: runs elsewhere" in out  # and never silently
    assert "INFO  P conclave_x" in out and "no shipped caller yet" in out and rep.fails == 0


def test_probe_covers_every_in_repo_distribution_the_part_installs(tmp_path, monkeypatch) -> None:
    import subprocess
    m = _mod()
    seen = {}
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo / "root_spoke"), "-e", str(repo / "pulled_in")])
    monkeypatch.setattr(m, "scan_imports", lambda d, l, skip=(), mods=(): (seen.setdefault("dirs", d), ([], []))[1])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "{}\n", ""))
    m.probe(m.Report(), {"name": "P", "roots": ["root_spoke"]}, tmp_path, Path("py"), set(), tmp_path / "l")
    assert seen["dirs"] == [tmp_path / "root_spoke", tmp_path / "pulled_in"]


def test_not_reached_vendored_modules_are_skipped_and_printed(tmp_path, capsys) -> None:
    m = _mod()
    d = tmp_path / "conclave_vendor_obsidian"
    (d / "src" / "obsidian").mkdir(parents=True)
    (d / "src" / "obsidian" / "__init__.py").write_text("")
    (d / "src" / "obsidian" / "kdf.py").write_text("import argon2\n")
    (d / "src" / "obsidian" / "egress.py").write_text("import jsonschema\n")
    _, third = m.scan_imports([d], set(), (), ("obsidian.kdf",))
    assert "argon2" not in third and "jsonschema" in third  # the skipped module's imports are not demanded
    _, third = m.scan_imports([d], set())
    assert "argon2" in third  # and without the entry they are
    assert 'or any(mi.name == k or mi.name.startswith(k + ".") for k in skip)' in m.PROBE  # submodule walk skips it too


def test_src_layout_scans_only_what_is_installed(tmp_path) -> None:
    m = _mod()
    d = tmp_path / "conclave_vendor_locutus"
    (d / "src" / "locutus").mkdir(parents=True)
    (d / "src" / "locutus" / "__init__.py").write_text("import jsonschema\n")
    (d / "tools").mkdir()
    (d / "tools" / "driver.py").write_text("import reportlab\n")  # loose script, not in the installed package
    _, third = m.scan_imports([d], set())
    assert third == ["jsonschema"]


def test_test_env_part_runs_its_tests_in_a_separate_locked_env_then_deletes_it(tmp_path, monkeypatch, capsys) -> None:
    import subprocess
    m = _mod()
    lists = tmp_path / "locks" / "lists"
    lists.mkdir(parents=True)
    (lists / "_te.txt").write_text("click==8.5.1\n")
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    monkeypatch.setattr(m, "load_sums", lambda win: _sums())
    m.CFG_LOCK.update({"lock": PARTS["lock"]})
    _stub_build_tools(m, monkeypatch)
    repo = tmp_path / "repo"
    (repo / "spoke" / "tests").mkdir(parents=True)
    calls = []
    def fake_run(cmd, log, cwd=None, env=None, isolate=False):
        calls.append([str(c) for c in cmd])
        if cmd[1:3] == ["-m", "venv"]:
            m.env_python(Path(cmd[3])).parent.mkdir(parents=True, exist_ok=True)
        return 0
    monkeypatch.setattr(m, "run", fake_run)
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])
    monkeypatch.setattr(m, "closure", lambda r, roots: ["-e", str(r / "spoke")])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    part = {"name": "P", "roots": ["spoke"], "python": "3.13", "test_env": {"list": "_te.txt", "roots": ["spoke"]}}
    (tmp_path / "envs" / "_logs").mkdir(parents=True)
    rep = m.Report()
    m.own_tests(rep, part, repo, Path("main_py"), tmp_path / "envs", tmp_path / "l", "done", "status")
    out = capsys.readouterr().out
    test_env_py = str(m.env_python(tmp_path / "envs" / "P-test"))
    assert any(c[0] == test_env_py and "pytest" in c for c in calls)  # tests ran in the test env
    assert not any(c[0] == "main_py" for c in calls)  # never in the installed part's env
    assert "PASS  P" in out and "its locked test environment" in out
    assert not (tmp_path / "envs" / "P-test").exists()  # deleted after the run


def test_share_tests_run_apart_in_their_own_env_and_every_file_runs_exactly_once(tmp_path, monkeypatch) -> None:
    m = _mod()
    part = {"name": "P", "roots": ["spoke"], "python": "3.13", "test_env": {"list": "x.txt", "roots": []},
            "share_test_env": {"list": "s.txt", "roots": [], "tests": ["tests/test_share.py"]}}
    (tmp_path / "spoke" / "tests").mkdir(parents=True)
    (tmp_path / "spoke" / "tests" / "test_share.py").write_text("")
    (tmp_path / "envs" / "_logs").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(m, "read_list", lambda p: {})
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append((str(cmd[0]), [str(c) for c in cmd])) or 0)
    monkeypatch.setattr(m, "_test_env", lambda *a, tag="test", **k: Path(tag))
    m.own_tests(m.Report(), part, tmp_path, Path("main_py"), tmp_path / "envs", tmp_path / "envs" / "_logs" / "d.txt", "built", "status")
    (main_py, main), (share_py, share) = calls
    assert main_py == "test" and main[-2:] == ["--ignore=tests/test_share.py", "tests"]
    assert share_py == "share-test" and share[-1] == "tests/test_share.py" and "tests" not in share
    (tmp_path / "spoke" / "tests" / "test_share.py").unlink()  # a pinned commit without the file: one run, nothing left out
    calls.clear()
    m.own_tests(m.Report(), part, tmp_path, Path("main_py"), tmp_path / "envs", tmp_path / "envs" / "_logs" / "d.txt", "built", "status")
    assert [c[-1] for _, c in calls] == ["tests"] and not any(a.startswith("--ignore") for _, c in calls for a in c)


@pytest.mark.parametrize("case", ["share install fails", "no share list"])
def test_no_test_env_is_left_when_the_share_env_cannot_be_built(tmp_path, monkeypatch, capsys, case) -> None:
    import subprocess
    m = _mod()
    part = {"name": "P", "roots": ["spoke"], "python": "3.13", "test_env": {"list": "x.txt", "roots": []},
            "share_test_env": {"list": "s.txt", "roots": [], "tests": ["tests/test_share.py"]}}
    (tmp_path / "spoke" / "tests").mkdir(parents=True)
    (tmp_path / "spoke" / "tests" / "test_share.py").write_text("")
    envs = tmp_path / "envs"
    (envs / "_logs").mkdir(parents=True)
    monkeypatch.setattr(m, "read_list", lambda p: None if case == "no share list" and p.name == "s.txt" else {})
    monkeypatch.setattr(m, "lock_reqs", lambda *a, **k: ([], []))
    monkeypatch.setattr(m, "load_sums", lambda win: {})
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])
    monkeypatch.setattr(m, "closure", lambda repo, roots: [])
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: Path(cmd[-1]).mkdir(exist_ok=True) if "venv" in cmd else 0)
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))  # pip check
    monkeypatch.setattr(m, "install_with_source",
                        lambda py, python, lines, lockfile, *a: ("list", "boom") if "share" in lockfile.name else ("", ""))
    rep = m.Report()
    m.own_tests(rep, part, tmp_path, Path("main_py"), envs, envs / "_logs" / "d.txt", "built", "status")
    assert rep.fails + rep.holds == 1 and rep.passes == 0, capsys.readouterr().out
    assert not (envs / "P-test").exists() and not (envs / "P-share-test").exists()


@pytest.mark.parametrize("case", ["bad also_runs entry", "no tests folder", "test tools not installed"])
def test_no_test_env_is_left_when_the_tests_cannot_be_run(tmp_path, monkeypatch, capsys, case) -> None:
    m = _mod()
    part = {"name": "P", "roots": ["spoke"], "python": "3.13", "test_env": {"list": "x.txt", "roots": []}}
    if case != "no tests folder":
        (tmp_path / "spoke" / "tests").mkdir(parents=True)
    if case == "bad also_runs entry":
        part["also_runs"] = {"other": "why"}
    envs = tmp_path / "envs"

    def test_env(*a, **k):
        (envs / "P-test").mkdir(parents=True)
        (envs / "P-test" / m.TEST_ENV_MARK).write_text("{}")
        return Path("py")

    monkeypatch.setattr(m, "_test_env", test_env)
    monkeypatch.setattr(m, "locked_install", lambda *a, **k: 1 if case == "test tools not installed" else 0)
    rep = m.Report()
    m.own_tests(rep, part, tmp_path, Path("main_py"), envs, envs / "_logs" / "d.txt", "built", "status")
    assert rep.fails + rep.holds == 1 and rep.passes == 0, capsys.readouterr().out
    assert not (envs / "P-test").exists()


def test_workbench_run_button_points_at_the_harness_env(tmp_path, monkeypatch, capsys) -> None:
    import subprocess
    m = _mod()
    envs = tmp_path / "envs"
    rep = m.Report()
    part = {"name": "workbench", "harness_from": "harness_adapters"}
    m.harness(rep, part, envs, Path("wb_py"), tmp_path / "log")
    assert rep.fails == 1 and "environment is not built" in capsys.readouterr().out  # never silently blank
    hp = m.env_python(envs / "harness_adapters")
    hp.parent.mkdir(parents=True)
    hp.write_text("")
    seen = []
    for out, rc, fails in (("WORKBENCH-HARNESS: OK /x (written to /s)\n", 0, 0), ("WORKBENCH-HARNESS: FAIL already set\n", 1, 1)):
        monkeypatch.setattr(m.subprocess, "run", lambda a, **k: (seen.append(a), subprocess.CompletedProcess(a, rc, out, ""))[1])
        rep = m.Report()
        m.harness(rep, part, envs, Path("wb_py"), tmp_path / "log")
        assert rep.fails == fails
    assert seen[0][0] == Path("wb_py") and seen[0][-1] == str(hp)  # run by the Workbench's Python, given the harness one
    parts = {p["name"]: p for p in PARTS["parts"]}
    assert parts["workbench"]["harness_from"] == "harness_adapters"


def test_workbench_harness_script_never_overwrites_a_chosen_value() -> None:
    src = (NESTEGG / "workbench_harness.py").read_text(encoding="utf-8")
    assert "if current is None:\n        keep_copy(path)\n        save_user_value" in src  # writes only when blank, after keeping a copy
    assert "harness_python_reader(schema, layers)()" in src  # reads back through the Workbench's own resolver
    assert '"-m", "conclave_harness_adapters.pipeline_run", "--help"' in src


def _wbh_with_fake_workbench(tmp_path: Path, monkeypatch, store: dict, settings: Path):
    import importlib.util
    import types
    mods = {
        "conclave_workbench": types.ModuleType("conclave_workbench"),
        "conclave_workbench.pages": types.ModuleType("p"), "conclave_workbench.pages.settings": types.ModuleType("s"),
        "conclave_workbench.pages.settings.catalog": types.SimpleNamespace(
            HARNESS_PYTHON_KEY="harness.python", HARNESS_READER_ENVS_KEY="harness.reader_envs",
            phase_a_defaults=lambda s, x: {}, workbench_schema=lambda x: None),
        "conclave_workbench.pages.settings.provenance": types.SimpleNamespace(
            Scope=types.SimpleNamespace(DEFAULT=0), ScopeLayer=lambda *a: None),
        "conclave_workbench.pages.settings.user_layer": types.SimpleNamespace(
            default_user_settings_path=lambda: settings, load_user_layer=lambda p: None,
            # like the real one: rewrites the file in place
            save_user_value=lambda p, k, v: (store.__setitem__(k, v), Path(p).write_text(f"{k}={v}"))),
        "conclave_workbench.seal": types.ModuleType("seal"),
        "conclave_workbench.seal.wiring": types.SimpleNamespace(
            harness_python_reader=lambda schema, layers: (lambda: store.get("harness.python") or None),
            harness_reader_envs_reader=lambda schema, layers: (lambda: store.get("harness.reader_envs") or None)),
    }
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)
    spec = importlib.util.spec_from_file_location("wbh_keep", NESTEGG / "workbench_harness.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    return w


def _stub_guarded_run(monkeypatch, w, fn) -> None:
    """workbench_harness runs its probes through progress_guard.run_guarded (RUN-3), not subprocess.run:
    stand in for that one call, keeping the same (argv, **kw) shape the old stub saw, and check the QUIET period."""
    import types

    def run_guarded(argv, quiet_s, **kw):
        assert quiet_s in (300, 600), quiet_s  # the quiet periods the harness probes are written with
        return fn(argv, **kw)

    monkeypatch.setattr(w, "_guard", lambda: types.SimpleNamespace(run_guarded=run_guarded))


def test_workbench_harness_keeps_a_copy_of_the_settings_file_before_every_save(tmp_path: Path, monkeypatch, capsys) -> None:
    """HARD STOP 4: the Workbench's own save rewrites user_settings.json in place, so a copy is kept first (create-only)."""
    import subprocess
    store: dict = {}
    settings = tmp_path / "user_settings.json"
    w = _wbh_with_fake_workbench(tmp_path, monkeypatch, store, settings)
    rec = tmp_path / "reader_envs.json"
    rec.write_text("{}")
    ok = lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, '{"presets": {}}\n', "")
    _stub_guarded_run(monkeypatch, w, ok)
    # no settings file yet: nothing to keep, and the save still happens
    assert w.reader_envs(str(rec), "py") == 0
    assert not list(tmp_path.glob("user_settings.json.kept-*"))
    # a file with the person's earlier values: the first save keeps it as it was, byte for byte
    store.clear()
    settings.write_text('{"theme": "dark"}')
    assert w.reader_envs(str(rec), "py") == 0
    kept = sorted(tmp_path.glob("user_settings.json.kept-*"))
    assert len(kept) == 1 and kept[0].read_text() == '{"theme": "dark"}'
    assert "WORKBENCH-KEPT:" in capsys.readouterr().out
    # a second save makes a second, different kept copy; the first is never overwritten
    store.clear()
    settings.write_text('{"theme": "light"}')
    assert w.reader_envs(str(rec), "py") == 0
    kept2 = sorted(tmp_path.glob("user_settings.json.kept-*"))
    assert len(kept2) == 2 and kept[0].read_text() == '{"theme": "dark"}'
    assert sorted(p.read_text() for p in kept2) == ['{"theme": "dark"}', '{"theme": "light"}']
    # failure path: the put-back-off save also keeps a copy first
    store.clear()
    settings.write_text('{"x": 1}')
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 2, "", "boom\n"))
    assert w.reader_envs(str(rec), "py") == 1
    assert len(list(tmp_path.glob("user_settings.json.kept-*"))) >= 4
    # the harness.python path
    store.clear()
    settings.write_text('{"y": 2}')
    before = len(list(tmp_path.glob("user_settings.json.kept-*")))
    _stub_guarded_run(monkeypatch, w, ok)
    assert w.main(str(tmp_path / "hpy")) == 0
    assert len(list(tmp_path.glob("user_settings.json.kept-*"))) == before + 1


def test_keep_copy_never_overwrites_an_existing_kept_copy(tmp_path: Path, monkeypatch) -> None:
    store: dict = {}
    settings = tmp_path / "s.json"
    w = _wbh_with_fake_workbench(tmp_path, monkeypatch, store, settings)
    assert w.keep_copy(settings) is None  # no file, nothing kept
    settings.write_text("NEW")
    monkeypatch.setattr(w.time, "strftime", lambda *a: "T")  # force every name to collide
    (tmp_path / "s.json.kept-T").write_text("OLD")
    got = Path(w.keep_copy(settings))
    assert got.name == "s.json.kept-T-1" and got.read_text() == "NEW"
    assert (tmp_path / "s.json.kept-T").read_text() == "OLD"  # the earlier kept copy is untouched


def test_reader_envs_fail_after_a_stale_replace_says_it_is_off_not_back_to_the_old_path(tmp_path: Path, monkeypatch, capsys) -> None:
    """R3b N6 on #208: the earlier value was a missing file, so a failed probe leaves the switch empty, and says so."""
    import subprocess
    gone = tmp_path / "gone" / "reader_envs.json"
    store = {"harness.reader_envs": str(gone)}
    w = _wbh_with_fake_workbench(tmp_path, monkeypatch, store, tmp_path / "s.json")
    rec = tmp_path / "reader_envs.json"
    rec.write_text("{}")
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 2, "", "boom\n"))
    assert w.reader_envs(str(rec), "py") == 1
    assert store["harness.reader_envs"] == ""
    assert (f"boom; harness.reader_envs put back off (empty), not to the earlier missing path {gone}; "
            "the earlier settings are in the kept copy") in capsys.readouterr().out


@pytest.mark.parametrize("key,run", [("harness.python", "python"), ("harness.reader_envs", "record")])
def test_workbench_harness_replaces_a_stored_path_only_when_its_file_is_gone(tmp_path: Path, monkeypatch, capsys, key, run) -> None:
    """IN-11 v6l (340): harness.python pointed at a drive that was gone and the Run button stayed broken. A missing
    file is replaced, after a kept copy; a path whose file exists stays untouched."""
    import subprocess
    store: dict = {}
    settings = tmp_path / "user_settings.json"
    w = _wbh_with_fake_workbench(tmp_path, monkeypatch, store, settings)
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, '{"presets": {}}\n', ""))
    target = tmp_path / "new" / "target"
    target.parent.mkdir()
    target.write_text("")
    go = (lambda: w.main(str(target))) if run == "python" else (lambda: w.reader_envs(str(target), "py"))

    theirs = tmp_path / "theirs"  # exists: the person's choice stays, nothing is copied or saved
    theirs.write_text("")
    store[key] = str(theirs)
    settings.write_text("EARLIER")
    assert go() == 1 and store[key] == str(theirs) and settings.read_text() == "EARLIER"
    assert not list(tmp_path.glob("*.kept-*")) and "REPLACED" not in capsys.readouterr().out

    gone = str(tmp_path / "gone-drive" / "python.exe")
    store[key] = gone
    assert go() == 0 and store[key] == str(target)
    kept = list(tmp_path.glob("user_settings.json.kept-*"))
    assert len(kept) == 1 and kept[0].read_text() == "EARLIER"  # copied before the write
    out = [ln for ln in capsys.readouterr().out.splitlines() if "REPLACED" in ln]
    assert len(out) == 1 and gone in out[0] and str(target) in out[0]


def test_a_replaced_setting_is_shown_as_a_warn_row(capsys) -> None:
    m = _mod()
    rep = m.Report()
    m.replaced_rows(rep, "workbench Run button", "WORKBENCH-KEPT: x\nWORKBENCH-HARNESS: REPLACED harness.python: a -> b\nok\n")
    out = capsys.readouterr().out
    assert rep.fails == 0 and "harness.python: a -> b; earlier settings kept at x" in out  # R3b N3: undo is one step
    m.replaced_rows(rep, "reader switch", "WORKBENCH-KEPT: k2\nWORKBENCH-READER-ENVS: REPLACED harness.reader_envs: c -> d\n")
    out = capsys.readouterr().out
    assert "WARN" in out and "harness.reader_envs: c -> d; earlier settings kept at k2" in out  # R3b N2


@pytest.mark.parametrize("key,run", [("harness.python", "python"), ("harness.reader_envs", "record")])
def test_workbench_harness_never_replaces_a_relative_stored_value(tmp_path: Path, monkeypatch, capsys, key, run) -> None:
    """R3b N2 on #208: only an ABSOLUTE path with nothing there counts as gone; a bare or relative value stays."""
    import subprocess
    store: dict = {}
    settings = tmp_path / "user_settings.json"
    w = _wbh_with_fake_workbench(tmp_path, monkeypatch, store, settings)
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, '{"presets": {}}\n', ""))
    target = tmp_path / "new" / "target"
    target.parent.mkdir()
    target.write_text("")
    store[key] = "relative-nowhere/python.exe"
    settings.write_text("EARLIER")
    go = w.main(str(target)) if run == "python" else w.reader_envs(str(target), "py")
    assert go == 1 and store[key] == "relative-nowhere/python.exe" and settings.read_text() == "EARLIER"
    assert not list(tmp_path.glob("*.kept-*")) and "REPLACED" not in capsys.readouterr().out


def test_workbench_harness_does_not_replace_when_the_new_python_is_missing_too(tmp_path: Path, monkeypatch, capsys) -> None:
    """R3b N2 on #208: a gone stored harness.python is replaced only by a python that exists."""
    import subprocess
    store: dict = {}
    settings = tmp_path / "user_settings.json"
    w = _wbh_with_fake_workbench(tmp_path, monkeypatch, store, settings)
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, '{"presets": {}}\n', ""))
    gone = str(tmp_path / "gone-drive" / "python.exe")
    store["harness.python"] = gone
    settings.write_text("EARLIER")
    assert w.main(str(tmp_path / "also-missing" / "python.exe")) == 1
    assert store["harness.python"] == gone and settings.read_text() == "EARLIER" and not list(tmp_path.glob("*.kept-*"))
    assert "REPLACED" not in capsys.readouterr().out


def test_engine_file_is_read_and_must_equal_the_saved_list(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    f = tmp_path / "engine_requirements.txt"
    f.write_text("# header\nmineru[core]==3.2.2 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\nsix==1.17.0 --hash=sha256:cc\n")
    assert m.read_engine_file(f) == {"mineru": "3.2.2", "six": "1.17.0"}
    assert m.read_engine_file(tmp_path / "missing.txt") is None
    lists = tmp_path / "locks" / "lists"
    lists.mkdir(parents=True)
    (lists / "_mineru_cli_py3.12.txt").write_text("mineru==3.2.2\nsix==1.16.0\n")  # disagrees on six
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    (tmp_path / "src" / "Conclave" / "s").mkdir(parents=True)
    (tmp_path / "src" / "Conclave" / "s" / "engine_requirements.txt").write_text(f.read_text())
    part = {"name": "MinerU", "repo": "Conclave", "side_env": {"name": "mineru", "python": "3.12", "packages": [],
            "check": ["mineru", "--help"], "engine_file": "s/engine_requirements.txt"}}
    rep = m.Report()
    m.side_envs(rep, part, tmp_path / "src", tmp_path / "envs", tmp_path / "l", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and "disagree" in out  # never built from either when the two differ


def test_engine_file_linux_markers_must_be_dropped_on_windows(tmp_path, monkeypatch, capsys) -> None:
    # the MarkerPdf file (PA-2) marks four packages `; sys_platform == "linux"` (no Windows wheel)
    m = _mod()
    body = ('six==1.17.0 \\\n    --hash=sha256:aa\n'
            'triton==3.9.0 ; sys_platform == "linux" \\\n    --hash=sha256:bb\n'
            'odd-pkg==1.0 ; sys_platform == "linux" \\\n    --hash=sha256:cc\n')
    f = tmp_path / "e.txt"
    f.write_text(body)
    assert m.read_engine_file(f) == {"six": "1.17.0", "triton": "3.9.0", "odd-pkg": "1.0"}
    assert m.engine_linux_only(f) == {"triton", "odd-pkg"}
    lists = tmp_path / "locks" / "lists"
    lists.mkdir(parents=True)
    (lists / "_marker_cli_py3.13.txt").write_text("six==1.17.0\ntriton==3.9.0\nodd-pkg==1.0\n")
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    m.CFG_LOCK.update({"lock": {"linux_only": "^(nvidia-.*|triton)$"}})
    (tmp_path / "src" / "Conclave" / "s").mkdir(parents=True)
    (tmp_path / "src" / "Conclave" / "s" / "engine_requirements.txt").write_text(body)
    part = {"name": "MarkerPdf", "repo": "Conclave", "side_env": {"name": "marker", "python": "3.13", "packages": [],
            "check": ["marker_single", "--help"], "engine_file": "s/engine_requirements.txt"}}
    rep = m.Report()
    m.side_envs(rep, part, tmp_path / "src", tmp_path / "envs", tmp_path / "l", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and "odd-pkg" in out and "Linux-only" in out
    # the other direction: the rule drops a package on Windows that the spoke's file installs there
    m.CFG_LOCK.update({"lock": {"linux_only": "^(nvidia-.*|triton|odd-pkg|six)$"}})
    rep = m.Report()
    m.side_envs(rep, part, tmp_path / "src", tmp_path / "envs", tmp_path / "l", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and "drops ['six']" in out


def test_engine_file_markers_are_honoured_per_platform(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    body = ('six==1.17.0 \\\n    --hash=sha256:aa\n'
            'triton==3.9.0 ; sys_platform == "linux" \\\n    --hash=sha256:bb\n'
            'colorama==0.4.6 ; sys_platform == "win32" \\\n    --hash=sha256:cc\n')
    f = tmp_path / "e.txt"
    f.write_text(body)
    assert m.engine_markers(f) == {"triton": "linux", "colorama": "win32"}
    f.write_text(body + 'odd==1 ; python_version < "3.10" \\\n    --hash=sha256:dd\n')
    assert m.engine_markers(f)["odd"].startswith("?")
    lists = tmp_path / "locks" / "lists"
    lists.mkdir(parents=True)
    (lists / "_marker_cli_py3.13.txt").write_text("six==1.17.0\ntriton==3.9.0\ncolorama==0.4.6\n")
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    m.CFG_LOCK.update({"lock": {"linux_only": "^(nvidia-.*|cuda-.*|triton)$"}})
    (tmp_path / "src" / "Conclave" / "s").mkdir(parents=True)
    (tmp_path / "src" / "Conclave" / "s" / "engine_requirements.txt").write_text(body)
    part = {"name": "MarkerPdf", "repo": "Conclave", "side_env": {"name": "marker", "python": "3.13", "packages": [],
            "check": ["marker_single", "--help"], "engine_file": "s/engine_requirements.txt"}}
    seen = {}
    monkeypatch.setattr(m, "lock_reqs", lambda pins, *a: (seen.setdefault(m.WIN, dict(pins)), ([], ["stop"]))[1])
    monkeypatch.setattr(m, "load_sums", lambda win: {})
    for win in (True, False):
        monkeypatch.setattr(m, "WIN", win)
        m.side_envs(m.Report(), part, tmp_path / "src", tmp_path / "envs", tmp_path / "l", Path("py"))
    assert seen[True] == {"six": "1.17.0", "colorama": "0.4.6"}  # Windows: linux lines out
    assert seen[False] == {"six": "1.17.0", "triton": "3.9.0"}  # Linux: win32 lines out
    (tmp_path / "src" / "Conclave" / "s" / "engine_requirements.txt").write_text(f.read_text())
    (lists / "_marker_cli_py3.13.txt").write_text("six==1.17.0\ntriton==3.9.0\ncolorama==0.4.6\nodd==1\n")
    rep = m.Report()
    m.side_envs(rep, part, tmp_path / "src", tmp_path / "envs", tmp_path / "l", Path("py"))
    assert rep.fails == 1 and "does not understand" in capsys.readouterr().out


def test_locutus_rulings_plugin_is_in_every_part_that_loads_it() -> None:
    # entry-point plugin: ReviewConsole wraps every Console with it, the Bridge refuses repeats without it
    parts = {p["name"]: p for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]}
    for n in ("harness_adapters", "apexbridge", "sequoia_bridge", "launcher", "workbench", "reviewconsole"):
        assert "conclave_integration_locutus_rulings" in parts[n]["roots"], n


def test_pip_check_problem_fails_the_part(tmp_path, monkeypatch, capsys) -> None:
    import subprocess
    m = _mod()
    src = tmp_path / "src"
    (src / "atrium").mkdir(parents=True)
    _stub_build_tools(m, monkeypatch)
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])
    monkeypatch.setattr(m, "run", lambda *a, **k: 0)
    monkeypatch.setattr(m, "closure", lambda repo, roots: ["-e", str(repo)])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "x 1.0 requires y, which is not installed.\n", ""))
    rep = m.Report()
    part = {"name": "atrium", "repo": "atrium", "roots": ["."], "python": "3.13"}
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert rep.fails == 1 and "FAIL  atrium pip check" in out and "requires y" in out
    assert "PASS  atrium " not in out


def test_cuda_build_from_a_pod_freeze(tmp_path, monkeypatch) -> None:
    m, p = _part(tmp_path, monkeypatch, "torch==2.6.0+cu124\n", torch="t")
    lines, probs = m.part_lock(p, _cfg(), tmp_path, True, False, _sums())  # Windows, no NVIDIA card: PyPI CPU build
    assert probs == [] and lines == ["torch==2.6.0 --hash=sha256:aa"]
    _, probs = m.part_lock(p, _cfg(), tmp_path, False, True, _sums())  # Linux: the +cu124 file itself must be hashed
    assert probs == ["torch==2.6.0+cu124 has no measured hash for Linux"]
    sums = {**_sums(), ("torch", "2.6.0+cu124"): ["cc"]}
    lines, probs = m.part_lock(p, _cfg(), tmp_path, False, True, sums)  # Linux, hashed: PyTorch's index, hash-checked
    assert probs == [] and lines == ["--extra-index-url https://download.pytorch.org/whl/cu124", "torch==2.6.0+cu124 --hash=sha256:cc"]


def test_linux_cuda_hashes_come_from_the_saved_cu124_list() -> None:
    m = _mod()  # real locks/ folder, not a test copy
    linux, win = m.load_sums(False, "linux_x86_64"), m.load_sums(True)
    for dv in (("torch", "2.6.0+cu124"), ("torchvision", "0.21.0+cu124"), ("torch", "2.4.1+cu124"), ("torchvision", "0.19.1+cu124")):
        assert dv in linux and dv not in win, dv  # the GPU files are Linux-only; Windows never gets them
    assert linux[("torch", "2.6.0+cu124")][0].startswith("0f3bc53c988c")


def test_engine_without_list_or_with_wrong_pin_fails(tmp_path, monkeypatch, capsys) -> None:
    m, _ = _part(tmp_path, monkeypatch, "")
    for f in ("SHA256SUMS_win_amd64.txt", "SHA256SUMS_linux_x86_64.txt", "SHA256SUMS_sdist.txt"):
        (tmp_path / f).write_text("", encoding="utf-8")
    m.CFG_LOCK.update(_cfg())
    se = {"name": "eng", "python": "3.13", "packages": ["tool==2.0"], "check": ["tool", "--help"]}
    rep = m.Report()
    m.side_envs(rep, {"name": "P", "side_env": se}, tmp_path, tmp_path / "envs", tmp_path / "l", Path("py"))
    (tmp_path / "lists" / "_eng_cli_py3.13.txt").write_text("tool==1.0\n", encoding="utf-8")
    m.side_envs(rep, {"name": "P", "side_env": se}, tmp_path, tmp_path / "envs", tmp_path / "l", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 3 and "no known-good list" in out and "the engine needs tool==2.0, the known-good list has 1.0" in out
    assert not (tmp_path / "envs").exists()


def _built(tmp_path, monkeypatch, part, status, tools=None, test_rc=0, plat="linux_x86_64"):
    import subprocess
    m = _mod()
    monkeypatch.setattr(m, "PLAT", plat)
    src = tmp_path / "src"
    (src / "Conclave" / "conclave_x" / "tests").mkdir(parents=True)
    locks = tmp_path / "locks"
    (locks / "lists").mkdir(parents=True)
    (locks / "LIST_STATUS.txt").write_text(f"{part['name']}_py3.13.txt: {status}\n", encoding="utf-8")
    (locks / "lists" / f"{part['name']}_py3.13.txt").write_text("", encoding="utf-8")
    for f in ("SHA256SUMS_win_amd64.txt", "SHA256SUMS_linux_x86_64.txt", "SHA256SUMS_linux_aarch64.txt", "SHA256SUMS_sdist.txt"):
        (locks / f).write_text("ab  pytest-9.0-py3-none-any.whl\n" if tools else "", encoding="utf-8")
    if tools:
        (locks / "lists" / "_test_tools_py3.13.txt").write_text("pytest==9.0\n", encoding="utf-8")
    monkeypatch.setattr(m, "LOCKS", locks)
    m.CFG_LOCK.update(PARTS)
    _stub_build_tools(m, monkeypatch)
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])
    monkeypatch.setattr(m, "run", lambda cmd, *a, **k: test_rc if "pytest" in map(str, cmd) and "-v" in map(str, cmd) else 0)
    monkeypatch.setattr(m, "closure", lambda repo, roots: [])
    monkeypatch.setattr(m, "probe", lambda *a, **k: None)
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    rows: list[tuple[str, str]] = []
    rep = m.Report()
    said = rep.row
    monkeypatch.setattr(rep, "row", lambda st, what, detail: rows.append((st, what)) or said(st, what, detail))
    m.build_part(rep, dict({"repo": "Conclave", "python": "3.13"}, **part), PARTS, src, tmp_path / "envs", False, False, set(), None)
    # every built part carries one PASS "build tools" row of its own; the counts below are the part's verdict
    assert [st for st, what in rows if what == f"{part['name']} build tools"] == ["PASS"]
    rep.passes -= 1
    return rep


def test_reader_on_an_unmatched_list_is_held_never_passed(tmp_path, monkeypatch) -> None:
    rep = _built(tmp_path, monkeypatch, {"name": "R", "roots": ["conclave_lens_x"]}, "RESOLVED TODAY, NOT MEASURED")
    assert (rep.holds, rep.passes, rep.fails) == (1, 0, 0)


def test_reader_on_a_matched_list_passes(tmp_path, monkeypatch) -> None:
    rep = _built(tmp_path, monkeypatch, {"name": "R", "roots": ["conclave_lens_x"]}, "MATCHED to pod freeze f.txt")
    assert (rep.holds, rep.passes, rep.fails) == (0, 1, 0)


def test_non_reader_needs_its_own_tests_under_the_locked_set(tmp_path, monkeypatch) -> None:
    part = {"name": "N", "roots": ["conclave_x"]}
    assert _built(tmp_path / "a", monkeypatch, part, "RESOLVED TODAY").holds == 1  # no locked test tools
    assert _built(tmp_path / "b", monkeypatch, part, "RESOLVED TODAY", tools=True).passes == 1
    assert _built(tmp_path / "c", monkeypatch, part, "RESOLVED TODAY", tools=True, test_rc=1).fails == 1


# ---- reader record (envs/reader_envs.json): what LensRunner's launcher needs to start each reader in its own Python
def _fake_env(envs: Path, name: str, *, lens: bool = True, contracts: bool = True) -> None:
    import subprocess
    import sysconfig
    env = envs / name
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    rel = Path(sysconfig.get_path("purelib")).relative_to(sysconfig.get_path("data"))
    site = env / rel
    if lens:
        d = site / "conclave_lens_fake-0.1.0.dist-info"
        d.mkdir(parents=True)
        (d / "METADATA").write_text("Metadata-Version: 2.1\nName: conclave-lens-fake\nVersion: 0.1.0\n", encoding="utf-8")
        (d / "entry_points.txt").write_text("[conclave.lenses]\nfake_lens = conclave_lens_fake:FakeLens\n", encoding="utf-8")
    if contracts:
        d = site / "conclave_contracts-1.2.3.dist-info"
        d.mkdir(parents=True)
        (d / "METADATA").write_text("Metadata-Version: 2.1\nName: conclave-contracts\nVersion: 1.2.3\n", encoding="utf-8")


def _reader_part(name: str) -> dict:
    return {"name": name, "roots": [f"conclave_lens_{name.lower()}"], "python": f"{sys.version_info[0]}.{sys.version_info[1]}"}


def test_reader_record_measures_the_readers_own_python(tmp_path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    _fake_env(tmp_path, "Fake")
    rep = m.Report()
    e = m.reader_entry(rep, _reader_part("Fake"), tmp_path, "PASS")
    assert rep.fails == 0 and e["status"] == "PASS"
    assert e["lens_ids"] == ["fake_lens"] and e["contracts_version"] == "1.2.3" and e["size_bytes"] > 0
    assert e["host_selftest"].startswith("NOT_RUN")  # never claimed until the reader host has answered


def test_reader_record_fails_loudly(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    _fake_env(tmp_path, "NoLens", lens=False)
    _fake_env(tmp_path, "NoContracts", contracts=False)
    rep = m.Report()
    assert m.reader_entry(rep, _reader_part("NoLens"), tmp_path, "PASS")["status"] == "FAIL"
    assert m.reader_entry(rep, _reader_part("NoContracts"), tmp_path, "PASS")["status"] == "FAIL"
    assert m.reader_entry(rep, _reader_part("Missing"), tmp_path, "PASS")["status"] == "FAIL"
    wrong = dict(_reader_part("NoLens"), python="2.7")
    assert m.reader_entry(rep, wrong, tmp_path, "PASS")["status"] == "FAIL"
    out = capsys.readouterr().out
    for s in ("no reader is registered", "conclave-contracts is not installed", "its Python is missing", "the build declares 2.7"):
        assert s in out
    assert rep.fails >= 4


def test_reader_record_file_replaces_rebuilt_parts_only(tmp_path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    m.write_reader_envs(tmp_path, [{"part": "A", "status": "PASS"}, {"part": "B", "status": "PASS"}])
    out = m.write_reader_envs(tmp_path, [{"part": "B", "status": "FAIL"}])  # a failed rebuild never keeps its last good entry
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["schema"] == 1 and doc["provisional"] is False and {e["part"]: e["status"] for e in doc["readers"]} == {"A": "PASS", "B": "FAIL"}
    assert not out.with_suffix(".tmp").exists()


def _fake_run_env(envs: Path, host_body: str | None) -> None:
    import sysconfig
    _fake_env(envs, "harness_adapters", lens=False)
    rel = Path(sysconfig.get_path("purelib")).relative_to(sysconfig.get_path("data"))
    pkg = envs / "harness_adapters" / rel / "conclave_lensrunner"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    if host_body is not None:
        (pkg / "reader_host.py").write_text(host_body, encoding="utf-8")


_HOST = """import json, sys
ids = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--lens-id"]
ok = {ok}
print(json.dumps({{"reader_host_selftest": 1, "protocol": 1, "lens_ids": ids if ok else [], "ok": ok,
                  "import_failures": {{}} if ok else {{i: "ImportError: boom" for i in ids}}}}))
sys.exit(0 if ok else 1)
"""


def test_reader_host_selftest_pass_fail_and_not_run(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    for case, body in (("pass", _HOST.format(ok=True)), ("fail", _HOST.format(ok=False)), ("nohost", None)):
        envs = tmp_path / case
        _fake_env(envs, "Fake")
        _fake_run_env(envs, body)
        rep = m.Report()
        e = m.reader_entry(rep, _reader_part("Fake"), envs, "PASS")
        m.host_selftest(rep, [e], envs)
        out = capsys.readouterr().out
        if case == "pass":
            assert e["status"] == "PASS" and e["host_selftest"]["ok"] is True and rep.fails == 0
        elif case == "fail":
            assert e["status"] == "FAIL" and "ImportError: boom" in out and rep.fails == 1
        else:
            assert e["status"] == "PASS" and e["host_selftest"].startswith("NOT_RUN") and "0.1.0a2" in out


def test_reader_host_selftest_finds_the_mineru_program_on_path(tmp_path, monkeypatch) -> None:
    """IN-18 stand-in: the MinerU pre-run check runs ``mineru`` by name; the self-test must see what a launcher sees.
    A program already on PATH wins over one of the same name in the MinerU environment (nothing is shadowed)."""
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    envs = tmp_path / "envs"
    _fake_env(envs, "Fake")
    mine, theirs = m.env_bin(envs / "_mineru_cli", "shared-tool"), m.env_bin(tmp_path / "earlier", "shared-tool")
    for exe in (m.env_bin(envs / "_mineru_cli", "mineru"), mine, theirs):
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("", encoding="utf-8")
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(theirs.parent), os.environ["PATH"]]))
    ok = f"bool(shutil.which('mineru')) and shutil.which('shared-tool').startswith({str(theirs.parent)!r})"
    _fake_run_env(envs, "import shutil\n" + _HOST.format(ok=ok))
    rep = m.Report()
    e = m.reader_entry(rep, _reader_part("Fake"), envs, "PASS")
    m.host_selftest(rep, [e], envs)
    assert e["status"] == "PASS" and e["host_selftest"]["ok"] is True and rep.fails == 0


def test_reader_host_selftest_finds_the_marker_program_on_path(tmp_path, monkeypatch) -> None:
    """IN-11 v6l row 44: the MarkerPdf pre-run check finds ``marker_single`` with shutil.which; the self-test must see
    what a launcher sees, and a program already on PATH still wins over one in the Marker environment."""
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    envs = tmp_path / "envs"
    _fake_env(envs, "Fake")
    mine, theirs = m.env_bin(envs / "_marker_cli", "shared-tool"), m.env_bin(tmp_path / "earlier", "shared-tool")
    for exe in (m.env_bin(envs / "_marker_cli", "marker_single"), mine, theirs):
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("", encoding="utf-8")
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(theirs.parent), os.environ["PATH"]]))
    ok = f"bool(shutil.which('marker_single')) and shutil.which('shared-tool').startswith({str(theirs.parent)!r})"
    _fake_run_env(envs, "import shutil\n" + _HOST.format(ok=ok))
    rep = m.Report()
    e = m.reader_entry(rep, _reader_part("Fake"), envs, "PASS")
    m.host_selftest(rep, [e], envs)
    assert e["status"] == "PASS" and e["host_selftest"]["ok"] is True and rep.fails == 0


def test_one_command_install_runs_both_phases_in_order_and_never_assumes_yes() -> None:
    """Jake 11/22: one command for all the parts. Static check (no PowerShell on CI's Linux runner)."""
    cmd = (NESTEGG / "Install AdAstra.cmd").read_text(encoding="utf-8")
    ps = (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="utf-8")
    assert "Install-AdAstra.ps1" in cmd
    assert ps.index("Install-Prereqs.ps1") < ps.index("install_parts.py")
    assert "AssumeYes" not in ps.split("param(", 1)[1]  # winget agreements and security boxes stay the person's
    assert "NESTEGG-PREREQS: PASS" in ps and "phase 2 not started" in ps
    for line in ("NESTEGG-INSTALL: PASS", "NESTEGG-INSTALL: HOLD", "NESTEGG-INSTALL: FAIL"):
        assert line in ps
    for verb in ("Remove-Item", "Set-ItemProperty", "setx", "keyring"):
        assert verb not in ps


def test_learning_folders_create_only_and_never_touch_existing(tmp_path, capsys) -> None:
    m = _mod()
    cfg = {"learning": PARTS_LEARNING}
    rep = m.Report()
    m.learning_folders(rep, cfg, tmp_path, False)
    for aim in PARTS_LEARNING["aims"]:
        for sub in PARTS_LEARNING["subdirs"]:
            assert (tmp_path / "learning" / aim / sub).is_dir()
        assert (tmp_path / "learning" / aim / "manifest.jsonl").read_text(encoding="utf-8") == ""
    kept = tmp_path / "learning" / "sequoia"
    (kept / "manifest.jsonl").write_text('{"sha256": "x"}\n', encoding="utf-8")
    (kept / "README.md").write_text("mine", encoding="utf-8")
    (kept / "approved" / "item.json").write_text("{}", encoding="utf-8")
    m.learning_folders(rep, cfg, tmp_path, False)  # repair / upgrade
    assert (kept / "manifest.jsonl").read_text(encoding="utf-8") == '{"sha256": "x"}\n'
    assert (kept / "README.md").read_text(encoding="utf-8") == "mine" and (kept / "approved" / "item.json").exists()
    assert rep.fails == 0 and "0 new item(s)" in capsys.readouterr().out
    m.learning_folders(rep, {}, tmp_path, False)
    assert rep.fails == 1  # undeclared folder list fails loudly (SET-9)


PARTS_LEARNING = json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["learning"]


def test_every_env_gets_a_root_marker_before_any_verdict() -> None:
    """Installed programs (e.g. Obsidian's learning-folder button) find the install root from <env>/adastra.json."""
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    body = src[src.index("def build_part("):src.index("def side_envs(")]
    assert body.index('"adastra.json"') < body.index('rep.row("PASS", name')
    assert '"install_root"' in body and 'INSTALL_ROOT["root"] = a.root or a.envs.parent' in src


def test_locked_files_come_from_the_saved_copy_first(tmp_path: Path, monkeypatch) -> None:
    """Decision 30 A: a wheel in the home copy is used (named for pip) and pip runs with --no-index when all are found."""
    import hashlib
    m = _mod()
    sc = m._saved_copies()
    whl = tmp_path / "demo-1.0-py3-none-any.whl"
    whl.write_bytes(b"wheel bytes")
    h = hashlib.sha256(b"wheel bytes").hexdigest()
    sc.split(whl, tmp_path / "root" / "saved", 2_000_000_000)
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    monkeypatch.setattr(m, "saved_file_names", lambda: {h: whl.name})
    monkeypatch.setattr(m, "target_tags", lambda py: ["cp313-cp313-win_amd64", "py3-none-any"])
    envs = tmp_path / "root" / "envs"
    (envs / "_logs").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    rc = m.locked_install(Path("py"), [f"demo==1.0 --hash=sha256:{h}"], envs / "_logs" / "x.lock.txt", envs / "_logs" / "x.txt")
    assert rc == 0 and (envs / "_wheelhouse" / whl.name).read_bytes() == b"wheel bytes"
    assert "--no-index" in calls[0] and str(envs / "_wheelhouse") in calls[0]


def test_no_saved_copy_means_plain_hash_checked_install(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    m.INSTALL_ROOT["root"] = tmp_path  # no saved\INDEX.json, release repo not chosen
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    (tmp_path / "envs" / "_logs").mkdir(parents=True)
    m.locked_install(Path("py"), ["demo==1.0 --hash=sha256:" + "0" * 64], tmp_path / "envs" / "_logs" / "l.txt", tmp_path / "envs" / "_logs" / "o.txt")
    assert "--no-index" not in calls[0] and "--find-links" not in calls[0]


def test_reader_models_placed_from_saved_copy_when_every_file_is_pinned(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    sc = m._saved_copies()
    f = tmp_path / "w.safetensors"
    f.write_bytes(b"weights")
    e = sc.split(f, tmp_path / "root" / "saved", 2_000_000_000)
    man = {"readers": {"TableSurgeon": {"models": {
        "ok": {"source": "huggingface", "repo_id": "o/ok", "revision": "a" * 40, "files": {"w.safetensors": {"bytes": 7, "sha256": e["sha256"]}}},
        "unpinned_file": {"source": "huggingface", "repo_id": "o/no", "revision": "b" * 40, "files": {"config.json": {"bytes": 2, "sha256": None}}}}}}}
    (tmp_path / "nest").mkdir()
    (tmp_path / "nest" / "models_pinned.json").write_text(json.dumps(man))
    monkeypatch.setattr(m, "HERE", tmp_path / "nest")
    monkeypatch.setattr(m, "_saved_copies", lambda: sc)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    rows = []
    rep = type("R", (), {"row": lambda self, s, w, d: rows.append((s, w, d))})()
    m.saved_models(rep, {"name": "TableSurgeon"}, tmp_path / "root" / "envs")
    assert (tmp_path / "hub" / "models--o--ok" / "snapshots" / ("a" * 40) / "w.safetensors").read_bytes() == b"weights"
    assert rows == [("INFO", "TableSurgeon saved models", "1 of 2 Hugging Face models placed from a saved copy: o/ok")]


def test_learning_folder_adders_carry_atrium_learning() -> None:
    """Learning-folders thread (Atrium #64 merged e53727a): workbench and obsidian add to learning folders (SET-9)."""
    by = {p["name"]: p for p in PARTS["parts"]}
    for n in ("workbench", "obsidian"):
        assert "atrium" in by[n].get("add_repos", []) and "atrium_learning" in by[n].get("must_import", [])


def _corrupt_home_copy(tmp_path: Path, sc, data: bytes) -> tuple[Path, str]:
    """Save `data` in the home copy, then change the stored bytes (same name): the saved copy no longer matches."""
    import hashlib
    f = tmp_path / "src.bin"
    f.write_bytes(data)
    h = hashlib.sha256(data).hexdigest()
    sc.split(f, tmp_path / "root" / "saved", 2_000_000_000)
    (tmp_path / "root" / "saved" / h).write_bytes(b"tampered " + data)
    return f, h


def test_changed_saved_package_copy_is_a_warn_row_on_screen(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #67 (no silent failure): a saved wheel whose bytes changed is a WARN row naming it, not only a
    log line; the install still goes on from the original index under --require-hashes."""
    m = _mod()
    sc = m._saved_copies()
    _, h = _corrupt_home_copy(tmp_path, sc, b"wheel bytes")
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    monkeypatch.setattr(m, "saved_file_names", lambda: {h: "demo-1.0-py3-none-any.whl"})
    monkeypatch.setattr(m, "target_tags", lambda py: ["cp313-cp313-win_amd64", "py3-none-any"])
    envs = tmp_path / "root" / "envs"
    (envs / "_logs").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    m.locked_install(Path("py"), [f"demo==1.0 --hash=sha256:{h}"], envs / "_logs" / "x.lock.txt", envs / "_logs" / "x.txt")
    out = capsys.readouterr().out
    assert any(ln.startswith("WARN") and "saved copy changed" in ln and "demo-1.0-py3-none-any.whl" in ln
               and "home copy" in ln for ln in out.splitlines()), out
    assert "--no-index" not in calls[0] and not (envs / "_wheelhouse" / "demo-1.0-py3-none-any.whl").exists()


def test_changed_saved_model_copy_is_a_warn_row(tmp_path: Path, monkeypatch) -> None:
    """Reviewer 3 on #67: the model path used to throw the refusal away and show only 'INFO 0 of 1 placed'."""
    m = _mod()
    sc = m._saved_copies()
    _, h = _corrupt_home_copy(tmp_path, sc, b"weights")
    man = {"readers": {"TableSurgeon": {"models": {"ok": {"source": "huggingface", "repo_id": "o/ok", "revision": "a" * 40,
                                                          "files": {"w.safetensors": {"bytes": 7, "sha256": h}}}}}}}
    (tmp_path / "nest").mkdir()
    (tmp_path / "nest" / "models_pinned.json").write_text(json.dumps(man))
    monkeypatch.setattr(m, "HERE", tmp_path / "nest")
    monkeypatch.setattr(m, "_saved_copies", lambda: sc)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    rows = []
    rep = type("R", (), {"row": lambda self, s, w, d: rows.append((s, w, d))})()
    m.saved_models(rep, {"name": "TableSurgeon"}, tmp_path / "root" / "envs")
    warns = [r for r in rows if r[0] == "WARN"]
    assert len(warns) == 1 and warns[0][1] == "TableSurgeon saved copy changed"
    assert "o/ok/w.safetensors" in warns[0][2] and "home copy" in warns[0][2] and "not the pinned" in warns[0][2]
    assert rows[-1][0] == "INFO" and "0 of 1" in rows[-1][2]


def test_trocr_saved_copy_refusal_is_not_thrown_away() -> None:
    src = (Path(__file__).resolve().parent.parent / "tools" / "nestegg" / "htrlens_models.py").read_text(encoding="utf-8")
    assert "say=lambda m: None" not in src and '"TrOCR saved copy changed"' in src


def test_reader_with_its_own_model_folder_gets_files_there(tmp_path: Path, monkeypatch) -> None:
    """im2latex loads from CONCLAVE_IM2LATEX_MODEL_DIR (else ~/.conclave/...), not the Hugging Face cache."""
    m = _mod()
    sc = m._saved_copies()
    f = tmp_path / "model.safetensors"
    f.write_bytes(b"im2latex weights")
    e = sc.split(f, tmp_path / "root" / "saved", 2_000_000_000)
    man = {"readers": {"FormulaLens": {"models": {"im2latex": {
        "source": "huggingface", "repo_id": "o/im2latex", "revision": "c" * 40,
        "local_dir": {"env": "TEST_IM2LATEX_DIR", "default": "~/never-used"},
        "files": {"model.safetensors": {"bytes": 16, "sha256": e["sha256"]}}}}}}}
    (tmp_path / "nest").mkdir()
    (tmp_path / "nest" / "models_pinned.json").write_text(json.dumps(man))
    monkeypatch.setattr(m, "HERE", tmp_path / "nest")
    monkeypatch.setattr(m, "_saved_copies", lambda: sc)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("TEST_IM2LATEX_DIR", str(tmp_path / "im2latex"))
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    rows = []
    rep = type("R", (), {"row": lambda self, s, w, d: rows.append((s, w, d))})()
    m.saved_models(rep, {"name": "FormulaLens"}, tmp_path / "root" / "envs")
    assert (tmp_path / "im2latex" / "model.safetensors").read_bytes() == b"im2latex weights"
    assert not (tmp_path / "hub").exists()
    assert rows == [("INFO", "FormulaLens saved models", "1 of 1 Hugging Face models placed from a saved copy: o/im2latex")]


def test_im2latex_pin_matches_the_package_lane_totals() -> None:
    man = json.loads((Path(__file__).resolve().parent.parent / "tools" / "nestegg" / "models_pinned.json").read_text(encoding="utf-8"))
    im = man["readers"]["FormulaLens"]["models"]["im2latex"]
    assert im["repo_id"] == "DGurgurov/im2latex" and im["revision"] == "6f28142d4d8358b6166c36d733e98ddea5862426"
    assert len(im["files"]) == 9 and sum(f["bytes"] for f in im["files"].values()) == 967_016_497
    assert all(len(f["sha256"]) == 64 for f in im["files"].values())


def _spoke_side_file() -> str:
    """As the spoke writes it: the saved list's versions plus colorama, which only Windows installs."""
    listed = (NESTEGG / "locks" / "lists" / "OcrPaddle_side_py3.12.txt").read_text(encoding="utf-8")
    return listed + 'colorama==0.4.6 ; sys_platform == "win32"\n'


def _paddle_spoke(tmp_path: Path) -> tuple[Path, dict]:
    repo = tmp_path / "Conclave"
    pkg = repo / "conclave_lens_ocrpaddle" / "src" / "conclave_lens_ocrpaddle"
    pkg.mkdir(parents=True)
    # the spoke's file names the same versions as the saved list (the installer refuses one that does not)
    (pkg / "engine_requirements.txt").write_text(_spoke_side_file(), encoding="utf-8")
    (pkg / "side_env_worker.py").write_text("")
    (pkg / "conclave_runtime_needs.toml").write_text(
        '[side_env]\npython = "3.12"\nneeded_when = "python_version >= \'3.13\'"\nrequirements = "engine_requirements.txt"\n'
        f'default_dir = "{(tmp_path / "home" / "ocrpaddle-side").as_posix()}"\nenv = "X"\nworker = "side_env_worker.py"\n'
        'gpu_swap = { remove = "paddlepaddle", add = "paddlepaddle-gpu==2.6.2" }\n')
    return repo, {"name": "OcrPaddle", "repo": "Conclave", "roots": ["conclave_lens_ocrpaddle"], "spoke_side_env": {"python": "3.12"}}


def test_paddle_side_env_built_from_the_spokes_hashed_list(tmp_path: Path, monkeypatch, capsys) -> None:
    """Conclave #2941: the installer builds the side env from engine_requirements.txt with --require-hashes at the
    spoke's default folder, runs the warmup, and names an old .paddle-env truthfully (it is looked at first) without touching it."""
    m = _mod()
    repo, part = _paddle_spoke(tmp_path)
    (repo / "conclave_lens_ocrpaddle" / ".paddle-env").mkdir()
    calls = []

    def fake_run(cmd, log, **k):
        calls.append([str(c) for c in cmd])
        if "venv" in calls[-1]:
            (Path(calls[-1][-1])).mkdir(parents=True, exist_ok=True)
        return 0
    monkeypatch.setattr(m, "run", fake_run)
    monkeypatch.setattr(m, "base_python", lambda v: ["python3.12"])
    rep = m.Report()
    m.side_envs(rep, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    out = capsys.readouterr().out
    target = tmp_path / "home" / "ocrpaddle-side"
    assert any("--require-hashes" in c and "--no-deps" in c and c[-1].endswith("engine_requirements.txt") for c in calls)
    assert any("--op" in c and "warmup" in c for c in calls) and (target / "adastra.json").is_file()
    assert "PASS  OcrPaddle side env" in out and "not locked" not in out
    assert (repo / "conclave_lens_ocrpaddle" / ".paddle-env").is_dir()  # named, not removed
    # the lens's real lookup order (Conclave side_env.discover): the variable, then <spoke>/.paddle-env, then the
    # installed folder, so the old folder wins and a mismatch stops the reader; never "uses <installed> instead"
    assert "WARN  OcrPaddle side env old folder" in out and "instead" not in out
    assert "CONCLAVE_OCRPADDLE_SIDE_ENV_PYTHON variable, then this folder, then" in out and "used first" in out
    assert "GPU swap to paddlepaddle-gpu==2.6.2 is not done" in out
    assert not list(target.parent.glob("ocrpaddle-side.*"))  # nothing left beside it on a first build


def _fake_side_run(fail_warmup: bool = False):
    calls = []

    def fake_run(cmd, log, **k):
        c = [str(x) for x in cmd]
        calls.append(c)
        if "venv" in c:
            Path(c[-1]).mkdir(parents=True, exist_ok=True)
        return 1 if (fail_warmup and "warmup" in c) else 0
    return calls, fake_run


def test_paddle_side_env_rebuild_keeps_the_working_one_and_switches_only_on_pass(tmp_path: Path, monkeypatch, capsys) -> None:
    """SET-11 / SEC-8: the new build goes beside the old one; on PASS the old one is kept under a dated name."""
    m = _mod()
    repo, part = _paddle_spoke(tmp_path)
    target = tmp_path / "home" / "ocrpaddle-side"
    target.mkdir(parents=True)
    (target / "adastra.json").write_text("{}")
    (target / "old.txt").write_text("working copy")
    calls, fake = _fake_side_run()
    monkeypatch.setattr(m, "run", fake)
    monkeypatch.setattr(m, "base_python", lambda v: ["python3.12"])
    rep = m.Report()
    m.side_envs(rep, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    out = capsys.readouterr().out
    kept = list(target.parent.glob("ocrpaddle-side.kept-*"))
    assert rep.fails == 0 and len(kept) == 1 and (kept[0] / "old.txt").read_text() == "working copy"
    assert not (target / "old.txt").exists() and (target / "adastra.json").is_file()
    assert any(".new-" in c[-1] for c in calls if "venv" in c)  # built beside, not in place
    assert sum("warmup" in c for c in calls) == 2  # before and after the switch
    assert "warmup passed before and after the switch" in out and "previous side environment is kept" in out


def test_paddle_side_env_failed_warmup_leaves_the_old_one_in_use(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    repo, part = _paddle_spoke(tmp_path)
    target = tmp_path / "home" / "ocrpaddle-side"
    target.mkdir(parents=True)
    (target / "adastra.json").write_text("{}")
    (target / "old.txt").write_text("working copy")
    calls, fake = _fake_side_run(fail_warmup=True)
    monkeypatch.setattr(m, "run", fake)
    monkeypatch.setattr(m, "base_python", lambda v: ["python3.12"])
    rep = m.Report()
    m.side_envs(rep, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and (target / "old.txt").read_text() == "working copy"
    assert "not switched in" in out and f"the one already at {target} stays in use" in out
    assert not list(target.parent.glob("ocrpaddle-side.kept-*"))


def test_paddle_side_env_never_reuses_or_removes_a_folder_it_did_not_build(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    repo, part = _paddle_spoke(tmp_path)
    foreign = tmp_path / "home" / "ocrpaddle-side"
    foreign.mkdir(parents=True)
    (foreign / "keep.txt").write_text("someone else's")
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append(cmd) or 0)
    monkeypatch.setattr(m, "base_python", lambda v: ["python3.12"])
    rep = m.Report()
    m.side_envs(rep, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    assert rep.fails == 1 and "was not built by this installer" in capsys.readouterr().out
    assert (foreign / "keep.txt").is_file() and not calls


def test_paddle_side_env_without_the_spokes_table_still_fails_as_not_locked(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    rep = m.Report()
    part = {"name": "OcrPaddle", "repo": "Conclave", "roots": ["conclave_lens_ocrpaddle"], "spoke_side_env": {"python": "3.12"}}
    m.side_envs(rep, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    assert rep.fails == 1 and "side env not locked" in capsys.readouterr().out


def _swap_setup(tmp_path: Path, monkeypatch, ok: bool, verified: bool = True, marker: str = ""):
    m = _mod()
    src = tmp_path / "src"
    (src / "atrium").mkdir(parents=True)
    env = tmp_path / "envs" / "atrium"
    env.mkdir(parents=True)
    (env / "old.txt").write_text("working copy")
    if verified:
        (env / m.VERIFIED).write_text("{}")
    if marker == "building":  # a build a crash interrupted
        (env / m.BUILDING).write_text("{}")
    elif marker == "legacy":  # built before the verified check existed: it has the root marker only
        (env / "adastra.json").write_text("{}")
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])

    def fake_build(rep, part, src_, envs, env_, log, base, lines, repo, local, stamp=""):
        env_.mkdir(parents=True, exist_ok=True)
        (env_ / "new.txt").write_text("new build")
        return ok
    monkeypatch.setattr(m, "_build_env", fake_build)
    part = {"name": "atrium", "repo": "atrium", "roots": ["."], "python": "3.13"}
    return m, part, src, env


def test_main_env_rebuild_keeps_the_working_copy_when_the_new_one_passes(tmp_path: Path, monkeypatch, capsys) -> None:
    """SET-11: the previous environment is kept under a dated name, never deleted."""
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=True)
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    kept = list(env.parent.glob("atrium.kept-*"))
    assert len(kept) == 1 and (kept[0] / "old.txt").read_text() == "working copy" and (env / "new.txt").is_file()
    assert "previous environment is kept at" in capsys.readouterr().out
    rep2 = m.Report()  # a later run names the kept copy again (reviewer 3 on #70)
    m.build_part(rep2, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert f"{kept[0]} (previous working copy, kept" in out


def test_main_env_failed_rebuild_puts_the_working_copy_back(tmp_path: Path, monkeypatch, capsys) -> None:
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False)
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    failed = list(env.parent.glob("atrium.failed-*"))
    assert (env / "old.txt").read_text() == "working copy" and not (env / "new.txt").exists()
    assert len(failed) == 1 and (failed[0] / "new.txt").is_file() and not list(env.parent.glob("atrium.kept-*"))
    assert "last verified working copy" in capsys.readouterr().out


def test_crash_then_failed_rerun_restores_the_true_working_copy(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #72: a crash leaves a half-built env at the real path with no VERIFIED marker. A re-run whose
    build fails must not call that half env 'the previous environment'; it restores the newest VERIFIED .kept- copy."""
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False, verified=False, marker="building")  # half build
    (env / "old.txt").write_text("half build")
    good = env.with_name("atrium.kept-20261123-070000")
    good.mkdir()
    (good / "old.txt").write_text("true working copy")
    (good / m.VERIFIED).write_text("{}")
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert (env / "old.txt").read_text() == "true working copy"
    unfinished = list(env.parent.glob("atrium.unfinished-*"))
    assert len(unfinished) == 1 and (unfinished[0] / "old.txt").read_text() == "half build"
    assert "last verified working copy (atrium.kept-20261123-070000) is back in use" in out
    assert "previous environment is back in use" not in out


def test_failed_rerun_with_no_verified_copy_says_so_plainly(tmp_path: Path, monkeypatch, capsys) -> None:
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False, verified=False)
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert rep.fails == 1 and "there is no verified working copy to put back" in out and not env.exists()
    assert "back in use" not in out and list(env.parent.glob("atrium.unfinished-*"))


def test_env_from_before_the_check_is_kept_but_not_called_verified(tmp_path: Path, monkeypatch, capsys) -> None:
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=True, verified=False, marker="legacy")
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert "kept, not verified, at" in out and "last known working copy" not in out
    assert (env / m.VERIFIED).is_file() and not list(env.parent.glob("atrium.kept-*"))
    assert len(list(env.parent.glob("atrium.legacy-*"))) == 1


def test_env_from_before_the_check_is_put_back_not_verified_when_the_rebuild_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #72, round 2: on the first run after this lands every env on Jake's PC is from before the check.
    A failed rebuild must put it back (SET-11), saying it is not verified, not leave the part uninstalled."""
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False, verified=False, marker="legacy")
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert (env / "old.txt").read_text() == "working copy" and not (env / "new.txt").exists()
    assert "put back, not verified" in out and "no verified working copy" not in out and rep.fails == 0
    assert not (env / m.VERIFIED).exists() and len(list(env.parent.glob("atrium.failed-*"))) == 1


def test_verified_kept_copy_outranks_a_legacy_env_on_failure(tmp_path: Path, monkeypatch, capsys) -> None:
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False, verified=False, marker="legacy")
    good = env.with_name("atrium.kept-20261123-070000")
    good.mkdir()
    (good / "old.txt").write_text("verified copy")
    (good / m.VERIFIED).write_text("{}")
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    assert (env / "old.txt").read_text() == "verified copy" and list(env.parent.glob("atrium.legacy-*"))
    assert "last verified working copy (atrium.kept-20261123-070000)" in capsys.readouterr().out


def test_crash_in_an_earlier_rebuild_does_not_strand_the_legacy_copy(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #72: run 1 set the pre-check env aside as .legacy- and crashed mid-build; run 2 fails too. The
    newest .legacy- from the earlier run is put back ("not verified"); the half build goes to .unfinished-."""
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False, verified=False, marker="building")
    (env / "old.txt").write_text("half build")
    older = env.with_name("atrium.legacy-20261123-060000")
    older.mkdir()
    (older / "old.txt").write_text("stale legacy")
    leg = env.with_name("atrium.legacy-20261123-070000")
    leg.mkdir()
    (leg / "old.txt").write_text("legacy working copy")
    (leg / "adastra.json").write_text("{}")
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert (env / "old.txt").read_text() == "legacy working copy" and rep.fails == 0
    assert "(atrium.legacy-20261123-070000) is put back, not verified" in out and "no verified working copy" not in out
    unf = list(env.parent.glob("atrium.unfinished-*"))
    assert len(unf) == 1 and (unf[0] / "old.txt").read_text() == "half build" and older.is_dir()


def test_crash_interrupted_env_is_never_put_back_when_the_rebuild_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    """A building marker with no verified marker is a build a crash cut off, even if adastra.json got written."""
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=False, verified=False, marker="building")
    (env / "adastra.json").write_text("{}")
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert rep.fails == 1 and "there is no verified working copy to put back" in out and not env.exists()
    assert "put back, not verified" not in out and len(list(env.parent.glob("atrium.unfinished-*"))) == 1


def test_verified_marker_write_failure_is_a_fail_row_not_a_crash(tmp_path: Path, monkeypatch, capsys) -> None:
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=True)
    real = Path.write_text
    monkeypatch.setattr(Path, "write_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError(28, "disk full"))
                        if self.name == m.VERIFIED else real(self, *a, **k))
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    out = capsys.readouterr().out
    assert "verified marker" in out and "cannot be counted as a working copy" in out
    assert (env / "old.txt").read_text() == "working copy"  # the verified previous copy is put back


def test_building_marker_is_written_before_the_venv_is_created(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    env = tmp_path / "envs" / "atrium"
    seen = []
    monkeypatch.setattr(m, "run", lambda cmd, log: seen.append((env / m.BUILDING).is_file()) or 1)
    rep = m.Report()
    ok = m._build_env(rep, {"name": "atrium", "roots": ["."]}, tmp_path, tmp_path / "envs", env, tmp_path / "l.txt",
                      ["py"], [], tmp_path, set(), "20261123-080000")
    assert not ok and seen == [True] and not (env / m.VERIFIED).exists()


def test_main_env_held_open_is_a_fail_row_not_a_crash(tmp_path: Path, monkeypatch, capsys) -> None:
    """Windows refuses to rename a folder a running program holds; that is a FAIL row and nothing changes."""
    m, part, src, env = _swap_setup(tmp_path, monkeypatch, ok=True)
    real = Path.rename
    monkeypatch.setattr(Path, "rename", lambda self, t: (_ for _ in ()).throw(PermissionError(32, "in use")) if self == env else real(self, t))
    rep = m.Report()
    m.build_part(rep, part, PARTS, src, tmp_path / "envs", False, False, set(), {})
    assert rep.fails == 1 and "could not set the existing environment aside" in capsys.readouterr().out
    assert (env / "old.txt").is_file() and not (env / "new.txt").exists()


def test_paddle_side_env_held_open_is_a_fail_row_and_the_old_one_stays(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    repo, part = _paddle_spoke(tmp_path)
    target = tmp_path / "home" / "ocrpaddle-side"
    target.mkdir(parents=True)
    (target / "adastra.json").write_text("{}")
    (target / "old.txt").write_text("working copy")
    calls, fake = _fake_side_run()
    monkeypatch.setattr(m, "run", fake)
    monkeypatch.setattr(m, "base_python", lambda v: ["python3.12"])
    real = Path.rename
    monkeypatch.setattr(Path, "rename", lambda self, t: (_ for _ in ()).throw(PermissionError(32, "in use")) if self == target else real(self, t))
    rep = m.Report()
    m.side_envs(rep, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 1 and "could not switch the new build in" in out and (target / "old.txt").is_file()
    rep2 = m.Report()  # the unfinished build beside it is named on the next run
    monkeypatch.setattr(Path, "rename", real)
    m.side_envs(rep2, part, tmp_path, tmp_path / "envs", tmp_path / "log.txt", Path("py"))
    assert "(unfinished build, left in place" in capsys.readouterr().out


def test_spacy_model_wheel_comes_from_the_saved_copy_first(tmp_path: Path, monkeypatch) -> None:
    """HR 14: en_core_web_sm installs from the saved copy (no internet), by its pinned sha256; else the URL."""
    import hashlib
    m = _mod()
    sc = m._saved_copies()
    body = b"spacy model wheel"
    whl = tmp_path / "en_core_web_sm-3.8.0-py3-none-any.whl"
    whl.write_bytes(body)
    spec = {"wheel": "https://example.invalid/x/" + whl.name, "wheel_sha256": hashlib.sha256(body).hexdigest(),
            "wheel_bytes": len(body), "name": "en_core_web_sm-3.8.0"}
    envs = tmp_path / "root" / "envs"
    envs.mkdir(parents=True)
    log = envs / "spacy.txt"
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    assert m.saved_model_wheel(spec, envs, log) is None  # no saved copy yet: the caller uses the URL
    sc.split(whl, tmp_path / "root" / "saved", 2_000_000_000)
    got = m.saved_model_wheel(spec, envs, log)
    assert got == envs / "_wheelhouse" / whl.name and got.read_bytes() == body
    other = dict(spec, wheel_sha256=hashlib.sha256(b"something else").hexdigest())
    assert m.saved_model_wheel(other, envs / "other", log) is None  # only the pinned sha256 is ever taken
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    step = src[src.index('elif step == "spacy_model":'):src.index('unknown model step')]
    assert step.index("saved_model_wheel(") < step.index('"--no-index", local') < step.index("#sha256=")


def test_saved_copy_build_fails_loudly_when_a_model_list_is_missing(tmp_path: Path) -> None:
    """No silent failure: a missing parts.json (or model list) must stop the build, not quietly drop its files."""
    import importlib.util
    import shutil

    import pytest
    for f in ("build_saved_release.py", "saved_copies.py", "saved_copies.json", "models_pinned.json", "htrlens_models.json"):
        shutil.copy(NESTEGG / f, tmp_path / f)
    spec = importlib.util.spec_from_file_location("bsr_missing", tmp_path / "build_saved_release.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    with pytest.raises(SystemExit, match="parts.json not found"):
        b.model_items()
    (tmp_path / "htrlens_models.json").unlink()
    with pytest.raises(SystemExit, match="htrlens_models.json not found"):
        b.model_items()


def test_only_a_scratch_test_folder_this_installer_made_is_removed(tmp_path: Path, monkeypatch, capsys) -> None:
    """Decision 50 A: envs\\<Part>-test is removed only when it carries the installer's own marker."""
    m = _mod()
    rep = m.Report()
    envs = tmp_path / "envs"
    (envs / "_logs").mkdir(parents=True)
    theirs = envs / "Demo-test"
    theirs.mkdir()
    (theirs / "keep.txt").write_text("made by Jake")
    monkeypatch.setattr(m, "read_list", lambda p: {"demo": "1.0"})
    monkeypatch.setattr(m, "lock_reqs", lambda *a, **k: (["demo==1.0 --hash=sha256:" + "0" * 64], []))
    monkeypatch.setattr(m, "load_sums", lambda win: {})
    part = {"name": "Demo", "python": "3.13", "test_env": {"list": "x.txt", "roots": []}}
    assert m._test_env(rep, part, tmp_path, envs, envs / "_logs" / "d.txt", "built", "status") is None
    assert (theirs / "keep.txt").read_text() == "made by Jake"
    assert rep.holds == 1 and "not made by this installer; left untouched" in capsys.readouterr().out
    (theirs / m.TEST_ENV_MARK).write_text("{}")  # an earlier run's own scratch folder: removed, then rebuilt
    monkeypatch.setattr(m, "base_python", lambda v: None)
    m._test_env(rep, part, tmp_path, envs, envs / "_logs" / "d.txt", "built", "status")
    assert not theirs.exists()
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    assert src.count("rmtree(envs / f\"{name}-test\"") == 1 and "TEST_ENV_MARK).is_file():" in src


def test_own_tests_cleanup_removes_only_a_marked_scratch_folder(tmp_path: Path, monkeypatch, capsys) -> None:
    """Decision 50 A guard after the test run: an unmarked <Part>-test folder survives; the marked one goes."""
    m = _mod()
    envs = tmp_path / "envs"
    (envs / "_logs").mkdir(parents=True)
    (tmp_path / "spoke" / "tests").mkdir(parents=True)
    part = {"name": "Demo", "python": "3.13", "roots": ["spoke"], "test_env": {"list": "x.txt", "roots": []}}
    monkeypatch.setattr(m, "read_list", lambda p: {})
    monkeypatch.setattr(m, "run", lambda *a, **k: 0)
    folder = envs / "Demo-test"
    for marked in (False, True):
        folder.mkdir(exist_ok=True)
        (folder / "keep.txt").write_text("x")
        if marked:
            (folder / m.TEST_ENV_MARK).write_text("{}")
        monkeypatch.setattr(m, "_test_env", lambda *a, **k: Path("py"))  # the test env step itself is covered elsewhere
        m.own_tests(m.Report(), part, tmp_path, Path("py"), envs, envs / "_logs" / "d.txt", "built", "status")
        assert folder.exists() is (not marked)


def test_saved_copy_error_for_spacy_wheel_is_a_fail_row_then_the_pinned_url(tmp_path: Path, monkeypatch, capsys) -> None:
    """An exception reading the saved copies is never silent (FAIL row); the install then uses the #sha256= pinned URL."""
    m = _mod()
    envs = tmp_path / "envs"
    envs.mkdir()
    spec = {"step": "spacy_model", "wheel": "https://example.invalid/x/en_core_web_sm-3.8.0-py3-none-any.whl",
            "wheel_sha256": "1" * 64, "name": "en_core_web_sm-3.8.0"}

    def boom(*a, **k):
        raise OSError("disk unreadable")

    calls = []
    monkeypatch.setattr(m, "saved_models", lambda *a, **k: None)
    monkeypatch.setattr(m, "saved_model_wheel", boom)
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    rep = m.Report()
    m.models(rep, {"name": "obsidian", "roots": ["."], "models": [spec]}, tmp_path, tmp_path, envs, Path("py"), envs / "l.txt")
    out = capsys.readouterr().out
    assert "FAIL  en_core_web_sm-3.8.0 saved copy" in out and "OSError: disk unreadable" in out
    assert rep.fails >= 1
    assert calls[0][-1] == spec["wheel"] + "#sha256=" + spec["wheel_sha256"] and "--no-index" not in calls[0]


def _reader_record(envs: Path, status: str = "PASS") -> Path:
    rec = envs / "reader_envs.json"
    rec.write_text(json.dumps({"schema": 1, "provisional": False, "readers": [{"part": "PdfText", "status": status}]}))
    return rec


def _wb_envs(tmp_path: Path, m) -> tuple[Path, list[dict]]:
    envs = tmp_path / "envs"
    for n in ("workbench", "harness_adapters"):
        py = m.env_python(envs / n)
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("")
    return envs, [{"name": "workbench", "harness_from": "harness_adapters"}]


def test_reader_envs_turned_on_per_reader_gate_and_every_reader_named(tmp_path: Path, monkeypatch, capsys) -> None:
    """Go-live (coordinator ruling 11/23): on when >= 1 reader is PASS and this run's Run button passed; other
    FAIL rows in the run do not block it; every reader is listed usable / not usable; otherwise LEFT OFF, loudly."""
    import subprocess
    m = _mod()
    envs, parts = _wb_envs(tmp_path, m)
    rec = envs / "reader_envs.json"
    rec.write_text(json.dumps({"schema": 1, "provisional": False, "readers": [
        {"part": "PdfText", "status": "PASS"}, {"part": "MinerU", "status": "FAIL"}]}))
    calls = []

    def fake(cmd, **k):
        calls.append([str(c) for c in cmd])
        return subprocess.CompletedProcess(cmd, 0, f"WORKBENCH-READER-ENVS: OK {rec} (written to x)\n", "")

    monkeypatch.setattr(m.subprocess, "run", fake)
    m.RUN_BUTTON.clear()
    m.turn_on_reader_envs(m.Report(), rec, envs, parts, False)
    out = capsys.readouterr().out
    assert calls == [] and "LEFT OFF (the workbench Run button was not checked in this run)" in out
    m.RUN_BUTTON["workbench"] = False
    m.turn_on_reader_envs(m.Report(), rec, envs, parts, False)
    assert calls == [] and "LEFT OFF (the workbench Run button row failed)" in capsys.readouterr().out
    m.RUN_BUTTON["workbench"] = True
    _reader_record(envs, "HOLD")
    m.turn_on_reader_envs(m.Report(), rec, envs, parts, False)
    assert calls == [] and "LEFT OFF (no reader environment passed)" in capsys.readouterr().out
    rec.write_text(json.dumps({"schema": 1, "provisional": False, "readers": [
        {"part": "PdfText", "status": "PASS"}, {"part": "MinerU", "status": "FAIL"}]}))
    good = m.Report()
    good.fails = 9  # unpinned model steps elsewhere in the run do not block a reader that is PASS
    m.turn_on_reader_envs(good, rec, envs, parts, False)
    out = capsys.readouterr().out
    assert calls and calls[0][-3:] == ["--reader-envs", str(rec), str(m.env_python(envs / "harness_adapters"))]
    assert "readers usable" in out and "1: PdfText" in out and "readers NOT usable" in out and "MinerU (FAIL)" in out
    assert good.passes == 1 and "harness.reader_envs on: 1 readers usable (1 not usable, listed above)" in out
    m.RUN_BUTTON.clear()


def test_reader_envs_script_failure_is_a_fail_row(tmp_path: Path, monkeypatch, capsys) -> None:
    import subprocess
    m = _mod()
    envs, parts = _wb_envs(tmp_path, m)
    rec = _reader_record(envs)
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(
        cmd, 1, "WORKBENCH-READER-ENVS: FAIL harness.reader_envs is already set to C:/other.json\n", ""))
    rep = m.Report()
    m.RUN_BUTTON["workbench"] = True
    m.turn_on_reader_envs(rep, rec, envs, parts, False)
    m.RUN_BUTTON.clear()
    assert rep.fails == 1 and "already set to C:/other.json" in capsys.readouterr().out


def test_workbench_reader_envs_writes_only_blank_and_puts_back_off_when_the_probe_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    """The Workbench side of the go-live switch, against stand-ins for the Workbench settings API."""
    import importlib.util
    import subprocess
    import types
    store: dict = {}
    mods = {
        "conclave_workbench": types.ModuleType("conclave_workbench"),
        "conclave_workbench.pages": types.ModuleType("p"), "conclave_workbench.pages.settings": types.ModuleType("s"),
        "conclave_workbench.pages.settings.catalog": types.SimpleNamespace(
            HARNESS_READER_ENVS_KEY="harness.reader_envs", phase_a_defaults=lambda s, x: {}, workbench_schema=lambda x: None),
        "conclave_workbench.pages.settings.provenance": types.SimpleNamespace(
            Scope=types.SimpleNamespace(DEFAULT=0), ScopeLayer=lambda *a: None),
        "conclave_workbench.pages.settings.user_layer": types.SimpleNamespace(
            default_user_settings_path=lambda: tmp_path / "user.json", load_user_layer=lambda p: None,
            save_user_value=lambda p, k, v: store.__setitem__(k, v)),
        "conclave_workbench.seal": types.ModuleType("seal"),
        "conclave_workbench.seal.wiring": types.SimpleNamespace(
            harness_reader_envs_reader=lambda schema, layers: (lambda: store.get("harness.reader_envs") or None)),
    }
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)
    spec = importlib.util.spec_from_file_location("wbh", NESTEGG / "workbench_harness.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    rec = tmp_path / "reader_envs.json"
    rec.write_text("{}")
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, '{"presets": {}}\n', ""))
    assert w.reader_envs(str(rec), "py") == 0 and store["harness.reader_envs"] == str(rec)
    store["harness.reader_envs"] = "C:/chosen.json"  # a value the person chose is never overwritten
    assert w.reader_envs(str(rec), "py") == 1 and store["harness.reader_envs"] == "C:/chosen.json"
    store.clear()
    _stub_guarded_run(monkeypatch, w, lambda cmd, **k: subprocess.CompletedProcess(cmd, 2, "", "boom\n"))
    assert w.reader_envs(str(rec), "py") == 1 and store["harness.reader_envs"] == ""  # put back off
    store["harness.reader_envs"] = str(rec)  # an earlier install left it on, and now the probe fails
    assert w.reader_envs(str(rec), "py") == 1 and store["harness.reader_envs"] == str(rec)
    assert "STILL ON" in capsys.readouterr().out  # never left on quietly


def test_reader_envs_left_off_when_the_harness_environment_is_not_built(tmp_path: Path, monkeypatch, capsys) -> None:
    """The fourth leg of the gate: with a PASS reader and a passed Run button, a missing harness env still leaves it off."""
    m = _mod()
    envs, parts = _wb_envs(tmp_path, m)
    m.env_python(envs / "harness_adapters").unlink()
    rec = _reader_record(envs)
    calls = []
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    rep = m.Report()
    m.RUN_BUTTON["workbench"] = True
    m.turn_on_reader_envs(rep, rec, envs, parts, False)
    m.RUN_BUTTON.clear()
    out = capsys.readouterr().out
    assert calls == [] and rep.passes == 0 and "LEFT OFF (the harness_adapters environment is not built)" in out


def _pinned_setup(tmp_path: Path, monkeypatch, models: dict) -> tuple:
    """A fake models_pinned.json next to the real saved_copies.py, with a home copy and the original site."""
    import shutil
    m = _mod()
    here = tmp_path / "nestegg"
    here.mkdir(parents=True)
    shutil.copy(NESTEGG / "saved_copies.py", here / "saved_copies.py")
    (here / "saved_copies.json").write_text(json.dumps({"max_part_bytes": 2_000_000_000, "locations": [
        {"name": "home copy", "kind": "folder", "path": "{install_root}/saved"},
        {"name": "original site", "kind": "origin"}]}), encoding="utf-8")
    (here / "models_pinned.json").write_text(json.dumps({"readers": {"Rdr": {"models": models}}}), encoding="utf-8")
    monkeypatch.setattr(m, "HERE", here)
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    envs = tmp_path / "root" / "envs"
    envs.mkdir(parents=True)
    spoke = tmp_path / "spoke"
    (spoke / "scripts").mkdir(parents=True)
    shutil.copy(NESTEGG / m.MINERU_TEMPLATE, here / m.MINERU_TEMPLATE)  # the kit ships it beside install_parts.py
    return m, envs, spoke, envs / "rdr.txt"


def _file_pin(tmp_path: Path, name: str, body: bytes) -> dict:
    import hashlib
    src = tmp_path / "origin" / name
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(body)
    return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "url": src.as_uri()}


def test_pinned_models_writes_the_readers_lock_and_runs_its_own_check(tmp_path: Path, monkeypatch, capsys) -> None:
    """HR 13/14: a lock-file reader (HtrQwen, GlmOcr) gets every pinned file, its lock in its own format, then
    its own fetch script re-checks it. A file from a saved copy and one from the original site both count."""
    target = tmp_path / "home" / "qwen"
    monkeypatch.setenv("FAKE_MODEL_DIR", str(target))
    files = {"config.json": _file_pin(tmp_path, "config.json", b"{}"),
             "model.safetensors": _file_pin(tmp_path, "model.safetensors", b"weights")}
    model = {"source": "huggingface", "repo_id": "org/qwen", "revision": "a" * 40, "files": files,
             "local_dir": {"env": "FAKE_MODEL_DIR", "default": "~/unused"}, "reader_lock": "conclave_model_lock.json"}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"q": model})
    sc = m._saved_copies()
    sc.split(tmp_path / "origin" / "config.json", tmp_path / "root" / "saved", 2_000_000_000)  # one in the home copy
    (spoke / "scripts" / "fetch_model.py").write_text("print('PASS')\n", encoding="utf-8")
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and rep.fails == 0, out
    assert "home copy" in out and "original site" in out and "own lock check passed" in out
    lock = json.loads((target / "conclave_model_lock.json").read_text(encoding="utf-8"))
    assert lock == {"repo": "org/qwen", "revision": "a" * 40, "files": {p: f["sha256"] for p, f in files.items()}}
    assert (target / "model.safetensors").read_bytes() == b"weights"
    (spoke / "scripts" / "fetch_model.py").write_text("print('FAIL')\n", encoding="utf-8")  # the reader's check decides too
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and rep.passes == 0


def test_pinned_models_never_overwrites_a_model_with_another_lock(tmp_path: Path, monkeypatch, capsys) -> None:
    target = tmp_path / "home" / "glm"
    target.mkdir(parents=True)
    monkeypatch.setenv("FAKE_MODEL_DIR", str(target))
    (target / "model.safetensors").write_bytes(b"theirs")
    (target / "conclave_model_lock.json").write_text(json.dumps({"revision": "b" * 40, "files": {}}), encoding="utf-8")
    model = {"source": "huggingface", "repo_id": "org/glm", "revision": "a" * 40,
             "files": {"model.safetensors": _file_pin(tmp_path, "model.safetensors", b"ours")},
             "local_dir": {"env": "FAKE_MODEL_DIR", "default": "~/unused"}, "reader_lock": "conclave_model_lock.json"}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"g": model})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.holds == 1 and rep.passes == 0 and "left untouched" in capsys.readouterr().out
    assert (target / "model.safetensors").read_bytes() == b"theirs"  # nothing of theirs changed
    assert not m._place_local_dir(m._saved_copies(), model, m._saved_copies().load_config(), tmp_path / "root", print)


def test_pinned_models_wrong_bytes_are_a_fail_and_the_cache_names_the_pin(tmp_path: Path, monkeypatch, capsys) -> None:
    """The standard cache: refs/main names the pinned commit. Bytes that do not match the pin are never used."""
    cache = tmp_path / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    good = _file_pin(tmp_path, "config.json", b"{}")
    model = {"source": "huggingface", "repo_id": "org/tt", "revision": "c" * 40, "pinned_in_code": False,
             "files": {"config.json": good}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"t": model})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and "does not name this revision" in out, out
    repo = cache / "models--org--tt"
    assert (repo / "refs" / "main").read_text(encoding="utf-8") == "c" * 40
    assert (repo / "snapshots" / ("c" * 40) / "config.json").read_bytes() == b"{}"
    bad = dict(model, revision="d" * 40, files={"config.json": dict(good, sha256="0" * 64)})
    m, envs, spoke, log = _pinned_setup(tmp_path / "2", monkeypatch, {"t": bad})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and rep.passes == 0
    assert not (repo / "snapshots" / ("d" * 40) / "config.json").exists()


def test_pinned_models_names_a_tag_ref_and_fails_an_unmeasured_source(tmp_path: Path, monkeypatch, capsys) -> None:
    """Docling asks the cache for tag v2.3.0, so that ref names the pin; RapidOCR (modelscope, not measured yet)
    is a FAIL row, never skipped quietly while the rest of the reader passes."""
    cache = tmp_path / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    models = {"tf": {"source": "huggingface", "repo_id": "org/tf", "revision": "e" * 40, "revision_ref": "tag v2.3.0",
                     "files": {"config.json": _file_pin(tmp_path, "config.json", b"{}")}},
              "ocr": {"source": "modelscope", "files": {"det.onnx": {"sha256": None}},
                      "unmeasured_reason": "modelscope is blocked here"}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, models)
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and rep.fails == 1 and "modelscope is blocked here" in out, out
    assert (cache / "models--org--tf" / "refs" / "v2.3.0").read_text(encoding="utf-8") == "e" * 40
    assert not (cache / "models--org--tf" / "refs" / "main").exists()
    assert m.hf_ref({"revision_ref": "main"}) == m.hf_ref({"revision_ref": "commit"}) == "main"


def _mineru_model(tmp_path: Path) -> dict:
    return {"source": "huggingface", "repo_id": "org/pek", "revision": "f" * 40, "mineru_config": True,
            "files": {"models/x.pt": _file_pin(tmp_path, "x.pt", b"pek")}}


def _fake_mineru_cli(envs: Path, body: str) -> None:
    """A _mineru_cli venv whose `python -m mineru.cli.models_download` runs `body` (a stand-in for MinerU's own)."""
    import subprocess
    import sysconfig
    env = envs / "_mineru_cli"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    site = env / Path(sysconfig.get_path("purelib")).relative_to(sysconfig.get_path("data"))
    (site / "mineru" / "cli").mkdir(parents=True)
    for d in (site / "mineru", site / "mineru" / "cli"):
        (d / "__init__.py").write_text("", encoding="utf-8")
    (site / "mineru" / "cli" / "models_download.py").write_text(body, encoding="utf-8")


def _mineru_writer(snap_or_dir: Path, rc: int = 0) -> str:
    """models_download stand-in that behaves like MinerU 3.2.2's (models_download.py: it fetches the @master template
    from the web only when no config exists, otherwise it loads the config and sets models-dir.pipeline). Here any
    web fetch is the failure: it must find the kit's pinned template already written, and a web request must be
    refused by the dead proxy (so the step is offline by construction, not by luck)."""
    tpl_sha = "1ab17030ab61f15993fa582648056343462a1829eeec48c02be444135428c71e"
    return ("import hashlib, json, os, sys, urllib.request\n"
            "cfg = os.environ['MINERU_TOOLS_CONFIG_JSON']\n"
            "assert os.path.isabs(cfg) and cfg.endswith(os.path.join('_models', 'mineru', 'mineru.json'))\n"
            "assert os.environ['HF_HUB_OFFLINE'] == '1' and 'CONCLAVE_MINERU_MODELS_DIR' not in os.environ\n"
            "try:\n"
            "    urllib.request.urlopen('http://example.com/mineru.template.json', timeout=5)\n"
            "    sys.exit('NETWORK FETCH SUCCEEDED: the config step is not offline')\n"
            "except OSError:\n"
            "    pass\n"
            "if not os.path.exists(cfg):\n"
            "    sys.exit('NO CONFIG: MinerU would fetch its @master template from the web here')\n"
            f"assert hashlib.sha256(open(cfg, 'rb').read()).hexdigest() == {tpl_sha!r}, 'not the kit template'\n"
            "d = json.load(open(cfg))\n"
            f"d['models-dir']['pipeline'] = {str(snap_or_dir)!r}\n"
            "open(cfg, 'w').write(json.dumps(d))\n"
            f"sys.exit({rc})\n")


def _with_pipeline(m, snap: Path) -> dict:
    d = json.loads((NESTEGG / m.MINERU_TEMPLATE).read_text(encoding="ascii"))
    d["models-dir"]["pipeline"] = str(snap)
    return d


def test_mineru_is_not_pass_until_its_reader_config_names_the_pinned_snapshot(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 (#86) + Decision 102 A: placed files alone are never PASS. The config is the install's own file
    (envs/_models/mineru/mineru.json); a home-folder mineru.json, or MINERU_TOOLS_CONFIG_JSON / CONCLAVE_MINERU_MODELS_DIR
    in the user's environment, never decide it, never stop it, and the home file is never touched."""
    cache = tmp_path / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    old_home = {"models-dir": {"pipeline": "E:\\AdAstra-IN11-cache"}, "keep": 1}
    (home / "mineru.json").write_text(json.dumps(old_home), encoding="utf-8")
    monkeypatch.setenv("MINERU_TOOLS_CONFIG_JSON", str(home / "mineru.json"))
    monkeypatch.setenv("CONCLAVE_MINERU_MODELS_DIR", str(tmp_path / "elsewhere"))
    snap = cache / "models--org--pek" / "snapshots" / ("f" * 40)
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"p": _mineru_model(tmp_path)})
    own = m.mineru_own_config(envs)
    assert own == envs / "_models" / "mineru" / "mineru.json"
    rep = m.Report()  # no _mineru_cli env: FAIL, never PASS, never a HOLD over the home file
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and rep.passes == 0 and rep.holds == 0 and "would not find it" in capsys.readouterr().out
    _fake_mineru_cli(envs, _mineru_writer(snap))
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and rep.holds == 0 and "names the pinned snapshot" in out and str(own) in out, out
    assert "left untouched" in out and json.loads((home / "mineru.json").read_text(encoding="utf-8")) == old_home
    assert json.loads(own.read_text(encoding="utf-8")) == _with_pipeline(m, snap)
    import shutil
    shutil.rmtree(envs / "_mineru_cli")  # a config that already names the pin is kept: no second run is needed
    before = own.read_bytes()
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.passes == 1 and own.read_bytes() == before
    other = {"models-dir": {"pipeline": str(tmp_path / "older")}, "keep": 2}
    own.write_text(json.dumps(other), encoding="utf-8")  # the install's own file naming another folder: set aside, never lost
    _fake_mineru_cli(envs, _mineru_writer(snap))
    before = set(own.parent.glob("mineru.json.kept-*"))  # the first, failed run's template was set aside earlier
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    kept = sorted(set(own.parent.glob("mineru.json.kept-*")) - before)
    assert rep.passes == 1 and len(kept) == 1 and json.loads(kept[0].read_text(encoding="utf-8")) == other, out
    assert "was kept as" in out and json.loads(own.read_text(encoding="utf-8")) == _with_pipeline(m, snap)
    assert "offline (from the kit's pinned 3.2.2 template" in out


def test_mineru_template_must_match_its_pin_before_anything_moves(tmp_path: Path, monkeypatch, capsys) -> None:
    """R3b B1: the template MinerU would otherwise fetch from @master ships in the kit, sha-pinned and ASCII. A changed
    template is a FAIL and the earlier config stays exactly where it was; the pinned bytes are MinerU 3.2.2's own."""
    cache = tmp_path / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"p": _mineru_model(tmp_path)})
    import hashlib
    real = (NESTEGG / m.MINERU_TEMPLATE).read_bytes()
    assert hashlib.sha256(real).hexdigest() == m.MINERU_TEMPLATE_SHA256 and real.isascii()
    assert json.loads(real)["config_version"] >= "1.3.1"  # MinerU re-fetches below this (string compare)
    own = m.mineru_own_config(envs)
    own.parent.mkdir(parents=True)
    own.write_text('{"models-dir": {"pipeline": "/old"}}', encoding="utf-8")
    (m.HERE / m.MINERU_TEMPLATE).write_bytes(real.replace(b"1.3.1", b"1.3.9"))
    _fake_mineru_cli(envs, _mineru_writer(cache / "x"))
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.fails == 1 and rep.passes == 0 and "not the pinned" in out and "nothing was changed" in out, out
    assert own.read_text(encoding="utf-8") == '{"models-dir": {"pipeline": "/old"}}' and not list(own.parent.glob("*.kept-*"))


def test_mineru_offline_env_refuses_the_web_and_aside_names_never_collide(tmp_path: Path, monkeypatch) -> None:
    """R3b B1 + N3: every proxy points at a dead port and NO_PROXY is gone; a set-aside name is always new."""
    m = _mod()
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("CONCLAVE_MINERU_MODELS_DIR", "/x")
    e = m.mineru_offline_env(tmp_path / "envs")
    assert all(e[k] == m.DEAD_PROXY for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"))
    assert "NO_PROXY" not in e and "CONCLAVE_MINERU_MODELS_DIR" not in e and e["HF_HUB_OFFLINE"] == "1"
    assert e["MINERU_TOOLS_CONFIG_JSON"] == str(m.mineru_own_config(tmp_path / "envs"))
    cfg = tmp_path / "mineru.json"
    first = m._aside_name(cfg)
    first.write_text("a", encoding="utf-8")
    second = m._aside_name(cfg)
    assert second != first and not second.exists() and second.name.startswith("mineru.json.kept-")


def test_capture_launcher_text_carries_the_mineru_lines(tmp_path: Path) -> None:
    """R3b N2: phase 3's capture launcher sets the MinerU pointer too (the doctor checks it at run time)."""
    m = _mod()
    envs = tmp_path / "envs"
    dest = tmp_path / "Open Workbench.cmd"
    assert m._write_launcher(dest, tmp_path / "key", tmp_path / "exe", envs) is None
    lines = dest.read_bytes().decode("utf-8").split("\r\n")
    assert all(line in lines for line in m.mineru_launcher_lines(envs)), lines


def test_mineru_launcher_lines_point_at_the_install_config(tmp_path: Path) -> None:
    """Decision 102 A: every launcher sets MINERU_TOOLS_CONFIG_JSON to the install's own file and clears
    CONCLAVE_MINERU_MODELS_DIR for its window only. Each also adds the MinerU program's folder to PATH (the reader
    starts ``mineru`` by name; IN-18 stand-in: "program 'mineru' is not installed"), and the Marker program's folder
    (the MarkerPdf reader starts ``marker_single`` by name; IN-11 v6l row 44), both at the END: those folders hold a
    python and pip too, which must not shadow any other."""
    m = _mod()
    envs = tmp_path / "envs"
    cli = envs / "_mineru_cli" / ("Scripts" if m.WIN else "bin")
    marker = envs / "_marker_cli" / ("Scripts" if m.WIN else "bin")
    assert m.mineru_launcher_lines(envs) == [f'set "MINERU_TOOLS_CONFIG_JSON={envs / "_models" / "mineru" / "mineru.json"}"',
                                             'set "CONCLAVE_MINERU_MODELS_DIR="', f'set "PATH=%PATH%;{cli};{marker}"']


def test_phase1_tool_folders_go_first_on_path_for_this_process_only(tmp_path: Path, monkeypatch) -> None:
    """IN-18 stand-in: Tesseract was installed but not on PATH (its installer never adds itself), so 7 parts failed.
    A parts-only run in a fresh window reads the folders phase 1 recorded; a bad or missing record adds none."""
    m = _mod()
    tess, pop = tmp_path / "Tesseract-OCR", tmp_path / "poppler" / "bin"
    tess.mkdir()
    pop.mkdir(parents=True)
    other = str(tmp_path / "other")
    monkeypatch.setenv("PATH", os.pathsep.join([other, str(pop)]))
    assert m.add_prereq_paths(tmp_path) == [] and os.environ["PATH"].startswith(other)  # no record yet
    meta = tmp_path / ".adastra"
    meta.mkdir()
    record = meta / "prereqs.json"
    for bad in ("not json", "[]", '{"found": []}', '{"nothing": 1}'):
        record.write_text(bad, encoding="utf-8")
        assert m.add_prereq_paths(tmp_path) == [], bad
    record.write_text(json.dumps({"found": {"tesseract_dir": str(tess), "poppler_bin": str(pop),
                                            "mutool_dir": str(tmp_path / "gone"), "git": "x"}}), encoding="utf-8-sig")
    assert m.add_prereq_paths(tmp_path) == [str(tess), str(pop)]
    assert os.environ["PATH"].split(os.pathsep) == [str(tess), str(pop), other]
    assert m.local_env()["PATH"] == os.environ["PATH"] == m.pytest_env()["PATH"]  # the children get it


def test_main_reads_the_recorded_tool_folders_from_the_install_root(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    tess = tmp_path / "Tesseract-OCR"
    tess.mkdir()
    (tmp_path / ".adastra").mkdir()
    (tmp_path / ".adastra" / "prereqs.json").write_text(json.dumps({"found": {"tesseract_dir": str(tess)}}), encoding="utf-8")
    monkeypatch.setattr(m, "has_nvidia", lambda: False)
    m.main(["--src", str(tmp_path / "src"), "--envs", str(tmp_path / "envs"), "--only", "no-such-part", "--dry-run"])
    assert os.environ["PATH"].split(os.pathsep)[0] == str(tess)
    assert "put on PATH" in capsys.readouterr().out


def test_pinned_models_guards_reviewer_3_listed(tmp_path: Path, monkeypatch, capsys) -> None:
    """The five legs reviewer 3's mutations showed untested (#86)."""
    target = tmp_path / "home" / "q"
    monkeypatch.setenv("FAKE_MODEL_DIR", str(target))
    files = {"w.bin": _file_pin(tmp_path, "w.bin", b"w")}
    lockm = {"source": "huggingface", "repo_id": "org/q", "revision": "a" * 40, "files": files,
             "local_dir": {"env": "FAKE_MODEL_DIR", "default": "~/x"}, "reader_lock": "conclave_model_lock.json"}
    # 1. same revision, different files in the lock: still someone else's model, HOLD
    target.mkdir(parents=True)
    (target / "conclave_model_lock.json").write_text(json.dumps({"revision": "a" * 40, "files": {"w.bin": "0" * 64}}))
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"q": lockm})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.holds == 1 and rep.passes == 0
    # 5. a lock that already matches the pin is never rewritten (its exact bytes stay)
    mine = json.dumps({"repo": "org/q", "revision": "a" * 40, "files": {"w.bin": files["w.bin"]["sha256"]}})
    (target / "conclave_model_lock.json").write_text(mine, encoding="utf-8")
    (spoke / "scripts" / "fetch_model.py").write_text("print('PASS')\n", encoding="utf-8")
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.passes == 1 and (target / "conclave_model_lock.json").read_text(encoding="utf-8") == mine
    # 2. a file without a pinned sha256: FAIL, nothing installed
    m, envs, spoke, log = _pinned_setup(tmp_path / "2", monkeypatch, {"n": dict(lockm, files={"w.bin": {"bytes": 1}})})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and "without a pinned sha256" in capsys.readouterr().out
    # 3. the package folder: a failing lookup is a FAIL, not a folder
    pkg = {"source": "github_release", "files": files, "package_dir": {"package": "no_such_pkg_xyz", "sub": "c"}}
    m, envs, spoke, log = _pinned_setup(tmp_path / "3", monkeypatch, {"k": pkg})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and "not found in the environment" in capsys.readouterr().out
    import subprocess
    real = m.subprocess.run
    monkeypatch.setattr(m.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, str(tmp_path / "pk") + "\n", "boom")
                        if "find_spec" in " ".join(map(str, cmd)) else real(cmd, **k))
    assert m._package_dir(Path(sys.executable), pkg["package_dir"], log) is None  # a path printed by a failed run is not trusted
    monkeypatch.setattr(m.subprocess, "run", real)
    # 4. a reader with nothing pinned: FAIL
    m, envs, spoke, log = _pinned_setup(tmp_path / "4", monkeypatch, {})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and "no model pinned" in capsys.readouterr().out


def test_mineru_read_back_and_a_config_without_a_pipeline(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 (#86 follow-up): MinerU's own run that writes another folder, or exits 1, is FAIL (the read-back
    decides, not the exit code alone). The install's own config without a models-dir.pipeline entry is set aside
    (kept, bytes unchanged) and written again, never a HOLD (Decision 102 A)."""
    cache = tmp_path / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(cache))
    monkeypatch.delenv("CONCLAVE_MINERU_MODELS_DIR", raising=False)
    monkeypatch.delenv("MINERU_TOOLS_CONFIG_JSON", raising=False)
    snap = cache / "models--org--pek" / "snapshots" / ("f" * 40)
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"p": _mineru_model(tmp_path)})
    own = m.mineru_own_config(envs)
    _fake_mineru_cli(envs, _mineru_writer(tmp_path / "elsewhere"))
    rep = m.Report()  # exit 0 but the wrong folder: FAIL
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and rep.passes == 0 and "was not written with the pinned snapshot" in capsys.readouterr().out
    import shutil
    shutil.rmtree(envs / "_mineru_cli")
    _fake_mineru_cli(envs, _mineru_writer(snap, rc=1))
    rep = m.Report()  # the right folder but exit 1: FAIL too
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.fails == 1 and rep.passes == 0 and "exit 1" in capsys.readouterr().out
    for k in own.parent.glob("mineru.json.kept-*"):
        k.unlink()  # test scratch only
    for f in list(own.parent.glob("mineru.json")):
        f.rename(own.parent / "scratch-set-aside.json")  # test scratch: the run above left its own file
    own.write_text(json.dumps({"other": 1}), encoding="utf-8")
    shutil.rmtree(envs / "_mineru_cli")
    _fake_mineru_cli(envs, _mineru_writer(snap))
    rep = m.Report()  # no pipeline entry: kept aside unchanged, written again, PASS
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    kept = list(own.parent.glob("mineru.json.kept-*"))
    assert rep.passes == 1 and rep.holds == 0 and len(kept) == 1, capsys.readouterr().out
    assert json.loads(kept[0].read_text(encoding="utf-8")) == {"other": 1}


def _capture_env(envs: Path, name: str, script: str) -> None:
    """A venv with a stand-in conclave_locutus_rulings.wiring (same capture_state rule) and the launcher's exe."""
    import subprocess
    import sysconfig
    env = envs / name
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    site = env / Path(sysconfig.get_path("purelib")).relative_to(sysconfig.get_path("data"))
    pkg = site / "conclave_locutus_rulings"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "wiring.py").write_text(
        "import os\ndef capture_state():\n"
        "    return 'Locutus capture: ON' if os.environ.get('CONCLAVE_LOCUTUS_KEY_FILE','').strip() "
        "else 'Locutus capture: OFF (no key)'\n", encoding="utf-8")
    exe = env / ("Scripts" if sys.platform == "win32" else "bin") / (script + (".exe" if sys.platform == "win32" else ""))
    exe.write_text("", encoding="utf-8")


def test_locutus_capture_key_made_once_never_shown_and_launchers_switch_it_on(tmp_path: Path, monkeypatch, capsys) -> None:
    """Decision 57 A: a random key in the user profile (outside OneDrive, the install folder and every repo), made
    only if none exists, never printed; each review launcher sets it for its own window, checked to read ON."""
    m = _mod()
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    root = tmp_path / "AdAstra"
    envs = root / "envs"
    envs.mkdir(parents=True)
    _capture_env(envs, "workbench", "conclave-workbench")
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=False)
    out = capsys.readouterr().out
    key = m.locutus_key_path()
    secret = key.read_text(encoding="ascii")
    assert len(secret) == 64 and int(secret, 16) >= 0 and key.parent.parent.parent == home
    assert secret not in out and rep.fails == 0, out
    launcher = (root / "Open Workbench.cmd").read_text(encoding="utf-8")
    assert f'set "CONCLAVE_LOCUTUS_KEY_FILE={key}"' in launcher and secret not in launcher
    assert all(line in launcher.splitlines() for line in m.mineru_launcher_lines(envs))  # Decision 102 A
    assert "conclave-workbench" in launcher and not (root / "Open Review Console.cmd").exists()
    assert "Open Workbench.cmd" in out and "Review Console" not in out
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=False)  # a second run: the key is never overwritten, loudly
    out = capsys.readouterr().out
    assert key.read_text(encoding="ascii") == secret and "NOT overwritten" in out
    assert m.make_locutus_key(key) is False and key.read_text(encoding="ascii") == secret


def test_locutus_capture_refuses_a_bad_key_place_and_a_launcher_it_did_not_write(tmp_path: Path, monkeypatch, capsys) -> None:
    """A failed step leaves capture off and says why; nothing of Jake's is replaced."""
    m = _mod()
    root = tmp_path / "AdAstra"
    envs = root / "envs"
    envs.mkdir(parents=True)
    home = tmp_path / "OneDrive - Home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("OneDrive", str(home))
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=False)
    assert rep.fails == 1 and "inside OneDrive" in capsys.readouterr().out and not home.exists()
    monkeypatch.delenv("OneDrive")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert "git repository" in m._key_place_problem(repo / "k" / "key", root)
    assert "install folder" in m._key_place_problem(root / "keys" / "key", root)
    assert m._key_place_problem(tmp_path / "plain" / "k" / "key", root) is None
    mine = root / "Open Workbench.cmd"
    mine.write_text("@echo off\r\nJake's own launcher\r\n", encoding="utf-8")
    assert "left untouched" in m._write_launcher(mine, tmp_path / "key", tmp_path / "exe", tmp_path / "envs")
    assert "Jake's own launcher" in mine.read_text(encoding="utf-8")
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=True)  # a dry run writes nothing
    assert rep.fails == 0 and not (home / ".adastra_keys").exists()


def test_locutus_key_place_follows_a_link_into_onedrive_on_first_install(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #87: on a first install the key folder does not exist yet, and a junction/symlink above it
    (here ~/.adastra_keys -> OneDrive) must still be followed. FAIL, no key made, nothing created in OneDrive."""
    m = _mod()
    home = tmp_path / "home"
    home.mkdir()
    od = tmp_path / "OneDrive - Personal"
    (od / "keys").mkdir(parents=True)
    (home / ".adastra_keys").symlink_to(od / "keys", target_is_directory=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("OneDrive", str(od))
    root = tmp_path / "AdAstra"
    envs = root / "envs"
    envs.mkdir(parents=True)
    key = m.locutus_key_path()
    assert not key.parent.exists() and "inside OneDrive" in m._key_place_problem(key, root)
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=False)
    assert rep.fails == 1 and rep.passes == 0 and "inside OneDrive" in capsys.readouterr().out
    assert list((od / "keys").iterdir()) == []
    monkeypatch.delenv("OneDrive")  # no OneDrive variable set: the folder name alone still refuses
    assert "looks like a OneDrive folder" in m._key_place_problem(key, root)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (home / ".adastra_keys").unlink()
    (home / ".adastra_keys").symlink_to(repo, target_is_directory=True)
    assert "git repository" in m._key_place_problem(key, root)
    (home / ".adastra_keys").unlink()
    (home / ".adastra_keys").symlink_to(root, target_is_directory=True)
    assert "install folder" in m._key_place_problem(key, root)


def test_locutus_keys_are_random(tmp_path: Path) -> None:
    """Two keys made apart differ (a fixed key would pass a length-and-hex check)."""
    m = _mod()
    a, b = tmp_path / "a" / "k", tmp_path / "b" / "k"
    assert m.make_locutus_key(a) and m.make_locutus_key(b)
    ka, kb = a.read_text(encoding="ascii"), b.read_text(encoding="ascii")
    assert len(ka) == len(kb) == 64 and ka != kb and len(set(ka)) > 4


def test_locutus_capture_no_launcher_without_capture_on_or_with_an_empty_key(tmp_path: Path, monkeypatch, capsys) -> None:
    """A launcher is written only after its environment reads "Locutus capture: ON" with the key; an empty key
    file is a FAIL with capture off."""
    m = _mod()
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(var, raising=False)
    root = tmp_path / "AdAstra"
    envs = root / "envs"
    envs.mkdir(parents=True)
    _capture_env(envs, "workbench", "conclave-workbench")
    import sysconfig
    site = envs / "workbench" / Path(sysconfig.get_path("purelib")).relative_to(sysconfig.get_path("data"))
    (site / "conclave_locutus_rulings" / "wiring.py").write_text(
        "def capture_state():\n    return 'Locutus capture: OFF (no key)'\n", encoding="utf-8")
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=False)
    out = capsys.readouterr().out
    assert rep.fails == 1 and "did not read capture ON" in out and not (root / "Open Workbench.cmd").exists()
    m.locutus_key_path().unlink()
    monkeypatch.setattr(m, "make_locutus_key", lambda k: (k.parent.mkdir(parents=True, exist_ok=True), k.write_text(""))[0] or True)
    rep = m.Report()
    m.locutus_capture(rep, envs, root, dry=False)
    out = capsys.readouterr().out
    assert rep.fails == 1 and rep.passes == 0 and "empty or not a file" in out
    assert not (root / "Open Workbench.cmd").exists()


def test_locutus_key_place_is_checked_again_after_the_folder_is_made(tmp_path: Path, monkeypatch, capsys) -> None:
    """If the place changes between the first check and mkdir (a link made in between), the check after mkdir
    refuses before any key is written."""
    m = _mod()
    home = tmp_path / "home"
    home.mkdir()
    od = tmp_path / "OneDrive - Personal"
    (od / "keys").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("OneDrive", str(od))
    real, calls = m._key_place_problem, []

    def first_passes_then_link(key, root):
        calls.append(1)
        if len(calls) == 1:
            (home / ".adastra_keys").symlink_to(od / "keys", target_is_directory=True)
            return None
        return real(key, root)
    monkeypatch.setattr(m, "_key_place_problem", first_passes_then_link)
    root = tmp_path / "AdAstra"
    (root / "envs").mkdir(parents=True)
    rep = m.Report()
    m.locutus_capture(rep, root / "envs", root, dry=False)
    assert len(calls) == 2 and rep.fails == 1 and "inside OneDrive" in capsys.readouterr().out
    assert not list(od.rglob("partition_key_v1"))


def test_pinned_models_places_surya_where_its_own_settings_say(tmp_path: Path, monkeypatch, capsys) -> None:
    """surya: the folder comes from surya's own settings, read in its side env; manifest.json goes in with the files."""
    import subprocess
    cache = tmp_path / "datalab" / "models"
    files = {"layout/2025_09_23/manifest.json": _file_pin(tmp_path, "manifest.json", b'{"files": ["model.safetensors"]}'),
             "layout/2025_09_23/model.safetensors": _file_pin(tmp_path, "model.safetensors", b"w")}
    model = {"source": "datalab_cdn", "pinned_in_code": True, "files": files,
             "settings_dir": {"env": "_marker_cli", "code": f"print({str(cache)!r})"}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"s": model})
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(envs / "_marker_cli")], check=True)
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.passes == 1 and rep.fails == 0, capsys.readouterr().out
    assert (cache / "layout" / "2025_09_23" / "manifest.json").is_file()
    assert (cache / "layout" / "2025_09_23" / "model.safetensors").read_bytes() == b"w"
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs.parent / "nowhere", Path(sys.executable), log)
    assert rep.fails == 1 and "could not read the model folder" in capsys.readouterr().out


def test_surya_pins_cover_every_folder_with_its_manifest_and_match_the_proof_build() -> None:
    man = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))
    files = man["readers"]["MarkerPdf"]["models"]["surya_checkpoints"]["files"]
    assert sum(f["bytes"] for f in files.values()) == 3_447_389_424  # the proof build's datalab cache, to the byte
    folders = {p.rsplit("/", 1)[0] for p in files}
    assert len(folders) == 5 and all(f"{d}/manifest.json" in files for d in folders)


def test_pinned_models_pc_measured_hashes_say_so_and_a_not_placed_reason_is_never_placed(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #89: a PASS on hashes the site never published says they are PC-measured (trust on first use);
    a placeable source carrying not_placed_reason is a named FAIL and nothing is fetched or placed."""
    import subprocess
    cache = tmp_path / "datalab"
    pin = _file_pin(tmp_path, "w.bin", b"w")
    pin["sha256_source"] = "measured 11/23/2026 on Jake's PC (measure_blocked_models.py), two downloads agree"
    model = {"source": "datalab_cdn", "pinned_in_code": True, "files": {"f/w.bin": pin},
             "settings_dir": {"env": "_marker_cli", "code": f"print({str(cache)!r})"}}
    held = {"source": "huggingface", "repo_id": "o/held", "revision": "a" * 40, "not_placed_reason": "reader loads it elsewhere",
            "files": {"h.bin": _file_pin(tmp_path, "h.bin", b"h")}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"s": model, "h": held})
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hf"))
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(envs / "_marker_cli")], check=True)
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and rep.fails == 1, out
    assert "hashes measured on the PC, the site publishes none (trust on first use)" in out
    assert "reader loads it elsewhere; not installed" in out
    assert not (m.hf_hub_cache() / "models--o--held").exists()


def test_settings_dir_ignores_output_from_a_failed_run(tmp_path: Path) -> None:
    """A non-zero exit is never a folder, even if something was printed first."""
    import subprocess
    m = _mod()
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "envs" / "_marker_cli")], check=True)
    log = tmp_path / "log.txt"
    sd = {"env": "_marker_cli", "code": "print('/looks/like/a/folder');raise SystemExit(2)"}
    assert m._settings_dir(tmp_path / "envs", sd, log) is None
    assert m._settings_dir(tmp_path / "envs", dict(sd, code="print('/ok')"), log) == Path("/ok")


def test_locutus_key_place_refuses_the_install_folder_reached_through_a_linked_install_root(tmp_path: Path) -> None:
    """Reviewer 3 on #87: when the install root itself is a link, a key under its real folder is still refused."""
    m = _mod()
    real = tmp_path / "real_install"
    real.mkdir()
    link = tmp_path / "AdAstra"
    link.symlink_to(real, target_is_directory=True)
    assert "install folder" in m._key_place_problem(real / "keys" / "key", link)
    assert "install folder" in m._key_place_problem(link / "keys" / "key", real)


def test_pinned_models_checks_models_shipped_in_a_wheel_in_place_and_reports_an_unused_pin(tmp_path: Path, monkeypatch, capsys) -> None:
    """RapidOCR in the installed Docling reader runs from the models inside the locked rapidocr wheel: each is
    hash-checked where the package keeps it, nothing fetched or written. A pin traced as not loaded is INFO."""
    import hashlib
    import subprocess
    import sysconfig
    body = b"onnx-bytes"
    bundled = {"source": "package_bundled", "package_dir": {"package": "fakeocr", "sub": "models"},
               "files": {"det.onnx": {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}}}
    unused = {"source": "modelscope", "unused_reason": "the reader never loads these", "files": {"x.onnx": {"sha256": "0" * 64}}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"b": bundled, "u": unused})
    env = envs / "rdr"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True)
    site = env / Path(sysconfig.get_path("purelib")).relative_to(sysconfig.get_path("data"))
    (site / "fakeocr" / "models").mkdir(parents=True)
    (site / "fakeocr" / "__init__.py").write_text("", encoding="utf-8")
    model = site / "fakeocr" / "models" / "det.onnx"
    model.write_bytes(body)
    py = m.env_python(env)
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, py, log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and rep.fails == 0 and "hash-checked in place" in out and "the reader never loads these" in out, out
    model.write_bytes(b"onnx-bytez")  # same size, other bytes: only the sha256 can tell
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, py, log)
    assert rep.fails == 1 and rep.passes == 0 and "not the pinned bytes" in capsys.readouterr().out
    assert model.read_bytes() == b"onnx-bytez"  # never replaced or fetched
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)  # no fakeocr in that python
    assert rep.fails == 1 and "not found in the environment" in capsys.readouterr().out
    model.write_bytes(body)
    bundled["requires_unset_env"] = ["DOCLING_ARTIFACTS_PATH"]
    (tmp_path / "nestegg" / "models_pinned.json").write_text(json.dumps({"readers": {"Rdr": {"models": {"b": bundled}}}}), encoding="utf-8")
    monkeypatch.setenv("DOCLING_ARTIFACTS_PATH", str(tmp_path / "elsewhere"))
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, py, log)
    assert rep.fails == 1 and rep.passes == 0 and "DOCLING_ARTIFACTS_PATH is set" in capsys.readouterr().out
    monkeypatch.delenv("DOCLING_ARTIFACTS_PATH")
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, py, log)
    assert rep.passes == 1 and rep.fails == 0


def test_docling_rapidocr_pins_match_the_wheel_it_runs_from() -> None:
    """The three models the installed reader loads are pinned (rapidocr 3.10.0 defaults); the v3.8.0 set is placed
    in RapidOcr/ for completeness (Decision 167), every file sha256-pinned, and the reader does not load it."""
    man = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))
    dm = man["readers"]["Docling"]["models"]
    w = dm["rapidocr_wheel_models"]
    assert w["source"] == "package_bundled" and w["package_dir"] == {"package": "rapidocr", "sub": "models"}
    assert sorted(w["files"]) == ["PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx", "ch_ppocr_mobile_v2.0_cls_mobile.onnx"]
    r = dm["rapidocr_models"]
    assert "unused_reason" not in r and "not_placed_reason" not in r and r["local_dir"]["default"] == "{models}/docling_artifacts/RapidOcr"
    assert len(r["files"]) == 10 and all(len(f["sha256"]) == 64 and f["url"].endswith(p) for p, f in r["files"].items())
    assert w["requires_unset_env"] == ["DOCLING_ARTIFACTS_PATH"]
    locks = (NESTEGG / "locks" / "SHA256SUMS_win_amd64.txt").read_text(encoding="utf-8")
    assert "2fc34e26cd0f48514804a94f8832283039c7334076bff60768b1fed9ad068050  rapidocr-3.10.0-py3-none-any.whl" in locks


def test_pc_measured_pins_with_a_published_listing_are_not_called_trust_on_first_use(tmp_path: Path, monkeypatch, capsys) -> None:
    """Reviewer 3 on #91: ModelScope publishes its hashes, so its pins never get the trust-on-first-use note."""
    import subprocess
    cache = tmp_path / "ms"
    pin = _file_pin(tmp_path, "r.onnx", b"r")
    pin["sha256_source"] = ("measured 11/23/2026 on Jake's PC (measure_blocked_models.py), two downloads agree; checked a second way: "
                            "ModelScope's own file listing for RapidAI/RapidOCR at v3.8.0 gives the same sha256")
    model = {"source": "datalab_cdn", "pinned_in_code": True, "files": {"r.onnx": pin},
             "settings_dir": {"env": "_side", "code": f"print({str(cache)!r})"}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"r": model})
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(envs / "_side")], check=True)
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    out = capsys.readouterr().out
    assert rep.passes == 1 and "trust on first use" not in out, out


def test_pinned_models_places_a_models_folder_model_and_visionlocal_uses_it(tmp_path: Path, monkeypatch, capsys) -> None:
    """VisionLocal: the pinned Qwen2-VL snapshot goes into {models}/qwen2_vl_7b (envs/_models), where the reader's
    setup script used to put revision "main"; its files are the pinned revision, hash-checked."""
    pin = _file_pin(tmp_path, "config.json", b"{}")
    model = {"source": "huggingface", "repo_id": "o/vl", "revision": "b" * 40, "files": {"config.json": pin},
             "local_dir": {"default": "{models}/vl"}}
    m, envs, spoke, log = _pinned_setup(tmp_path, monkeypatch, {"v": model})
    rep = m.Report()
    m.pinned_models(rep, {"name": "Rdr"}, spoke, envs, Path(sys.executable), log)
    assert rep.passes == 1 and rep.fails == 0, capsys.readouterr().out
    assert (envs / "_models" / "vl" / "config.json").read_bytes() == b"{}"
    assert "does not name this revision" not in capsys.readouterr().out
    try:
        m._local_target(model)  # a {models} folder is never guessed without the environments folder
        raise AssertionError("no ValueError")
    except ValueError:
        pass
    man = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))
    assert man["readers"]["VisionLocal"]["models"]["qwen2_vl_7b_instruct"]["local_dir"]["default"] == "{models}/qwen2_vl_7b"
    parts = {p["name"]: p for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]}
    assert parts["VisionLocal"]["models"] == [{"step": "pinned_models", "what": parts["VisionLocal"]["models"][0]["what"]}]


def test_measured_and_matched_lists_pass_and_unmeasured_lists_hold() -> None:
    m = _mod()
    status = {ln.split(":", 1)[0]: ln.split(":", 1)[1].strip()
              for ln in (NESTEGG / "locks" / "LIST_STATUS.txt").read_text(encoding="utf-8").splitlines()
              if ln.endswith(")") or ":" in ln and ln.split(":", 1)[0].endswith(".txt")}
    # The real LIST_STATUS lines: a MEASURED proof-run list and a MATCHED pod-freeze list both count as measured.
    assert m.list_is_measured(status["PdfText_py3.13.txt"])
    assert m.list_is_measured(status["StructuredHeuristic_py3.13.txt"])
    assert m.list_is_measured(status["OcrTesseract_py3.13.txt"])
    assert m.list_is_measured(status["OcrPaddle_py3.13.txt"])
    assert m.list_is_measured(status["FormFieldLens_py3.13.txt"])
    assert m.list_is_measured(status["atrium_py3.13.txt"])
    # Negative controls: resolved-today and kit-recipe lists stay not measured, as does a missing status.
    assert not m.list_is_measured(status["harness_adapters_py3.13.txt"])
    # MarkerPdf and FormulaLens were the last KIT RECIPE lists; IN-16 run 2 measured both, so the kit-recipe form is
    # now checked as a literal (the exact status they carried) and a real still-unmeasured reader list stays a control.
    assert m.list_is_measured(status["MarkerPdf_py3.13.txt"])
    assert m.list_is_measured(status["FormulaLens_py3.13.txt"])
    assert not m.list_is_measured("KIT RECIPE, resolved today, NOT matched to a pod freeze (ran on pod 1, whose freezes were never copied home and are gone)")
    assert not m.list_is_measured(status["Adjudicator_py3.13.txt"])
    assert not m.list_is_measured(m.list_status("no_such_list.txt"))
    assert not m.list_is_measured("NOT MEASURED")
    # A hedged or partial MEASURED status never passes: only the full proof-run form counts (reviewer 3 follow-up 1).
    assert not m.list_is_measured("MEASURED? in proof run 20261122-shard3 (this list equals that run's freeze exactly)")
    assert not m.list_is_measured("MEASURED in proof run 20261122-shard3 (partly; some packages differ)")
    assert not m.list_is_measured("MEASURED")


def _home_copy_of(tmp_path: Path, sc, files: dict[str, bytes]) -> dict[str, str]:
    """Save each named file in the home copy; returns sha256 -> name (as SHA256SUMS would)."""
    import hashlib
    out = {}
    for name, data in files.items():
        f = tmp_path / "in" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        sc.split(f, tmp_path / "root" / "saved", 2_000_000_000)
        out[hashlib.sha256(data).hexdigest()] = name
    return out


WIN313 = ["cp313-cp313-win_amd64", "cp313-abi3-win_amd64", "cp312-abi3-win_amd64", "py3-none-win_amd64",
          "cp313-none-any", "py3-none-any"]


def test_saved_copy_takes_the_file_built_for_the_environments_own_python(tmp_path: Path, monkeypatch) -> None:
    """PC install 11/23 11:03 PM CT: the list line carries the cp312 AND cp313 Windows files; the installer took the
    first (cp312) for a Python 3.13 environment and ran pip with --no-index, so every part failed. The file taken
    must be the one the environment's own interpreter accepts."""
    m = _mod()
    sc = m._saved_copies()
    names = _home_copy_of(tmp_path, sc, {"numpy-2.5.5-cp312-cp312-win_amd64.whl": b"np312",
                                         "numpy-2.5.5-cp313-cp313-win_amd64.whl": b"np313",
                                         "numpy-2.5.5-cp313-cp313-manylinux_2_28_x86_64.whl": b"nplinux"})
    by = {v: k for k, v in names.items()}
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    monkeypatch.setattr(m, "saved_file_names", lambda: names)
    monkeypatch.setattr(m, "target_tags", lambda py: WIN313)
    envs = tmp_path / "root" / "envs"
    (envs / "_logs").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    line = "numpy==2.5.5 " + " ".join(f"--hash=sha256:{by[n]}" for n in sorted(by))  # cp312 sorts first
    m.locked_install(Path("py"), [line], envs / "_logs" / "x.lock.txt", envs / "_logs" / "x.txt")
    got = sorted(p.name for p in (envs / "_wheelhouse").iterdir())
    assert got == ["numpy-2.5.5-cp313-cp313-win_amd64.whl"], got
    assert "--no-index" in calls[0]


def test_only_other_python_files_saved_means_pip_may_still_reach_the_index(tmp_path: Path, monkeypatch) -> None:
    """Negative control: with only a cp312 file saved, nothing is taken for a 3.13 environment, the wheelhouse is not
    'complete', and pip runs WITHOUT --no-index (still --require-hashes), so it can fetch the right file."""
    m = _mod()
    sc = m._saved_copies()
    names = _home_copy_of(tmp_path, sc, {"numpy-2.5.5-cp312-cp312-win_amd64.whl": b"np312"})
    (h,) = names
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    monkeypatch.setattr(m, "saved_file_names", lambda: names)
    monkeypatch.setattr(m, "target_tags", lambda py: WIN313)
    envs = tmp_path / "root" / "envs"
    (envs / "_logs").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    m.locked_install(Path("py"), [f"numpy==2.5.5 --hash=sha256:{h}"], envs / "_logs" / "x.lock.txt", envs / "_logs" / "x.txt")
    assert "--no-index" not in calls[0] and "--require-hashes" in calls[0]
    assert not (envs / "_wheelhouse" / "numpy-2.5.5-cp312-cp312-win_amd64.whl").exists()


def test_unreadable_interpreter_tags_mean_no_saved_copies(tmp_path: Path, monkeypatch) -> None:
    """If the environment's tags cannot be read, the saved copies are not used at all (never a guess)."""
    m = _mod()
    sc = m._saved_copies()
    names = _home_copy_of(tmp_path, sc, {"demo-1.0-py3-none-any.whl": b"d"})
    m.INSTALL_ROOT["root"] = tmp_path / "root"
    monkeypatch.setattr(m, "saved_file_names", lambda: names)
    monkeypatch.setattr(m, "target_tags", lambda py: None)
    envs = tmp_path / "root" / "envs"
    (envs / "_logs").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(m, "run", lambda cmd, log, **k: calls.append([str(c) for c in cmd]) or 0)
    (h,) = names
    m.locked_install(Path("py"), [f"demo==1.0 --hash=sha256:{h}"], envs / "_logs" / "x.lock.txt", envs / "_logs" / "x.txt")
    assert "--no-index" not in calls[0] and "--find-links" not in calls[0]


def test_wheel_rank_reads_dotted_tags_and_refuses_other_pythons() -> None:
    m = _mod()
    rank = {t: i for i, t in enumerate(WIN313)}
    assert m.wheel_rank("a-1-cp313-cp313-win_amd64.whl", rank) == 0
    assert m.wheel_rank("a-1-py2.py3-none-any.whl", rank) == WIN313.index("py3-none-any")
    assert m.wheel_rank("a-1-cp312-cp312-win_amd64.whl", rank) is None
    assert m.wheel_rank("a-1-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl", rank) is None
    assert m.wheel_rank("a-1.tar.gz", rank) == len(rank)
    assert m.wheel_rank("a-1.exe", rank) is None


def test_target_tags_reads_the_interpreters_own_tags() -> None:
    """Real call on this test's own interpreter: its first tag names its own Python version."""
    m = _mod()
    tags = m.target_tags(Path(sys.executable))
    assert tags and tags[0].startswith(f"cp{sys.version_info[0]}{sys.version_info[1]}-")
    assert m.target_tags(Path("no-such-python-here")) is None


def test_docling_models_go_to_the_artifacts_folder_the_reader_reads(tmp_path: Path) -> None:
    """Decision 167 A (Jake 11/26): the Docling reader passes {envs}/_models/docling_artifacts to docling as
    artifacts_path (found through <env>/adastra.json) and checks every sha256 itself. So every Docling Hugging Face
    model is placed there, in docling's own <org>--<name> folder layout, never only in the HF cache."""
    m = _mod()
    dm = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))["readers"]["Docling"]["models"]
    hf = {k: v for k, v in dm.items() if v.get("source") == "huggingface"}
    assert set(hf) == {"docling_layout_heron", "docling_tableformer", "document_figure_classifier", "code_formula_v2"}
    envs = tmp_path / "envs"
    for v in hf.values():
        assert "env" not in v["local_dir"]  # one shared root: a per-model env override would point them all at one folder
        assert all(len(f.get("sha256") or "") == 64 for f in v["files"].values())
        want = envs / "_models" / "docling_artifacts" / v["repo_id"].replace("/", "--")
        assert m._local_target(v, envs) == want


# ---------------------------------------------------------------- OcrPaddle: the spoke places its own pinned models
def test_ocrpaddle_pins_name_every_kept_file_and_match_the_conclave_measurement() -> None:
    by = {p["name"]: p for p in PARTS["parts"]}
    assert [m["step"] for m in by["OcrPaddle"]["models"]] == ["spoke_pinned_folders"]
    r = json.loads((NESTEGG / "models_pinned.json").read_text(encoding="utf-8"))["readers"]["OcrPaddle"]
    assert r["local_root"] == "~/.paddleocr/conclave_pinned"
    files = r["models"]["ppstructure_v2_en"]["files"]
    assert len(files) == 4
    for fn, meta in files.items():
        assert meta["folder"].endswith("-" + meta["sha256"][:16])  # the Conclave worker names folders this way
        assert set(meta["kept_files"]) == {"inference.pdiparams", "inference.pdiparams.info", "inference.pdmodel"}
        assert all(len(k["sha256"]) == 64 and k["bytes"] > 0 for k in meta["kept_files"].values())


def _paddle_reader(tmp_path: Path, monkeypatch):
    import hashlib
    m = _mod()
    here = tmp_path / "nest"
    here.mkdir()
    body = {"inference.pdmodel": b"model", "inference.pdiparams": b"params", "inference.pdiparams.info": b"info"}
    kept = {n: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in body.items()}
    root = tmp_path / "pinned"
    man = {"readers": {"P": {"local_root": str(root), "models": {"x": {"files": {
        "a.tar": {"sha256": "a" * 64, "url": "https://example.invalid/a.tar", "folder": "det-aaaa", "kept_files": kept},
        "b.tar": {"sha256": "b" * 64, "url": "https://example.invalid/b.tar", "folder": "rec-bbbb", "kept_files": kept}}}}}}}
    (here / "models_pinned.json").write_text(json.dumps(man), encoding="utf-8")
    monkeypatch.setattr(m, "HERE", here)
    return m, root, body


def test_spoke_pinned_folders_pass_only_when_every_file_matches_and_never_touch_a_wrong_one(tmp_path, monkeypatch, capsys) -> None:
    m, root, body = _paddle_reader(tmp_path, monkeypatch)
    rep = m.Report()
    m.spoke_pinned_folders(rep, {"name": "P"})
    assert rep.fails == 1 and "6 of 6 pinned files not in place" in capsys.readouterr().out
    for d in ("det-aaaa", "rec-bbbb"):
        (root / d).mkdir(parents=True)
        for n, b in body.items():
            (root / d / n).write_bytes(b)
    rep = m.Report()
    m.spoke_pinned_folders(rep, {"name": "P"})
    out = capsys.readouterr().out
    assert rep.fails == 0 and "2 pinned model folders" in out and "all 6 files match" in out
    (root / "rec-bbbb" / "inference.pdmodel").write_bytes(b"other")
    rep = m.Report()
    m.spoke_pinned_folders(rep, {"name": "P"})
    out = capsys.readouterr().out
    assert rep.fails == 1 and "does not match its pin (b.tar)" in out
    assert (root / "rec-bbbb" / "inference.pdmodel").read_bytes() == b"other"  # read only: left as found


def test_spoke_pinned_folders_fail_without_folder_pins(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    here = tmp_path / "nest"
    here.mkdir()
    (here / "models_pinned.json").write_text(json.dumps({"readers": {"P": {"models": {"x": {"files": {"a.tar": {"sha256": "a" * 64}}}}}}}), encoding="utf-8")
    monkeypatch.setattr(m, "HERE", here)
    monkeypatch.setattr(m, "saved_models", lambda *a, **k: None)  # Hugging Face placement is not this step
    rep = m.Report()
    m.models(rep, {"name": "P", "roots": ["x"], "models": [{"step": "spoke_pinned_folders"}]}, tmp_path, tmp_path, tmp_path / "envs", Path("py"), tmp_path / "l")
    assert rep.fails == 1 and "no local_root, folder and kept_files" in capsys.readouterr().out


# ---------------------------------------------------------------- C-6 (11/24): obsidian's base requirements
def test_every_environment_holding_obsidian_carries_its_spacy_requirements() -> None:
    """Obsidian #67 (PA-3) made spaCy and en_core_web_sm base requirements of the obsidian dist. Every part that
    installs obsidian (as its repo or through add_repos) must lock spaCy and install the model wheel, or the
    installer's own `pip check` fails that part on a fresh install (reproduced 11/24 at Obsidian a95747a)."""
    for p in PARTS["parts"]:
        if p["repo"] != "obsidian" and "obsidian" not in p.get("add_repos", []):
            continue
        lst = (LOCKS / "lists" / f"{p['name']}_py{p['python']}.txt").read_text(encoding="utf-8")
        names = {ln.split("==")[0].lower() for ln in lst.splitlines() if "==" in ln}
        assert {"spacy", "thinc", "spacy-legacy", "spacy-loggers", "weasel"} <= names, p["name"]
        assert any(m["step"] == "spacy_model" for m in p.get("models", [])), p["name"]


def test_model_wheels_go_in_before_pip_check(tmp_path: Path, monkeypatch) -> None:
    """The pinned model wheel is installed after the part's source and BEFORE `pip check`; a failed install is a
    FAIL row and stops the build (no pip check against a half-built environment)."""
    m = _mod()
    calls: list[list[str]] = []
    monkeypatch.setattr(m, "saved_model_wheel", lambda spec, envs, log: None)
    monkeypatch.setattr(m, "run", lambda argv, log, **kw: calls.append([str(a) for a in argv]) or 0)
    part = {"name": "locutus", "models": [{"step": "spacy_model", "wheel": "https://example.invalid/w.whl",
                                           "wheel_sha256": "a" * 64, "name": "w"}, {"step": "unpinned"}]}
    rep = m.Report()
    assert m.model_wheels_before_check(rep, part, tmp_path, tmp_path / "py", tmp_path / "log.txt") is True
    assert calls == [[str(tmp_path / "py"), "-m", "pip", "install", "--no-deps", "https://example.invalid/w.whl#sha256=" + "a" * 64]]
    monkeypatch.setattr(m, "run", lambda argv, log, **kw: 1)
    rep = m.Report()
    assert m.model_wheels_before_check(rep, part, tmp_path, tmp_path / "py", tmp_path / "log.txt") is False
    assert rep.fails == 1
    assert m.model_wheels_before_check(m.Report(), {"name": "x"}, tmp_path, tmp_path / "py", tmp_path / "log.txt") is True
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_env("):]
    assert body.index("model_wheels_before_check(") < body.index('"pip", "check"')


def test_a_missing_home_copy_is_a_fail_row_on_screen_and_counted(capsys, tmp_path: Path) -> None:
    """Option A fallback refused (no room for a separate copy): the line reaches the screen as FAIL and is kept for
    the end-of-phase FAIL row, never only in the part's log (HR14, reviewer 3 condition 2)."""
    m = _mod()
    with (tmp_path / "log.txt").open("w", encoding="utf-8") as fh:
        m._saved_say("FAIL  x/w.safetensors             home copy: not made (hard link not possible: no; not enough disk)", fh)
        m._saved_say("INFO  x/y.bin                     home copy: separate copy (hard link not possible: no)", fh)
    out = capsys.readouterr().out
    assert out.startswith("FAIL  home copy") and "x/w.safetensors" in out and "x/y.bin" not in out
    assert m.HOME_GAPS == ["x/w.safetensors"]
    assert "home copy: not made" in (tmp_path / "log.txt").read_text(encoding="utf-8")
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    assert src.index('rep.row("FAIL", "home copy"') < src.index('counts = f"HOLD {rep.holds}')


# ---------------------------------------------------------------- Linux ARM (Decision 262: native on the PC and the Dell)
def test_machine_type_comes_from_the_machine(monkeypatch) -> None:
    m = _mod()
    for win, sysplat, mach, want in ((True, "win32", "AMD64", "win_amd64"), (True, "win32", "ARM64", "windows_arm64"),
                                     (False, "linux", "x86_64", "linux_x86_64"), (False, "linux", "aarch64", "linux_aarch64"),
                                     (False, "linux", "riscv64", "linux_riscv64"), (False, "darwin", "arm64", "darwin_arm64")):
        monkeypatch.setattr(m, "WIN", win)
        monkeypatch.setattr(m.sys, "platform", sysplat)
        monkeypatch.setattr(m.platform, "machine", lambda mach=mach: mach)
        assert m.platform_key() == want, (win, sysplat, mach)
    assert set(m.SUMS_FILES) == {"win_amd64", "linux_x86_64", "linux_aarch64"}  # Windows ARM, RISC-V, macOS: refused


def test_arm_reads_only_its_own_hash_list(tmp_path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path)
    (tmp_path / "SHA256SUMS_linux_aarch64.txt").write_text("a1  numpy-2.4.4-cp313-cp313-manylinux_2_28_aarch64.whl\n", encoding="utf-8")
    (tmp_path / "SHA256SUMS_linux_x86_64.txt").write_text("x1  numpy-2.4.4-cp313-cp313-manylinux_2_28_x86_64.whl\n", encoding="utf-8")
    (tmp_path / "SHA256SUMS_cu124_linux.txt").write_text("c1  torch-2.6.0+cu124-cp313-cp313-linux_x86_64.whl\n", encoding="utf-8")
    (tmp_path / "SHA256SUMS_sdist.txt").write_text("s1  langdetect-1.0.9.tar.gz\n", encoding="utf-8")
    arm = m.load_sums(False, "linux_aarch64")
    assert arm == {("numpy", "2.4.4"): ["a1"], ("langdetect", "1.0.9"): ["s1"]}  # no x86 file, no PyTorch-index CUDA file
    assert m.load_sums(False, "linux_x86_64")[("numpy", "2.4.4")] == ["x1"]
    assert m.load_sums(False, "linux_riscv64") == {("langdetect", "1.0.9"): ["s1"]}  # unknown: source files only


def test_arm_refuses_the_cu124_torch_and_takes_a_hashed_pypi_torch(tmp_path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "LOCKS", tmp_path)
    (tmp_path / "SHA256SUMS_linux_aarch64.txt").touch()
    lk = {"lock": PARTS["lock"]}
    lines, probs = m.lock_reqs({"torch": "2.6.0+cu124", "click": "8.5.1"}, lk, False, _sums(), "linux_aarch64")
    assert lines == ["click==8.5.1 --hash=sha256:bb"]  # no PyTorch-index line: nothing there is an ARM CUDA file
    assert probs == ["torch==2.6.0+cu124 is a CUDA build from PyTorch's own index with no measured Linux ARM file "
                     "(PyPI's torch 2.6.0 is the CPU build on ARM); this list waits for its move to torch 2.15.0 "
                     "after its certified-sheet comparison (Decision 262)"]
    sums = {("torch", "2.15.0"): ["t15"], ("torchvision", "0.29.2"): ["v29"]}
    lines, probs = m.lock_reqs({"torch": "2.15.0", "torchvision": "0.29.2"}, lk, False, sums, "linux_aarch64")
    assert probs == [] and lines == ["torch==2.15.0 --hash=sha256:t15", "torchvision==0.29.2 --hash=sha256:v29"]
    _, probs = m.lock_reqs({"coremltools": "8.3.0"}, lk, False, sums, "linux_aarch64")
    assert probs == ["coremltools==8.3.0 has no measured hash for Linux ARM"]
    (tmp_path / "SHA256SUMS_linux_aarch64.txt").unlink()
    _, probs = m.lock_reqs({"coremltools": "8.3.0"}, lk, False, sums, "linux_aarch64")
    assert probs == ["coremltools==8.3.0 has no measured hash for Linux ARM "
                     "(locks/SHA256SUMS_linux_aarch64.txt is not in this kit yet)"]


def test_unknown_machine_type_installs_nothing(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    monkeypatch.setattr(m, "PLAT", "linux_riscv64")
    monkeypatch.setattr(m, "build_part", lambda *a, **k: (_ for _ in ()).throw(AssertionError("built on an unknown machine")))
    rc = m.main(["--src", str(tmp_path / "src"), "--envs", str(tmp_path / "envs"), "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 1 and "FAIL  machine type" in out and "linux_riscv64 has no measured hash lists" in out
    assert out.rstrip().splitlines()[-1] == "NESTEGG-PARTS: FAIL 1, HOLD 0, PASS 0"


def test_missing_own_hash_list_is_a_named_fail(tmp_path: Path, monkeypatch, capsys) -> None:
    m = _mod()
    monkeypatch.setattr(m, "PLAT", "linux_aarch64")
    monkeypatch.setattr(m, "LOCKS", tmp_path)
    monkeypatch.setattr(m, "build_part", lambda *a, **k: None)
    monkeypatch.setattr(m, "load_sums", lambda *a, **k: {})
    rc = m.main(["--src", str(tmp_path / "src"), "--envs", str(tmp_path / "envs"), "--only", "atrium", "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 1 and "FAIL  hash list" in out and "SHA256SUMS_linux_aarch64.txt is not in this kit" in out


# ---------------------------------------------------------------- reviewer 3 F1: an x86 measurement never passes on ARM
def test_a_list_measured_on_x86_holds_on_arm(tmp_path, monkeypatch, capsys) -> None:
    for st in ("MATCHED to pod freeze f.txt",
               "MEASURED in proof run 20261122-shard3 (Conclave 0f03c13; this list equals that run's freeze exactly)"):
        rep = _built(tmp_path / "x86" / st[:4], monkeypatch, {"name": "R", "roots": ["conclave_lens_x"]}, st)
        assert (rep.holds, rep.passes, rep.fails) == (0, 1, 0)  # the PC and the x86 pod: unchanged
        rep = _built(tmp_path / "arm" / st[:4], monkeypatch, {"name": "R", "roots": ["conclave_lens_x"]}, st,
                     plat="linux_aarch64")
        assert (rep.holds, rep.passes, rep.fails) == (1, 0, 0), st
    out = capsys.readouterr().out
    assert "list measured on x86 only (MEASURED in proof run 20261122-shard3), not on linux_aarch64" in out
    assert "list measured on x86 only (MATCHED to pod freeze f.txt), not on linux_aarch64" in out


def test_a_non_reader_on_arm_is_measured_by_its_own_tests_there(tmp_path, monkeypatch) -> None:
    part = {"name": "N", "roots": ["conclave_x"]}
    st = "MATCHED to pod freeze f.txt"
    assert _built(tmp_path / "a", monkeypatch, part, st, tools=True, plat="linux_aarch64").passes == 1
    assert _built(tmp_path / "b", monkeypatch, part, st, tools=True, test_rc=1, plat="linux_aarch64").fails == 1
    assert _built(tmp_path / "c", monkeypatch, part, st, plat="linux_aarch64").holds == 1  # no test tools: HOLD


def test_measured_here_counts_x86_and_the_pc_only() -> None:
    m = _mod()
    st = "MEASURED in proof run 20261122-shard3 (this list equals that run's freeze exactly)"
    for plat, want in (("linux_x86_64", True), ("win_amd64", True), ("linux_aarch64", False)):
        m.PLAT = plat
        assert m.measured_here(st) is want and m.measured_here("MATCHED to pod freeze f.txt") is want
        assert m.measured_here("empty on purpose (no outside packages)")  # nothing to measure on any machine
        assert not m.measured_here("RESOLVED TODAY, NOT MEASURED")


def test_engine_and_paddle_side_env_hold_on_arm(tmp_path: Path, monkeypatch, capsys) -> None:
    m, _ = _part(tmp_path, monkeypatch, "")
    (tmp_path / "SHA256SUMS_linux_aarch64.txt").write_text("aa  tool-2.0-py3-none-any.whl\n", encoding="utf-8")
    (tmp_path / "SHA256SUMS_sdist.txt").write_text("", encoding="utf-8")
    (tmp_path / "lists" / "_eng_cli_py3.13.txt").write_text("tool==2.0\n", encoding="utf-8")
    (tmp_path / "LIST_STATUS.txt").write_text("_eng_cli_py3.13.txt: MATCHED to pod freeze f.txt\n", encoding="utf-8")
    m.CFG_LOCK.update(_cfg())
    calls, fake_run = _fake_side_run()
    monkeypatch.setattr(m, "run", fake_run)
    monkeypatch.setattr(m, "base_python", lambda v: ["python3.13"])
    monkeypatch.setattr(m, "env_bin", lambda env, name: tmp_path / "LIST_STATUS.txt")  # any file that exists
    monkeypatch.setattr(m, "locked_install", lambda *a, **k: 0)
    monkeypatch.setattr(m, "PLAT", "linux_aarch64")
    se = {"name": "eng", "python": "3.13", "packages": ["tool==2.0"], "check": ["tool", "--help"]}
    rep = m.Report()
    m.side_envs(rep, {"name": "P", "side_env": se}, tmp_path, tmp_path / "envs", tmp_path / "l", Path("py"))
    out = capsys.readouterr().out
    assert (rep.holds, rep.passes, rep.fails) == (1, 0, 0), out
    assert "HOLD  P engine" in out and "not on linux_aarch64" in out
    m2 = _mod()
    repo, part = _paddle_spoke(tmp_path / "pad")
    calls2, fake2 = _fake_side_run()
    monkeypatch.setattr(m2, "run", fake2)
    monkeypatch.setattr(m2, "base_python", lambda v: ["python3.12"])
    monkeypatch.setattr(m2, "PLAT", "linux_aarch64")
    rep = m2.Report()
    m2.side_envs(rep, part, tmp_path / "pad", tmp_path / "pad" / "envs", tmp_path / "pad" / "log.txt", Path("py"))
    out = capsys.readouterr().out
    assert "HOLD  OcrPaddle side env" in out and "measured on x86 only, not on linux_aarch64" in out
    assert "PASS  OcrPaddle side env" not in out


# --- IN-11 v4 failed on 340 at 16:02 CT 12/16: two bugs the old fakes could not see -------------------------------------
# (1) side_envs read CFG_LOCK["linux_only"], but CFG_LOCK is the whole parts.json, so the key is CFG_LOCK["lock"]["linux_only"]:
#     KeyError at MarkerPdf's side env, every later part never ran. The old tests filled CFG_LOCK with the same wrong flat
#     shape, so they passed. (2) mpire and docling-parse need pywin32 on Windows only; a Linux-measured list leaves it out.


def test_cfg_lock_lookups_use_the_real_parts_json_shape() -> None:
    """Every literal CFG_LOCK["key"] in install_parts.py must be a top-level key of parts.json (the whole file is loaded into it)."""
    import ast
    tree = ast.parse((NESTEGG / "install_parts.py").read_text(encoding="utf-8"))
    keys = [n.slice.value for n in ast.walk(tree) if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
            and n.value.id == "CFG_LOCK" and isinstance(n.slice, ast.Constant)]
    assert keys, "the scan found no CFG_LOCK lookups at all: the guard itself is broken"
    assert [k for k in keys if k not in PARTS] == []
    assert set(PARTS["lock"]) >= {"linux_only", "cuda_local", "windows_extras"}  # and these are what sits one level down


def test_side_env_engine_check_works_on_the_real_parts_json_shape(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    m.CFG_LOCK.clear()
    m.CFG_LOCK.update(PARTS)  # exactly what main() does: the whole parts.json
    body = 'six==1.17.0 \\\n    --hash=sha256:aa\ntriton==3.9.0 ; sys_platform == "linux" \\\n    --hash=sha256:bb\n'
    lists = tmp_path / "locks" / "lists"
    lists.mkdir(parents=True)
    (lists / "_marker_cli_py3.13.txt").write_text("six==1.17.0\ntriton==3.9.0\n")
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    (tmp_path / "src" / "Conclave" / "s").mkdir(parents=True)
    (tmp_path / "src" / "Conclave" / "s" / "engine_requirements.txt").write_text(body)
    part = {"name": "MarkerPdf", "repo": "Conclave", "side_env": {"name": "marker", "python": "3.13", "packages": [],
            "check": ["marker_single", "--help"], "engine_file": "s/engine_requirements.txt"}}
    monkeypatch.setattr(m, "lock_reqs", lambda pins, *a: ([], ["stop"]))
    monkeypatch.setattr(m, "load_sums", lambda win: {})
    for win in (True, False):
        monkeypatch.setattr(m, "WIN", win)
        rep = m.Report()
        m.side_envs(rep, part, tmp_path / "src", tmp_path / "envs", tmp_path / "l", Path("py"))  # must not raise KeyError
        assert "stop" in capsys.readouterr().out  # it got all the way to the lock step


def test_pywin32_is_added_on_windows_only_when_a_dependent_is_listed() -> None:
    m = _mod()
    ex = PARTS["lock"]["windows_extras"]["pywin32"]
    assert ex["when"] == ["mpire", "docling-parse"] and ex["version"] == "312" and len(ex["sha256"]) == 1
    sums = {("mpire", "2.10.2"): ["aa"], ("docling-parse", "5.11.0"): ["bb"], ("six", "1.17.0"): ["cc"]}
    for pins in ({"mpire": "2.10.2"}, {"docling-parse": "5.11.0"}, {"mpire": "2.10.2", "docling-parse": "5.11.0"}):
        lines, probs = m.lock_reqs(pins, PARTS, True, sums)
        assert probs == [] and any(x == f"pywin32==312 --hash=sha256:{ex['sha256'][0]}" for x in lines)
    assert not any(x.startswith("pywin32") for x in m.lock_reqs({"six": "1.17.0"}, PARTS, True, sums)[0])
    assert not any(x.startswith("pywin32") for x in m.lock_reqs({"mpire": "2.10.2"}, PARTS, False, sums)[0])  # Linux never gets it
    assert "pywin32" not in {k[0] for k in sums}  # the shared sums dict passed in is not changed
    # a pywin32 the list itself already pins is left alone
    lines, _ = m.lock_reqs({"mpire": "2.10.2", "pywin32": "311"}, PARTS, True, {**sums, ("pywin32", "311"): ["zz"]})
    assert [x for x in lines if x.startswith("pywin32")] == ["pywin32==311 --hash=sha256:zz"]


def test_docling_locks_on_windows_with_pywin32_and_pip_check_would_find_nothing_missing() -> None:
    m = _mod()
    m.CFG_LOCK.clear()
    m.CFG_LOCK.update(PARTS)
    part = next(p for p in PARTS["parts"] if p["name"] == "Docling")
    pins = m.read_list(NESTEGG / "locks" / "lists" / f"Docling_py{part['python']}.txt")
    assert pins["mpire"] == "2.10.2" and pins["docling-parse"] == "5.11.0" and "pywin32" not in pins
    lines, probs = m.lock_reqs(pins, PARTS, True, m.load_sums(True))
    assert not any("pywin32" in p for p in probs)
    assert any(x.startswith("pywin32==312 --hash=sha256:c53e878d") for x in lines)


def test_every_windows_only_dependency_of_the_real_lists_is_covered() -> None:
    """The IN-11 v4 pip-check finds (12/16, from PyPI metadata of every pinned package, Windows + the list's Python):
    Docling mpire/docling-parse -> pywin32, FormulaLens pix2tex -> pyreadline3, HtrHosted + launcher keyring ->
    pywin32-ctypes, MinerU pytest -> colorama. Each must come out of lock_reqs on Windows with a measured hash."""
    import re
    m = _mod()
    sums = m.load_sums(True)
    want = {"Docling_py3.13.txt": "pywin32", "FormulaLens_py3.13.txt": "pyreadline3", "HtrHosted_py3.13.txt": "pywin32-ctypes",
            "launcher_py3.13.txt": "pywin32-ctypes", "MinerU_py3.13.txt": "colorama"}
    for lst, pkg in want.items():
        pins = m.read_list(NESTEGG / "locks" / "lists" / lst)
        lines, probs = m.lock_reqs(pins, PARTS, True, sums)
        assert not [p for p in probs if pkg in p], (lst, probs)
        assert any(re.match(rf"{re.escape(pkg)}==\S+ --hash=sha256:[0-9a-f]{{64}}", x) for x in lines), (lst, pkg)
        assert not any(x.startswith(pkg + "==") for x in m.lock_reqs(pins, PARTS, False, m.load_sums(False))[0]
                       if pkg in ("pywin32", "pyreadline3", "pywin32-ctypes"))  # never on Linux


def test_windows_extras_entries_are_complete() -> None:
    for n, x in PARTS["lock"]["windows_extras"].items():
        assert x["version"] and x["when"] and x["why"], n
        if n != "colorama":  # colorama's hash is in the saved Windows hash file; the rest carry their own, with the source
            assert x["sha256"] and all(len(h) == 64 and set(h) <= set("0123456789abcdef") for h in x["sha256"]), n
            assert x["source"].startswith("https://pypi.org/project/") and x["file"].endswith(".whl"), n


def test_scratch_env_puts_pip_cache_and_temp_on_the_install_volume_without_touching_settings(tmp_path) -> None:
    """IN-11 (E: install): pip's cache and temp go under the install root, process-only, never over a value the person
    set, and never HF_HOME (an in-process-only HF_HOME would hide the installed models from the readers at run time)."""
    m = _mod()
    env = {"TEMP": "D:\\mine"}
    done = m.scratch_env(tmp_path, env)
    assert env["PIP_CACHE_DIR"] == str(tmp_path / "cache" / "pip") and env["TMP"] == env["TMPDIR"] == str(tmp_path / "tmp")
    assert env["TEMP"] == "D:\\mine" and "TEMP" not in done            # the person's own value wins
    assert (tmp_path / "cache" / "pip").is_dir() and (tmp_path / "tmp").is_dir()
    assert "HF_HOME" not in env and "HF_HUB_CACHE" not in env
    assert m.scratch_env(tmp_path, env) == {}                          # second call: nothing changes
    dry = tmp_path / "dry"
    m.scratch_env(dry, {}, make=False)
    assert not dry.exists()                                            # a dry run creates no folder


# ---------------------------------------------------------------- IN-11 v6c failure (12/17): Hello guard, test names, exFAT, lists
def test_parts_tests_run_verbose_with_the_no_hello_guard() -> None:
    m = _mod()
    cmd = m.pytest_cmd("py", ["-p", "no:pytest-qt"])
    assert cmd[:3] == ["py", "-m", "pytest"] and "-v" in cmd and cmd[cmd.index("adastra_nohello") - 1] == "-p" and cmd[-1] == "tests"
    env = m.pytest_env()
    assert str(NESTEGG / "guards") in env["PYTHONPATH"].split(os.pathsep) and env["PYTHONFAULTHANDLER"] == "1"
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    assert src.count("pytest_cmd(") >= 2 and '"-m", "pytest"' in src and src.count('"-m", "pytest"') == 1  # one place builds it


def test_no_hello_guard_refuses_both_windows_hello_doors(monkeypatch) -> None:
    import sys
    import types
    spec = importlib.util.spec_from_file_location("adastra_nohello", NESTEGG / "guards" / "adastra_nohello.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    hello = types.ModuleType("obsidian.hello")
    hello._WinNCrypt = object
    fido = types.ModuleType("fido2.client.windows")
    fido.WindowsClient = object
    for name, mod in (("obsidian", types.ModuleType("obsidian")), ("obsidian.hello", hello), ("fido2", types.ModuleType("fido2")),
                      ("fido2.client", types.ModuleType("fido2.client")), ("fido2.client.windows", fido)):
        monkeypatch.setitem(sys.modules, name, mod)
    g.install()
    assert hello._WinNCrypt is not object and fido.WindowsClient is not object
    for door in (hello._WinNCrypt, fido.WindowsClient):
        with pytest.raises(g.HelloRefused, match="Windows Hello is switched off"):
            door()
        try:
            door()
        except Exception:                 # a handler like obsidian's own RecoveryError one must NOT catch the refusal
            pytest.fail("the refusal was swallowed by except Exception")
        except BaseException:
            pass
    assert len(g.REFUSALS) == 4


def test_no_hello_guard_is_harmless_where_the_libraries_are_absent() -> None:
    spec = importlib.util.spec_from_file_location("adastra_nohello", NESTEGG / "guards" / "adastra_nohello.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    g.install()                      # neither library present in the test environment: no error


def test_scratch_env_turns_symlinks_off_only_on_a_volume_without_them(tmp_path, monkeypatch) -> None:
    """IN-11 v6c: the first model download on exFAT E: died with [WinError 1]; process-only, never over the person's value."""
    m = _mod()
    monkeypatch.setattr(m, "_volume_without_symlinks", lambda root: True)
    env = {"HF_HUB_DISABLE_SYMLINKS_WARNING": "0"}
    done = m.scratch_env(tmp_path, env)
    assert env["HF_HUB_DISABLE_SYMLINKS"] == "1" and done["HF_HUB_DISABLE_SYMLINKS"] == "1"
    assert env["HF_HUB_DISABLE_SYMLINKS_WARNING"] == "0"            # the person's own value wins
    monkeypatch.setattr(m, "_volume_without_symlinks", lambda root: False)
    env2: dict = {}
    m.scratch_env(tmp_path, env2)
    assert "HF_HUB_DISABLE_SYMLINKS" not in env2                     # NTFS: untouched
    assert "HF_HOME" not in env and "HF_HOME" not in env2


def test_volume_check_is_false_off_windows(tmp_path) -> None:
    if os.name != "nt":
        assert _mod()._volume_without_symlinks(tmp_path) is False


def test_apexbridge_and_launcher_lists_carry_what_pip_check_wants() -> None:
    """IN-11 v6c: 'conclave-lensrunner requires packaging' (apexbridge) and launcher's tzdata (Windows)."""
    for sub in ("lists", "candidates/torch215"):
        ap = (LOCKS / sub / "apexbridge_py3.13.txt").read_text(encoding="utf-8")
        la = (LOCKS / sub / "launcher_py3.13.txt").read_text(encoding="utf-8")
        assert any(x.startswith("packaging==") for x in ap.splitlines()), sub
        assert any(x.startswith("tzdata==") for x in la.splitlines()), sub


def test_a_test_that_swallows_the_hello_refusal_still_fails(tmp_path) -> None:
    """R3b concern on #136: even a bare except in the code under test cannot turn a Hello reach into a pass."""
    import subprocess
    import sys
    (tmp_path / "obsidian").mkdir()
    (tmp_path / "obsidian" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "obsidian" / "hello.py").write_text("class _WinNCrypt:\n    pass\n", encoding="utf-8")
    (tmp_path / "test_x.py").write_text(
        "import obsidian.hello as h\n\ndef test_swallowed():\n    try:\n        h._WinNCrypt()\n    except BaseException:\n        pass\n\n"
        "def test_clean():\n    assert True\n", encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(NESTEGG / "guards"), str(tmp_path)]))
    r = subprocess.run([sys.executable, "-m", "pytest", "-p", "adastra_nohello", "-p", "no:cacheprovider", "-q", "test_x.py"],
                       cwd=tmp_path, env=env, capture_output=True, text=True)
    assert "1 failed, 1 passed" in r.stdout and "swallowed the refusal" in r.stdout, r.stdout


# ---------------------------------------------------------------- IN-11 v6f failure (12/17): console control events, exFAT symlink temp
def test_a_parts_tests_get_their_own_console_so_a_ctrl_break_cannot_reach_the_installer(monkeypatch, tmp_path) -> None:
    m = _mod()
    seen = []

    def fake_subprocess_run(cmd, **kw):
        seen.append(kw)
        return __import__("types").SimpleNamespace(returncode=0)

    monkeypatch.setattr(m.subprocess, "run", fake_subprocess_run)
    log = tmp_path / "l.txt"
    monkeypatch.setattr(m, "WIN", True)
    assert m.run(["x"], log, isolate=True) == 0
    assert seen[-1]["creationflags"] == 0x08000000 | 0x00000200      # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    assert "[own console]" in log.read_text(encoding="utf-8")
    m.run(["x"], log)
    assert "creationflags" not in seen[-1]                           # every other command is unchanged
    monkeypatch.setattr(m, "WIN", False)
    m.run(["x"], log, isolate=True)
    assert "creationflags" not in seen[-1]                           # the flags exist only on Windows
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    assert "env=pytest_env(envs.parent), isolate=True)" in src       # the one place a part's tests run


def test_the_test_run_temp_moves_off_a_volume_that_cannot_make_symlinks(monkeypatch, tmp_path) -> None:
    m = _mod()
    local = tmp_path / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(m, "WIN", True)
    monkeypatch.setattr(m, "_volume_without_symlinks", lambda root: True)
    env = m.pytest_env(tmp_path / "root")
    want = str(local / "Temp" / "adastra-in11-pytest")
    assert env["TEMP"] == env["TMP"] == env["TMPDIR"] == want and Path(want).is_dir()
    monkeypatch.setattr(m, "_volume_without_symlinks", lambda root: False)
    assert m.pytest_env(tmp_path / "root").get("TEMP") != want       # a volume with symlinks keeps its own temp
    assert "adastra-in11-pytest" not in m.pytest_env().get("TEMP", "")


def _also_runs_run(tmp_path, monkeypatch, capsys, rcs: dict[str, int]):
    import subprocess
    m = _mod()
    lists = tmp_path / "locks" / "lists"
    lists.mkdir(parents=True)
    (lists / "_te.txt").write_text("click==8.5.1\n")
    monkeypatch.setattr(m, "LOCKS", tmp_path / "locks")
    monkeypatch.setattr(m, "load_sums", lambda win: _sums())
    m.CFG_LOCK.update({"lock": PARTS["lock"]})
    _stub_build_tools(m, monkeypatch)
    repo = tmp_path / "repo"
    for d in ("spoke", "other"):
        (repo / d / "tests").mkdir(parents=True)
    ran = []
    def fake_run(cmd, log, cwd=None, env=None, isolate=False):
        if cmd[1:3] == ["-m", "venv"]:
            m.env_python(Path(cmd[3])).parent.mkdir(parents=True, exist_ok=True)
            return 0
        if "pytest" in cmd:
            ran.append(Path(cwd).name)
            return rcs[Path(cwd).name]
        return 0
    monkeypatch.setattr(m, "run", fake_run)
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])
    monkeypatch.setattr(m, "closure", lambda r, roots: ["-e", str(r / "spoke")])
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    part = {"name": "P", "roots": ["spoke"], "python": "3.13", "test_env": {"list": "_te.txt", "roots": ["spoke"]},
            "also_runs": {"other": "label"}}
    (tmp_path / "envs" / "_logs").mkdir(parents=True)
    m.own_tests(m.Report(), part, repo, Path("main_py"), tmp_path / "envs", tmp_path / "l", "done", "status")
    return ran, capsys.readouterr().out


def test_also_runs_suites_are_run_and_counted(tmp_path, monkeypatch, capsys) -> None:
    ran, out = _also_runs_run(tmp_path, monkeypatch, capsys, {"spoke": 0, "other": 0})
    assert ran == ["spoke", "other"]
    assert "PASS  P" in out and "2 suites: spoke, other" in out


def test_a_failing_first_suite_does_not_hide_the_also_runs_suite_and_the_part_fails(tmp_path, monkeypatch, capsys) -> None:
    ran, out = _also_runs_run(tmp_path, monkeypatch, capsys, {"spoke": 1, "other": 0})
    assert ran == ["spoke", "other"]
    assert "FAIL  P" in out and "PASS  P" not in out


def test_an_also_runs_suite_that_fails_fails_the_part(tmp_path, monkeypatch, capsys) -> None:
    ran, out = _also_runs_run(tmp_path, monkeypatch, capsys, {"spoke": 0, "other": 2})
    assert "FAIL  P" in out and "failing: other" in out and "PASS  P" not in out


# ---------------------------------------------------------------- R3b IN-11 v6h B1: no key-named variable reaches a child
def test_key_named_variables_never_reach_a_childs_environment(tmp_path, monkeypatch) -> None:
    import sys
    m = _mod()
    fakes = {"ANTHROPIC_API_KEY": "x", "HF_TOKEN": "x", "RUNPOD_API_KEY": "x", "GITHUB_TOKEN": "x", "GH_TOKEN": "x", "MY_SERVICE_PASSWORD": "x"}
    for k, v in fakes.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ADASTRA_ORDINARY", "kept")
    assert not (set(fakes) & set(m.pytest_env()))              # a part's tests (the live_api suites) never see one
    assert m.pytest_env()["ADASTRA_ORDINARY"] == "kept"
    probe = "import os,sys;sys.stdout.write(','.join(sorted(k for k in os.environ if k in %r or k=='ADASTRA_ORDINARY')))" % (sorted(fakes),)
    for passed in (None, dict(os.environ)):                    # run() strips both the inherited and the passed environment
        log = tmp_path / ("run_%s.log" % (passed is None))
        assert m.run([sys.executable, "-c", probe], log, env=passed) == 0
        assert log.read_text(encoding="utf-8").strip().endswith("ADASTRA_ORDINARY")
    assert m.strip_key_vars({"PATH": "p", "SESSIONNAME": "s", "SSH_AUTH_SOCK": "x", "apikey": "x"}) == {"PATH": "p", "SESSIONNAME": "s"}


def test_the_no_implicit_token_switch_survives_the_key_strip_by_exact_name_and_value(tmp_path, monkeypatch) -> None:
    """IN-11 v6l (R3j): HF_HUB_DISABLE_IMPLICIT_TOKEN holds the word TOKEN but is the switch that stops huggingface_hub sending a
    token file; it is kept by EXACT name and only with the value 1. A longer name, a prefix, or another value is still stripped."""
    import sys
    m = _mod()
    sw = "HF_HUB_DISABLE_IMPLICIT_TOKEN"
    assert m.strip_key_vars({sw: "1", "PATH": "p"}) == {sw: "1", "PATH": "p"}
    if os.name == "nt":
        assert m.strip_key_vars({sw.lower(): "1"}) == {sw.lower(): "1"}              # Windows names are case-insensitive
    assert m.strip_key_vars({sw: "0", "PATH": "p"}) == {sw: "0", "PATH": "p"}         # 4C: the strip keeps the exact name; the child env then FORCES the value (below)
    assert m.strip_key_vars({sw + "_EXTRA": "1", "X" + sw: "1", "HF_TOKEN": "1"}) == {}
    monkeypatch.setenv(sw, "1")
    monkeypatch.setenv("HF_TOKEN", "x")
    assert m.pytest_env()[sw] == "1" and "HF_TOKEN" not in m.pytest_env()           # a part's tests keep the switch
    probe = "import os,sys;sys.stdout.write(os.environ.get(%r,'MISSING')+'/'+('HF_TOKEN' in os.environ and 'LEAK' or 'clean'))" % (sw,)
    log = tmp_path / "run.log"
    assert m.run([sys.executable, "-c", probe], log) == 0                            # run() children keep it too
    assert log.read_text(encoding="utf-8").strip().endswith("1/clean")
    monkeypatch.setenv(sw, "0")
    assert m.pytest_env()[sw] == "1"                                                  # an inherited value is never used: we set 1


def test_settings_dir_child_sees_the_override_variable_the_manifest_names(tmp_path: Path, monkeypatch) -> None:
    """R3j on #199 (B1): the allow-list must not hide surya's MODEL_CACHE_DIR / marker's FONT_DIR from the child that computes the
    folder, or the installer places and checks checkpoints in the default folder while the reader looks in the user's one."""
    import subprocess
    m = _mod()
    man = json.loads((Path(m.HERE) / "models_pinned.json").read_text(encoding="utf-8"))
    sds = [mm["settings_dir"] for rd in man["readers"].values() for mm in rd["models"].values() if mm.get("settings_dir")]
    assert {n for sd in sds for n in sd.get("env_names", [])} == {"MODEL_CACHE_DIR", "FONT_DIR"}   # both real entries name theirs
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp_path / "envs" / "_marker_cli")], check=True)
    monkeypatch.setenv("MODEL_CACHE_DIR", "/elsewhere/models")
    monkeypatch.setenv("FONT_DIR", "/elsewhere/fonts")
    monkeypatch.setenv("UNRELATED_NAME", "/nope")
    log = tmp_path / "log.txt"
    probe = "import os;print(os.environ.get('MODEL_CACHE_DIR','unset')+'|'+os.environ.get('FONT_DIR','unset')+'|'+os.environ.get('UNRELATED_NAME','unset'))"
    for sd in sds:                                   # the real entries' env_names, with a probe in place of the library call
        want = {"MODEL_CACHE_DIR": "/elsewhere/models|unset|unset", "FONT_DIR": "unset|/elsewhere/fonts|unset"}[sd["env_names"][0]]
        assert m._settings_dir(tmp_path / "envs", dict(sd, code="print(%r)" % "x") , log) is not None
        got = m._settings_dir(tmp_path / "envs", dict(sd, code=probe), log)
        assert str(got).replace("\\", "/") == want, (sd["env_names"], got)
    nonames = {"env": "_marker_cli", "code": probe}                                    # an entry naming nothing gets nothing
    assert str(m._settings_dir(tmp_path / "envs", nonames, log)) == "unset|unset|unset"


_FULL = "MEASURED in proof run r1 (x86 pod; this list equals that run's freeze exactly)"


@pytest.mark.parametrize("status,plat,want", [
    (_FULL, "win_amd64", "PASS"),                                     # IN-11 v6l rows 2 and 3: was HOLD
    ("MATCHED to pod freeze f.txt", "win_amd64", "PASS"),
    ("MEASURED, partly; this list equals that run's freeze exactly", "win_amd64", "HOLD"),  # only the full form counts
    ("RESOLVED TODAY, NOT MEASURED", "win_amd64", "HOLD"),
    (_FULL, "linux_aarch64", "HOLD"),                                 # measured on x86 only
])
def test_side_env_passes_on_a_measured_list_as_well_as_a_matched_one(tmp_path, monkeypatch, capsys, status, plat, want) -> None:
    """Decision 80: MEASURED (full form) and MATCHED are equivalent for passing, for a side environment too."""
    m = _mod()
    monkeypatch.setattr(m, "PLAT", plat)
    locks = tmp_path / "locks"
    (locks / "lists").mkdir(parents=True)
    (locks / "lists" / "_eng_cli_py3.13.txt").write_text("tool==2.0\n", encoding="utf-8")
    (locks / "LIST_STATUS.txt").write_text(f"_eng_cli_py3.13.txt: {status}\n", encoding="utf-8")
    monkeypatch.setattr(m, "LOCKS", locks)
    monkeypatch.setattr(m, "base_python", lambda v: ["py"])
    monkeypatch.setattr(m, "run", lambda *a, **k: 0)
    monkeypatch.setattr(m, "lock_reqs", lambda *a: (["tool==2.0 --hash=sha256:aa"], []))
    monkeypatch.setattr(m, "load_sums", lambda win: {})
    monkeypatch.setattr(m, "locked_install", lambda *a: False)
    exe = m.env_bin(tmp_path / "envs" / "_eng_cli", "tool")
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    se = {"name": "eng", "python": "3.13", "packages": ["tool==2.0"], "check": ["tool", "--help"]}
    rep = m.Report()
    m.side_envs(rep, {"name": "P", "side_env": se}, tmp_path, tmp_path / "envs", tmp_path / "l", Path("py"))
    out = capsys.readouterr().out
    assert rep.fails == 0 and (rep.passes, rep.holds) == ((1, 0) if want == "PASS" else (0, 1)), out


# ---------------------------------------------------------------- SET-10/14: locked build tools, no build isolation
def _record_calls(tmp_path: Path, monkeypatch, fail_at: str = ""):
    m = _mod()
    calls: list[list[str]] = []

    def fake_run(cmd, log, **k):
        calls.append([str(c) for c in cmd])
        return 1 if fail_at and fail_at in calls[-1] else 0
    monkeypatch.setattr(m, "run", fake_run)
    monkeypatch.setattr(m, "CFG_LOCK", PARTS)
    monkeypatch.setattr(m, "PLAT", "linux_x86_64")
    monkeypatch.setattr(m, "WIN", False)
    monkeypatch.setattr(m, "saved_wheelhouse", lambda *a: (None, False))
    return m, calls


def test_source_is_built_with_the_locked_tools_first_and_no_build_isolation(tmp_path: Path, monkeypatch) -> None:
    m, calls = _record_calls(tmp_path, monkeypatch)
    step, used = m.install_with_source(Path("py"), "3.13", ["a==1 --hash=sha256:ff"], tmp_path / "l.txt",
                                       ["-e", "src"], tmp_path / "x.log")
    assert step == "" and used == "packaging 26.3, setuptools 84.2.1, wheel 0.48.0"
    tools, lst, source, cleanup = calls
    assert "--require-hashes" in tools and tools[-1].endswith("l.buildtools.txt")
    text = (tmp_path / "l.buildtools.txt").read_text(encoding="utf-8")
    for pin in ("setuptools==84.2.1", "wheel==0.48.0", "packaging==26.3"):
        assert pin in text
    assert "--require-hashes" in lst and "--no-build-isolation" in lst
    assert source[-2:] == ["-e", "src"]
    for flag in ("--no-build-isolation", "--check-build-dependencies", "--no-index", "--no-deps"):
        assert flag in source, flag
    assert cleanup[3:] == ["uninstall", "-y", "packaging", "setuptools", "wheel"]


def test_a_build_tool_the_parts_list_carries_is_kept_and_named_at_the_lists_version(tmp_path: Path, monkeypatch) -> None:
    m, calls = _record_calls(tmp_path, monkeypatch)
    step, used = m.install_with_source(Path("py"), "3.13", ["setuptools==78.1.0 --hash=sha256:ff"],
                                       tmp_path / "l.txt", ["-e", "src"], tmp_path / "x.log")
    assert step == "" and "setuptools 78.1.0" in used
    assert calls[-1][3:] == ["uninstall", "-y", "packaging", "wheel"]


def test_no_source_is_built_when_the_build_tools_cannot_be_installed(tmp_path: Path, monkeypatch) -> None:
    m, calls = _record_calls(tmp_path, monkeypatch, fail_at="--require-hashes")
    step, why = m.install_with_source(Path("py"), "3.13", [], tmp_path / "l.txt", ["-e", "src"], tmp_path / "x.log")
    assert step == "tools" and "could not be installed" in why and len(calls) == 1
    step, why = m.install_with_source(Path("py"), "3.99", [], tmp_path / "l.txt", ["-e", "src"], tmp_path / "x.log")
    assert step == "tools" and "not locked" in why and len(calls) == 1


def test_every_list_with_a_source_package_is_installed_where_the_build_tools_are() -> None:
    """A source (sdist) pin in a list installed without the build tools would make pip fetch a backend unhashed."""
    m = _mod()
    sdists = {m._dist_ver(ln.split()[1]) for ln in (LOCKS / "SHA256SUMS_sdist.txt").read_text(encoding="utf-8").splitlines()}
    with_tools = {f"{p['name']}_py{p['python']}.txt" for p in PARTS["parts"]}
    with_tools |= {p["test_env"]["list"] for p in PARTS["parts"] if p.get("test_env")}
    with_tools |= {p["share_test_env"]["list"] for p in PARTS["parts"] if p.get("share_test_env")}  # same installer path
    with_tools |= {"votingengine_beta_py3.13.txt"}
    for f in (LOCKS / "lists").iterdir():
        if f.name not in with_tools:
            assert not sdists & set((m.read_list(f) or {}).items()), f.name


def test_a_spoke_file_that_disagrees_with_the_saved_list_is_refused_per_platform(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setattr(m, "CFG_LOCK", PARTS)
    part = {"name": "OcrPaddle", "spoke_side_env": {"python": "3.12"}}
    listed = _spoke_side_file()
    req = tmp_path / "engine_requirements.txt"
    req.write_text(listed, encoding="utf-8")
    assert m.side_list_problem(part, req, False) is None and m.side_list_problem(part, req, True) is None
    assert m.platform_pins(req, True)["protobuf"] == "3.20.2" and m.platform_pins(req, False)["protobuf"] == "7.36.2"
    req.write_text(listed.replace("protobuf==3.20.2", "protobuf==7.36.2"), encoding="utf-8")
    assert "protobuf" in m.side_list_problem(part, req, True) and m.side_list_problem(part, req, False) is None
    req.write_text(listed.replace('sys_platform == "win32"', 'platform_system == "Windows"'), encoding="utf-8")
    assert "marker not understood" in m.side_list_problem(part, req, True)

"""Decision 118: the named (part, vendored obsidian module) pairs the import probe may leave unprobed.
The negative controls run probe() itself, with a real child process in a scratch environment."""
from __future__ import annotations

import importlib.util
import venv
from pathlib import Path

import pytest

NE = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
ABSENT = "absent_pkg_d118"

_SHARE = ["burnin", "detect", "original", "protect", "routes", "share", "text", "vault"]
_SEALED = ["kdf", "store", "unlock", "sealed_runs"]
_PINNED = {
    **{p: _SHARE + ["versions"] + _SEALED for p in (
        "ColPaliVerify", "HtrHosted", "Adjudicator", "VisionClaude", "votingengine", "documentprofiler", "positional_match")},
    **{p: _SHARE + ["versions"] for p in (
        "harness_adapters", "apexbridge", "reviewconsole", "observatory", "stage1_triage", "observatory_triage",
        "vendor_obsidian", "sequoia_bridge", "launcher")},
    **{p: ["detect"] for p in ("claimclassifier", "contracts", "e2e_regression", "htr_calibration")},
    "workbench": _SHARE,
}


def _mod():
    spec = importlib.util.spec_from_file_location("install_parts_d118", NE / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_list_is_exactly_what_was_approved() -> None:
    got = _mod().VENDORED_SKIPS["pairs"]
    assert {p: sorted(v) for p, v in got.items()} == {p: sorted(f"obsidian.{x}" for x in v) for p, v in _PINNED.items()}
    assert sum(map(len, got.values())) == 184


@pytest.fixture(scope="module")
def env(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("env")
    venv.create(d, with_pip=False)
    return d


def _run(tmp_path: Path, env: Path, app: dict[str, str], *, part: str = "p", deps: str = "obsidian>=0.1",
         pairs: list[str] | None = None, vendor: dict[str, str] | None = None, lock: list[str] | None = None):
    """A repo with one app distribution and the vendored copy, installed by a .pth, then probe() on it."""
    m = _mod()
    files = {"__init__.py": "", "egress.py": "import json\n", "detect.py": "",
             "vault.py": f"import {ABSENT}\n", "share.py": "from obsidian import vault\n"}
    files.update(vendor or {})
    repo = tmp_path / "repo"
    for name, dist, dependencies, sources in (
            ("conclave_app", "conclave-app", [deps], {f"app/{k}": v for k, v in {"__init__.py": "", **app}.items()}),
            ("conclave_vendor_obsidian", "obsidian", [], {f"obsidian/{k}": v for k, v in files.items()})):
        for rel, text in sources.items():
            f = repo / name / "src" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        (repo / name / "pyproject.toml").write_text(f'[project]\nname = "{dist}"\ndependencies = {dependencies!r}\n')
    py = m.env_python(env)
    site = next(env.rglob("site-packages"))
    (site / "d118.pth").write_text(f"{repo / 'conclave_app' / 'src'}\n{repo / 'conclave_vendor_obsidian' / 'src'}\n")
    if pairs is not None:
        m.VENDORED_SKIPS["pairs"] = {part: pairs}
    if lock is not None:  # a scratch lock list; otherwise the part's real one under tools/nestegg/locks
        (tmp_path / "locks" / "lists").mkdir(parents=True)
        (tmp_path / "locks" / "lists" / f"{part}_py3.13.txt").write_text("".join(f"{x}\n" for x in lock))
        m.LOCKS = tmp_path / "locks"
    rows: list[tuple[str, str, str]] = []
    rep = m.Report()
    keep = rep.row
    rep.row = lambda s, w, d: (rows.append((s, w, d)), keep(s, w, d))[1]
    m.probe(rep, {"name": part, "roots": ["conclave_app"], "python": "3.13"}, repo, py, set(), tmp_path / "log")
    return rows


def _fails(rows) -> str:
    return "\n".join(f"{w}: {d}" for s, w, d in rows if s == "FAIL")


LISTED = ["obsidian.vault", "obsidian.share"]


def test_unreached_listed_modules_are_left_out_and_named(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {"a.py": "from obsidian import egress\n"}, pairs=LISTED, lock=["jsonschema==1"],
                vendor={"vault.py": "import pykeepass\n"})
    assert not _fails(rows) and any(s == "PASS" for s, _, _ in rows)
    left = [d.split(":")[0] for s, w, d in rows if s == "INFO" and w == "p not probed"]
    assert left == ["obsidian.share", "obsidian.vault"]
    assert ("INFO", "p outside packages not checked", "pykeepass") in rows


def test_an_unlisted_module_is_probed(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {}, pairs=["obsidian.share"])
    assert "obsidian.vault" in _fails(rows)


@pytest.mark.parametrize("app, vendor", [
    ({"a.py": "def f():\n    from obsidian.share import x\n"}, {}),                     # lazy, through another module
    ({"a.py": "def f():\n    from obsidian import vault\n"}, {}),
    ({"a.py": "from obsidian import egress\n"}, {"egress.py": "def f():\n    from . import vault\n"}),     # relative
    ({"a.py": "import obsidian.egress\n"}, {"__init__.py": "def f():\n    from obsidian import vault\n"}),  # parent
    ({"a.py": "CMD = ['-m', 'obsidian.vault']\n"}, {}),                                  # a string naming the module
], ids=["lazy-share", "lazy-vault", "relative", "parent", "string"])
def test_a_reached_module_fails_when_its_package_is_absent(tmp_path: Path, env: Path, app, vendor) -> None:
    rows = _run(tmp_path, env, app, pairs=LISTED, vendor=vendor)
    assert "obsidian.vault" in _fails(rows) and ABSENT in _fails(rows)


def test_an_installed_extra_is_never_left_out(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {}, deps="obsidian[share]>=0.1", pairs=LISTED)
    assert "obsidian.vault" in _fails(rows)


def test_the_vendored_part_probes_the_sealed_modules_it_installs() -> None:
    m = _mod()
    sealed = set(m.VENDORED_SKIPS["extra_modules"]["sealed"])
    assert sealed == {f"obsidian.{x}" for x in _SEALED + ["factors", "hello"]}
    assert not sealed & set(m.VENDORED_SKIPS["pairs"]["vendor_obsidian"])
    dirs = [Path("x") / "conclave_vendor_obsidian"]
    assert m.vendored_extras(dirs, ["-e", "x/conclave_vendor_obsidian[sealed]"]) == {"sealed"}


@pytest.mark.parametrize("app, vendor", [
    ({"a.py": "def (:\n"}, {}),
    ({"a.py": "from obsidian import egress\n"}, {"egress.py": "def (:\n"}),
], ids=["own-file", "vendored-file"])
def test_a_walk_error_fails_and_probes_everything(tmp_path: Path, env: Path, app, vendor) -> None:
    rows = _run(tmp_path, env, app, pairs=LISTED, vendor=vendor)
    assert "p skip check" in _fails(rows) and "obsidian.vault" in _fails(rows)


def test_a_vendored_folder_with_no_modules_is_a_walk_error(tmp_path: Path) -> None:
    m = _mod()
    (tmp_path / "conclave_vendor_obsidian" / "src").mkdir(parents=True)
    with pytest.raises(ValueError, match="no modules found"):
        m.vendored_reached([tmp_path / "conclave_vendor_obsidian"], set())


def test_workbench_share_after_conclave_3951_still_fails(tmp_path: Path, env: Path) -> None:
    """S7: the real list leaves Workbench's share modules out only until Workbench imports them (dantes_share.py's
    lazy imports). Its packages are not installed, so the rows FAIL: that choice is its own decision."""
    names = sorted({x for v in _PINNED.values() for x in v} - set(_SEALED))
    vendor = {f"{x}.py": f"import {ABSENT}\n" for x in names}
    code = ("def open_flow():\n    from obsidian.share import ShareFlow\n    from obsidian.vault import Vault\n\n"
            "def load_ner():\n    from obsidian.detect import Ner\n")
    before = _run(tmp_path / "before", env, {}, part="workbench", vendor=vendor)
    left = [d.split(":")[0] for s, w, d in before if w == "workbench not probed"]
    assert {f"obsidian.{x}" for x in _SHARE} <= set(left)
    after = _run(tmp_path / "after", env, {"dantes_share.py": code}, part="workbench", vendor=vendor)
    failed = _fails(after)
    assert all(f"obsidian.{x}" in failed for x in ("share", "vault", "detect"))


@pytest.mark.parametrize("part, name, module", [
    ("reviewconsole", "pdfminer", "routes"),
    ("observatory_triage", "pdfminer", "routes"),
    ("contracts", "spacy", "detect"),
], ids=["reviewconsole-pdfminer", "observatory_triage-pdfminer", "contracts-spacy"])
def test_a_package_the_parts_lock_list_installs_still_fails_when_absent(tmp_path: Path, env: Path, part, name, module) -> None:
    """The module stays unprobed, but the part's real lock list installs the package, so its import is still checked."""
    rows = _run(tmp_path, env, {}, part=part, pairs=[f"obsidian.{module}"],
                vendor={f"{module}.py": f"def f():\n    import {name}\n"})
    assert ("INFO", f"{part} not probed") in [(s, w) for s, w, _ in rows]
    assert f"{part} import: {name}: ModuleNotFoundError" in _fails(rows)


def test_a_package_the_lock_list_does_not_install_is_left_out(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {}, pairs=["obsidian.routes"], lock=["jsonschema==1"],
                vendor={"routes.py": "def f():\n    import pdfminer\n"})
    assert ("INFO", "p outside packages not checked", "pdfminer") in rows and "pdfminer" not in _fails(rows)


def test_without_a_lock_list_or_a_known_name_the_package_stays_checked(tmp_path: Path) -> None:
    m = _mod()
    assert m.installed_by_list({"name": "no_such_part", "python": "3.13"}, ["pdfminer"]) == ["pdfminer"]
    assert m.installed_by_list({"name": "reviewconsole", "python": "3.13"}, ["a_new_name", "pikepdf"]) == ["a_new_name"]


def test_an_unparsable_unreached_vendored_module_fails_and_probes_everything(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {"a.py": "from obsidian import egress\n"}, pairs=LISTED,
                vendor={"never_imported.py": "def (:\n"})
    assert "p skip check" in _fails(rows) and "never_imported" in _fails(rows) and "obsidian.vault" in _fails(rows)


def test_the_share_extra_covers_every_listed_share_module() -> None:
    m = _mod()
    assert {f"obsidian.{x}" for x in _SHARE + ["versions"]} <= set(m.VENDORED_SKIPS["extra_modules"]["share"])


def test_a_module_imported_by_an_installed_extras_module_is_probed(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {}, deps="obsidian[sealed]>=0.1", pairs=["obsidian.vault"],
                vendor={"unlock.py": "from obsidian import vault\n"})
    assert "obsidian.vault" in _fails(rows)


def test_a_listed_module_that_became_a_package_is_probed(tmp_path: Path, env: Path) -> None:
    rows = _run(tmp_path, env, {}, pairs=["obsidian.routes"],
                vendor={"routes/__init__.py": "", "routes/new.py": f"import {ABSENT}\n"})
    assert "obsidian.routes.new" in _fails(rows)


def test_an_extra_is_read_whatever_its_letter_case(tmp_path: Path) -> None:
    d = tmp_path / "conclave_app"
    d.mkdir()
    (d / "pyproject.toml").write_text('[project]\nname = "a"\ndependencies = ["Obsidian[Share]>=0.1"]\n')
    assert _mod().vendored_extras([d], ["-e", str(d)]) == {"share"}


def test_the_spacy_model_step_counts_as_installing_the_model() -> None:
    m = _mod()
    part = {"name": "reviewconsole", "python": "3.13"}
    assert m.installed_by_list(part, ["en_core_web_sm"]) == []
    assert m.installed_by_list({**part, "models": [{"step": "spacy_model"}]}, ["en_core_web_sm"]) == ["en_core_web_sm"]

"""The Workbench's in-app Share (Conclave #3951) loads Obsidian's share engine only when clicked, so the installer
must install its packages and the name model, and load all of it at install time (share_load), failing by name."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import venv
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
PARTS = json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))
BY = {p["name"]: p for p in PARTS["parts"]}
SHARE_PACKAGES = ("pikepdf", "pykeepass", "py7zr", "pytesseract", "spacy", "thinc", "weasel", "lxml")
OUTSIDE = ("pikepdf", "pymupdf", "PIL.Image", "pdfminer.high_level", "pykeepass", "py7zr", "pytesseract",
           "cryptography", "argon2", "spacy", "en_core_web_sm")


def _mod():
    spec = importlib.util.spec_from_file_location("ip_share", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_the_workbench_part_declares_the_share_engine() -> None:
    wb = BY["workbench"]
    assert wb["roots"][0] == "conclave_infra_workbench[share]"
    assert wb["share_load"] == "obsidian.share:ShareFlow"
    (model,) = [m for m in wb["models"] if m["step"] == "spacy_model"]
    (other,) = [m for m in BY["obsidian"]["models"] if m["step"] == "spacy_model"]
    assert {k: model[k] for k in ("wheel", "name", "wheel_sha256", "wheel_bytes")} == \
        {k: other[k] for k in ("wheel", "name", "wheel_sha256", "wheel_bytes")}


@pytest.mark.parametrize("lst", ["workbench_py3.13.txt", "_test_env_workbench_py3.13.txt"])
def test_the_share_packages_are_locked_with_hashes_on_every_platform(lst: str) -> None:
    m = _mod()
    pins = m.read_list(m.LOCKS / "lists" / lst)
    proven = m.read_list(m.LOCKS / "lists" / "obsidian_py3.13.txt")
    for name in SHARE_PACKAGES:
        assert pins.get(name) == proven[name], name
    share = {n: v for n, v in pins.items() if n in SHARE_PACKAGES}
    for win, plat in ((True, None), (False, "linux_x86_64"), (False, "linux_aarch64")):
        _, probs = m.lock_reqs(share, PARTS, win, m.load_sums(win, plat), plat)
        assert probs == [], (win, plat)


@pytest.fixture(scope="module")
def stub_env(tmp_path_factory) -> tuple[Path, Path]:
    """A real environment holding stand-ins for the share engine and each outside package: (python, site-packages)."""
    env = tmp_path_factory.mktemp("share") / "env"
    venv.create(env, with_pip=False)
    py = _mod().env_python(env)
    site = Path(subprocess.run([py, "-I", "-c", "import sysconfig;print(sysconfig.get_path('purelib'))"],
                               capture_output=True, text=True, check=True).stdout.strip())
    files = {
        "obsidian/__init__.py": "", "obsidian/share.py": "class ShareFlow: pass\n", "obsidian/dantes.py": "",
        "obsidian/vault.py": "",
        "obsidian/detect.py": "NER_MODEL = 'm'\nPINNED_MODELS = {'m': 'x'}\n"
                              "class Ner:\n    @classmethod\n    def load(cls, d, sha):\n"
                              "        return cls() if (d / 'ok').is_file() else None\n"
                              "    def entities(self, text):\n        return []\n",
    }
    for name in OUTSIDE:
        top, _, sub = name.partition(".")
        files[f"{top}/__init__.py"] = ""
        if sub:
            files[f"{top}/{sub}.py"] = ""
    files["en_core_web_sm/m/ok"] = ""
    for rel, body in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(body, encoding="utf-8")
    return py, site


def _load(py: Path):
    m = _mod()
    rep = m.Report()
    return m.share_load(rep, {"name": "workbench", "share_load": "obsidian.share:ShareFlow"}, py), rep


def test_the_load_passes_when_everything_is_there(stub_env, capsys) -> None:
    ok, rep = _load(stub_env[0])
    assert ok is True and rep.fails == 0, capsys.readouterr().out
    assert "workbench share engine load" in capsys.readouterr().out


@pytest.mark.parametrize("name", OUTSIDE)
def test_a_missing_package_fails_the_load_by_name(stub_env, capsys, name: str) -> None:
    py, site = stub_env
    top = name.partition(".")[0]
    (site / top).rename(site / f"_gone_{top}")
    try:
        ok, rep = _load(py)
    finally:
        (site / f"_gone_{top}").rename(site / top)
    out = capsys.readouterr().out
    assert ok is False and rep.fails == 1
    assert f"No module named '{top}'" in out, out


def test_a_name_model_that_does_not_load_fails(stub_env, capsys) -> None:
    py, site = stub_env
    marker = site / "en_core_web_sm" / "m" / "ok"
    marker.rename(marker.with_name("not_ok"))
    try:
        ok, rep = _load(py)
    finally:
        marker.with_name("not_ok").rename(marker)
    assert ok is False and rep.fails == 1
    assert "name model en_core_web_sm did not load" in capsys.readouterr().out


def test_the_load_is_part_of_the_build_and_only_for_parts_that_ask(tmp_path: Path) -> None:
    m = _mod()
    rep = m.Report()
    assert m.share_load(rep, {"name": "x"}, Path(sys.executable)) is True and rep.fails == 0
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    body = src[src.index("def _build_env("):]
    assert body.index("model_wheels_before_check(") < body.index("if not share_load(rep, part, py):\n        return False")


def test_the_reportlab_probe_row_is_answered_by_installing_it(tmp_path: Path) -> None:
    """The probe reads the vendored locutus tools scripts, which import reportlab: the part locks and loads it."""
    m = _mod()
    tools = tmp_path / "conclave_vendor_locutus" / "tools"
    tools.mkdir(parents=True)
    (tools / "split_probe_run.py").write_text("from reportlab.pdfgen import canvas\n", encoding="utf-8")
    _, third = m.scan_imports([tools.parent], set())
    assert "reportlab" in third  # the probe does ask for it
    wb = BY["workbench"]
    assert "reportlab.pdfgen.canvas" in wb["must_import"]
    assert "reportlab" not in {**PARTS["probe"]["ignore"], **wb.get("probe_ignore", {})}
    for lst in ("workbench_py3.13.txt", "_test_env_workbench_py3.13.txt"):
        pins = m.read_list(m.LOCKS / "lists" / lst)
        assert pins["reportlab"] == m.read_list(m.LOCKS / "lists" / "locutus_py3.13.txt")["reportlab"], lst
    for win, plat in ((True, None), (False, "linux_x86_64"), (False, "linux_aarch64")):
        _, probs = m.lock_reqs({"reportlab": pins["reportlab"]}, PARTS, win, m.load_sums(win, plat), plat)
        assert probs == [], (win, plat)

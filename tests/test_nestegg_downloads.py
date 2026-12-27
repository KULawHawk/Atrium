"""IN-18 groups B and C: original-site TLS goes through the Windows verifier and is never turned off; a part's model
script cannot hit huggingface_hub's symlink race. Fakes only: no network, no huggingface_hub, no Windows."""

from __future__ import annotations

import hashlib
import importlib.util
import re
import ssl
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"t_dl_{name}", NESTEGG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeContext(ssl.SSLContext):
    """Stands in for truststore.SSLContext: a real context, so urllib accepts it."""


def _fake_truststore(monkeypatch):
    fake = types.ModuleType("truststore")
    fake.__version__ = "0.0-fake"
    fake.SSLContext = _FakeContext
    monkeypatch.setitem(sys.modules, "truststore", fake)


def _origin(tmp_path: Path, sc, say, data: bytes = b"model"):
    cfg = {"max_part_bytes": 1000, "locations": [{"name": "original site", "kind": "origin"}]}
    return sc.fetch(hashlib.sha256(data).hexdigest(), None, "m.onnx", tmp_path / "out" / "m.onnx", cfg, tmp_path,
                    origin_url="https://models.example.invalid/m.onnx", say=say)


def test_on_windows_the_download_uses_the_windows_verifier_and_says_so_once(tmp_path: Path, monkeypatch) -> None:
    sc = _load("saved_copies")
    monkeypatch.setattr(sc, "_windows", lambda: True)
    _fake_truststore(monkeypatch)
    seen = []
    monkeypatch.setattr(urllib.request, "_opener", None)

    def retrieve(url, to):
        seen.extend(h._context for h in urllib.request._opener.handlers if isinstance(h, urllib.request.HTTPSHandler))
        Path(to).write_bytes(b"model")

    monkeypatch.setattr(urllib.request, "urlretrieve", retrieve)
    rows: list[str] = []
    assert _origin(tmp_path, sc, rows.append) == "original site"
    assert len(seen) == 1 and isinstance(seen[0], _FakeContext)
    assert seen[0].verify_mode == ssl.CERT_REQUIRED and seen[0].check_hostname
    sc._download("https://models.example.invalid/m.onnx", tmp_path / "again", rows.append)
    said = [r for r in rows if "TLS verifier" in r]
    assert len(said) == 1 and said[0].startswith("INFO") and "Windows certificate verifier" in said[0]


def test_the_shipped_truststore_wheel_is_the_locked_one_and_loads() -> None:
    sc = _load("saved_copies")
    assert hashlib.sha256(sc.TRUSTSTORE_WHEEL.read_bytes()).hexdigest() == sc.TRUSTSTORE_SHA256
    for plat in ("win_amd64", "linux_x86_64"):
        sums = (NESTEGG / "locks" / f"SHA256SUMS_{plat}.txt").read_text(encoding="utf-8")
        assert f"{sc.TRUSTSTORE_SHA256}  {sc.TRUSTSTORE_WHEEL.name}" in sums
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import truststore; "
            "print(truststore.__version__, truststore.SSLContext.__name__)")
    out = subprocess.run([sys.executable, "-I", "-c", code, str(sc.TRUSTSTORE_WHEEL)], capture_output=True, text=True)
    assert out.stdout.split() == ["0.10.5", "SSLContext"], out.stderr


@pytest.mark.parametrize("bad", ["missing", "changed"])
def test_without_the_verifier_nothing_is_downloaded(tmp_path: Path, monkeypatch, bad: str) -> None:
    sc = _load("saved_copies")
    monkeypatch.setattr(sc, "_windows", lambda: True)
    wheel = tmp_path / "w.whl"
    if bad == "changed":
        wheel.write_bytes(b"other")
    monkeypatch.setattr(sc, "TRUSTSTORE_WHEEL", wheel)
    monkeypatch.setattr(urllib.request, "urlretrieve", lambda *a: pytest.fail("downloaded without the verifier"))
    rows: list[str] = []
    assert _origin(tmp_path, sc, rows.append) is None
    assert any("Windows certificate verifier could not be loaded" in r for r in rows)


def test_a_refused_certificate_is_a_fail_row_naming_the_host(tmp_path: Path, monkeypatch, capsys) -> None:
    sc = _load("saved_copies")
    monkeypatch.setattr(sc, "_windows", lambda: True)
    _fake_truststore(monkeypatch)

    def refuse(url, to):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer certificate"))

    monkeypatch.setattr(urllib.request, "urlretrieve", refuse)
    rows: list[str] = []
    assert _origin(tmp_path, sc, rows.append) is None
    fail = [r for r in rows if r.startswith("FAIL")]
    assert len(fail) == 1
    assert "certificate not verified: host models.example.invalid" in fail[0] and "checking stays on" in fail[0]
    ip = _load("install_parts")
    log = (tmp_path / "log").open("w", encoding="utf-8")
    with log:
        for row in rows + rows:
            ip._saved_say(row, log)
    screen = capsys.readouterr().out.splitlines()
    assert len([ln for ln in screen if ln.startswith("FAIL  TLS models.example.invalid")]) == 1
    assert len([ln for ln in screen if ln.startswith("INFO  TLS verifier")]) == 1


def test_no_unverified_context_exists_anywhere_in_nestegg() -> None:
    bad = re.compile(r"CERT_NONE|CERT_OPTIONAL|_create_unverified|_create_stdlib_context|verify\s*=\s*False|"
                     r"check_hostname\s*=\s*False|verify_mode\s*=|PYTHONHTTPSVERIFY|--trusted-host|--insecure|"
                     r"\bcurl(\.exe)?\s+[^\n]*\s-k\b|SkipCertificateCheck|ServerCertificateValidationCallback|sslVerify")
    files = [f for f in NESTEGG.rglob("*") if f.suffix in {".py", ".ps1", ".sh", ".cmd", ".json", ".yml"}]
    assert len(files) > 20
    hits = [f"{f.name}: {m.group(0)}" for f in files for m in bad.finditer(f.read_text(encoding="utf-8", errors="replace"))]
    assert not hits, hits


def _racy_file_download():
    """huggingface_hub 0.36.2's shape: "supported" is recorded before the test that may overturn it."""
    mod = types.ModuleType("file_download")
    known: dict = {}

    def are_symlinks_supported(cache_dir=None):
        if cache_dir not in known:
            known[cache_dir] = True
            time.sleep(0.05)
            known[cache_dir] = False
        return known[cache_dir]

    mod.are_symlinks_supported = are_symlinks_supported
    return mod


def _answers(mod) -> list[bool]:
    out: list[bool] = []
    threads = [threading.Thread(target=lambda: out.append(mod.are_symlinks_supported("c"))) for _ in range(8)]
    for t in threads:
        t.start()
        time.sleep(0.002)
    for t in threads:
        t.join()
    return out


def test_the_lock_closes_the_symlink_race() -> None:
    run = _load("hf_spoke_run")
    assert any(_answers(_racy_file_download()))  # the fake really has the race
    mod = _racy_file_download()
    assert run.serialise_symlink_check(mod) and run.serialise_symlink_check(mod)
    assert _answers(mod) == [False] * 8


def test_the_wrapper_runs_the_script_as_python_would_with_the_check_wrapped(tmp_path: Path) -> None:
    hub = tmp_path / "site" / "huggingface_hub"
    hub.mkdir(parents=True)
    (hub / "__init__.py").write_text("", encoding="utf-8")
    (hub / "file_download.py").write_text("def are_symlinks_supported(c=None):\n    return True\n", encoding="utf-8")
    scripts = tmp_path / "spoke" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "helper.py").write_text("", encoding="utf-8")
    (scripts / "dl.py").write_text(
        "import sys, helper\nfrom huggingface_hub import file_download as f\n"
        "print(f.are_symlinks_supported.adastra_locked, sys.argv[1:], __name__)\nsys.exit(3)\n", encoding="utf-8")
    import os

    got = subprocess.run([sys.executable, str(NESTEGG / "hf_spoke_run.py"), "scripts/dl.py", "a"], cwd=tmp_path / "spoke",
                         env=dict(os.environ, PYTHONPATH=str(tmp_path / "site")), capture_output=True, text=True)
    assert got.returncode == 3, got.stderr
    assert got.stdout.strip() == "True ['a'] __main__"


def test_the_installer_runs_part_model_scripts_through_the_wrapper(tmp_path: Path, monkeypatch) -> None:
    ip = _load("install_parts")
    cmds: list[list] = []
    monkeypatch.setattr(ip, "run", lambda cmd, *a, **k: cmds.append(cmd) or 0)
    part = {"name": "P", "roots": ["spoke"], "models": [{"step": "spoke_script", "script": "scripts/download_models.py"}]}
    ip.models(ip.Report(), part, tmp_path, tmp_path, tmp_path / "envs", Path("py"), tmp_path / "x.log")
    assert cmds == [[Path("py"), ip.HERE / "hf_spoke_run.py", "scripts/download_models.py"]]

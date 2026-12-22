"""--keep-test-env and the 'Rebuild Workbench Test Env' launcher (Jake's go-ahead 12/22).

Default behaviour stays Decision 50 A: the scratch test folder an install made is removed after the proof. Only the
switch skips that one removal; a folder the installer did not make is never touched either way.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
CMD = NESTEGG / "Rebuild Workbench Test Env.cmd"
PS1 = NESTEGG / "Rebuild-WorkbenchTestEnv.ps1"


@pytest.fixture()
def ip():
    spec = importlib.util.spec_from_file_location("install_parts_keep", NESTEGG / "install_parts.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _run_own_tests(ip, tmp_path, monkeypatch, *, keep: bool, made_by_installer: bool = True, rc: int = 0):
    repo, envs = tmp_path / "repo", tmp_path / "envs"
    (repo / "conclave_infra_workbench" / "tests").mkdir(parents=True)
    env = envs / "workbench-test"
    env.mkdir(parents=True)
    if made_by_installer:
        (env / ip.TEST_ENV_MARK).write_text("{}", encoding="utf-8")
    log = tmp_path / "log.txt"
    log.write_text("", encoding="utf-8")
    part = {"name": "workbench", "python": "3.13", "roots": ["conclave_infra_workbench"], "test_env": {"list": "x", "roots": []}}
    monkeypatch.setattr(ip, "_test_env", lambda *a, **k: Path("py"))
    monkeypatch.setattr(ip, "lock_reqs", lambda *a, **k: ([], []))
    monkeypatch.setattr(ip, "load_sums", lambda *a, **k: {})
    monkeypatch.setattr(ip, "locked_install", lambda *a, **k: 0)
    monkeypatch.setattr(ip, "run", lambda *a, **k: rc)
    monkeypatch.setattr(ip, "_all_skipped", lambda *a, **k: False)
    monkeypatch.setattr(ip, "read_list", lambda p: {} if "_test_tools" in str(p) or "workbench" in str(p) else None)
    ip.KEEP_TEST_ENV["on"] = keep
    rep = ip.Report()
    try:
        ip.own_tests(rep, part, repo, Path("py"), envs, log, "done", "status")
    finally:
        ip.KEEP_TEST_ENV["on"] = False
    return rep, env


def test_default_removes_the_scratch_test_env_as_before(ip, tmp_path, monkeypatch) -> None:
    rep, env = _run_own_tests(ip, tmp_path, monkeypatch, keep=False)
    assert rep.passes == 1 and not env.exists()


def test_keep_flag_keeps_it_and_still_reports_the_result(ip, tmp_path, monkeypatch, capsys) -> None:
    rep, env = _run_own_tests(ip, tmp_path, monkeypatch, keep=True)
    assert rep.passes == 1 and env.is_dir()
    assert "kept at" in capsys.readouterr().out


def test_keep_flag_keeps_it_when_the_tests_fail_and_says_fail(ip, tmp_path, monkeypatch) -> None:
    rep, env = _run_own_tests(ip, tmp_path, monkeypatch, keep=True, rc=1)
    assert rep.fails == 1 and env.is_dir()


def test_a_folder_the_installer_did_not_make_is_never_removed(ip, tmp_path, monkeypatch) -> None:
    _, env = _run_own_tests(ip, tmp_path, monkeypatch, keep=False, made_by_installer=False)
    assert env.is_dir()


def test_main_wires_the_switch_and_defaults_off() -> None:
    src = (NESTEGG / "install_parts.py").read_text(encoding="utf-8")
    assert '"--keep-test-env", action="store_true"' in src
    assert 'KEEP_TEST_ENV["on"] = a.keep_test_env' in src
    assert 'KEEP_TEST_ENV = {"on": False}' in src


def test_the_install_never_passes_the_switch() -> None:
    assert "--keep-test-env" not in (NESTEGG / "Install-AdAstra.ps1").read_text(encoding="ascii")


def test_launcher_is_pinned_pwsh_ascii_crlf_and_calls_the_one_part_with_the_switch() -> None:
    raw = CMD.read_bytes()
    assert raw.isascii() and b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode("ascii")
    assert "pwsh-7.6.11" in text and "Rebuild-WorkbenchTestEnv.ps1" in text and "AssumeYes" not in text
    code = PS1.read_text(encoding="ascii")
    assert "'--only', $Part, '--keep-test-env'" in code
    assert "WORKBENCH-TEST-ENV: PASS" in code and "WORKBENCH-TEST-ENV: FAIL" in code
    assert code.count("exit ") == 2  # Done() and the PowerShell-7 guard; every other path goes through Done


def test_launcher_ends_on_one_verdict_and_removes_nothing() -> None:
    code = PS1.read_text(encoding="ascii")
    for bad in ("Remove-Item", "rmdir", "Invoke-Expression", "pip install", "winget"):
        assert bad not in code
    lines = [ln for ln in code.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert lines[-1].lstrip().startswith("Done (\"WORKBENCH-TEST-ENV: PASS")


def test_launcher_checks_the_parts_own_locked_list_not_a_hard_coded_import() -> None:
    """The first cut imported pytest, pytestqt and lingua. lingua is not in the Workbench test list (only babel's),
    so a correct Workbench test env would have ended FAIL. The check now reads the part's own list."""
    code = PS1.read_text(encoding="ascii")
    assert "lingua" not in code and "import pytest" not in code
    assert "pip list --format=json" in code and "pip check" in code
    assert "--print-test-env-names" in code


def test_launcher_part_defaults_to_workbench_and_must_have_a_test_env() -> None:
    code = PS1.read_text(encoding="ascii")
    assert "[string]$Part = 'workbench'" in code
    assert "is not a part with a locked test environment" in code
    assert "($Part + '-test\\Scripts\\python.exe')" in code


def test_every_list_the_launcher_can_check_exists_and_has_pins() -> None:
    import json
    cfg = json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))
    parts = [p for p in cfg["parts"] if p.get("test_env")]
    assert any(p["name"] == "workbench" for p in parts)
    for p in parts:
        lines = (NESTEGG / "locks" / "lists" / p["test_env"]["list"]).read_text(encoding="utf-8").splitlines()
        assert any("==" in ln for ln in lines), p["name"]


def _names(ip, win: bool) -> list[str]:
    import io
    import json
    ip.WIN = win
    cfg = json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))
    buf = io.StringIO()
    assert ip.print_test_env_names(cfg, "workbench", out=buf) == 0
    return buf.getvalue().split()


def test_windows_names_leave_out_what_the_installer_does_not_install_there(ip) -> None:
    """R3k on #171: the raw Linux-measured list names nvidia-* and triton, which the Windows installer never installs, so a
    complete Workbench env on 340 would have ended FAIL 'n of 109 not installed'. The wanted names come from the installer."""
    raw = [ln.split("==")[0] for ln in (NESTEGG / "locks" / "lists" / "_test_env_workbench_py3.13.txt").read_text(encoding="utf-8").splitlines() if "==" in ln]
    linux_only = [n for n in raw if n.lower().startswith("nvidia") or n.lower() == "triton"]
    assert linux_only  # the control: the list does name Linux-only packages
    win = _names(ip, True)
    assert len(win) < len(raw)
    assert not [n for n in win if n.startswith("nvidia") or n == "triton"]
    # the remainder is the list (normalised) minus exactly the filtered names
    norm = lambda n: n.lower().replace("_", "-").replace(".", "-")
    assert set(win) <= {norm(n) for n in raw}
    assert {norm(n) for n in raw} - set(win) >= {norm(n) for n in linux_only}


def test_linux_names_are_the_whole_list(ip) -> None:
    raw = [ln for ln in (NESTEGG / "locks" / "lists" / "_test_env_workbench_py3.13.txt").read_text(encoding="utf-8").splitlines() if "==" in ln]
    assert len(_names(ip, False)) == len(raw)


def test_launcher_asks_the_installer_for_the_names_not_the_raw_list() -> None:
    code = PS1.read_text(encoding="ascii")
    assert "--print-test-env-names" in code and "locks\\lists" not in code and "test_env.list" not in code

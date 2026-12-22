"""Guards for tools/nestegg/install_finish.py (go-live item 21: Settings switches, launchers, shortcuts, the
install inventory, core start-up, and the doctor).

A fake install root stands in for a built one: the workbench environment's python is a small shell script that
answers the reader-switch query and the headless start-up, and a fake Windows shell writes .lnk stand-ins.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake environment python is a POSIX shell script")


def _mod():
    spec = importlib.util.spec_from_file_location("nestegg_install_finish_t", NESTEGG / "install_finish.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


class FakeShell:
    def __init__(self, base: Path) -> None:
        self.programs, self.desktop = base / "Programs", base / "Desktop"
        self.made: list[Path] = []

    def folders(self):
        return self.programs, self.desktop

    def make(self, lnk, target, workdir, desc, icon):
        lnk.write_text(f"{target}\n{workdir}\n{desc}\n{icon}\n", encoding="utf-8")
        self.made.append(lnk)

    def target(self, lnk):
        return lnk.read_text(encoding="utf-8").splitlines()[0]


VALIDATOR = '''
import json
class ReaderEnvsError(Exception):
    pass
class _E:
    def __init__(self, d):
        self.part, self.status, self.lens_ids = d["part"], d["status"], tuple(d["lens_ids"])
class _R:
    def __init__(self, es):
        self.entries = es
    def installed_lens_ids(self):
        return sorted({l for e in self.entries if e.status == "PASS" for l in e.lens_ids})
def load_reader_envs(path):
    d = json.loads(open(path, encoding="utf-8").read())
    if d.get("provisional"):
        raise ReaderEnvsError("provisional is true")
    return _R(tuple(_E(e) for e in d["readers"]))
'''


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture()
def inst(tmp_path: Path, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1",
                 "HOME": str(tmp_path / "home")}.items():
        monkeypatch.setenv(k, v)
    (tmp_path / "home").mkdir()
    m = _mod()
    root = tmp_path / "AdAstra"
    lay = m.Layout(root)
    settings = tmp_path / "local" / "Conclave" / "user_settings.json"
    # every part has a verified environment
    for p in json.loads((NESTEGG / "parts.json").read_text(encoding="utf-8"))["parts"]:
        (lay.envs / p["name"]).mkdir(parents=True)
        (lay.envs / p["name"] / m.ip.VERIFIED).write_text("{}", encoding="utf-8")
    wb = lay.envs / "workbench" / "bin"
    wb.mkdir(parents=True)
    py = wb / "python"
    py.write_text(
        "#!/bin/sh\n"
        'if [ "$3" = "conclave_workbench" ]; then\n'
        '  [ "$CONCLAVE_WORKBENCH_SMOKE" = "1" ] && [ "$QT_QPA_PLATFORM" = "offscreen" ] || exit 9\n'
        '  [ -n "$FAKE_WB_SLEEP" ] && sleep "$FAKE_WB_SLEEP"\n'
        '  [ -n "$FAKE_WB_RC" ] && { echo "boom from the workbench" >&2; exit "$FAKE_WB_RC"; }\n'
        "  exit 0\n"
        "fi\n"
        '[ -n "$FAKE_NO_SWITCHES" ] && { echo "ModuleNotFoundError: conclave" >&2; exit 1; }\n'
        f"echo '{{\"keys\": {{\"HtrQwen\": \"readers_on.htrqwen\", \"GlmOcr\": \"readers_on.glmocr\", "
        f"\"HtrHosted\": \"readers_on.htrhosted\"}}, \"path\": \"{settings}\"}}'\n",
        encoding="utf-8")
    py.chmod(0o755)
    for part, script in (("workbench", "conclave-workbench"), ("reviewconsole", "conclave-review-gui")):
        exe = lay.envs / part / "bin" / script
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
    meta = lay.meta
    meta.mkdir(parents=True)
    (meta / "prereqs.json").write_text(json.dumps({"found": {
        "python": sys.executable, "tesseract_dir": "C:\\Program Files\\Tesseract-OCR",
        "poppler_bin": "C:\\poppler\\Library\\bin", "mutool_dir": "C:\\mupdf"}}), encoding="utf-8")
    doc = lay.src / "atrium" / "tools" / "nestegg" / "Doctor AdAstra.cmd"
    doc.parent.mkdir(parents=True)
    doc.write_text("@echo off\r\n", encoding="ascii")
    # the five repos at the pinned commits, and pins naming them
    repos = {}
    for name in m.fc.REPO_DIRS:
        d = lay.src / name
        d.mkdir(parents=True, exist_ok=True)
        _git("init", "-q", "-b", "main", cwd=d)
        (d / ".gitignore").write_text("", encoding="utf-8")
        if name == "atrium":
            (d / ".gitignore").write_text("tools/\n", encoding="utf-8")
        if name == "Conclave":
            v = d / "conclave_infra_lensrunner" / "src" / "conclave_lensrunner" / "reader_envs.py"
            v.parent.mkdir(parents=True)
            v.write_text(VALIDATOR, encoding="utf-8")
        _git("add", ".", cwd=d)
        _git("commit", "-q", "-m", "c", cwd=d)
        repos[name] = {"repo": f"Owner/{name}", "commit": _git("rev-parse", "HEAD", cwd=d)}
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps({"schema": 1, "release": "RC-test", "status": "draft", "repos": repos}), encoding="utf-8")
    monkeypatch.setattr(m.fc, "PINS", pins)
    (lay.envs / "reader_envs.json").write_text(json.dumps({"provisional": False, "readers": [
        {"part": "OcrTesseract", "status": "PASS", "lens_ids": ["OcrTesseract"]},
        {"part": "MinerU", "status": "FAIL", "lens_ids": ["MinerU"]}]}), encoding="utf-8")
    shell = FakeShell(tmp_path)
    monkeypatch.setattr(m, "SHELL", shell)
    return m, lay, settings, shell, tmp_path


def _choices(tmp: Path, names) -> Path:
    p = tmp / "choices.json"
    p.write_text(json.dumps({"schema": 1, "readers_on": names}), encoding="utf-8")
    return p


def test_finish_end_to_end(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"theme": "dark", "readers_on.glmocr": False}), encoding="utf-8")
    rc = m.main(["finish", "--root", str(lay.root), "--choices", str(_choices(tmp, ["HtrQwen"]))])
    out = capsys.readouterr().out
    assert rc == 0 and out.rstrip().splitlines()[-1].startswith("NESTEGG-FINISH: PASS"), out
    # 1. only the ticked switch went on; nothing else changed; the old file is kept
    cur = json.loads(settings.read_text(encoding="utf-8"))
    assert cur == {"theme": "dark", "readers_on.glmocr": False, "readers_on.htrqwen": True}
    kept = list(settings.parent.glob("user_settings.json.kept-*"))
    assert len(kept) == 1 and json.loads(kept[0].read_text(encoding="utf-8"))["theme"] == "dark"
    assert "research runs" in out
    # 2. launchers carry the tool folders phase 1 recorded, CRLF, ASCII, the installer's mark
    wbl = lay.bin / "Open Workbench.cmd"
    body = wbl.read_bytes().decode("ascii")
    assert m.BIN_MARK in body and "\r\n" in body and "CONCLAVE_TESSERACT_DIR=C:\\Program Files\\Tesseract-OCR" in body
    assert "CONCLAVE_POPPLER_BIN=" in body and "C:\\mupdf;%PATH%" in body and "conclave-workbench" in body
    # 3. shortcuts: Start menu x3, Desktop x2
    names = sorted(str(p.relative_to(tmp)) for p in shell.made)
    assert names == ["Desktop/Ad Astra Review Console.lnk", "Desktop/Ad Astra Workbench.lnk",
                     "Programs/Ad Astra/Ad Astra Doctor.lnk", "Programs/Ad Astra/Ad Astra Review Console.lnk",
                     "Programs/Ad Astra/Ad Astra Workbench.lnk"]
    # 4. inventory
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    assert inv["schema_version"] == 1 and inv["release"]["name"] == "RC-test" and inv["release"]["status"] == "draft"
    assert all(r["commit"] == r["release_commit"] and r["clean"] for r in inv["repos"].values())
    assert all(p["verified"] for p in inv["parts"])
    kinds = [t["kind"] for t in inv["external_touchpoints"]]
    assert kinds.count("start_menu_shortcut") == 3 and kinds.count("desktop_shortcut") == 2
    assert "python_interpreter" in kinds and "workbench_user_settings" in kinds and "locutus_capture_key" in kinds
    st = next(t for t in inv["external_touchpoints"] if t["kind"] == "workbench_user_settings")
    assert st["managed"] is False and st["keys_set_by_installer"] == ["readers_on.htrqwen"]
    # 5. core start-up ran for real
    assert "PASS  core start-up" in out


def test_no_choices_leaves_every_opt_in_reader_off_and_writes_no_settings(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root), "--no-desktop"]) == 0
    out = capsys.readouterr().out
    assert not settings.exists() and "every opt-in reader stays OFF (strictest" in out
    assert not shell.desktop.exists() and len(shell.made) == 3


def test_no_ticks_with_a_switch_already_on_names_it_and_never_says_all_off(inst, capsys) -> None:
    """Reviewer 3 on #122: with nothing ticked, a key already ON must be named, not reported as OFF (false PASS)."""
    m, lay, settings, shell, tmp = inst
    settings.parent.mkdir(parents=True)
    before = {"readers_on.htrqwen": True, "theme": "dark"}
    settings.write_text(json.dumps(before), encoding="utf-8")
    assert m.main(["finish", "--root", str(lay.root), "--no-desktop"]) == 0
    out = capsys.readouterr().out
    assert "every opt-in reader stays OFF" not in out
    assert "left ON (never switched off), research runs (RUN-11): readers_on.htrqwen" in out
    assert "OFF: readers_on.glmocr, readers_on.htrhosted" in out
    assert json.loads(settings.read_text(encoding="utf-8")) == before and not list(settings.parent.glob("*.kept-*"))


def test_no_ticks_with_an_unreadable_settings_file_is_a_fail(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json", encoding="utf-8")
    assert m.main(["finish", "--root", str(lay.root), "--no-desktop"]) == 1
    out = capsys.readouterr().out
    assert "already ON cannot be confirmed" in out and "every opt-in reader stays OFF" not in out
    assert settings.read_text(encoding="utf-8") == "{not json"


def test_ticked_branch_also_names_switches_already_on(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"readers_on.htrhosted": True}), encoding="utf-8")
    assert m.main(["finish", "--root", str(lay.root), "--choices", str(_choices(tmp, ["HtrQwen"]))]) == 0
    out = capsys.readouterr().out
    assert "ON as ticked: readers_on.htrqwen" in out and "left ON (never switched off), research runs (RUN-11): readers_on.htrhosted" in out


def test_unreadable_settings_file_is_never_overwritten(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json", encoding="utf-8")
    rc = m.main(["finish", "--root", str(lay.root), "--choices", str(_choices(tmp, ["GlmOcr"]))])
    out = capsys.readouterr().out
    assert rc == 1 and settings.read_text(encoding="utf-8") == "{not json"
    assert "left untouched and the ticked readers stay OFF: glmocr" in out
    assert not list(settings.parent.glob("*.kept-*"))


@pytest.mark.parametrize("names,needle", [(["NotAReader"], "not opt-in readers in this Conclave: notareader"),
                                          ("HtrQwen", "not readable")])
def test_bad_choices_change_no_switch(inst, capsys, names, needle) -> None:
    m, lay, settings, shell, tmp = inst
    rc = m.main(["finish", "--root", str(lay.root), "--choices", str(_choices(tmp, names))])
    out = capsys.readouterr().out
    assert rc == 1 and needle in out and not settings.exists()


def test_ticked_reader_with_no_switch_list_is_a_fail_not_silence(inst, monkeypatch, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    monkeypatch.setenv("FAKE_NO_SWITCHES", "1")
    rc = m.main(["finish", "--root", str(lay.root), "--choices", str(_choices(tmp, ["HtrQwen"]))])
    out = capsys.readouterr().out
    assert rc == 1 and "were NOT turned on: htrqwen" in out and not settings.exists()


def test_phase3_capture_launcher_wins_and_foreign_bin_file_is_untouched(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    cap = lay.root / "Open Workbench.cmd"
    cap.write_text(f"@echo off\r\n{m.ip.LAUNCHER_MARK}\r\n", encoding="ascii")
    lay.bin.mkdir(parents=True)
    foreign = lay.bin / "Open Review Console.cmd"
    foreign.write_text("@echo mine\r\n", encoding="ascii")
    rc = m.main(["finish", "--root", str(lay.root)])
    out = capsys.readouterr().out
    assert rc == 1 and foreign.read_bytes() == b"@echo mine\r\n"
    assert "written by phase 3, Locutus capture ON" in out and "was not written by this installer; left untouched" in out
    assert not (lay.bin / "Open Workbench.cmd").exists()
    inv = json.loads(lay.inventory.read_text(encoding="utf-8"))
    assert inv["launchers"] == {"Ad Astra Workbench": str(cap)}


def test_someone_elses_shortcut_is_left_alone_but_our_own_is_renewed(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    theirs = shell.desktop / "Ad Astra Workbench.lnk"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("theirs", encoding="utf-8")
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    out = capsys.readouterr().out
    assert theirs.read_text(encoding="utf-8") == "theirs" and "is not this installer's; left untouched" in out
    ours = shell.programs / "Ad Astra" / "Ad Astra Workbench.lnk"
    ours.write_text("stale", encoding="utf-8")
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    assert ours.read_text(encoding="utf-8").startswith(str(lay.bin / "Open Workbench.cmd"))
    assert theirs.read_text(encoding="utf-8") == "theirs"
    assert len(list(lay.meta.glob("install_inventory.json.kept-*"))) == 1  # the previous inventory is kept


@pytest.mark.parametrize("envset,needle", [({"FAKE_WB_RC": "3"}, "exited 3: boom from the workbench"),
                                           ({"FAKE_WB_SLEEP": "5"}, "hang guard")])
def test_core_startup_failure_and_hang_are_fails(inst, monkeypatch, capsys, envset, needle) -> None:
    m, lay, settings, shell, tmp = inst
    for k, v in envset.items():
        monkeypatch.setenv(k, v)
    rep = m.Report()
    m.core_startup(rep, lay, False, timeout=1)
    assert rep.fails == 1 and needle in capsys.readouterr().out


def test_dry_run_writes_nothing_and_never_says_pass(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    ch = _choices(tmp, ["HtrQwen"])
    before = sorted(str(p) for p in tmp.rglob("*"))
    rc = m.main(["finish", "--root", str(lay.root), "--choices", str(ch), "--dry-run"])
    out = capsys.readouterr().out
    after = sorted(str(p) for p in tmp.rglob("*"))
    assert rc == 0 and before == after and shell.made == []
    assert out.rstrip().splitlines()[-1] == "NESTEGG-FINISH: DRY RUN, nothing changed (see the TODO rows)"
    assert "would turn ON" in out and "readers_on.htrqwen" in out


def test_inventory_records_the_key_place_only(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    key = m.ip.locutus_key_path()
    key.parent.mkdir(parents=True)
    key.write_bytes(b"NOT-A-REAL-KEY-SENTINEL")
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    text = lay.inventory.read_text(encoding="utf-8")
    assert "NOT-A-REAL-KEY-SENTINEL" not in text and "NOT-A-REAL-KEY-SENTINEL" not in capsys.readouterr().out
    t = next(t for t in json.loads(text)["external_touchpoints"] if t["kind"] == "locutus_capture_key")
    assert t == {"kind": "locutus_capture_key", "path": str(key), "managed": False, "present": True,
                 "note": "path only; the key is never opened or copied"}


def test_doctor_after_finish_holds_only_for_the_draft_then_catches_a_missing_shortcut(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    assert m.main(["finish", "--root", str(lay.root)]) == 0
    capsys.readouterr()
    rc = m.main(["doctor", "--root", str(lay.root)])
    out = capsys.readouterr().out
    assert rc == 2 and out.rstrip().splitlines()[-1].startswith("NESTEGG-DOCTOR: HOLD 1,"), out
    assert "\nFAIL " not in out and "1 readers installed: OcrTesseract" in out and "MinerU (FAIL)" in out
    (shell.programs / "Ad Astra" / "Ad Astra Doctor.lnk").rename(tmp / "moved.lnk")  # test-made file, set aside
    rc = m.main(["doctor", "--root", str(lay.root)])
    out = capsys.readouterr().out
    assert rc == 1 and "Ad Astra Doctor.lnk is missing" in out


def test_doctor_reports_an_invalid_reader_record_and_a_moved_repo(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    m.main(["finish", "--root", str(lay.root)])
    (lay.envs / "reader_envs.json").write_text(json.dumps({"provisional": True, "readers": []}), encoding="utf-8")
    (lay.src / "sequoia" / "new.txt").write_text("x", encoding="utf-8")
    capsys.readouterr()
    rc = m.main(["doctor", "--root", str(lay.root)])
    out = capsys.readouterr().out
    assert rc == 1 and "ReaderEnvsError: provisional is true" in out and "HOLD  sequoia" in out


def test_doctor_on_an_empty_folder_fails_without_writing(tmp_path: Path, capsys) -> None:
    m = _mod()
    root = tmp_path / "none"
    assert m.main(["doctor", "--root", str(root)]) == 1
    assert not root.exists() and "phase 4 has not run" in capsys.readouterr().out


def test_finish_never_deletes_reads_keys_or_changes_windows() -> None:
    src = (NESTEGG / "install_finish.py").read_text(encoding="utf-8")
    for bad in ("rmtree", "os.remove", ".unlink(", "rmdir", "setx", "Set-ItemProperty", "winreg", "keyring",
                "read_bytes()", "read_text()"):
        assert bad not in src.replace("fc.PINS.read_bytes()", ""), bad
    assert "locutus_key_path().is_file()" in src  # the key is looked at as a path, never opened


def test_readers_on_list_and_readers_listing(inst, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    assert m.main(["readers", "--root", str(lay.root)]) == 0
    out = capsys.readouterr().out
    assert [ln for ln in out.splitlines() if ln.startswith("READER ")] == ["READER GlmOcr", "READER HtrHosted",
                                                                         "READER HtrQwen"]
    assert m.main(["finish", "--root", str(lay.root), "--readers-on", "GlmOcr, htrqwen"]) == 0
    assert json.loads(settings.read_text(encoding="utf-8")) == {"readers_on.glmocr": True, "readers_on.htrqwen": True}
    rc = m.main(["finish", "--root", str(lay.root), "--readers-on", "GlmOcr", "--choices", str(_choices(tmp, []))])
    assert rc == 1 and "both a choices file and --readers-on" in capsys.readouterr().out


def test_readers_listing_fails_loudly_without_the_installed_conclave(inst, monkeypatch, capsys) -> None:
    m, lay, settings, shell, tmp = inst
    monkeypatch.setenv("FAKE_NO_SWITCHES", "1")
    assert m.main(["readers", "--root", str(lay.root)]) == 1
    assert capsys.readouterr().out.startswith("NESTEGG-READERS: FAIL")


def test_windows_shell_uses_the_pinned_pwsh_when_the_launcher_sets_it(monkeypatch) -> None:
    m = _mod()
    seen: list[list[str]] = []

    def fake_run(argv, quiet_s, **kw):    # the seam moved from subprocess.run to the quiet-period runner (RUN-3)
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(m, "run_with_guard", fake_run)
    monkeypatch.setenv("ADASTRA_PWSH", r"C:\tools\pwsh-7.6.11\pwsh.exe")
    m.WindowsShell()._ps("1")
    assert seen[-1][0] == r"C:\tools\pwsh-7.6.11\pwsh.exe"
    monkeypatch.delenv("ADASTRA_PWSH")
    m.WindowsShell()._ps("1")
    assert seen[-1][0] == m.PINNED_PWSH         # never the stock 5.1 (PC-17)
    monkeypatch.setenv("ADASTRA_PWSH", "")
    m.WindowsShell()._ps("1")
    assert seen[-1][0] == m.PINNED_PWSH         # an empty value is no value


def test_a_pwsh_override_must_be_the_pinned_file(tmp_path) -> None:
    """R3b (12/17): ADASTRA_PWSH set by a caller was used without a hash check."""
    m = _mod()
    exe = tmp_path / "pwsh.exe"
    exe.write_bytes(b"not powershell")
    assert "not the pinned" in m.pwsh_problem(str(exe), on_windows=True)
    assert "could not be read" in m.pwsh_problem(str(tmp_path / "none.exe"), on_windows=True)
    assert m.pwsh_problem(str(exe), on_windows=False) == ""             # Linux/macOS: no pwsh pin
    import hashlib
    m.PINNED_PWSH_SHA256 = hashlib.sha256(b"not powershell").hexdigest()
    assert m.pwsh_problem(str(exe), on_windows=True) == ""


# ---- RUN-3: the start-up guard is progress-based (fake clock, no real waiting) ----
class _FakeProc:
    def __init__(self, clock, exits_at=None):
        self.clock, self.exits_at = clock, exits_at

    def poll(self):
        return 0 if self.exits_at is not None and self.clock.t >= self.exits_at else None


class _FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s
        assert self.t < 20000, "guard never stopped: livelock"


def _guard(m, clock, proc, activity, quiet=100.0, files=(), note=None):
    return m.wait_with_progress_guard(proc, list(files), quiet, activity=activity, clock=clock,
                                      sleep=clock.sleep, poll_s=1.0, note=note)


def test_a_progressing_startup_is_never_cut_by_a_whole_run_clock() -> None:
    m, clock = _mod(), _FakeClock()
    notes: list[str] = []
    assert _guard(m, clock, _FakeProc(clock, exits_at=1000.0), lambda: clock.t, note=notes.append) is True
    assert clock.t >= 1000.0 and len(notes) >= 5  # ran 10x the quiet period, and said so each period


def test_a_hung_startup_is_stopped_after_one_quiet_period() -> None:
    m, clock = _mod(), _FakeClock()
    assert _guard(m, clock, _FakeProc(clock), lambda: 5.0) is False
    assert 100.0 <= clock.t <= 100.0 + m.SMOKE_SAMPLE_S + 1.0


def test_work_then_stall_is_stopped_one_period_after_the_stall() -> None:
    m, clock = _mod(), _FakeClock()
    assert _guard(m, clock, _FakeProc(clock), lambda: min(clock.t, 300.0)) is False
    assert 400.0 <= clock.t <= 400.0 + m.SMOKE_SAMPLE_S + 1.0


def test_cpu_jitter_and_unreadable_cpu_never_extend_the_guard() -> None:
    m, clock = _mod(), _FakeClock()
    assert _guard(m, clock, _FakeProc(clock), lambda: clock.t * m.SMOKE_MIN_CPU_FRACTION / 10) is False
    clock2 = _FakeClock()
    assert _guard(m, clock2, _FakeProc(clock2), lambda: None) is False
    assert clock.t < 120 and clock2.t < 120


def test_growing_output_counts_as_progress(tmp_path) -> None:
    m, clock = _mod(), _FakeClock()
    f = tmp_path / "out"
    f.write_text("x")
    real_sleep = clock.sleep

    def sleep(s):
        real_sleep(s)
        if clock.t < 500:
            f.write_text("x" * int(clock.t + 2))

    assert m.wait_with_progress_guard(_FakeProc(clock), [f], 100.0, activity=None, clock=clock, sleep=sleep,
                                      poll_s=1.0) is False
    assert 598.0 <= clock.t <= 602.0  # stopped one quiet period after the output stopped growing


def test_tree_cpu_sums_the_tree_and_is_none_when_unreadable() -> None:
    m = _mod()

    class NoSuch(Exception):
        pass

    class FakePs:
        NoSuchProcess = ZombieProcess = AccessDenied = NoSuch

        class Process:
            def __init__(self, pid):
                if pid == 99:
                    raise NoSuch()
                self.pid = pid

            def children(self, recursive=False):
                return [FakePs.Process(2)] if self.pid == 1 else []

            def cpu_times(self):
                return type("T", (), {"user": 1.0, "system": 0.5})

    assert m.tree_cpu_seconds(1, psutil=FakePs) == 3.0
    assert m.tree_cpu_seconds(99, psutil=FakePs) is None


# ---- review round: wiring of core_startup (kill, psutil present/absent), note cadence, first None reading ----
class _RecProc:
    """A fake Popen: runs for `lifetime` real seconds unless killed; records kill()/wait()."""

    def __init__(self, lifetime=None):
        import time as _t
        self._t, self.born, self.lifetime = _t, _t.monotonic(), lifetime
        self.killed = self.waited = 0
        self.returncode = None
        self.args = ["fake"]
        self.pid = 4242

    def poll(self):
        if self.killed:
            return -9
        if self.lifetime is not None and self._t.monotonic() - self.born >= self.lifetime:
            self.returncode = 0
            return 0
        return None

    def kill(self):
        self.killed += 1
        self.returncode = -9

    def wait(self):
        self.waited += 1


def _fake_install(m, tmp_path, monkeypatch, proc):
    """core_startup against a fake layout whose Popen returns `proc`."""
    py = tmp_path / "py"
    py.write_text("x")
    lay = type("L", (), {"env_py": lambda self, n: py})()
    monkeypatch.setattr(m, "prereq_paths", lambda lay: {})
    monkeypatch.setattr(m.subprocess, "Popen", lambda *a, **k: proc)
    return lay


def test_a_hung_startup_is_really_killed_and_reaped(tmp_path, monkeypatch, capsys) -> None:
    m = _mod()
    proc = _RecProc()
    lay = _fake_install(m, tmp_path, monkeypatch, proc)
    monkeypatch.setitem(sys.modules, "psutil", None)  # no psutil: only output counts, and it says so
    rep = m.Report()
    m.core_startup(rep, lay, False, timeout=1)
    out = capsys.readouterr()
    assert proc.killed == 1 and proc.waited == 1
    assert rep.fails == 1 and "hang guard" in out.out
    assert "psutil could not be loaded" in out.err and "fixed 1s clock" in out.err  # loud, never silent


def test_with_psutil_present_a_cpu_busy_but_silent_startup_is_not_cut(tmp_path, monkeypatch, capsys) -> None:
    import time as _t
    m = _mod()
    proc = _RecProc(lifetime=2.5)  # silent for 2.5 s, 2.5x the 1 s quiet period
    lay = _fake_install(m, tmp_path, monkeypatch, proc)

    class NoSuch(Exception):
        pass

    class FakePs:
        NoSuchProcess = ZombieProcess = AccessDenied = NoSuch

        class Process:
            def __init__(self, pid):
                pass

            def children(self, recursive=False):
                return []

            def cpu_times(self):
                return type("T", (), {"user": _t.monotonic() * 1.0, "system": 0.0})  # one busy core

    monkeypatch.setitem(sys.modules, "psutil", FakePs)
    monkeypatch.setattr(m, "SMOKE_SAMPLE_S", 0.2)
    rep = m.Report()
    m.core_startup(rep, lay, False, timeout=1)
    err = capsys.readouterr().err
    assert proc.killed == 0 and rep.fails == 0, "a start still using CPU must not be cut"
    assert "psutil could not be loaded" not in err


def test_the_psutil_load_psutil_returned_is_the_one_used_for_the_cpu_reading(tmp_path, monkeypatch, capsys) -> None:
    """Wiring test (review R2c): psutil is NOT importable here; only what load_psutil() returns can supply CPU.
    Passing nothing to tree_cpu_seconds (re-importing instead) would read None, count as no progress, and cut a busy start."""
    import time as _t
    m = _mod()
    proc = _RecProc(lifetime=2.5)
    lay = _fake_install(m, tmp_path, monkeypatch, proc)

    class NoSuch(Exception):
        pass

    used: list[int] = []

    class FakePs:
        NoSuchProcess = ZombieProcess = AccessDenied = NoSuch

        class Process:
            def __init__(self, pid):
                used.append(pid)

            def children(self, recursive=False):
                return []

            def cpu_times(self):
                return type("T", (), {"user": _t.monotonic() * 1.0, "system": 0.0})

    monkeypatch.setitem(sys.modules, "psutil", None)          # a plain `import psutil` fails
    monkeypatch.setattr(m, "load_psutil", lambda _lay: FakePs)  # only this route reaches psutil
    monkeypatch.setattr(m, "SMOKE_SAMPLE_S", 0.2)
    rep = m.Report()
    m.core_startup(rep, lay, False, timeout=1)
    assert used, "the psutil that load_psutil returned was never asked for a CPU reading"
    assert proc.killed == 0 and rep.fails == 0, "a start still using CPU must not be cut"
    assert "psutil could not be loaded" not in capsys.readouterr().err


def test_the_note_is_once_per_quiet_period_not_every_poll() -> None:
    m, clock = _mod(), _FakeClock()
    notes: list[str] = []
    assert _guard(m, clock, _FakeProc(clock, exits_at=1000.0), lambda: clock.t, note=notes.append) is True
    assert 8 <= len(notes) <= 11  # 1000 s / 100 s quiet period, never one per 1 s poll


def test_an_unreadable_first_cpu_reading_gives_no_credit_and_does_not_crash() -> None:
    m, c1 = _mod(), _FakeClock()
    seq = iter([None])
    assert _guard(m, c1, _FakeProc(c1), lambda: next(seq, 5.0)) is False
    assert c1.t <= 101.0  # no free credit from the unreadable first reading
    c2, first = _FakeClock(), [True]

    def rising():
        if first[0]:
            first[0] = False
            return None
        return c2.t

    assert _guard(m, c2, _FakeProc(c2, exits_at=1000.0), rising) is True


def test_tree_cpu_is_none_when_psutil_cannot_be_imported(monkeypatch) -> None:
    m = _mod()
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert m.tree_cpu_seconds(1) is None


# ---- psutil comes from the workbench environment when the bare installer python lacks it (hard rule 13) ----
def test_load_psutil_falls_back_to_the_workbench_env_site_packages(tmp_path, monkeypatch) -> None:
    m = _mod()
    root = tmp_path / "AdAstra"
    sp = root / "envs" / "workbench" / "Lib" / "site-packages"
    (sp / "psutil").mkdir(parents=True)
    (sp / "psutil" / "__init__.py").write_text("MARK = 'from-workbench'\n", encoding="utf-8")
    monkeypatch.delitem(sys.modules, "psutil", raising=False)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if "site-packages" not in p or "workbench" in p])
    import builtins
    real = builtins.__import__

    def _no_system_psutil(name, *a, **k):  # the bare installer python has none of its own
        if name == "psutil" and str(sp) not in sys.path:
            raise ImportError("no psutil here")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", _no_system_psutil)
    got = m.load_psutil(m.Layout(root))
    assert got is not None and got.MARK == "from-workbench"
    sys.modules.pop("psutil", None)


def test_load_psutil_is_none_when_nowhere(tmp_path, monkeypatch) -> None:
    m = _mod()
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert m.load_psutil(m.Layout(tmp_path / "nothing")) is None


# ---- RUN-3: the PowerShell call (was 120 s) and the interpreter probe (was 60 s) are quiet periods, not wall clocks ----
def test_run_with_guard_lets_a_slow_run_that_keeps_printing_finish_past_the_quiet_period() -> None:
    m = _mod()
    code = "import time,sys\nfor i in range(8):\n print('tick',flush=True); time.sleep(0.4)\nprint('done')"
    r = m.run_with_guard([sys.executable, "-c", code], 1.5, psutil_mod=None, poll_s=0.1, say=lambda _m: None)
    assert r.returncode == 0 and r.stdout.strip().endswith("done")     # ran ~3.2 s against a 1.5 s quiet period


def test_run_with_guard_stops_and_kills_a_silent_hung_run_and_raises_timeoutexpired() -> None:
    import subprocess as sp
    m = _mod()
    with pytest.raises(sp.TimeoutExpired):
        m.run_with_guard([sys.executable, "-c", "import time; time.sleep(60)"], 1.0, psutil_mod=None, poll_s=0.1,
                         say=lambda _m: None)


def test_run_with_guard_says_so_loudly_when_psutil_is_absent(monkeypatch) -> None:
    m = _mod()
    monkeypatch.setitem(sys.modules, "psutil", None)
    said: list[str] = []
    m.run_with_guard([sys.executable, "-c", "print(1)"], 5, poll_s=0.1, say=said.append)
    assert any("psutil could not be loaded" in s for s in said)


def test_the_powershell_call_and_the_interpreter_probe_use_the_quiet_period(monkeypatch, tmp_path) -> None:
    m = _mod()
    seen: list[tuple[list, float]] = []

    def fake(argv, quiet_s, **kw):
        seen.append((list(argv), quiet_s))
        import subprocess as sp
        return sp.CompletedProcess(argv, 0, "3.13.1", "")

    monkeypatch.setattr(m, "run_with_guard", fake)
    monkeypatch.setattr(m, "pwsh_problem", lambda exe: "")
    m.WindowsShell()._ps("Write-Output 1")
    out = m.interpreter_touchpoints({"python": "C:/py/python.exe"})
    assert seen[0][1] == 120 and seen[1] == (["C:/py/python.exe", "--version"], 60)
    assert out and out[0]["version"] == "3.13.1"


def test_install_finish_no_longer_has_the_two_wall_clock_timeouts() -> None:
    text = (NESTEGG / "install_finish.py").read_text(encoding="utf-8")
    assert "timeout=120" not in text and "timeout=60)" not in text


# ---- real-child proofs for run_with_guard (kill path, not-killed path, rc, env, psutil wiring) ----
def _pid_gone(pid, wait_s=5.0):
    import time
    psutil = pytest.importorskip("psutil")
    end = time.time() + wait_s
    while time.time() < end:
        if not psutil.pid_exists(pid):
            return True
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.05)
    return False


_NEST = (
    "import subprocess,sys,time,os\n"
    "mid=\"import subprocess,sys,time;g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)']);"
    "open(sys.argv[1]+'.g','w').write(str(g.pid));time.sleep(120)\"\n"
    "c=subprocess.Popen([sys.executable,'-c',mid,sys.argv[1]])\n"
    "open(sys.argv[1],'w').write('%d %d'%(os.getpid(),c.pid));time.sleep(120)\n"
)


def test_a_quiet_stop_leaves_no_process_of_the_hung_tree_alive(tmp_path) -> None:
    import subprocess as sp
    psutil = pytest.importorskip("psutil")
    m = _mod()
    import time
    pids = tmp_path / "pids.txt"
    t0 = time.time()
    with pytest.raises(sp.TimeoutExpired):
        m.run_with_guard([sys.executable, "-c", _NEST, str(pids)], 3.0, psutil_mod=psutil, poll_s=0.1,
                         say=lambda _m: None)
    assert time.time() - t0 < 60, "the guard waited for the hung parent to end by itself instead of killing it"
    parent, child = (int(x) for x in pids.read_text().split())
    grand = int((tmp_path / "pids.txt.g").read_text())
    assert _pid_gone(parent) and _pid_gone(child) and _pid_gone(grand)


def test_a_quiet_stop_without_psutil_still_kills_the_process_it_started(tmp_path) -> None:
    import subprocess as sp
    m = _mod()
    pidf = tmp_path / "pid.txt"
    code = f"import os,time;open({str(pidf)!r},'w').write(str(os.getpid()));time.sleep(120)"
    import time
    t0 = time.time()
    with pytest.raises(sp.TimeoutExpired):
        m.run_with_guard([sys.executable, "-c", code], 1.0, psutil_mod=None, poll_s=0.1, say=lambda _m: None)
    assert time.time() - t0 < 60, "the guard waited for the hung process to end by itself instead of killing it"
    assert _pid_gone(int(pidf.read_text()))


def test_the_real_return_code_and_both_streams_come_back(tmp_path) -> None:
    m = _mod()
    r = m.run_with_guard([sys.executable, "-c", "import sys;print('o');print('e',file=sys.stderr);sys.exit(7)"], 30,
                         psutil_mod=None, say=lambda _m: None)
    assert r.returncode == 7 and r.stdout.strip() == "o" and r.stderr.strip() == "e"


def test_the_callers_environment_reaches_the_child() -> None:
    m = _mod()
    env = dict(os.environ, NESTEGG_GUARD_PROBE="value-123")
    r = m.run_with_guard([sys.executable, "-c", "import os;print(os.environ.get('NESTEGG_GUARD_PROBE'))"], 30,
                         env=env, psutil_mod=None, say=lambda _m: None)
    assert r.stdout.strip() == "value-123"


def test_a_run_that_only_writes_to_stderr_is_never_stopped_past_the_quiet_period() -> None:
    m = _mod()
    code = "import sys,time\nfor i in range(8):\n print('t',file=sys.stderr,flush=True);time.sleep(0.4)"
    r = m.run_with_guard([sys.executable, "-c", code], 1.5, psutil_mod=None, poll_s=0.1, say=lambda _m: None)
    assert r.returncode == 0 and r.stderr.count("t") == 8


def test_a_silent_busy_run_is_kept_alive_by_the_cpu_reading_run_with_guard_wires_up(monkeypatch) -> None:
    psutil = pytest.importorskip("psutil")
    m = _mod()
    monkeypatch.setattr(m, "SMOKE_SAMPLE_S", 0.5)
    code = "import time\nt=time.time()\nwhile time.time()-t<5: sum(range(10000))"
    r = m.run_with_guard([sys.executable, "-c", code], 2.0, psutil_mod=psutil, poll_s=0.1, say=lambda _m: None)
    assert r.returncode == 0


def test_a_silent_idle_run_is_stopped_even_with_a_working_cpu_reading() -> None:
    import subprocess as sp
    psutil = pytest.importorskip("psutil")
    m = _mod()
    monkeypatch_sample = 0.5
    m.SMOKE_SAMPLE_S = monkeypatch_sample
    with pytest.raises(sp.TimeoutExpired):
        m.run_with_guard([sys.executable, "-c", "import time;time.sleep(60)"], 2.0, psutil_mod=psutil, poll_s=0.1,
                         say=lambda _m: None)


def test_the_psutil_module_handed_in_is_the_one_the_cpu_reading_uses(monkeypatch) -> None:
    m = _mod()
    seen = []
    fake = object()
    monkeypatch.setattr(m, "tree_cpu_seconds", lambda pid, ps=None: (seen.append(ps), 1.0)[1])
    monkeypatch.setattr(m, "SMOKE_SAMPLE_S", 0.2)
    m.run_with_guard([sys.executable, "-c", "import time;time.sleep(1)"], 30, psutil_mod=fake, poll_s=0.1,
                     say=lambda _m: None)
    assert seen and all(x is fake for x in seen)


def test_the_note_callback_is_prefixed_with_the_command_and_says_still_working() -> None:
    m = _mod()
    said: list[str] = []
    code = "import time\nfor i in range(10):\n print('t',flush=True);time.sleep(0.3)"
    m.run_with_guard([sys.executable, "-c", code], 1.0, psutil_mod=None, poll_s=0.1, say=said.append)
    notes = [s for s in said if s.startswith(sys.executable + ": ")]
    assert notes, said

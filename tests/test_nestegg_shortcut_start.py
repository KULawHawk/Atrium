"""Guards for tools/nestegg/shortcut_start_check.py (GUI-02: the installed Workbench shortcut opens the Workbench).

A fake Windows shell stands in for the .lnk reader and a scripted process list stands in for Windows, so every check
runs on any platform (the real run is on the PC). The checks: each refusal names the first thing that failed, a
Workbench the person already had open is never stopped, a leftover process is a FAIL, a dry run never prints PASS.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

NESTEGG = Path(__file__).resolve().parents[1] / "tools" / "nestegg"


def _mod():
    spec = importlib.util.spec_from_file_location("nestegg_shortcut_start_t", NESTEGG / "shortcut_start_check.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


m = _mod()


class FakeShell:
    def __init__(self, base: Path) -> None:
        self.programs, self.desktop = base / "Programs", base / "Desktop"

    def folders(self):
        return self.programs, self.desktop

    def target(self, lnk):
        return lnk.read_text(encoding="utf-8").splitlines()[0]


class FakeProcs:
    """snapshot() answers from a script of states; launch() records the environment it was given."""

    def __init__(self, existing=None, after_launch=None, stays=False) -> None:
        self.state = dict(existing or {})
        self.after_launch = dict(after_launch or {})   # appears once launched
        self.stays = stays                             # stop() does not stop it
        self.launched: list[tuple[Path, dict]] = []
        self.stopped: list[int] = []

    def snapshot(self, envdir):
        return dict(self.state)

    def launch(self, target, env):
        self.launched.append((target, env))
        self.state.update(self.after_launch)

    def stop(self, pids):
        self.stopped.extend(pids)
        if not self.stays:
            for p in pids:
                self.state.pop(p, None)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


@pytest.fixture()
def inst(tmp_path: Path):
    root = tmp_path / "AdAstra"
    lay = m.fin.Layout(root)
    exe = lay.envs / "workbench" / "Scripts" / "conclave-workbench.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x", encoding="utf-8")
    lay.bin.mkdir(parents=True)
    launcher = lay.bin / "Open Workbench.cmd"
    launcher.write_text(f'@echo off\r\n{m.fin.BIN_MARK}\r\nsetlocal\r\nstart "" "{exe}" %*\r\n', encoding="utf-8")
    shell = FakeShell(tmp_path / "shell")
    shell.desktop.mkdir(parents=True)
    (shell.programs / "Ad Astra").mkdir(parents=True)
    (shell.desktop / f"{m.NAME}.lnk").write_text(f"{launcher}\n", encoding="utf-8")
    (shell.programs / "Ad Astra" / f"{m.NAME}.lnk").write_text(f"{launcher}\n", encoding="utf-8")
    return lay, shell, exe, launcher


def _run(lay, shell, procs, **kw):
    clk = Clock()
    rep = m.Report()
    kw.setdefault("on_windows", True)
    problem = m.check(rep, lay, shell, procs, sleep=clk.sleep, clock=clk.now, **kw)
    return rep, problem


WB = lambda pid=500, title="Conclave Workbench": {pid: ("x\\conclave-workbench.exe", title)}  # noqa: E731


def test_pass_opens_window_then_stops_only_its_own(inst, capsys) -> None:
    lay, shell, exe, launcher = inst
    jakes = {100: ("x\\conclave-workbench.exe", "Workbench (already open)")}
    procs = FakeProcs(existing=jakes, after_launch=WB())
    rep, problem = _run(lay, shell, procs)
    assert problem is None and rep.fails == 0
    assert procs.stopped == [500]                      # the new one only
    assert 100 in procs.state and 500 not in procs.state   # the person's own Workbench is untouched
    out = capsys.readouterr().out
    assert "the Workbench window 'Conclave Workbench' opened (pid 500)" in out and "cleanup" in out


def test_launch_gets_a_private_instance_key_and_no_pythonpath(inst, monkeypatch) -> None:
    lay, shell, *_ = inst
    monkeypatch.setenv("PYTHONPATH", "C:\\elsewhere")
    procs = FakeProcs(after_launch=WB())
    _run(lay, shell, procs)
    target, env = procs.launched[0]
    assert target == lay.bin / "Open Workbench.cmd"
    assert env["CONCLAVE_WORKBENCH_INSTANCE_KEY"].startswith("adastra-shortcut-check-")
    assert "PYTHONPATH" not in env


def test_start_menu_shortcut_is_checked_when_asked(inst) -> None:
    lay, shell, *_ = inst
    (shell.desktop / f"{m.NAME}.lnk").unlink()    # test-made file: only the Start menu one is left
    rep, problem = _run(lay, shell, FakeProcs(after_launch=WB()), which="start")
    assert problem is None
    rep2, problem2 = _run(lay, shell, FakeProcs(after_launch=WB()), which="desktop")
    assert problem2 and problem2.startswith("shortcut: ") and "is missing" in problem2


def test_not_windows_is_a_fail_not_a_pass(inst, capsys) -> None:
    lay, shell, *_ = inst
    procs = FakeProcs(after_launch=WB())
    rep, problem = _run(lay, shell, procs, on_windows=False)
    assert problem and problem.startswith("platform:") and rep.fails == 1 and rep.passes == 0
    assert not procs.launched


def test_target_outside_the_install_root_is_never_started(inst, tmp_path) -> None:
    lay, shell, *_ = inst
    stray = tmp_path / "elsewhere.cmd"
    stray.write_text(f'{m.fin.BIN_MARK}\r\nstart "" "{stray}"\r\n', encoding="utf-8")
    (shell.desktop / f"{m.NAME}.lnk").write_text(f"{stray}\n", encoding="utf-8")
    procs = FakeProcs(after_launch=WB())
    _rep, problem = _run(lay, shell, procs)
    assert problem and problem.startswith("launcher:") and "outside the install root" in problem
    assert not procs.launched


def test_launcher_without_the_installer_mark_is_never_started(inst) -> None:
    lay, shell, exe, launcher = inst
    launcher.write_text(f'@echo off\r\nstart "" "{exe}"\r\n', encoding="utf-8")
    procs = FakeProcs(after_launch=WB())
    _rep, problem = _run(lay, shell, procs)
    assert problem and "no mark" in problem and not procs.launched


def test_launcher_that_starts_something_else_is_never_started(inst, tmp_path) -> None:
    lay, shell, exe, launcher = inst
    launcher.write_text(f'{m.fin.BIN_MARK}\r\nstart "" "{tmp_path / "other.exe"}"\r\n', encoding="utf-8")
    procs = FakeProcs(after_launch=WB())
    _rep, problem = _run(lay, shell, procs)
    assert problem and "not in the Workbench environment" in problem and not procs.launched


def test_missing_program_is_a_fail(inst) -> None:
    lay, shell, exe, launcher = inst
    exe.rename(exe.with_name("renamed.exe"))   # test-made file, set aside
    _rep, problem = _run(lay, shell, FakeProcs(after_launch=WB()))
    assert problem and "does not exist" in problem and "not installed" in problem


def test_launcher_with_no_start_line_is_a_fail(inst) -> None:
    lay, shell, exe, launcher = inst
    launcher.write_text(f"{m.fin.BIN_MARK}\r\necho hi\r\n", encoding="utf-8")
    _rep, problem = _run(lay, shell, FakeProcs(after_launch=WB()))
    assert problem and "no `start" in problem


def test_shortcut_pointing_at_nothing_is_a_fail(inst) -> None:
    lay, shell, *_ = inst
    (shell.desktop / f"{m.NAME}.lnk").write_text("\n", encoding="utf-8")
    _rep, problem = _run(lay, shell, FakeProcs())
    assert problem and problem.startswith("shortcut target:")


def test_a_process_without_a_window_is_a_fail_and_is_still_cleaned_up(inst) -> None:
    lay, shell, *_ = inst
    procs = FakeProcs(after_launch=WB(title=""))
    rep, problem = _run(lay, shell, procs, wait_s=5)
    assert problem and problem.startswith("window:") and "none showed a window" in problem
    assert procs.stopped == [500] and 500 not in procs.state


def test_no_new_process_is_a_fail_and_nothing_is_stopped(inst) -> None:
    lay, shell, *_ = inst
    procs = FakeProcs(existing={100: ("x", "Workbench (already open)")})
    _rep, problem = _run(lay, shell, procs, wait_s=5)
    assert problem and "no new Workbench process appeared" in problem
    assert procs.stopped == [] and 100 in procs.state


def test_a_leftover_process_is_a_fail(inst) -> None:
    lay, shell, *_ = inst
    procs = FakeProcs(after_launch=WB(), stays=True)
    rep, problem = _run(lay, shell, procs)
    assert problem and problem.startswith("cleanup:") and "[500]" in problem
    assert rep.passes >= 3     # the earlier checks stay reported; the leftover is what fails it


def test_dry_run_starts_nothing_and_is_never_a_pass(inst, capsys) -> None:
    lay, shell, *_ = inst
    procs = FakeProcs(after_launch=WB())
    rep, problem = _run(lay, shell, procs, dry=True)
    assert problem is None and not procs.launched and not procs.stopped
    out = capsys.readouterr().out
    assert "TODO  start" in out and "would start" in out


def test_main_off_windows_prints_one_fail_line_and_exits_1(tmp_path, capsys) -> None:
    if m.WIN:
        pytest.skip("the not-Windows branch")
    rc = m.main(["--root", str(tmp_path / "AdAstra")])
    out = capsys.readouterr().out
    assert rc == 1 and "GUI-02 FAIL: platform:" in out and "GUI-02 PASS" not in out


def test_launcher_exe_reads_the_nestegg_start_line() -> None:
    assert m.launcher_exe('@echo off\r\nstart "" "C:\\a b\\c.exe" %*\r\n') == "C:\\a b\\c.exe"
    assert m.launcher_exe("@echo off\r\necho hi\r\n") is None


def test_the_powershell_text_takes_values_only_from_the_environment() -> None:
    for ps in (m._PS_LIST, m._PS_STOP):
        assert "$env:ADASTRA_" in ps
        assert "C:\\" not in ps
    assert "-Force" in m._PS_STOP and "^[0-9]+$" in m._PS_STOP   # only integer PIDs are ever passed on


@pytest.fixture()
def fake_windows_main(inst, monkeypatch):
    """main() as if on Windows, with the fake shell and a scripted process list in place of the real ones."""
    lay, shell, *_ = inst
    procs = FakeProcs(after_launch=WB())
    monkeypatch.setattr(m, "WIN", True)
    monkeypatch.setattr(m.fin, "SHELL", shell)
    monkeypatch.setattr(m, "WindowsProcs", lambda _shell: procs)
    return lay, procs


def test_main_dry_run_never_prints_pass_and_starts_nothing(fake_windows_main, capsys) -> None:
    lay, procs = fake_windows_main
    rc = m.main(["--root", str(lay.root), "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 0 and "GUI-02 PASS" not in out and "DRY RUN, nothing was started" in out
    assert not procs.launched and not procs.stopped


def test_main_real_run_prints_the_pass_line(fake_windows_main, capsys) -> None:
    lay, procs = fake_windows_main
    rc = m.main(["--root", str(lay.root), "--wait", "5"])
    out = capsys.readouterr().out
    assert rc == 0 and out.rstrip().splitlines()[-1] == "GUI-02 PASS" and procs.stopped == [500]


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "0", "-3", "abc"])
def test_main_rejects_a_wait_that_would_turn_the_hang_guard_off(bad, tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as e:
        m.main(["--root", str(tmp_path), "--wait", bad])
    assert e.value.code == 2 and "--wait" in capsys.readouterr().err


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0.0, -1.0])
def test_check_itself_refuses_a_bad_wait_and_starts_nothing(inst, bad) -> None:
    lay, shell, *_ = inst
    procs = FakeProcs(after_launch=WB())
    rep, problem = _run(lay, shell, procs, wait_s=bad)
    assert problem and problem.startswith("wait:") and not procs.launched


class SlowWindowProcs(FakeProcs):
    """The process starts at once but its window only shows `after_s` fake seconds later (a slow first start)."""

    def __init__(self, clk, after_s: float) -> None:
        super().__init__(after_launch={500: ("x", "")})
        self.clk, self.after_s, self.t_launch = clk, after_s, None

    def launch(self, target, env):
        super().launch(target, env)
        self.t_launch = self.clk.t

    def snapshot(self, envdir):
        st = dict(self.state)
        if self.t_launch is not None and self.clk.t - self.t_launch >= self.after_s and 500 in st:
            st[500] = ("x", "Ad Astra Workbench")
        return st


def _run_slow(lay, shell, procs, clk, **kw):
    rep = m.Report()
    problem = m.check(rep, lay, shell, procs, sleep=clk.sleep, clock=clk.now, on_windows=True, **kw)
    return rep, problem


def test_a_slow_start_that_keeps_using_cpu_gets_its_window_past_the_old_90s_cap(inst) -> None:
    lay, shell, *_ = inst
    clk = Clock()
    procs = SlowWindowProcs(clk, after_s=400)               # window after 6.7 min; the old wait gave up at 90 s
    rep, problem = _run_slow(lay, shell, procs, clk, wait_s=90, cpu_probe=lambda pids: clk.t * 0.8)
    assert problem is None, problem


def test_a_start_that_goes_quiet_is_still_stopped_after_the_quiet_period(inst) -> None:
    lay, shell, *_ = inst
    clk = Clock()
    procs = SlowWindowProcs(clk, after_s=10**9)             # never shows a window; CPU flat
    rep, problem = _run_slow(lay, shell, procs, clk, wait_s=90, cpu_probe=lambda pids: 1.0)
    assert problem and problem.startswith("window:") and "no progress for 90s" in problem
    assert procs.stopped == [500]                           # still cleaned up
    assert clk.t < 400


class FlickerProcs(SlowWindowProcs):
    """A hung start of ours (pid 500, no window, flat CPU) plus an unrelated process from the same folder that appears
    every 30 fake seconds and burns CPU (R3f, 12/22). Only pid 500 descends from the launcher this check started."""

    def __init__(self, clk) -> None:
        super().__init__(clk, after_s=10**9)

    def snapshot(self, envdir):
        assert self.clk.t < 2000, "guard never stopped (livelock)"      # without this bound a livelock would never end
        st = dict(self.state)
        if self.t_launch is not None:
            st[600 + int((self.clk.t - self.t_launch) // 30)] = ("y", "")
        return st

    def owned(self, pids):
        return [p for p in pids if p == 500]


def test_a_foreign_process_appearing_and_using_cpu_never_keeps_a_hung_start_alive(inst, capsys) -> None:
    lay, shell, *_ = inst
    clk = Clock()
    procs = FlickerProcs(clk)
    cpu = lambda pids: sum(clk.t * 0.8 if p != 500 else 1.0 for p in pids)   # foreign CPU rises, ours is flat
    rep, problem = _run_slow(lay, shell, procs, clk, wait_s=90, cpu_probe=cpu)
    assert problem and problem.startswith("window:") and "no progress for 90s" in problem, problem
    assert procs.stopped == [500]                                              # only the owned process is stopped
    assert clk.t < 400
    out = capsys.readouterr().out
    assert "WARN" in out and "other processes" in out


def test_a_foreign_window_is_never_a_pass(inst) -> None:
    lay, shell, *_ = inst

    class P(FakeProcs):
        def owned(self, pids):
            return []
    procs = P(after_launch={700: ("z", "Some other Workbench")})
    rep = m.Report()
    clk = Clock()
    problem = m.check(rep, lay, shell, procs, sleep=clk.sleep, clock=clk.now, on_windows=True, wait_s=30, cpu_probe=lambda p: 1.0)
    assert problem and problem.startswith("window:"), problem
    assert procs.stopped == []


# --- ownership layer (R3h, 12/22): the parent walk is checked here, not only through check() ---
B = 10**17                                                   # creation-time ticks; 1 s = 10**7
S = 10**7
W = (B + 10 * S, B + 10 * S + S // 10)                       # the launcher was started inside this window
T = {100: (1, B + 10 * S + S // 20), 200: (100, B + 20 * S), 300: (200, B + 30 * S), 1: (0, B)}   # live root 100 -> 200 -> 300


def test_owned_walk_takes_children_and_grandchildren_of_a_live_root_only() -> None:
    table = dict(T)
    table[400] = (1, B + 40 * S)                              # 400 hangs off some other parent
    assert m._owned_from_table(table, 100, W, [200, 300, 400]) == [200, 300]


def test_owned_walk_refuses_a_reused_parent_pid() -> None:
    """300's recorded parent pid 200 now belongs to a process created AFTER 300 (the real parent died, the pid was reused)."""
    table = dict(T)
    table[200] = (100, B + 50 * S)
    assert m._owned_from_table(table, 100, W, [300]) == []
    table[200] = (100, B + 30 * S)                            # created at the same tick: not older, refused too
    assert m._owned_from_table(table, 100, W, [300]) == []


def test_a_dead_root_still_owns_what_it_started() -> None:
    """`start` with no /wait: the cmd root exits at once, the exe is left with the dead root's pid as its parent (the real Windows case)."""
    table = {200: (100, B + 20 * S), 300: (200, B + 30 * S), 1: (0, B)}
    assert 100 not in table
    assert m._owned_from_table(table, 100, W, [200, 300]) == [200, 300]


def test_a_dead_root_never_owns_a_process_older_than_the_launch() -> None:
    table = {200: (100, B + 5 * S), 1: (0, B)}                # named pid 100 as parent, but existed before the check started
    assert m._owned_from_table(table, 100, W, [200]) == []


def test_a_reused_root_pid_cannot_adopt_strangers() -> None:
    """Root 100 exited; a stranger now holds pid 100 (created after the launch window); its children are not ours, and a child of the
    real root (created before the stranger took the pid) still is."""
    table = {100: (1, B + 100 * S), 200: (100, B + 120 * S), 250: (100, B + 20 * S), 1: (0, B)}
    assert m._owned_from_table(table, 100, W, [200, 250]) == [250]


def test_a_live_root_holder_outside_the_window_is_not_our_root() -> None:
    table = {100: (1, B + 3 * S), 200: (100, B + 20 * S), 1: (0, B)}   # created long before the launch window: another process
    assert m._owned_from_table(table, 100, W, [200]) == []


def test_a_live_root_never_owns_a_child_older_than_itself() -> None:
    table = dict(T)
    table[400] = (100, B + 5 * S)                             # names the live root as parent but was created before it
    assert m._owned_from_table(table, 100, W, [400]) == []


def test_the_launch_window_allows_two_seconds_of_clock_slack_and_no_more() -> None:
    ok = {100: (1, W[0] - S), 200: (100, B + 20 * S), 1: (0, B)}
    assert m._owned_from_table(ok, 100, W, [200]) == [200]
    late = {100: (1, W[0] - 3 * S), 200: (100, B + 20 * S), 1: (0, B)}
    assert m._owned_from_table(late, 100, W, [200]) == []


def test_owned_walk_fails_closed_on_every_gap() -> None:
    assert m._owned_from_table(T, None, W, [200, 300]) == []                   # no root: nobody is owned
    assert m._owned_from_table(T, 100, None, [200, 300]) == []                 # no launch window: nobody is owned
    assert m._owned_from_table(T, 100, W, [777]) == []                         # the pid itself is unknown
    assert m._owned_from_table({1: (2, B + 5), 2: (1, B + 4)}, 100, W, [1]) == []   # a parent loop ends, never hangs
    assert m._owned_from_table({300: (250, B + 30 * S)}, 100, W, [300]) == []  # missing link, parent not the root


def test_the_root_itself_is_not_reported_as_owned() -> None:
    assert m._owned_from_table(T, 100, W, [100]) == []


def test_parse_table_keeps_whole_numbers_only() -> None:
    txt = "100\t1\t10\n200\t100\t20\nbad\t1\t2\n300\t200\n400\t5\tx\n\n500\t-1\t3\n"
    assert m._parse_table(txt) == {100: (1, 10), 200: (100, 20)}


class _Shell:
    def __init__(self, rc=0, out="", err=""):
        self.rc, self.out, self.err, self.calls = rc, out, err, []

    def _ps(self, script, env=None):
        self.calls.append((script, env))
        import subprocess
        return subprocess.CompletedProcess(["x"], self.rc, stdout=self.out, stderr=self.err)


def test_windows_procs_owned_answers_none_until_a_launcher_was_started() -> None:
    sh = _Shell(out=f"100\t1\t{B + 10 * S + S // 20}\n200\t100\t{B + 20 * S}\n")
    wp = m.WindowsProcs(sh)
    assert wp.root_pid is None and wp.window is None
    assert wp.owned([200]) == []                              # the fail-open case: no root must mean NO pid is ours
    wp.root_pid = 100                                         # a root pid with no launch window is still nobody's
    assert wp.owned([200]) == [] and sh.calls == []
    wp.window = W
    assert wp.owned([]) == [] and sh.calls == []
    assert wp.owned([200, 999]) == [200]
    assert len(sh.calls) == 1


def test_windows_procs_owned_raises_when_the_process_table_cannot_be_read() -> None:
    wp = m.WindowsProcs(_Shell(rc=1, err="boom"))
    wp.root_pid, wp.window = 100, W
    with pytest.raises(OSError, match="boom"):
        wp.owned([200])


def test_launch_records_the_launcher_pid(monkeypatch, tmp_path) -> None:
    class P:
        pid = 4321
    seen = {}
    monkeypatch.setattr(m.subprocess, "Popen", lambda *a, **k: (seen.setdefault("a", a), P())[1])
    wp = m.WindowsProcs(_Shell())
    wp.launch(tmp_path / "x.cmd", {})
    assert wp.root_pid == 4321 and seen["a"][0][:2] == ["cmd.exe", "/c"]
    lo, hi = wp.window
    assert 0 < lo <= hi and abs(m._filetime_now() - hi) < 5 * S       # the window brackets the launch, on the clock WMI uses


def test_the_ownership_powershell_reads_creation_times_and_takes_nothing_from_the_caller() -> None:
    assert "CreationDate" in m._PS_TREE and "ParentProcessId" in m._PS_TREE and "ADASTRA" not in m._PS_TREE

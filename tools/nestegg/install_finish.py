"""Nestegg phase 4 (finish) and the doctor: Settings switches, launchers, shortcuts, the install inventory, and the
core start-up check. Go-live item 21.

  python -I install_finish.py finish --root <InstallRoot> [--readers-on A,B | --choices <file>] [--no-desktop] [--dry-run]
  python -I install_finish.py doctor --root <InstallRoot>
  python -I install_finish.py readers --root <InstallRoot>     (the opt-in readers, for the Customized checklist)

finish (after phase 3 built the parts):
  1. Settings switches. The opt-in readers (Decisions 249 A / 252 A / 267 A / 271 A) stay OFF unless the person
     ticked them in the Customized install (--readers-on from Install-AdAstra.ps1 -Customized or -ReadersOn, or a
     --choices file). The switch names and the Settings file's place are read from the installed Conclave
     (conclave.contracts.reader_switches, run in the workbench environment), never copied here. Only the ticked keys are set to true; nothing is ever switched
     off or removed; any other key is left as it is; a Settings file that cannot be read is never overwritten (FAIL);
     the previous file is kept as user_settings.json.kept-<time> before the change. A run with one ON is a research
     run (RUN-11), and the row says so.
  2. Launchers in <InstallRoot>\\bin (only where phase 3's capture launcher is not there): start the Workbench from
     its own environment, with the Tesseract, Poppler and mutool folders phase 1 recorded. The
     Scorer (Sequoia scoring screen) has no console script: its launcher runs its environment's pythonw on
     start_screen.py (a failed start is logged to <InstallRoot>\\logs\\scorer_start.log and shown), with
     %USERPROFILE%\\AdAstra Scorer as the working folder. A missing environment, module or start_screen.py is a FAIL.
  3. Shortcuts: Start menu folder "Ad Astra" (Workbench, Scorer, Doctor) and, unless --no-desktop, the
     Desktop (Workbench, Scorer). Made with the Windows shell (WScript.Shell), values passed as environment
     variables, never pasted into script text. A shortcut that is already there and is not in this installer's
     inventory is never replaced.
  4. The install inventory <InstallRoot>\\.adastra\\install_inventory.json (Atrium INSTALL_PATH_DESIGN.md section 5):
     the release and each repo's commit, every part's verified environment, and every touchpoint outside the
     install folder (shortcuts: managed; the Python interpreters, the Settings file and the capture key's place: not
     managed, path only; the key itself is never opened). The previous inventory is kept as .kept-<time>.
  5. Core start-up: the Workbench is started for real, headless (CONCLAVE_WORKBENCH_SMOKE=1, the app's own one-tick
     launch self-test, Qt offscreen, a private single-instance key), and must exit 0. Hang guard only (RUN-3).
  6. Scorer start-up: start_screen.py --check builds the Scorer's window headless and must exit 0; a window that opens
     while the module says Conclave did not load (CONCLAVE_AVAILABLE, CONCLAVE_LOAD_ERROR) fails. Same hang guard.

doctor (read-only, apart from the Workbench's own start-up log): re-checks a finished install: the repos at the
release's commits (fetch_code verify), every part's verified environment, the reader record against LensRunner's
own validator (loaded from the installed Conclave by path; it is standard library only), the Settings file reads,
every managed touchpoint in the inventory still exists and points at something that exists, and the core and Scorer start-ups.

Never: a key read or written, a Windows setting or the PATH changed, anything deleted (SEC-1, SEC-8, SEC-9).
Last line: NESTEGG-FINISH: PASS n | HOLD n | FAIL n  /  NESTEGG-DOCTOR: PASS n | HOLD n | FAIL n. Exit 0 / 2 / 1.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIN = os.name == "nt"
# RUN-3 hang guard: SMOKE_TIMEOUT_S is the QUIET period, not a whole-run clock. The start-up is stopped only
# after this long with no output and no CPU use by its process tree; a first Qt start on a cold disk that keeps
# working is never cut. A reading that cannot be taken (None) or CPU below the floor never counts as progress,
# so jitter cannot keep a hung start alive.
SMOKE_TIMEOUT_S = 900
SMOKE_MIN_CPU_FRACTION = 0.01  # of one core, over a sample window
SMOKE_SAMPLE_S = 10.0
INVENTORY_SCHEMA = 1
BIN_MARK = "REM adastra-bin v1 (written by the Nestegg installer; the next install writes it again)"


def _load(name: str, path: Path):
    """A sibling module loaded by path (python -I does not put this folder on sys.path)."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ip = _load("nestegg_install_parts", HERE / "install_parts.py")
fc = _load("nestegg_fetch_code", HERE / "fetch_code.py")
Report = ip.Report

# (shortcut name, part, console script or "-m <module>", phase-3 capture launcher file name)
SCORER_MODULE = "integration_gui"
SCORER_FOLDER = r"%USERPROFILE%\AdAstra Scorer"  # its working folder: it writes relative paths
APPS = (("Ad Astra Workbench", "workbench", "conclave-workbench", "Open Workbench.cmd"),
        ("Ad Astra Scorer", "sequoia_bridge", f"-m {SCORER_MODULE}", "Open Scorer.cmd"))
DOCTOR_NAME = "Ad Astra Doctor"
# Made by earlier installs, no longer: its console script (conclave-review-gui) only prints a notice and exits.
RETIRED_NAME = "Ad Astra Review Console"
RETIRED_CMD = "Open Review Console.cmd"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def kept_name(p: Path) -> Path:
    k = p.with_name(f"{p.name}.kept-{stamp()}")
    n = 1
    while k.exists():
        k = p.with_name(f"{p.name}.kept-{stamp()}-{n}")
        n += 1
    return k


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> tuple[object | None, str | None]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError) as exc:
        return None, f"{path} could not be read as JSON ({type(exc).__name__}: {exc})"


# ---------------------------------------------------------------- the Windows shell (replaced in tests)
_PS_FOLDERS = "[Environment]::GetFolderPath('Programs'); [Environment]::GetFolderPath('Desktop')"
_PS_LNK = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ADASTRA_LNK); "
           "$s.TargetPath = $env:ADASTRA_TARGET; $s.WorkingDirectory = $env:ADASTRA_WORKDIR; "
           "$s.Description = $env:ADASTRA_DESC; if ($env:ADASTRA_ICON) { $s.IconLocation = $env:ADASTRA_ICON }; $s.Save()")
_PS_READ = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:ADASTRA_LNK).TargetPath"


PINNED_PWSH_SHA256 = "d654a4b483453f5dde56c8529100387e3996023dce1c4b414156fdc0cc44b734"   # pwsh.exe itself (not the zip), RULEBOOK v1.339
PINNED_PWSH = r"C:\Users\jmlee\Desktop\AL\tools\pwsh-7.6.11\pwsh.exe"   # RULEBOOK PC-17 pin


def pwsh_problem(exe: str, on_windows: bool | None = None) -> str:
    """'' when the file at `exe` is the pinned pwsh 7.6.11 (sha256 of pwsh.exe), else why not. A value ADASTRA_PWSH holds is
    checked like the pinned path (R3b, 12/17): a caller's override must be this exact file. Checked on Windows only."""
    if not (WIN if on_windows is None else on_windows):
        return ""
    try:
        h = hashlib.sha256()
        with open(exe, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        got = h.hexdigest()
    except OSError as exc:
        return f"PowerShell 7 could not be read at {exe} ({exc})"
    return "" if got == PINNED_PWSH_SHA256 else f"the file at {exe} is not the pinned pwsh 7.6.11 (sha256 {got})"


class WindowsShell:
    """Start-menu and Desktop folders, and .lnk files, through the Windows shell. Values go in as environment
    variables only, so no path can change what the PowerShell text does."""

    def _ps(self, script: str, env: dict | None = None) -> subprocess.CompletedProcess:
        # every kit runs PowerShell 7 only (PC-17): the one ADASTRA_PWSH names (the launcher and the .cmd files set it), else the pin
        exe = os.environ.get("ADASTRA_PWSH") or PINNED_PWSH
        why = pwsh_problem(exe)
        if why:
            return subprocess.CompletedProcess([exe], 1, stdout="", stderr=why)
        return subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, env=ip.local_env(env), timeout=120)  # allow-list; the shortcut values ride as extras

    def folders(self) -> tuple[Path, Path]:
        if not WIN:
            raise OSError("shortcuts need Windows")
        r = self._ps(_PS_FOLDERS)
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        if r.returncode != 0 or len(lines) != 2:
            raise OSError(f"the Start menu and Desktop folders could not be read ({r.stderr.strip()[-200:]})")
        return Path(lines[0]), Path(lines[1])

    def make(self, lnk: Path, target: Path, workdir: Path, desc: str, icon: Path | None) -> None:
        r = self._ps(_PS_LNK, {"ADASTRA_LNK": str(lnk), "ADASTRA_TARGET": str(target), "ADASTRA_WORKDIR": str(workdir),
                               "ADASTRA_DESC": desc, "ADASTRA_ICON": str(icon) if icon else ""})
        if r.returncode != 0 or not lnk.is_file():
            raise OSError(f"the shortcut was not made ({r.stderr.strip()[-200:] or 'no file written'})")

    def target(self, lnk: Path) -> str:
        r = self._ps(_PS_READ, {"ADASTRA_LNK": str(lnk)})
        if r.returncode != 0:
            raise OSError(r.stderr.strip()[-200:])
        return r.stdout.strip()


SHELL = WindowsShell()


# ---------------------------------------------------------------- layout
class Layout:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.src = root / "src"
        self.envs = root / "envs"
        self.bin = root / "bin"
        self.meta = root / ".adastra"
        self.inventory = self.meta / "install_inventory.json"
        self.prereqs = self.meta / "prereqs.json"

    def env_py(self, part: str) -> Path:
        return ip.env_python(self.envs / part)

    @property
    def start_screen(self) -> Path:
        return self.src / "atrium" / "tools" / "nestegg" / "start_screen.py"


def prereq_paths(lay: Layout) -> dict:
    doc, _ = read_json(lay.prereqs)
    found = doc.get("found") if isinstance(doc, dict) else None
    return found if isinstance(found, dict) else {}


# ---------------------------------------------------------------- 1. Settings switches
_SWITCH_QUERY = ("import json;from conclave.contracts import reader_switches as r;"
                 "print(json.dumps({'keys':dict(r.OPT_IN_SWITCH_KEYS),'path':str(r.default_user_settings_path())}))")


def switch_names(lay: Layout) -> tuple[dict | None, str | None]:
    """({'keys': {lens_id: settings key}, 'path': settings file}, problem) read from the installed Conclave."""
    py = lay.env_py("workbench")
    if not py.exists():
        return None, f"the workbench environment is not built ({py})"
    r = subprocess.run([str(py), "-I", "-c", _SWITCH_QUERY], env=ip.local_env(), capture_output=True, text=True)
    try:
        ans = json.loads(r.stdout.strip().splitlines()[-1])
        assert isinstance(ans.get("keys"), dict) and isinstance(ans.get("path"), str)
        return ans, None
    except (ValueError, IndexError, AssertionError, AttributeError):
        return None, f"the installed Conclave did not name its reader switches (exit {r.returncode}: {r.stderr.strip()[-200:]})"


def settings_switches(rep: Report, lay: Layout, choices_file: Path | None, dry: bool,
                      readers_on: list[str] | None = None) -> dict | None:
    """Returns the inventory touchpoint for the Settings file, or None. The ticked readers come from a choices file
    or a --readers-on list (Install-AdAstra.ps1 -Customized / -ReadersOn), never both."""
    label = "Settings switches"
    wanted: list[str] = sorted({x.strip().lower() for x in readers_on or [] if x.strip()})
    if choices_file is not None and readers_on is not None:
        rep.row("FAIL", label, "both a choices file and --readers-on were given; no switch changed")
        return None
    if choices_file is not None:
        doc, prob = read_json(choices_file)
        if prob or not isinstance(doc, dict) or doc.get("schema") != 1 or not isinstance(doc.get("readers_on"), list) \
                or not all(isinstance(x, str) for x in doc["readers_on"]):
            rep.row("FAIL", label, f"the Customized choices {choices_file} are not readable (schema 1, readers_on: a list "
                                   f"of names){': ' + prob if prob else ''}; no switch changed")
            return None
        wanted = sorted({x.strip().lower() for x in doc["readers_on"] if x.strip()})
    names, prob = switch_names(lay)
    if names is None:
        if wanted:
            rep.row("FAIL", label, f"{prob}; the {len(wanted)} ticked reader switch(es) were NOT turned on: {', '.join(wanted)}")
        elif dry:
            rep.row("TODO", label, "would read the opt-in reader switches from the installed Conclave; none ticked, all stay OFF")
        else:
            rep.row("WARN", label, f"{prob}; nothing ticked and no switch changed, but whether any opt-in reader is already ON could not be checked")
        return None
    keys = {k.lower(): v for k, v in names["keys"].items()}
    target = Path(names["path"])
    touch = {"kind": "workbench_user_settings", "path": str(target), "managed": False, "keys_set_by_installer": []}
    unknown = [w for w in wanted if w not in keys]
    if unknown:
        rep.row("FAIL", label, f"not opt-in readers in this Conclave: {', '.join(unknown)} (they are: "
                               f"{', '.join(sorted(keys))}); no switch changed")
        return touch
    # The Settings file is read in every branch (reviewer 3, #122): a switch already ON is never reported as OFF.
    cur, prob = read_json(target)
    if prob or (cur is not None and not isinstance(cur, dict)):
        tail = f"the ticked readers stay OFF: {', '.join(wanted)}" if wanted else \
            "so whether any opt-in reader is already ON cannot be confirmed"
        rep.row("FAIL", label, f"{prob or f'{target} does not hold a JSON object'}; it is left untouched and {tail}")
        return touch
    cur = dict(cur or {})
    set_keys = [keys[w] for w in wanted]
    left_on = sorted(k for k in keys.values() if cur.get(k) is True and k not in set_keys)
    left_note = (f"; already ON before this install and left ON (never switched off), research runs (RUN-11): "
                 f"{', '.join(left_on)}") if left_on else ""
    if not wanted:
        if left_on:
            off = sorted(k for k in keys.values() if k not in left_on)
            rep.row("PASS", label, f"nothing ticked; OFF: {', '.join(off) or 'none'}{left_note}")
        else:
            rep.row("PASS", label, f"every opt-in reader stays OFF (strictest; each can be turned on later in Settings): "
                                   f"{', '.join(sorted(keys))} (read in {target})")
        return touch
    if dry:
        rep.row("TODO", label, f"would turn ON in {target}: {', '.join(set_keys)}{left_note}")
        return touch
    todo = [k for k in set_keys if cur.get(k) is not True]
    touch["keys_set_by_installer"] = set_keys
    if not todo:
        rep.row("PASS", label, f"already ON: {', '.join(set_keys)} (research runs, RUN-11){left_note}")
        return touch
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            kept = kept_name(target)
            shutil.copy2(target, kept)
            touch["previous_copy"] = str(kept)
        for k in todo:
            cur[k] = True
        atomic_write(target, json.dumps(cur, indent=2, sort_keys=True) + "\n")
    except OSError as exc:
        rep.row("FAIL", label, f"could not write {target} ({exc.strerror or exc}); the ticked readers stay OFF")
        return touch
    back, prob = read_json(target)
    if prob or not all(isinstance(back, dict) and back.get(k) is True for k in set_keys):
        rep.row("FAIL", label, f"{target} did not read back with {', '.join(set_keys)} ON")
        return touch
    rep.row("PASS", label, f"ON as ticked: {', '.join(set_keys)} in {target}. Runs using them are research runs "
                           f"(RUN-11); turn any off in Settings{left_note}")
    return touch


# ---------------------------------------------------------------- 2. launchers
def _tool_lines(found: dict) -> list[str]:
    lines = []
    if found.get("tesseract_dir"):
        lines += [f'set "CONCLAVE_TESSERACT_DIR={found["tesseract_dir"]}"', f'set "PATH={found["tesseract_dir"]};%PATH%"']
    if found.get("poppler_bin"):
        lines += [f'set "CONCLAVE_POPPLER_BIN={found["poppler_bin"]}"', f'set "PATH={found["poppler_bin"]};%PATH%"']
    if found.get("mutool_dir"):
        lines += [f'set "PATH={found["mutool_dir"]};%PATH%"']
    return lines


def module_problem(lay: Layout, part: str, module: str) -> str | None:
    """Why the part's environment cannot start this screen through start_screen.py, or None."""
    py = lay.env_py(part)
    pyw = py.with_name("pythonw.exe")
    if not py.exists() or not pyw.exists():
        return f"{py if not py.exists() else pyw} is missing (the {part} part is not installed)"
    if not lay.start_screen.is_file():
        return f"{lay.start_screen} is missing"
    probe = f"import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('{module}') else 3)"
    try:  # progress hang guard, not a wall clock (RUN-3)
        ended, r = run_guarded(lay, f"module check {part}", [str(py), "-I", "-c", probe], ip.local_env(), SMOKE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{py} could not be asked for the module {module} ({type(exc).__name__}: {exc})"
    if not ended:
        return f"{py} made no progress for {SMOKE_TIMEOUT_S}s while asked for the module {module}: stopped by the hang guard"
    if r.returncode != 0:
        return f"the module {module} is not installed in the {part} environment (exit {r.returncode}) {r.stderr.strip()[-200:]}".rstrip()
    return None


def launchers(rep: Report, lay: Layout, dry: bool) -> dict[str, Path]:
    """{shortcut name: what it starts}. Phase 3's capture launcher wins where it was written; otherwise a plain one
    in bin\\. A file in bin\\ this installer did not write is never replaced."""
    found = prereq_paths(lay)
    out: dict[str, Path] = {}
    for name, part, script, capture in APPS:
        cap = lay.root / capture
        if cap.is_file() and ip.LAUNCHER_MARK in cap.read_text(encoding="utf-8", errors="replace"):
            out[name] = cap
            rep.row("PASS", f"launcher {part}", f"{cap} (written by phase 3, Locutus capture ON)")
            continue
        module = script.removeprefix("-m ") if script.startswith("-m ") else None
        exe = lay.env_py(part).with_name("pythonw.exe") if module else ip.env_bin(lay.envs / part, script)
        dest = lay.bin / capture
        if dry:
            rep.row("TODO", f"launcher {part}", f"would write {dest} to start {exe}{' ' + script if module else ''}")
            out[name] = dest
            continue
        if module:
            why = module_problem(lay, part, module)
        else:
            why = None if exe.exists() else f"{exe} is missing (the {part} part is not installed)"
        if why:
            rep.row("FAIL", f"launcher {part}", f"{why}; no launcher, no shortcut")
            continue
        if dest.exists() and BIN_MARK not in dest.read_text(encoding="utf-8", errors="replace"):
            rep.row("FAIL", f"launcher {part}", f"{dest} exists and was not written by this installer; left untouched")
            continue
        body = ["@echo off", BIN_MARK, "setlocal", *_tool_lines(found), *ip.mineru_launcher_lines(lay.envs),
                'set "PYTHONPATH="', "set PYTHONUTF8=1"]
        if module:
            body += [f'if not exist "{SCORER_FOLDER}" mkdir "{SCORER_FOLDER}"',
                     f'cd /d "{SCORER_FOLDER}" || (echo The folder "{SCORER_FOLDER}" could not be opened. & pause & exit /b 1)',
                     f'start "" "{exe}" -I -X utf8 "{lay.start_screen}" --module {module} --log "{lay.root / "logs" / "scorer_start.log"}"']
        else:
            body.append(f'start "" "{exe}" %*')
        try:
            lay.bin.mkdir(parents=True, exist_ok=True)
            dest.write_text("\r\n".join(body) + "\r\n", encoding="ascii", newline="")
        except (OSError, UnicodeEncodeError) as exc:
            rep.row("FAIL", f"launcher {part}", f"could not write {dest} ({exc})")
            continue
        miss = [k for k in ("tesseract_dir", "poppler_bin", "mutool_dir") if not found.get(k)]
        note = f"; phase 1 recorded no {', '.join(miss)} (readers that need them will say so)" if miss else ""
        capture_note = "" if module else " (Locutus capture OFF: phase 3 did not write its launcher)"
        rep.row("PASS", f"launcher {part}", f"{dest}{capture_note}{note}")
        out[name] = dest
    return out


# ---------------------------------------------------------------- 3. shortcuts
def shortcuts(rep: Report, lay: Layout, starts: dict[str, Path], desktop: bool, old_inv: dict | None, dry: bool,
              shell=None) -> list[dict]:
    shell = shell or SHELL
    owned = {t.get("path") for t in (old_inv or {}).get("external_touchpoints", [])
             if isinstance(t, dict) and t.get("managed") and t.get("created_by") == "nestegg"}
    doctor = lay.src / "atrium" / "tools" / "nestegg" / "Doctor AdAstra.cmd"
    icon = lay.src / "Conclave" / "conclave.ico"
    icon = icon if icon.is_file() else None
    plan: list[tuple[str, str, Path]] = []  # (kind, name, target)
    for name, target in starts.items():
        plan.append(("start_menu_shortcut", name, target))
        if desktop:
            plan.append(("desktop_shortcut", name, target))
    plan.append(("start_menu_shortcut", DOCTOR_NAME, doctor))
    if dry:
        for kind, name, target in plan:
            rep.row("TODO", "shortcut", f"would make {kind.replace('_', ' ')} '{name}' -> {target}")
        return []
    try:
        programs, desk = shell.folders()
    except OSError as exc:
        rep.row("FAIL", "shortcuts", f"none made: {exc}")
        return []
    made = []
    for kind, name, target in plan:
        folder = programs / "Ad Astra" if kind == "start_menu_shortcut" else desk
        lnk = folder / f"{name}.lnk"
        label = f"{'Start menu' if kind == 'start_menu_shortcut' else 'Desktop'} '{name}'"
        if not target.exists():
            rep.row("FAIL", label, f"not made: {target} does not exist")
            continue
        if lnk.exists() and str(lnk) not in owned:
            rep.row("WARN", label, f"{lnk} already exists and is not this installer's; left untouched")
            made.append({"kind": kind, "path": str(lnk), "target": str(target), "managed": False, "left_untouched": True,
                         "note": "the user's own shortcut, left alone; doctor only checks that it still exists"})
            continue
        try:
            folder.mkdir(parents=True, exist_ok=True)
            shell.make(lnk, target, target.parent, f"{name} (Ad Astra, installed by Nestegg)", icon)
        except OSError as exc:
            rep.row("FAIL", label, str(exc))
            continue
        made.append({"kind": kind, "path": str(lnk), "target": str(target), "icon": str(icon) if icon else None,
                     "created_by": "nestegg", "managed": True})
        rep.row("PASS", label, f"{lnk} -> {target}")
    return made


def retired_surfaces(rep: Report, lay: Layout, old_inv: dict | None) -> list[dict]:
    """Review Console files an earlier install made: each one this installer can tell is its own (the launcher mark,
    or the inventory record for a shortcut) gets a WARN. Nothing is deleted or changed. Returns the shortcut records
    to keep, unmanaged, so a later run still knows them and doctor does not demand them back once deleted."""
    def warn(path: Path) -> None:
        rep.row("WARN", "old Review Console",
                f"{path} was written by an earlier install and opens nothing; you can delete it")

    for f, mark in ((lay.bin / RETIRED_CMD, BIN_MARK), (lay.root / RETIRED_CMD, ip.LAUNCHER_MARK)):
        try:
            ours = f.is_file() and mark in f.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            rep.row("FAIL", "old Review Console", f"{f} could not be read ({exc.strerror or exc}); left untouched")
            continue
        if ours:
            warn(f)
    keep = []
    for t in (old_inv or {}).get("external_touchpoints", []):
        if not (isinstance(t, dict) and t.get("created_by") == "nestegg" and (t.get("managed") or t.get("retired"))):
            continue
        path = Path(t.get("path") or "")
        if path.name == f"{RETIRED_NAME}.lnk" and path.is_file():
            warn(path)
            keep.append({"kind": t.get("kind"), "path": str(path), "created_by": "nestegg", "managed": False,
                         "retired": True})
    return keep


# ---------------------------------------------------------------- 4. inventory
def parts_state(lay: Layout) -> tuple[list[dict], list[str]]:
    cfg = json.loads((HERE / "parts.json").read_text(encoding="utf-8"))
    rows, missing = [], []
    for p in cfg["parts"]:
        env = lay.envs / p["name"]
        ver = env / ip.VERIFIED
        if ver.is_file():
            rows.append({"part": p["name"], "env": str(env), "verified": True})
        else:
            rows.append({"part": p["name"], "env": str(env), "verified": False})
            missing.append(p["name"])
    return rows, missing


def interpreter_touchpoints(found: dict) -> list[dict]:
    out = []
    for key in ("python", "python312"):
        path = found.get(key)
        if not path:
            continue
        ver = None
        try:
            r = subprocess.run([path, "--version"], env=ip.local_env(), capture_output=True, text=True, timeout=60)
            ver = (r.stdout or r.stderr).strip().removeprefix("Python ").strip() or None
        except (OSError, subprocess.SubprocessError):
            pass
        out.append({"kind": "python_interpreter", "path": path, "version": ver, "managed": False})
    return out


def write_inventory(rep: Report, lay: Layout, old: dict | None, made: list[dict], settings: dict | None,
                    starts: dict[str, Path], dry: bool, retired: list[dict] | None = None) -> None:
    pins, probs = fc.load_pins(fc.PINS)
    repos = {}
    for name in fc.REPO_DIRS:
        head, clean, prob = fc.head_and_clean(lay.src / name) if (lay.src / name).exists() else (None, None, "missing")
        repos[name] = {"commit": head, "clean": clean, **({"problem": prob} if prob else {}),
                       "release_commit": pins["repos"][name]["commit"] if pins else None}
    parts, _ = parts_state(lay)
    touch = interpreter_touchpoints(prereq_paths(lay))
    touch += made + (retired or [])
    keep_paths = {t["path"] for t in made + (retired or [])}
    for t in (old or {}).get("external_touchpoints", []):  # a managed touchpoint from an earlier run that still exists
        if isinstance(t, dict) and t.get("managed") and t.get("path") not in keep_paths and Path(t.get("path", "")).exists():
            touch.append(t)
    if settings:
        touch.append(settings)
    touch.append({"kind": "locutus_capture_key", "path": str(ip.locutus_key_path()), "managed": False,
                  "present": ip.locutus_key_path().is_file(), "note": "path only; the key is never opened or copied"})
    doc = {"schema_version": INVENTORY_SCHEMA, "written_at": now_iso(), "install_root": str(lay.root),
           "release": {"name": pins["release"] if pins else None, "status": pins["status"] if pins else None,
                       "pins_sha256": hashlib.sha256(fc.PINS.read_bytes()).hexdigest() if fc.PINS.is_file() else None},
           "repos": repos, "parts": parts,
           "launchers": {n: str(p) for n, p in starts.items()},
           "expected_shortcuts": sorted({t["path"] for t in touch if isinstance(t, dict) and t.get("path")
                                         and (t.get("left_untouched") or (t.get("managed") and t.get("kind") in ("start_menu_shortcut", "desktop_shortcut")))}),
           "external_touchpoints": touch}
    if dry:
        rep.row("TODO", "install inventory", f"would write {lay.inventory} ({len(touch)} touchpoints outside the install folder)")
        return
    try:
        lay.meta.mkdir(parents=True, exist_ok=True)
        if lay.inventory.exists():
            shutil.copy2(lay.inventory, kept_name(lay.inventory))
        atomic_write(lay.inventory, json.dumps(doc, indent=1) + "\n")
    except OSError as exc:
        rep.row("FAIL", "install inventory", f"could not write {lay.inventory} ({exc.strerror or exc})")
        return
    managed = sum(1 for t in touch if t.get("managed"))
    rep.row("PASS", "install inventory", f"{lay.inventory}: {len(touch)} touchpoints outside the install folder "
                                         f"({managed} managed), {len(parts)} parts, release {doc['release']['name']}")


# ---------------------------------------------------------------- 5. core start-up
def load_psutil(lay: Layout):
    """psutil for the CPU reading of the start-up guard, or None.

    This script runs under the bare ``py -3.13 -I``, which has no psutil. psutil IS declared, hash-locked and installed
    in the workbench environment (locks/lists/workbench_py3.13.txt, phase 3 runs before phase 4), and that environment
    is the same CPython, so its copy is loaded from its site-packages (appended last, so nothing else is shadowed).
    """
    try:
        import psutil
        return psutil
    except ImportError:
        pass
    envs = getattr(lay, "envs", None)
    if envs is None:
        return None
    env = envs / "workbench"
    cands = [env / "Lib" / "site-packages"] + sorted((env / "lib").glob("python3.*/site-packages"))
    for sp in cands:
        if (sp / "psutil").is_dir():
            sys.path.append(str(sp))
            try:
                import psutil
                return psutil
            except ImportError:
                sys.path.remove(str(sp))
    return None


def tree_cpu_seconds(pid: int, psutil=None) -> float | None:
    """Cumulative user+system CPU seconds of `pid` and its descendants; None when it cannot be read."""
    if psutil is None:
        try:
            import psutil  # type: ignore[no-redef]
        except ImportError:
            return None
    try:
        root = psutil.Process(pid)
        procs = [root] + root.children(recursive=True)
    except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied):
        return None
    total = 0.0
    for pr in procs:
        try:
            t = pr.cpu_times()
        except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied):
            continue
        total += t.user + t.system
    return total


def wait_with_progress_guard(proc, out_files, quiet_s: float, *, activity=None, clock=time.monotonic,
                             sleep=time.sleep, poll_s: float = 0.5, note=None) -> bool:
    """Wait for `proc`; return True if it ended, False if it was quiet for `quiet_s` (the caller stops it).
    Progress = a captured output file grew, or `activity()` (cumulative CPU seconds) rose by at least
    SMOKE_MIN_CPU_FRACTION of a core over a SMOKE_SAMPLE_S window. Without `activity` only output counts and the
    guard is the old fixed clock in effect; the caller says so loudly. Known limit (RUN-3, alive = extend): a process
    that burns CPU in a busy loop without output is never stopped by this guard."""
    start = clock()
    last_progress = last_note = mark_t = start
    mark_cpu = activity() if activity else None
    sizes = [-1] * len(out_files)
    while proc.poll() is None:
        now = clock()
        for i, f in enumerate(out_files):
            try:
                sz = os.fstat(f.fileno()).st_size if hasattr(f, "fileno") else os.path.getsize(f)
            except OSError:
                continue
            if sz != sizes[i]:
                if sizes[i] >= 0:
                    last_progress = now
                sizes[i] = sz
        if activity and now - mark_t >= SMOKE_SAMPLE_S:
            cpu = activity()
            if cpu is not None and mark_cpu is not None and cpu - mark_cpu >= SMOKE_MIN_CPU_FRACTION * (now - mark_t):
                last_progress = now
            if cpu is not None:
                mark_cpu = cpu
            mark_t = now
        if now - last_progress >= quiet_s:
            return False
        if note and now - last_note >= quiet_s:
            note(f"still working after {now - start:.0f}s (last progress {now - last_progress:.0f}s ago); guard extended")
            last_note = now
        sleep(poll_s)
    return True


def run_guarded(lay: Layout, label: str, argv: list[str], env: dict, timeout: int,
                cwd: str | None = None) -> tuple[bool, subprocess.CompletedProcess]:
    """(ended, result) of one start-up child under the progress hang guard (RUN-3); a stopped child is killed."""
    psutil_mod = load_psutil(lay)
    have_psutil = psutil_mod is not None
    if not have_psutil:
        print(f"{label} guard: psutil could not be loaded (not importable here and not in the workbench environment's "
              f"site-packages), so only output growth counts as progress and the guard acts like a fixed {timeout}s clock "
              "(RUN-3 wants a progress guard; psutil is declared in the workbench list and should be there)", file=sys.stderr)
    # anonymous capture files: nothing is created by name, so nothing is left behind or has to be deleted (SEC-8)
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as fo, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as fe:
        proc = subprocess.Popen(argv, stdout=fo, stderr=fe, env=env, cwd=cwd)
        ended = wait_with_progress_guard(
            proc, [fo, fe], float(timeout), activity=(lambda: tree_cpu_seconds(proc.pid, psutil_mod)) if have_psutil else None,
            note=lambda m: print(f"{label}: {m}", file=sys.stderr))
        if not ended:
            proc.kill()
            proc.wait()
        fo.flush(); fe.flush()
        fo.seek(0); fe.seek(0)
        return ended, subprocess.CompletedProcess(proc.args, proc.returncode, fo.read(), fe.read())


def core_startup(rep: Report, lay: Layout, dry: bool, timeout: int = SMOKE_TIMEOUT_S) -> None:
    label = "core start-up"
    py = lay.env_py("workbench")
    if dry:
        rep.row("TODO", label, f"would start the Workbench headless once with {py}")
        return
    if not py.exists():
        rep.row("FAIL", label, f"the workbench environment is not built ({py})")
        return
    # allow-list (child_env.py): the app's output is captured and shown on FAIL, so no key-named variable may reach it.
    # The instance name below is ours (a process id), not an inherited value; its NAME only looks like a key.
    env = ip.local_env({"CONCLAVE_WORKBENCH_SMOKE": "1", "QT_QPA_PLATFORM": "offscreen",
                        "CONCLAVE_WORKBENCH_INSTANCE_KEY": f"adastra-startup-check-{os.getpid()}", "PYTHONUTF8": "1"})
    env.pop("PYTHONPATH", None)
    found = prereq_paths(lay)
    extra = [found[k] for k in ("tesseract_dir", "poppler_bin", "mutool_dir") if found.get(k)]
    if extra:
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    t0 = time.monotonic()
    ended, r = run_guarded(lay, label, [str(py), "-I", "-m", "conclave_workbench"], env, timeout)
    if not ended:
        rep.row("FAIL", label, f"the Workbench made no progress (no output, no CPU) for {timeout}s: stopped by the hang guard")
        return
    secs = time.monotonic() - t0
    if r.returncode == 0:
        rep.row("PASS", label, f"the Workbench started headless and exited cleanly in {secs:.0f}s (its own launch self-test)")
    else:
        tail = (r.stderr.strip() or r.stdout.strip())[-400:]
        rep.row("FAIL", label, f"the Workbench start-up exited {r.returncode}: {tail}")
    rep.row("INFO", "review console start-up", "not started here: its own window is not built yet, so no shortcut is made "
                                               "for it; its imports are proven by phase 3's probe")


# ---------------------------------------------------------------- 6. Scorer start-up
def scorer_startup(rep: Report, lay: Layout, dry: bool, timeout: int = SMOKE_TIMEOUT_S) -> None:
    label = "scorer start-up"
    py = lay.env_py("sequoia_bridge")
    if dry:
        rep.row("TODO", label, f"would build the Scorer's window headless once with {py}")
        return
    if not py.exists():
        rep.row("FAIL", label, f"the sequoia_bridge environment is not built ({py})")
        return
    if not lay.start_screen.is_file():
        rep.row("FAIL", label, f"{lay.start_screen} is missing")
        return
    env = ip.local_env({"PYTHONUTF8": "1"})
    env.pop("PYTHONPATH", None)
    found = prereq_paths(lay)
    extra = [found[k] for k in ("tesseract_dir", "poppler_bin", "mutool_dir") if found.get(k)]
    if extra:
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    log = Path(tempfile.gettempdir()) / f"adastra-scorer-check-{os.getpid()}.log"  # written only on failure
    t0 = time.monotonic()
    ended, r = run_guarded(lay, label, [str(py), "-I", "-X", "utf8", str(lay.start_screen), "--module", SCORER_MODULE,
                                        "--log", str(log), "--check", "--require-true", "CONCLAVE_AVAILABLE", "--require-true", "SEQUOIA_AVAILABLE",
                                        "--require-none", "CONCLAVE_LOAD_ERROR"], env, timeout, cwd=tempfile.gettempdir())
    if not ended:
        rep.row("FAIL", label, f"the Scorer made no progress (no output, no CPU) for {timeout}s: stopped by the hang guard")
    elif r.returncode == 0:
        rep.row("PASS", label, f"the Scorer's window was built headless in {time.monotonic() - t0:.0f}s")
    else:
        tail = (r.stderr.strip() or r.stdout.strip())[-600:]
        rep.row("FAIL", label, f"the Scorer start-up exited {r.returncode}: {tail}")


# ---------------------------------------------------------------- doctor
def doctor_reader_record(rep: Report, lay: Layout) -> None:
    rec = lay.envs / "reader_envs.json"
    mod_path = lay.src / "Conclave" / "conclave_infra_lensrunner" / "src" / "conclave_lensrunner" / "reader_envs.py"
    if not rec.is_file():
        rep.row("FAIL", "reader record", f"{rec} is missing")
        return
    if not mod_path.is_file():
        rep.row("FAIL", "reader record", f"LensRunner's validator {mod_path} is missing from the installed Conclave")
        return
    try:
        mod = _load("conclave_lensrunner_reader_envs_by_path", mod_path)
        r = mod.load_reader_envs(rec)
    except Exception as exc:  # the validator's own refusal names the problem; anything else is also a FAIL
        rep.row("FAIL", "reader record", f"{type(exc).__name__}: {str(exc)[:400]}")
        return
    ok = r.installed_lens_ids()
    notok = sorted(f"{e.part} ({e.status})" for e in r.entries if e.status != "PASS")
    rep.row("PASS", "reader record", f"valid by LensRunner's own check; {len(ok)} readers installed: {', '.join(ok) or 'none'}")
    if notok:
        rep.row("WARN", "readers not installed", ", ".join(notok))


def doctor_mineru_config(rep: Report, lay: Layout) -> None:
    """Decision 102 A: the MinerU reader reads only the install's own config, through the launchers. Every launcher
    this installer wrote (bin\\ and phase 3's capture launchers) must set MINERU_TOOLS_CONFIG_JSON to that file; one
    that does not is a FAIL. With the MinerU part installed, the file must exist and name a models-dir.pipeline
    folder that exists. A mineru.json in the home folder is only reported, never read or touched."""
    label = "MinerU config"
    want = ip.mineru_launcher_lines(lay.envs)
    seen = bad = 0
    for _, _, _, capture in APPS:
        for f, mark in ((lay.bin / capture, BIN_MARK), (lay.root / capture, ip.LAUNCHER_MARK)):
            if not f.is_file():
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if mark not in text:
                continue  # not written by this installer; never judged or changed here
            seen += 1
            lines = [ln.strip() for ln in text.splitlines()]
            if not all(w in lines for w in want):
                bad += 1
                rep.row("FAIL", label, f"{f} does not point MinerU at {ip.mineru_own_config(lay.envs)} or does not put "
                                       "the MinerU and Marker programs on PATH (run the installer again to rewrite its launchers)")
    home = Path.home() / "mineru.json"
    if home.exists():
        rep.row("INFO", label, f"{home} exists; Ad Astra does not read it and left it untouched")
    parts, _ = parts_state(lay)
    if not any(r["part"] == "MinerU" and r["verified"] for r in parts):
        rep.row("INFO", label, "the MinerU part is not installed here; its config is not checked")
        return
    cfg = ip.mineru_own_config(lay.envs)
    pdir = ip._mineru_pipeline_of(cfg)
    pin = ip.mineru_pinned_snapshot_name()
    if pdir is None:
        rep.row("FAIL", label, f"{cfg} is missing or names no models-dir.pipeline (run the installer again)")
    elif pin is None:
        rep.row("FAIL", label, "models_pinned.json names no MinerU model with mineru_config; the config cannot be checked")
    elif pdir.name != pin[1] or pdir.parent.name != "snapshots" or pdir.parent.parent.name != pin[0]:
        rep.row("FAIL", label, f"{cfg} names {pdir}, not the pinned snapshot {pin[0]}/snapshots/{pin[1]} (run the installer again)")
    elif not pdir.is_dir():
        rep.row("FAIL", label, f"{cfg} names {pdir}, which is not there (run the installer again)")
    elif not bad:
        if seen == 0:
            rep.row("INFO", label, "no launcher written by this installer was found to check (phase 4 writes them)")
        rep.row("PASS", label, f"{cfg} names the pinned snapshot {pdir}; {seen} launcher(s) point MinerU at it")


def doctor_home_copy(rep: Report, lay: Layout) -> None:
    """Every home-copy file hashed again, each named linked or separate (reviewer 3, option A condition 1)."""
    sc = ip._saved_copies()
    home = sc.home_folder(sc.load_config(), lay.root)
    linked, separate, failed = sc.home_report(home, say=print)
    gaps = sc.placed_report(home, say=print)  # a placed file with no home copy at all (reviewer 3 on #124)
    if gaps:
        rep.row("FAIL", "home copy", f"{gaps} installed file(s) have no home copy in {home} (rows above); run the install again with room on that drive")
    if failed:
        rep.row("FAIL", "home copy", f"{failed} file(s) missing or changed in {home} (rows above); take them again from the release")
    elif not gaps:
        rep.row("PASS", "home copy", f"{home}: {linked} linked to the installed files, {separate} separate copies, all match their pins")


def doctor(rep: Report, lay: Layout, shell=None) -> None:
    shell = shell or SHELL
    pins, probs = fc.load_pins(fc.PINS)
    for pr in probs:
        rep.row("FAIL", "release pins", pr)
    if pins:
        print("--- repos")
        fc.verify(lay.src, pins, rep)  # fetch_code's rows land in this report
        if pins["status"] != "tested":
            rep.row("HOLD", "release", f"{pins['release']} is a {pins['status']}, not a tested release")
    print("--- parts")
    parts, missing = parts_state(lay)
    if missing:
        rep.row("FAIL", "parts", f"{len(missing)} of {len(parts)} not installed (no verified environment): {', '.join(missing)}")
    else:
        rep.row("PASS", "parts", f"all {len(parts)} have a verified environment")
    doctor_reader_record(rep, lay)
    print("--- MinerU config")
    doctor_mineru_config(rep, lay)
    print("--- home copy")
    doctor_home_copy(rep, lay)
    print("--- settings")
    names, prob = switch_names(lay)
    if names is None:
        rep.row("FAIL", "Settings switches", prob)
    else:
        cur, prob = read_json(Path(names["path"]))
        if prob or (cur is not None and not isinstance(cur, dict)):
            rep.row("FAIL", "Settings file", f"{prob or names['path'] + ' does not hold a JSON object'}: every opt-in "
                                             "reader reads OFF until it is fixed")
        else:
            on = sorted(k for k in names["keys"].values() if (cur or {}).get(k) is True)
            rep.row("PASS", "Settings file", f"{names['path']} reads; opt-in readers ON: {', '.join(on) or 'none (strictest)'}")
    print("--- inventory")
    inv, prob = read_json(lay.inventory)
    if inv is None:
        rep.row("FAIL", "install inventory", prob or f"{lay.inventory} is missing (phase 4 has not run)")
    elif not isinstance(inv, dict) or inv.get("schema_version") != INVENTORY_SCHEMA:
        rep.row("FAIL", "install inventory", f"{lay.inventory}: schema_version must be {INVENTORY_SCHEMA}")
    else:
        bad = 0
        tps = [t for t in inv.get("external_touchpoints", []) if isinstance(t, dict)]
        n_managed = sum(1 for t in tps if t.get("managed"))
        # Every left-alone record (a user's own shortcut finish did not touch) is checked on its own: well formed
        # (left_untouched exactly true, a non-empty string path) and still on disk. A bad or vanished one is a FAIL.
        left = [t for t in inv.get("external_touchpoints", []) if isinstance(t, dict) and "left_untouched" in t]
        left_ok = []
        for t in left:
            path = t.get("path")
            if t.get("left_untouched") is not True or not isinstance(path, str) or not path.strip():
                rep.row("FAIL", "left-alone shortcut", f"an inventory record is not well formed: {t!r} (run the installer again)")
                bad += 1
            elif not Path(path).exists():
                rep.row("FAIL", "left-alone shortcut", f"{path} was left alone as the user's own and is now missing (run the installer again to put a shortcut back)")
                bad += 1
            else:
                left_ok.append(path)
        # finish writes the list of shortcuts it expects (made, or found already there). Each must exist and be accounted for
        # by a managed record or a well-formed left-alone record, so a record alone never excuses a missing shortcut.
        exp = inv.get("expected_shortcuts")
        accounted = {t.get("path") for t in tps if t.get("managed")} | set(left_ok)
        if isinstance(exp, list):
            for e in exp:
                if not isinstance(e, str) or not e.strip():
                    rep.row("FAIL", "install inventory", f"expected_shortcuts holds a bad entry: {e!r} (run the installer again)")
                    bad += 1
                elif e not in accounted:
                    rep.row("FAIL", "install inventory", f"{e} is an expected shortcut with no record of it (run the installer again)")
                    bad += 1
        if n_managed == 0:
            # nothing examined is not a pass. The one legitimate zero: every expected shortcut already existed as the user's own
            if not (isinstance(exp, list) and exp and left_ok):
                rep.row("FAIL", "install inventory", f"{lay.inventory} lists no managed touchpoints, so nothing was checked (run the installer again)")
                bad += 1
            else:
                rep.row("INFO", "install inventory", f"no managed touchpoints: {len(left_ok)} shortcut(s) already existed as the user's own and were left untouched")
        for t in inv.get("external_touchpoints", []):
            if not isinstance(t, dict) or not t.get("managed"):
                continue
            p = Path(t.get("path", ""))
            tgt = Path(t["target"]) if t.get("target") else None
            if not p.exists():
                rep.row("FAIL", t.get("kind", "touchpoint"), f"{p} is missing (run the installer again to put it back)")
                bad += 1
            elif tgt is not None and not tgt.exists():
                rep.row("FAIL", t.get("kind", "touchpoint"), f"{p} points at {tgt}, which is missing")
                bad += 1
        if not bad:
            if n_managed:
                rep.row("PASS", "install inventory", f"{n_managed} managed touchpoints present and pointing at files that exist")
            else:
                rep.row("PASS", "install inventory", f"{len(left_ok)} shortcut(s) the user already had are present and were left alone; finish made none")
    print("--- start-up")
    core_startup(rep, lay, False)
    scorer_startup(rep, lay, False)


def final(rep: Report, tag: str, dry: bool = False) -> int:
    if dry and not rep.fails:  # a dry run proves nothing installed: never a PASS line (DEC-18)
        print(f"{tag}: DRY RUN, nothing changed (see the TODO rows)")
        return 0
    if rep.fails:
        print(f"{tag}: FAIL {rep.fails}, HOLD {rep.holds}, PASS {rep.passes}")
        return 1
    if rep.holds:
        print(f"{tag}: HOLD {rep.holds}, PASS {rep.passes} (not a clean result: see the HOLD rows)")
        return 2
    print(f"{tag}: PASS {rep.passes}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ip.ce.utf8_stdout()
    ap = argparse.ArgumentParser(description="Nestegg phase 4 (finish) and the doctor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("finish")
    f.add_argument("--root", type=Path, required=True)
    f.add_argument("--choices", type=Path, default=None)
    f.add_argument("--no-desktop", action="store_true")
    f.add_argument("--dry-run", action="store_true")
    f.add_argument("--readers-on", default=None, help="comma-separated opt-in readers to turn ON (default: none)")
    d = sub.add_parser("doctor")
    d.add_argument("--root", type=Path, required=True)
    r = sub.add_parser("readers", help="list the installed Conclave's opt-in readers (for the Customized checklist)")
    r.add_argument("--root", type=Path, required=True)
    a = ap.parse_args(argv)
    lay = Layout(a.root)
    rep = Report()
    if a.cmd == "readers":
        names, prob = switch_names(lay)
        if names is None:
            print(f"NESTEGG-READERS: FAIL {prob}")
            return 1
        for lens in sorted(names["keys"]):
            print(f"READER {lens}")
        print(f"NESTEGG-READERS: PASS {len(names['keys'])} (all OFF unless ticked; Settings file {names['path']})")
        return 0
    if a.cmd == "doctor":
        print(f"Nestegg doctor: {lay.root} (read-only)")
        doctor(rep, lay)
        return final(rep, "NESTEGG-DOCTOR")
    dry = a.dry_run
    print(f"Nestegg phase 4 (finish): {lay.root}{'  [DRY RUN]' if dry else ''}")
    old, prob = read_json(lay.inventory)
    if prob:
        rep.row("WARN", "install inventory", f"{prob}; it is kept as .kept-<time> and a new one is written")
        old = None
    ron = None if a.readers_on is None else [x for x in a.readers_on.split(",") if x.strip()]
    settings = settings_switches(rep, lay, a.choices, dry, ron)
    starts = launchers(rep, lay, dry)
    made = shortcuts(rep, lay, starts, not a.no_desktop, old if isinstance(old, dict) else None, dry)
    retired = retired_surfaces(rep, lay, old if isinstance(old, dict) else None)
    write_inventory(rep, lay, old if isinstance(old, dict) else None, made, settings, starts, dry, retired)
    core_startup(rep, lay, dry)
    scorer_startup(rep, lay, dry)
    return final(rep, "NESTEGG-FINISH", dry)


if __name__ == "__main__":
    sys.exit(main())

"""The environment a child process of the installer gets (SEC-1 / SEC-6; follow-up to Atrium #196).

#196 stripped key-named variables from ``pytest_env`` and ``run()`` only. Every child started directly (the Workbench
start-up, the shortcut launch, PowerShell, git, gh, the ``-I -c`` probes) still inherited this process's whole
environment (reviewer R3j, 12/22). This module is the one place that decides what a child may see:

  strip_key_vars(env)        deny by NAME: a copy without any key-named variable (pip, a part's tests, model downloads)
  child_env(tier, extra)     allow by NAME: built from an allow-list, then the key-name rule is applied on top

Names are matched; a value is never read, printed, logged or compared. Standard library only, no import of a sibling
(every installer file runs with ``python -I`` and loads this file by path).

Tiers (each one is the tier before it plus a few names):
  local    probes, the Workbench start-up, the shortcut launch, PowerShell, local git commands. No network settings.
  network  local + proxy and certificate-bundle names, for a child that must reach the network without a credential.
  github   network + the GitHub CLI's own credential names. ONLY for a child whose job is to talk to GitHub (gh, and
           the git clone / fetch that uses gh's credential helper). This is the one place a credential-named variable
           is passed on purpose, and only those exact names.

The safety switch HF_HUB_DISABLE_IMPLICIT_TOKEN contains the word TOKEN, so the key-name rule alone would strip it
(reviewer R3b, 12/22). It is exempt by EXACT name (never a pattern: a longer or different name is still stripped), and
every environment built here sets it to "1" itself, so the inherited value is never used and nothing can ride through
under that name.
"""

from __future__ import annotations

import os
import re
import sys

# Same pattern as the launcher's key check (IN11_RUN.ps1) and RUN_WITH_ALLOWLIST_ENV rev3. Format only, never a value.
KEY_LIKE = re.compile(r"(?i)(^|[_\-.])(KEY|KEYS|TOKEN|SECRET|PASSWORD|PASSWD|PIN|PAT|CREDENTIAL|CREDENTIALS|AUTH|COOKIE|SESSION|SAS|PRIVATE)($|[_\-.])|APIKEY|ACCESSKEY|TOKEN|SECRET|PASSW|CREDENTIAL")

HF_NO_IMPLICIT_TOKEN = "HF_HUB_DISABLE_IMPLICIT_TOKEN"
# EXACT names that match KEY_LIKE and are not keys. Kept in step with the launcher (IN11_RUN.ps1 Get-KeyNamedVars).
KEY_SAFE_EXACT = frozenset({HF_NO_IMPLICIT_TOKEN})

_WIN = os.name == "nt"


def _norm(name: str) -> str:
    """Windows variable names are case-insensitive; elsewhere the name is taken as written."""
    # isascii() first: str.upper() folds some look-alike Unicode letters onto ASCII ones (the dotless i becomes I), so a name such
    # as HF_HUB_DISABLE_IMPLıCIT_TOKEN would otherwise become the exempt name. A non-ASCII name is never normalised, so it never
    # equals an exempt name and stays key-named (stripped).
    return name.upper() if (_WIN and name.isascii()) else name


def utf8_stdout(stream=None) -> None:
    """When Install-AdAstra.ps1 pipes a phase's rows to keep them for LATEST_RESULT.txt (it sets ADASTRA_UTF8_STDOUT),
    write them as UTF-8, a line at a time: a pipe would otherwise use the Windows code page (a path outside it would
    raise) and hold rows back in a buffer."""
    stream = stream or sys.stdout
    if os.environ.get("ADASTRA_UTF8_STDOUT") == "1" and hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


def is_key_named(name: str) -> bool:
    """True when the NAME looks like a key, token, password or session variable. The exact-name exemptions are not."""
    return bool(KEY_LIKE.search(name)) and _norm(name) not in KEY_SAFE_EXACT


def strip_key_vars(env: dict[str, str]) -> dict[str, str]:
    """A copy of ``env`` without any key-named variable. Names are matched, values never read or printed."""
    return {k: v for k, v in env.items() if not is_key_named(k)}


def no_implicit_token(env: dict[str, str]) -> dict[str, str]:
    """``env`` with the Hugging Face safety switch set by us (in place, and returned): the library then never attaches
    the token file from the default Hugging Face folder. The inherited value under that name is replaced, never used."""
    for k in [k for k in env if _norm(k) == HF_NO_IMPLICIT_TOKEN]:
        del env[k]
    env[HF_NO_IMPLICIT_TOKEN] = "1"
    return env


# ---- the allow-list -------------------------------------------------------------------------------------------------
# Windows names are the launcher's own list (IN11_RUN.ps1 $script:AllowEnv, kit IN-11 v6l), so a child started here sees
# no less than the launcher's clean child already does. Compared upper-case.
_SYSTEM = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432", "ALLUSERSPROFILE", "PUBLIC", "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL", "PROCESSOR_REVISION", "NUMBER_OF_PROCESSORS", "OS", "PSMODULEPATH",
    "USERNAME", "USERDOMAIN", "COMPUTERNAME", "LOGONSERVER", "SESSIONNAME", "HOME",
    # the install volume check reads these in THIS process only; a launcher (.cmd) started as a child may read them too
    "ONEDRIVE", "ONEDRIVECONSUMER", "ONEDRIVECOMMERCIAL",
    # POSIX (CI and the Linux test machines)
    "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ", "TMPDIR", "TERM", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
    "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
    # Python switches that change output or diagnostics only (never where code is loaded from)
    "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONFAULTHANDLER", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
    # pip: where its download cache is, nothing that can name an index (an index URL can carry a password)
    "PIP_CACHE_DIR", "PIP_DISABLE_PIP_VERSION_CHECK",
    "CI",
})
# Whole families the installer, the launcher or the installed readers read (install_parts.py hf_hub_cache, the reader
# manifests' own variable names, htrlens_models.py, the Workbench). A key-named member of a family is still dropped.
_PREFIXES = ("ADASTRA_", "NESTEGG_", "IN11_", "CONCLAVE_", "HF_", "HUGGINGFACE_", "TRANSFORMERS_", "MINERU_", "DOCLING_",
             "TESSDATA_", "KRAKEN_", "PADDLE_", "TORCH_", "CUDA_", "NVIDIA_", "OMP_", "MKL_", "QT_", "XDG_", "LC_",
             "GATE3_", "RUNNER_", "GITHUB_")
_NETWORK = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
                      "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "GIT_SSL_CAINFO", "NODE_EXTRA_CA_CERTS"})
# The GitHub CLI's own names. Passed ONLY in the github tier, to a child whose job is GitHub. Names, never values.
_GITHUB = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST",
                     "GH_CONFIG_DIR", "GH_REPO"})
TIERS = ("local", "network", "github")


def allowed(name: str, tier: str = "local", also: frozenset[str] | set[str] | tuple[str, ...] = ()) -> bool:
    """Whether a variable NAME may reach a child of that tier. ``also``: more exact names the caller's own data files
    name (a reader manifest's model-folder variable); a key-named one is refused like any other."""
    if tier not in TIERS:
        raise ValueError(f"unknown child-environment tier {tier!r} (one of {', '.join(TIERS)})")
    up = name.upper()
    if tier == "github" and up in _GITHUB:
        return True
    if is_key_named(name):
        return False
    if up in _SYSTEM or up.startswith(_PREFIXES) or _norm(name) in KEY_SAFE_EXACT or name in also:
        return True
    return tier in ("network", "github") and up in _NETWORK


def child_env(tier: str = "local", extra: dict[str, str] | None = None, environ: dict[str, str] | None = None,
              also: frozenset[str] | set[str] | tuple[str, ...] = ()) -> dict[str, str]:
    """The environment for one child: the allowed names from ``environ`` (default: this process), the Hugging Face
    safety switch set to "1", then ``extra`` on top. ``extra`` is the caller's own, named in code (a private instance
    name, a file PATH); it is not filtered, so a caller never puts an inherited value there."""
    src = os.environ if environ is None else environ
    env = {k: v for k, v in src.items() if allowed(k, tier, also)}
    no_implicit_token(env)
    env.update(extra or {})
    return env


def dropped_names(tier: str = "local", environ: dict[str, str] | None = None,
                  also: frozenset[str] | set[str] | tuple[str, ...] = ()) -> list[str]:
    """The NAMES ``child_env`` leaves out, sorted, for a log line. Never a value or its length."""
    src = os.environ if environ is None else environ
    return sorted(k for k in src if not allowed(k, tier, also))

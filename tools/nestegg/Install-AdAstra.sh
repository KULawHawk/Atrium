#!/usr/bin/env bash
# Install-AdAstra.sh - the Linux counterpart of Install-AdAstra.ps1 (Decision 262, Jake 11/30: native on the PC and
# on the Dell, one torch). The same phases, the same exact hash-checked parts, the same PASS / HOLD / FAIL lines.
# install_parts.py picks the hash list from the machine type itself: linux_x86_64 or linux_aarch64 (the Dell).
#
#   bash Install-AdAstra.sh                          (installs into ~/AdAstra)
#   bash Install-AdAstra.sh --dry-run                (says what each phase would do; installs nothing)
#   bash Install-AdAstra.sh --bundle /path/RC-1      (the code from an offline bundle instead of GitHub)
#   bash Install-AdAstra.sh --src ~/dev              (use clones already there: checked, never changed)
#   bash Install-AdAstra.sh --install-root /data/AdAstra
#
# It runs, in order, stopping at the first phase that FAILs (a HOLD carries on and is reported at the end):
#   phase 1  (in this script)  CHECKS the Linux programs: Python for every part's version (parts.json), Git, GitHub
#                              CLI (only when the code comes from GitHub), Tesseract, Poppler (pdftoppm), MuPDF
#                              (mutool). It installs nothing and never runs sudo or a package manager: a missing
#                              program is a FAIL row naming it, and the person installs it.
#   phase 2  fetch_code.py     the five repos at the release's pinned commits (release_pins.json)
#   phase 3  install_parts.py  every part in its own environment from exact, hash-checked versions for this
#                              machine type, then the reader record and each reader's self-test
#   phase 4  install_finish.py is Windows-only today (.cmd launchers, Start menu .lnk shortcuts). It is NOT run
#                              here: phase 4 is a named HOLD, so a Linux install never ends PASS until a Linux
#                              finish step exists. The Workbench starts from <install root>/envs/workbench/bin.
# It deletes nothing, changes no system setting, reads no key.
# Last line: NESTEGG-INSTALL: PASS | HOLD | FAIL | DRY RUN (never a silent pass). Exit 0 / 2 / 1 / 0.
set -u

INSTALL_ROOT="${HOME}/AdAstra"
SRC=""
BUNDLE=""
DRY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --install-root) INSTALL_ROOT="${2:?--install-root needs a folder}"; shift 2 ;;
        --src) SRC="${2:?--src needs a folder}"; shift 2 ;;
        --bundle) BUNDLE="${2:?--bundle needs a folder}"; shift 2 ;;
        --dry-run) DRY=1; shift ;;
        --customized|--readers-on|--no-desktop)
            echo ""; echo "NESTEGG-INSTALL: FAIL - $1 belongs to phase 4 (finish), which is Windows-only today; nothing installed"; exit 1 ;;
        *) echo ""; echo "NESTEGG-INSTALL: FAIL - unknown option '$1'; nothing installed"; exit 1 ;;
    esac
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHECK_ONLY=0
[ -n "$SRC" ] && CHECK_ONLY=1
[ -z "$SRC" ] && SRC="${INSTALL_ROOT}/src"
ENVS="${INSTALL_ROOT}/envs"
REPOS="Conclave locutus sequoia obsidian atrium"
HOLDS=""
PY="python3.13"

done_() { echo ""; echo "$1"; exit "$2"; }
add_hold() { if [ -n "$HOLDS" ]; then HOLDS="${HOLDS}, $1"; else HOLDS="$1"; fi; }

# Free space before each phase, as in Install-AdAstra.ps1 (reviewer 3, option A condition 6). Phase 3's worst case
# is the same measured figure, less what the install folder already holds (saved_copies.py held: linked bytes once).
PHASE3_WORST_GB=115
free_gb() {
    local d="$INSTALL_ROOT"
    while [ ! -d "$d" ] && [ "$d" != "/" ]; do d="$(dirname "$d")"; done
    df -Pk -- "$d" 2>/dev/null | awk 'NR==2 { printf "%.1f", $4 / 1048576 }'
}
held_gb() {
    [ -d "$INSTALL_ROOT" ] || { echo 0; return; }
    local out
    out="$("$PY" -I "${HERE}/saved_copies.py" held "$INSTALL_ROOT" 2>/dev/null)" || { echo 0; return; }
    case "$out" in ''|*[!0-9.]*) echo 0 ;; *) echo "$out" ;; esac
}
need_free() {  # $1 phase, $2 GB needed
    [ "$DRY" = 1 ] && return 0
    local free
    free="$(free_gb)"
    [ -n "$free" ] || done_ "NESTEGG-INSTALL: FAIL - could not read free space on the install drive before $1; nothing more started" 1
    if awk -v f="$free" -v n="$2" 'BEGIN { exit !(f < n) }'; then
        done_ "NESTEGG-INSTALL: FAIL - $1 needs about $2 GB free for ${INSTALL_ROOT}, ${free} GB free; $1 not started (free space and run again: finished work is kept)" 1
    fi
    echo "PASS  free space before $1: ${free} GB free, about $2 GB needed"
}

if [ "$CHECK_ONLY" = 1 ] && [ -n "$BUNDLE" ]; then done_ 'NESTEGG-INSTALL: FAIL - give --src (clones already there) or --bundle (offline code), not both' 1; fi
if [ -n "$BUNDLE" ] && [ ! -f "${BUNDLE}/bundle_manifest.json" ]; then
    done_ "NESTEGG-INSTALL: FAIL - ${BUNDLE} holds no bundle_manifest.json; nothing installed" 1
fi

need_free 'phase 1' 3
echo "=== phase 1 of 4: Linux programs (checked, never installed) ==="
P1_FAILS=0
p1_row() {  # $1 status, $2 what, $3 detail
    printf '%-5s %-30s %s\n' "$1" "$2" "$3"
    [ "$1" = FAIL ] && P1_FAILS=$((P1_FAILS + 1))
    return 0
}
echo "machine: $(uname -s) $(uname -m)"
if command -v "$PY" >/dev/null 2>&1; then
    p1_row PASS "Python 3.13" "$(command -v "$PY")"
    # read first, then loop: an unreadable parts.json must be a FAIL row, never an empty loop that passes (reviewer 3, A1)
    VERS="$("$PY" -I -c "import json,sys; print(' '.join(sorted({p['python'] for p in json.load(open(sys.argv[1], encoding='utf-8'))['parts']} - {'3.13'})))" "${HERE}/parts.json" 2>/dev/null)"
    VRC=$?
    if [ "$VRC" != 0 ]; then
        p1_row FAIL "parts.json" "${HERE}/parts.json could not be read for the parts' Python versions (exit ${VRC}); the other Pythons are not checked"
    else
        for ver in $VERS; do
            if command -v "python${ver}" >/dev/null 2>&1; then p1_row PASS "Python ${ver}" "$(command -v "python${ver}") (parts.json names it)"
            else p1_row FAIL "Python ${ver}" "python${ver} is not on PATH; parts.json builds parts on it (install it, then run again)"; fi
        done
    fi
else
    p1_row FAIL "Python 3.13" "python3.13 is not on PATH (install it, then run again); the other Python versions are checked after it"
fi
p1_tool() {  # $1 label, $2 command, $3 why, $4 the flag that makes it print its version, $5 the pattern its first version line must match
    if ! command -v "$2" >/dev/null 2>&1; then
        p1_row FAIL "$1" "$2 is not on PATH: $3 (install it, then run again)"; return 0
    fi
    # present is not usable: a program on PATH that cannot start (a missing shared library) must not read as "works".
    # It must exit 0 AND print its own name with a version (an error like "GLIBC_2.38 not found" has digits and dots but not that)
    local ver rc
    ver="$("$2" "$4" 2>&1 < /dev/null)"; rc=$?
    ver="$(printf '%s' "$ver" | head -n 3 | tr '\n' ' ')"
    if [ "$rc" -eq 0 ] && printf '%s' "$ver" | grep -Eq "$5"; then p1_row PASS "$1" "$(command -v "$2")"
    else p1_row FAIL "$1" "$2 is on PATH but '$2 $4' did not exit 0 with its own version line (exit ${rc}: ${ver:-no output}): $3 (reinstall it, then run again)"; fi
}
p1_tool Git git "the five repos are git clones" --version '^git version [0-9]+\.[0-9]+'
if [ "$CHECK_ONLY" = 0 ] && [ -z "$BUNDLE" ]; then p1_tool "GitHub CLI" gh "the code comes from GitHub with your own gh sign-in" --version '^gh version [0-9]+\.[0-9]+'; fi
p1_tool "Tesseract OCR" tesseract "the OCR readers call it" --version '^tesseract (v|version )?[0-9]+\.[0-9]+'
p1_tool "Poppler" pdftoppm "the page images come from it" -v '^pdftoppm version [0-9]+\.[0-9]+'
p1_tool "MuPDF mutool" mutool "the PDF readers call it" -v '^mutool version [0-9]+\.[0-9]+'
if [ "$P1_FAILS" -gt 0 ]; then
    echo "NESTEGG-PREREQS: FAIL ${P1_FAILS}"
    done_ "NESTEGG-INSTALL: FAIL - phase 1 ended 'NESTEGG-PREREQS: FAIL ${P1_FAILS}'; phase 2 not started" 1
fi
echo "NESTEGG-PREREQS: PASS"

need_free 'phase 2' 3
echo "=== phase 2 of 4: code (the five repos at one release) ==="
if [ "$CHECK_ONLY" = 1 ]; then
    "$PY" -I "${HERE}/fetch_code.py" verify --src "$SRC"
else
    set -- fetch --src "$SRC"
    [ -n "$BUNDLE" ] && set -- "$@" --bundle "$BUNDLE"
    [ "$DRY" = 1 ] && set -- "$@" --dry-run
    "$PY" -I "${HERE}/fetch_code.py" "$@"
fi
rc=$?
if [ "$rc" = 2 ]; then add_hold 'phase 2 (code)'
elif [ "$rc" != 0 ]; then done_ "NESTEGG-INSTALL: FAIL - phase 2 exit ${rc} (see the FAIL rows above); phase 3 not started" 1; fi

MISSING=""
for r in $REPOS; do [ -d "${SRC}/${r}" ] || MISSING="${MISSING:+${MISSING}, }${r}"; done
if [ -n "$MISSING" ] && [ "$DRY" = 0 ]; then done_ "NESTEGG-INSTALL: FAIL - source folders missing in ${SRC}: ${MISSING}" 1; fi

HELD="$(held_gb)"
NEED3="$(awk -v w="$PHASE3_WORST_GB" -v h="$HELD" 'BEGIN { n = w - h; if (n < 5) n = 5; printf "%.1f", n }')"
need_free 'phase 3' "$NEED3"
echo "=== phase 3 of 4: parts ==="
if [ -n "$MISSING" ]; then
    echo "TODO  phase 3 dry run not run: the code is not in ${SRC} yet (a dry run downloads nothing)"
else
    set -- --src "$SRC" --envs "$ENVS"
    [ "$DRY" = 1 ] && set -- "$@" --dry-run
    "$PY" -I "${HERE}/install_parts.py" "$@"
    rc=$?
    if [ "$rc" = 2 ]; then add_hold 'phase 3 (parts)'
    elif [ "$rc" != 0 ]; then done_ "NESTEGG-INSTALL: FAIL - phase 3 exit ${rc} (see the FAIL rows above); phase 4 not started" 1; fi
fi

echo "=== phase 4 of 4: finish ==="
echo "HOLD  phase 4 (finish)                Windows-only today (.cmd launchers, Start menu shortcuts); not run on Linux. Start the Workbench with ${ENVS}/workbench/bin/conclave-workbench"
add_hold 'phase 4 (finish, Windows-only today)'

if [ "$DRY" = 1 ]; then done_ 'NESTEGG-INSTALL: DRY RUN - nothing installed (see the TODO rows above)' 0; fi
done_ "NESTEGG-INSTALL: HOLD - installed, but ${HOLDS} ended HOLD: a draft release, parts that wait on a measurement or a decision, or the Windows-only finish step (see the HOLD rows above)" 2

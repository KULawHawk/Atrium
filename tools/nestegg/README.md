# Nestegg: the APEX suite installer for other Windows PCs

Jake, 11/20/2026 9:20 PM CT: "an entire installation suite so this can be automatically installed on other computers", then "I mean everything. Everything."
Decision 273 = A (9:29 PM CT): a **script bundle with one double-click file**. It runs in phases, each phase prints PASS/FAIL, and there is a check-only dry run.
Coordinator defaults (under "assume approved when obvious", Jake told so he can object): I3 A (a "Check for updates" button in Settings), I4 A (core + CPU readers; the rest are OFF switches), I5 A (install to `C:\Users\<name>\AdAstra\`).
Plan: project share `installer/PLAN_installer_2026-11-20.md`.

## What is here now

| File | Phase | What it does |
|---|---|---|
| **`Install AdAstra.cmd` / `Install-AdAstra.ps1`** | **1 to 4, the one command** | Jake 11/22: "Anytime you can run one command that will take care of all the parts at once, that's the way it should be done." Runs phases 1 to 4 in order; a FAIL stops the next phase, a HOLD carries on and is reported at the end. Phase 2 downloads the five repos into `<InstallRoot>\src` at the release's commits (or, with `-Src <folder>`, only checks clones already there and never changes them; with `-Bundle <folder>`, installs them from an offline bundle). `-Customized` asks one question after the parts are built: which optional readers to turn on (Enter = none); `-ReadersOn A,B` gives the same answer up front. `-NoDesktop` makes Start menu shortcuts only. Creates the per-aim learning folders under `<InstallRoot>\learning` (create-only, never touches existing contents). `-DryRun` installs nothing and ends `NESTEGG-INSTALL: DRY RUN`. Otherwise it ends `NESTEGG-INSTALL: PASS`, `HOLD` or `FAIL`. |
| **`Install-AdAstra.sh`** | **1 to 4 on Linux (the Dell, a pod)** | Decision 262 (Jake 11/30): native on the PC and the Dell. The same phases and result lines as the .ps1. Phase 1 only *checks* the programs (Python for each part's version, Git, GitHub CLI when the code comes from GitHub, Tesseract, Poppler, mutool) and never runs sudo or a package manager. Phase 3 takes the hash list for the machine type (`linux_x86_64` or `linux_aarch64`; the ARM list comes from package accounting). Phase 4 is Windows-only today, so it is a named HOLD and a Linux run never ends `PASS`. `--src`, `--bundle`, `--install-root`, `--dry-run`. |
| `Check AdAstra.cmd` / `Check-AdAstra.ps1` | 0, read-only | Checks Windows, disk, install folder, winget, Python 3.13 and 3.12, Git, Tesseract, Poppler, MuPDF mutool, VC++ runtime, GPU and TPM (report only), network, GitHub sign-in. Ends `NESTEGG-CHECK: PASS` or `GAPS n`. Installs nothing. |
| `Install-Prereqs.ps1` | 1, programs | See below. Ends `NESTEGG-PREREQS: PASS` or `FAIL n`. |
| `fetch_code.py` + `release_pins.json` | 2, code | See below. Ends `NESTEGG-CODE: PASS`, `HOLD n` or `FAIL n`. |
| `install_parts.py` + `parts.json` + `locks/` | 3, parts | Builds every one of the 38 parts in its own environment from exact versions with hashes, then proves it is complete. Ends `NESTEGG-PARTS: PASS`, `HOLD n` or `FAIL n`. |
| `htrlens_models.py` + `htrlens_models.json` | 3, HtrLens model files | Fetches the Kraken and TrOCR weights, checks every pinned sha256, loads them offline. Ends `NESTEGG-HTRLENS: PASS` or `FAIL n`. |
| `saved_copies.py` + `saved_copies.json` | 3, saved copies | Decision 30 A (Jake 11/23). Every package and model file is looked for in this order: the home copy `<InstallRoot>\saved`, then the private saved-copy release, then the original site. Each file is hash-checked whichever copy it came from. Files are stored under their sha256, in parts under 2 GiB. A file taken from the private release (or the original site) during an install is streamed straight into its place, each piece and the whole file hash-checked, and only then kept in the home copy as a hard link: a second name for the same bytes, stored whole and marked read-only, so the next install needs no GitHub download and the disk holds the bytes once (option A, IN-11 11/28). What that means for the backup: deleting or replacing an installed file leaves the home copy intact, and copying the home folder to another drive copies the real bytes; but a write into the file itself (read-only makes that fail by name) or disk damage inside it hits both names, and the hash check then sends the install back to the release. Where a link is not possible (another drive, FAT/exFAT, some shares) a separate copy is made after a free-space check and named in a row; with no room it is a FAIL row. The Doctor re-hashes every home file and names each one linked or separate. Nothing a download leaves behind is deleted: a refused or partial file stays beside its target as `.joining-<time>` or `.download-<time>`, named in the row, and a different file already at the target is set aside as `.kept-<time>` (SEC-8). A home-network disk can be added as one more folder entry. `check <folder>` re-hashes a copy. |
| `install_finish.py` | 4, finish | See below. Ends `NESTEGG-FINISH: PASS`, `HOLD n` or `FAIL n`. |
| `Check Shortcut Start.cmd` + `shortcut_start_check.py` | after, GUI-02 | Double-click on the PC after an install: opens the Desktop shortcut "Ad Astra Workbench" the way a click does (private single-instance key, so a Workbench you already have open is never touched), waits up to a 90 s hang guard for a Workbench window with a title, then stops only the processes it started and proves they are gone. Refuses a shortcut that points outside the install root or at a launcher the installer did not write. Ends `GUI-02 PASS` or `GUI-02 FAIL: <first failing check>`; `--which start` checks the Start menu shortcut; `--dry-run` starts nothing and never prints PASS. Windows only (anywhere else: FAIL, no false OK). Tests: `tests/test_nestegg_shortcut_start.py` (17, fake shell and scripted process list). Not yet run on the PC. |
| `Doctor AdAstra.cmd` | after, read-only | The Start menu's "Ad Astra Doctor". Re-checks a finished install. Ends `NESTEGG-DOCTOR: PASS`, `HOLD n` or `FAIL n`. |
| `Pull Saved Copies.cmd` | home copy | Double-click: fills `%USERPROFILE%\AdAstra\saved` from the private release, checking free disk first and hash-checking every piece. Uses your own `gh` sign-in. Ends `SAVED-COPIES: PASS` or `FAIL n`. |
| `build_saved_release.py` + `release/build-saved-copy.yml` | release build | Runs only in the private saved-copies repository (Atrium is public). It downloads each pinned file, refuses a wrong hash, uploads it in parts, and keeps only one file on disk at a time. It can resume after a stop. |
| `release/source_pin.py` | release build | Pins the saved-copies repository's tools to one Atrium commit on main. `make` writes SOURCE.txt (the commit plus a sha256 for every tool file at that commit). The build job runs `verify` (fetched from that commit) and stops before uploading anything if a file differs or an unpinned file is present. |

Not done yet: the Windows proof of phases 2 and 4 on a real PC (staged as a press-Enter item), and marking a release `tested` (only Jake's RC manifest does that; until then every install ends HOLD).

## Phase 2: code (`fetch_code.py`)

`python -I fetch_code.py fetch --src <InstallRoot>\src [--bundle <folder>] [--dry-run]` / `verify --src <folder>` / `make-bundle --from <clones> --out <empty folder>`

I2 = C: GitHub at one tested release by default, plus an offline bundle on request.

1. **One release, five commits.** `release_pins.json` names the release, its status (`draft` or `tested`) and the full 40-character commit of each repo. A pins file with any problem is refused whole. A `draft` release installs exactly, but the run ends HOLD: it is not a release candidate until Jake's RC manifest marks it `tested`.
2. **From GitHub** with the person's own `gh` sign-in (git uses `gh auth git-credential`; never a password prompt, never a stored token). Each repo is cloned beside the target as `<repo>.new-<time>`, checked out at the pinned commit (detached), and read back: HEAD must equal the pin and the tree must be clean. Files are checked out as committed (`core.autocrlf=false`, `core.eol=lf` in that copy's own `.git/config` only), so hashed files keep the bytes CI tested.
3. **From an offline bundle**: `make-bundle` writes one `git bundle` per repo plus `bundle_manifest.json` (commit, size, sha256). `fetch --bundle` refuses a bundle for another release and any bundle file whose sha256 differs from the manifest.
4. **Nothing deleted.** A copy already at the pin with a clean tree is left alone. Any other copy is renamed `<repo>.kept-<time>` (WARN if it had local changes) before the new one moves in. A failed download leaves the old copy untouched.
5. **`-Src` = check only.** Clones a developer already has are checked with `verify` and never changed: a different commit or local changes is HOLD.

## Phase 4: finish (`install_finish.py`)

`python -I install_finish.py finish --root <InstallRoot> [--readers-on A,B] [--no-desktop] [--dry-run]` / `doctor --root <InstallRoot>` / `readers --root <InstallRoot>`

1. **Settings switches** (I4 A, SET-2): every optional reader stays OFF unless ticked. The switch names and the Settings file's place come from the installed Conclave (`conclave.contracts.reader_switches`), never from here. Only the ticked switches are set to `true`; nothing else changes; the old file is kept as `.kept-<time>`; a Settings file that cannot be read is never overwritten (FAIL).
2. **Launchers**: phase 3's capture launcher where it was written; otherwise `<InstallRoot>\bin\Open Workbench.cmd` with the Tesseract, Poppler and mutool folders phase 1 recorded. The Sequoia scoring screen gets `bin\Open Scorer.cmd` (runs `start_screen.py`; works in `%USERPROFILE%\AdAstra Scorer`; a failed start is shown and logged to `logs\scorer_start.log`). A file there the installer did not write is never replaced.
3. **Shortcuts**: Start menu folder "Ad Astra" (Workbench, Scorer, Doctor) and the Desktop (Workbench, Scorer). No Review Console shortcut or launcher is made (its own window is not built yet; review in the Workbench). Ones an earlier install made are left in place and named in a WARN row. A shortcut already there that is not in the installer's inventory is left alone (WARN).
4. **Install inventory** `<InstallRoot>\.adastra\install_inventory.json` (INSTALL_PATH_DESIGN.md section 5): the release and each repo's commit, every part's verified environment, and every touchpoint outside the install folder (shortcuts managed; the Python interpreters, the Settings file and the capture key's place not managed; the key is never opened). The previous one is kept as `.kept-<time>`.
5. **Core start-up**: the Workbench starts for real, headless (its own launch self-test), and must exit 0 within the hang guard.

The **doctor** re-checks all of it read-only: the repos at the release, every part's verified environment, the reader record against LensRunner's own validator, the Settings file, every managed touchpoint, and the start-up.

## Phase 3: parts (`install_parts.py`)

`python -I install_parts.py --src <folder with Conclave, locutus, sequoia, obsidian, atrium> --envs <folder> [--only A,B] [--dry-run]`

For each part in `parts.json`:

1. **Locked install.** The part's known-good list `locks/lists/<part>_py<ver>.txt` (measured by the package accounting thread; copied here byte for byte, `locks/SOURCE_SHA256.txt` records the source hashes, so there is one set of lists) is installed with `pip install --require-hashes --no-deps` against `locks/SHA256SUMS_*.txt`. Then the part's own source with `--no-deps`, then `pip check`. On Windows, Linux-only packages (`nvidia-*`, `triton`) are left out and `colorama` is added where click, tqdm or colorlog need it.
2. **Not locked = FAIL, never installed from the open index:** no known-good list yet; a package with no measured hash for this platform; a `parts.json` torch pin, added package or gate-3 constraint that the list disagrees with; CUDA torch on Windows (only the CPU build is measured); the Marker and MinerU engines (no known-good lists yet); the Paddle side env until its spoke declares a hash-locked `[side_env]` list (Conclave #2941), which the installer then builds at the spoke's own folder.
3. **Model files.** Pinned steps (HtrLens, the spaCy model, spoke scripts that pin revision and hash, and `pinned_models`: every file of the reader in `models_pinned.json`, saved copy first then the original site at the pinned commit, each sha256-checked, plus the reader's own lock check where it keeps one) must verify; unpinned ones (VisionLocal's revision "main", a model not placed yet such as Docling's RapidOCR (pinned and saved; its load folder is not traced yet), and the `unpinned` entries) are FAIL "not pinned", even when the download worked.
4. **Probe.** Imports every module of the part plus every outside package its code names; each failure is a FAIL row by name. Programs the part needs (tesseract, pdftoppm, mutool) must be on PATH.
5. **Measured or not.** A reader (`conclave_lens_*`, and the Marker/MinerU engines) PASSes only when its list is MATCHED to a measured pod run or MEASURED (the two are **equivalent for passing**; equal to a measured proof run's freeze, written in full as "MEASURED in proof run ... this list equals that run's freeze exactly"; the Marker/MinerU engine side environments still pass on MATCHED only); on a list resolved today it installs exactly and shows HOLD "locked, not measured". A part that is not a reader PASSes on a list resolved today only when its own tests pass under that exact set (test tools from `locks/lists/_test_tools_py<ver>.txt`, hash-checked); until that list exists it is HOLD. The status of each list is in `locks/LIST_STATUS.txt`. Candidate lists for a torch raise (Decision 262 A) are in `locks/candidates/`; they are not installed until each part passes its comparison on the certified sheets. `locks/SHA256SUMS_linux_aarch64.txt` holds the Dell's (Linux ARM) file hashes: `install_parts.py` reads it on Linux ARM (`Install-AdAstra.sh`), and the saved-copy build saves those files (see `platform/README.md`).
6. **Re-runs keep the last working copy (SET-11).** An existing environment `<envs>\<Part>` is renamed `<Part>.kept-<time>`, and the new one is built at the real path. It stays only if its own verdict and import probe have no FAIL row. Only then is `adastra_verified.json` written into it. An existing environment without that file is set aside as `<Part>.unfinished-<time>` and is never called the working copy. That covers a build a crash interrupted, or one made before this check existed. If the new build fails, the newest verified `.kept-` copy is put back. If there is none, the run says plainly that the part is not installed. The failed build is kept as `<Part>.failed-<time>`. The Paddle side env is built beside as `<folder>.new-<time>` and switched in after its warmup. Nothing is deleted: **each passing re-run of a part adds one kept copy** beside it (about the size of that environment, often 1 to 5 GB). Every run lists all `.kept-`, `.unfinished-`, `.new-` and `.failed-` folders as INFO rows. Removing them is your call; nothing removes them automatically. A folder held open by a running program is a FAIL row ("close any program using it"), and nothing changes. **`-Only` rebuilds the named parts and checks the rest.** Parts are editable installs of `<InstallRoot>\src`, so after new code is fetched every part runs it. Each other installed part gets its import probe and warmup checks against that code, with no rebuild; a break, or a check that could not run, is a FAIL row naming the part. The `NESTEGG-PARTS-ONLY:` line says which parts were rebuilt and which were only checked. Its own tests are not re-run and its locked packages are not changed. So a part whose package list, in-repo closure, side-env list or model pins differ from what it was built with, or that has no record of them (built by an older kit), is a FAIL row: add it to `-Only`.
7. **Held** items (for example betacal, PA-3) print HOLD and never count as PASS. The last line counts FAIL, HOLD and PASS separately (`NESTEGG-PARTS: FAIL n, HOLD n, PASS n`), so a HOLD never reads as a clean install.

The build tools for each part's own source are locked too (SET-10/14): `locks/lists/_build_tools_py3.1x.txt` (setuptools, wheel, packaging) is installed hash-checked first, the source is built with no build isolation and no index, and tools the part's list does not carry are removed afterwards ("<part> build tools" row). The saved-copy release needs a re-publish to hold the wheel file; until then it comes from the original index, hash-checked.

## Never automated (the person's own steps)

Windows security boxes, sign-ins, signups and agreements (including any HIPAA agreement), API keys (Windows Credential Manager only), Windows Hello, the phone-tool passkey, and any Windows setting change. No patient data is shipped or tested.

## Phase 1: prerequisites (`Install-Prereqs.ps1`)

Installs what is missing, leaves what is present alone: Python 3.13 and 3.12 (per user), Git,
GitHub CLI, Tesseract OCR, Poppler (per user), MuPDF mutool, VC++ runtime. Everything comes through
winget at one pinned version (`--version`), and winget checks each download against its signed
manifest's sha256. Tesseract is locked to the version proven on Jake's PC, 5.4.0.20240606: its installer's
sha256 and its tesseract.exe's sha256 are measured and written in `Install-Prereqs.ps1`, and it installs only from
the kept installer file. A program with no measured version would be FAIL "not locked" if it had to be installed,
and is never installed unpinned. CI checks winget still offers
every pinned version. A program that is already present is left alone at whatever version it is (only fresh installs are pinned); phase 0 reports the version it finds. `-DryRun` only says what it would do.
Windows security boxes and winget's agreement question are the person's own answers; `-AssumeYes`
exists only for the clean-Windows test machine. Nothing is deleted and no Windows setting or
permanent PATH is changed by this script. Log: `<InstallRoot>\.adastra\install_log\`; found paths:
`<InstallRoot>\.adastra\prereqs.json`. Last line `NESTEGG-PREREQS: PASS` or `FAIL n`.

## Updating Tesseract: the comparison test (SET-11)

Before any other Tesseract version becomes the one in use, run
`python compare_tesseract.py --known <folder of the working tesseract> --candidate <folder of the new one>`.
Both run on the same fixed synthetic pages in `comparison/tesseract/` (each checked against its sha256 in
`inputs.json`; made-up text only) with the same arguments, and their text must match page for page.
`TESS-COMPARE: PASS n` means every page matched; `FAIL n` prints the differences, and the known-working version
stays in use. The script only reads and runs the two programs: it installs, replaces and deletes nothing, and the
kept installer of the working version is never touched.

## Saved copies of the Windows programs (Decision 174 B)

`programs_pinned.json` pins the installer file of every program phase 1 uses. `build_saved_release.py --kind programs`
saves them to the private release `programs-v1`. `Install-Prereqs.ps1` takes MuPDF mutool 1.23.0 from that saved copy
first (sha256-checked, unpacked into a working folder, version read, then renamed to
`%LOCALAPPDATA%\AdAstra\tools\mupdf-1.23.0`), and uses winget at the same pin only when no saved copy can be read. The
folder it chose is recorded as `mutool_dir` in `<InstallRoot>\.adastra\prereqs.json`.

**Licences, for the record.** mutool is AGPL-3.0 (Artifex); Git and Poppler are GPL-2.0 (or later). Keeping
private copies for Jake's own use needs nothing more. If the saved-copies store, or an installer bundle that carries
these files, is ever shared beyond Jake, each of those programs must come with its source code or a written source
offer (AGPL-3.0 section 6, GPL-2.0 section 3), and the AGPL also covers a modified mutool offered over a network.
Python (PSF-2.0), the GitHub CLI (MIT) and Tesseract (Apache-2.0) need their licence notices kept. The VC++ runtime
follows Microsoft's redistributable terms.

## Downloads from original sites

On Windows their certificates are checked by the Windows certificate verifier (truststore, shipped as
`wheels/truststore-0.10.5-py3-none-any.whl` and used only when it matches its sha256), so a root Windows has not
fetched yet is fetched as a browser would. Checking is never turned off; a refusal is a FAIL row naming the host.
A part's own Hugging Face download script runs through `hf_spoke_run.py`, so an account that cannot make symlinks
gets plain files (no Windows setting is changed).

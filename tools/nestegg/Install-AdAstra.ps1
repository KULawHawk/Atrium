# Install-AdAstra.ps1 - the ONE command that installs the APEX suite (Jake 11/22 5:34 PM: "Anytime you can run one
# command that will take care of all the parts at once, that's the way it should be done.")
#
#   Double-click "Install AdAstra.cmd"                   (installs, Standard: every opt-in reader stays OFF)
#   ... Install AdAstra.cmd -DryRun                       (says what each phase would do; installs nothing)
#   ... Install AdAstra.cmd -Customized                   (one checklist after the parts are built: opt-in readers)
#   ... Install AdAstra.cmd -ReadersOn HtrQwen,GlmOcr     (the same choice given up front, no question asked)
#   ... Install AdAstra.cmd -Bundle D:\AdAstra-RC-1       (the code from an offline bundle instead of GitHub)
#   ... Install AdAstra.cmd -Src C:\dev                   (use clones already there: checked, never changed)
#   ... Install AdAstra.cmd -NoDesktop                    (Start menu shortcuts only)
#   ... Install AdAstra.cmd -Src C:\AdAstra\src -Only A,B (rebuild only A and B, then phase 4; an old environment is set
#                                  aside, not deleted; every other part is checked, not rebuilt, against the code in -Src)
#
# It runs, in order, stopping at the first phase that FAILs (a HOLD carries on and is reported at the end):
#   phase 1  Install-Prereqs.ps1   the Windows programs (Python 3.13, Git, GitHub CLI, Tesseract, Poppler, ...)
#   phase 2  fetch_code.py         the five repos at the release's pinned commits (release_pins.json), from GitHub
#                                  with the person's own gh sign-in, or from an offline bundle; with -Src, only checked
#   phase 3  install_parts.py      every part in its own environment from exact, hash-checked versions, then the
#                                  reader record (envs\reader_envs.json) and each reader's self-test
#   phase 4  install_finish.py     Settings switches, launchers, Start menu / Desktop shortcuts, the install
#                                  inventory, and a real headless start of the Workbench
# Afterwards "Ad Astra Doctor" in the Start menu re-checks the install (read-only).
# Every Windows security box, winget agreement and sign-in stays the person's own answer: this script never passes
# -AssumeYes, never clicks, skips or avoids one. It deletes nothing, changes no Windows setting, reads no key.
# Last line: NESTEGG-INSTALL: PASS | HOLD | FAIL (never a silent pass). The same line and the result rows are also
# written to <InstallRoot>\out\LATEST_RESULT.txt (a fixed name to watch) and to <InstallRoot>\out\RESULT_<UTC time>.txt; not for -DryRun. The previous LATEST_RESULT.txt is renamed
# .kept-<time> first, never written over or deleted.
[CmdletBinding(PositionalBinding=$false)]
param(
    [string]$InstallRoot = (Join-Path $env:USERPROFILE 'AdAstra'),
    [string]$Src = '',
    [string]$Bundle = '',
    [string]$ReadersOn = '',
    [switch]$Customized,
    [switch]$NoDesktop,
    [string]$Only = '',
    [switch]$DryRun,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$UnknownArgs = @()   # nothing binds by position; leftovers land here
)
# Unknown options, stray words ("-Only a b") and common parameters (-Verbose, -ErrorAction) are refused before anything runs.
$KnownOptions = @('InstallRoot', 'Src', 'Bundle', 'ReadersOn', 'Customized', 'NoDesktop', 'Only', 'DryRun')
$refused = @($UnknownArgs) + @($PSBoundParameters.Keys | Where-Object { $_ -ne 'UnknownArgs' -and $KnownOptions -notcontains $_ } | ForEach-Object { "-$_" })
if ($refused.Count -gt 0) {
    Write-Host ("NESTEGG-INSTALL: FAIL - unknown option(s) or stray word(s): {0}. Known: -InstallRoot -Src -Bundle -ReadersOn -Customized -NoDesktop -Only -DryRun (each value after its own option; -Only lists parts with commas, no spaces); nothing was done." -f ($refused -join ' '))
    exit 1
}
$null = $PSBoundParameters.Remove('UnknownArgs')
# ---- PowerShell 7 only (PC-17): a 5.x start relaunches once in the pinned pwsh 7.6.11 after its sha256 matches, or stops and says why ----
$Pwsh7 = 'C:\Users\jmlee\Desktop\AL\tools\pwsh-7.6.11\pwsh.exe'   # pinned by the PC lane; bare 'pwsh' on 340 is the 7.6.10 MSI, so never used
$Pwsh7Sha256 = 'd654a4b483453f5dde56c8529100387e3996023dce1c4b414156fdc0cc44b734'
if ($PSVersionTable.PSVersion.Major -lt 7) {
    if (-not (Test-Path -LiteralPath $Pwsh7 -PathType Leaf)) {
        Write-Host "PowerShell 7 was not found at $Pwsh7. This script runs only under that pwsh 7.6.11; nothing was done."
        exit 1
    }
    if ((Get-FileHash -LiteralPath $Pwsh7 -Algorithm SHA256).Hash -ine $Pwsh7Sha256) {
        Write-Host "The file at $Pwsh7 is not the pinned pwsh 7.6.11 (its sha256 differs); nothing was done."
        exit 1
    }
    if ($env:ADASTRA_PWSH_RELAUNCHED -eq '1') {
        Write-Host "Relaunched once in $Pwsh7 and this is still PowerShell $($PSVersionTable.PSVersion); nothing was done."
        exit 1
    }
    $fwd = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath)
    foreach ($k in $PSBoundParameters.Keys) {
        $v = $PSBoundParameters[$k]
        if ($v -is [switch]) { if ($v.IsPresent) { $fwd += "-$k" } } else { $fwd += @("-$k", [string]$v) }
    }
    Write-Host "PowerShell $($PSVersionTable.PSVersion) is not pwsh 7; relaunching once in $Pwsh7"
    $env:ADASTRA_PWSH_RELAUNCHED = '1'
    try { & $Pwsh7 @fwd } catch { Write-Host "NESTEGG-INSTALL: FAIL - $Pwsh7 could not be started: $($_.Exception.Message); nothing was done."; exit 1 }
    exit $LASTEXITCODE
}
# Done and the result-file writer come before anything that can fail (R3b N1 on #208): the trap below is hoisted to
# the whole script, so an error anywhere after the pwsh 7 relaunch still ends with a FAIL line and a result file.
$script:resultRows = New-Object System.Collections.Generic.List[string]
function Free-Name([string]$Stem, [string]$Ext) {
    $p = "$Stem$Ext"
    $n = 0
    while (Test-Path -LiteralPath $p) { $n++; $p = "$Stem-$n$Ext" }
    return $p
}
function Write-NewFile([string]$Path, [string]$Text) {
    $f = [IO.File]::Open($Path, [IO.FileMode]::CreateNew)   # fails if the file exists: never writes over one
    try { $b = [Text.Encoding]::UTF8.GetBytes($Text); $f.Write($b, 0, $b.Length) } finally { $f.Dispose() }
}
function Write-ResultFile([string]$Line) {
    try {
        $out = [IO.Path]::GetFullPath((Join-Path $InstallRoot 'out'))
        [void][IO.Directory]::CreateDirectory($out)
        $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
        $text = ((@($Line, '', 'Result rows:') + $script:resultRows.ToArray()) -join "`r`n") + "`r`n"
        Write-NewFile (Free-Name (Join-Path $out "RESULT_$stamp") '.txt') $text
        $latest = Join-Path $out 'LATEST_RESULT.txt'
        $new = Free-Name (Join-Path $out "LATEST_RESULT.txt.new-$stamp") ''
        Write-NewFile $new $text
        if (Test-Path -LiteralPath $latest) { [IO.File]::Move($latest, (Free-Name "$latest.kept-$stamp" '')) }
        [IO.File]::Move($new, $latest)
        Write-Host "RESULT-FILE: $latest"
    } catch {
        Write-Host ("WARN  result file                    could not be written under {0}: {1}" -f $InstallRoot, $_.Exception.Message)
    }
}
$script:WriteResult = ${function:Write-ResultFile}
# Done stays ONE line: ci_windows_proof.py check 10 cuts it out of this file by its first line and runs it.
function Done([string]$Line, [int]$Code) { if (-not $DryRun -and $script:WriteResult) { & $script:WriteResult $Line }; Write-Host ''; Write-Host $Line; exit $Code }
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$checkOnly = [bool]$Src
if (-not $Src) { $Src = Join-Path $InstallRoot 'src' }
$envs = Join-Path $InstallRoot 'envs'
$repos = @('Conclave', 'locutus', 'sequoia', 'obsidian', 'atrium')
$holds = @()

# Every result row the phases print is shown as before and kept for the result file. The Python phases are asked to
# write UTF-8, line by line, since their output now comes through this pipe.
$env:ADASTRA_UTF8_STDOUT = '1'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { Write-Host 'WARN  console encoding                could not be set to UTF-8; a path with unusual letters may show wrongly' }
function Keep-Rows {
    process {
        $s = "$_"
        Write-Host $s
        if ($s -cmatch '^(PASS|FAIL|HOLD|WARN|INFO|TODO|NOTE|NESTEGG-[A-Z-]+:)(\s|$)') { $script:resultRows.Add($s) }
    }
}
# an error nothing above expected still ends with a FAIL line and a result file, never a silent stop
trap { Done ("NESTEGG-INSTALL: FAIL - unexpected error: {0}" -f $_.Exception.Message) 1 }

# Free space before each phase (reviewer 3, option A condition 6), so a low estimate stops between phases with the
# numbers, never partway through a write. Phase 3's need is the worst case for a fresh install (models 59.1 GB and
# wheels 8.1 GB measured, 37 environments 32-45 GB estimated from wheel sizes, the home copy linked to the same
# bytes) less what this install folder already holds, so a resumed run is not refused for parts it already has.
$Phase3WorstGB = 115
$ModelsMeasuredGB = 59.1   # B2: the most the model credit may be, so it never covers environment or wheel bytes
function Free-GB {
    $qual = Split-Path -Qualifier $InstallRoot
    $d = Get-CimInstance Win32_LogicalDisk -Filter ("DeviceID='{0}'" -f $qual)
    return [math]::Round($d.FreeSpace / 1GB, 1)
}
function Held-GB {
    # each set of bytes once: the home copy is linked to the installed files (saved_copies.py held)
    if (-not (Test-Path -LiteralPath $InstallRoot)) { return 0 }
    $out = & py -3.13 -I (Join-Path $here 'saved_copies.py') held $InstallRoot 2>$null
    $gb = 0.0
    if ($LASTEXITCODE -eq 0 -and [double]::TryParse(("$out").Trim(), [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$gb)) { return $gb }
    return 0
}
function Reusable {
    # B2: bytes and count of pinned model files already in place (saved_copies.py reusable: size and sha256 checked).
    # Anything unreadable, a failed run or an unexpected answer is no credit at all.
    try {
        $out = & py -3.13 -I (Join-Path $here 'saved_copies.py') reusable $InstallRoot 2>$null
        if ($LASTEXITCODE -eq 0 -and "$(@($out) | Select-Object -Last 1)" -cmatch '^REUSABLE (\d+) (\d+)$') { return @([double]$Matches[1], [int]$Matches[2]) }
    } catch { Write-Host ("WARN  reusable model files          could not be counted ({0}); no credit" -f $_.Exception.Message) }
    return @(0, 0)
}
function Need-Free([string]$Phase, [double]$NeedGB, [switch]$CreditModels) {
    if ($DryRun) { return }
    try { $free = Free-GB } catch { Done ("NESTEGG-INSTALL: FAIL - could not read free space on the install drive before {0}; nothing more started" -f $Phase) 1 }
    # B2: only when free space alone is short, and never below the 5 GB floor of real free space
    if ($CreditModels -and $free -lt $NeedGB -and $free -ge 5) {
        Write-Host ("INFO  free space before {0}: {1} GB free, under {2}; hashing the model files already in place (this can take several minutes)" -f $Phase, $free, $NeedGB)
        $found = Reusable
        $credit = [math]::Floor($found[0] / 1GB * 10) / 10   # rounded down
        $capped = ''
        if ($credit -gt $ModelsMeasuredGB) { $credit = $ModelsMeasuredGB; $capped = "; capped at $ModelsMeasuredGB GB, the measured models" }
        $sum = [math]::Round($free + $credit, 1)
        $row = "disk: {0} GB free + {1} GB already in place ({2} files, sha256 checked{5}) = {3}; need {4}" -f $free, $credit, $found[1], $sum, $NeedGB, $capped
        if ($sum -ge $NeedGB) {
            Write-Host "PASS  $row"
            if ($null -ne $script:resultRows) { $script:resultRows.Add("PASS  $row") }
            return
        }
        Done ("NESTEGG-INSTALL: FAIL - {0} needs about {1} GB free on {2}, {3} GB free; {0} not started (free space and run again: finished work is kept). {4}" -f $Phase, $NeedGB, (Split-Path -Qualifier $InstallRoot), $free, $row) 1
    }
    if ($free -lt $NeedGB) {
        Done ("NESTEGG-INSTALL: FAIL - {0} needs about {1} GB free on {2}, {3} GB free; {0} not started (free space and run again: finished work is kept)" -f $Phase, $NeedGB, (Split-Path -Qualifier $InstallRoot), $free) 1
    }
    Write-Host ("PASS  free space before {0}: {1} GB free, about {2} GB needed" -f $Phase, $free, $NeedGB)
}

if ($checkOnly -and $Bundle) { Done 'NESTEGG-INSTALL: FAIL - give -Src (clones already there) or -Bundle (offline code), not both' 1 }
if ($Customized -and $ReadersOn) { Done 'NESTEGG-INSTALL: FAIL - give -Customized (asks later) or -ReadersOn (given now), not both' 1 }
if ($Bundle -and -not (Test-Path -LiteralPath (Join-Path $Bundle 'bundle_manifest.json') -PathType Leaf)) {
    Done ("NESTEGG-INSTALL: FAIL - {0} holds no bundle_manifest.json; nothing installed" -f $Bundle) 1
}

Need-Free 'phase 1' 3
Write-Host "=== phase 1 of 4: Windows programs ==="
$p1 = @{ InstallRoot = $InstallRoot }
if ($DryRun) { $p1.DryRun = $true }
$last1 = ''
& (Join-Path $here 'Install-Prereqs.ps1') @p1 *>&1 | Keep-Rows
if ($script:resultRows.Count) { $last1 = @($script:resultRows | Where-Object { $_ -like 'NESTEGG-PREREQS:*' } | Select-Object -Last 1) -join '' }
if ($last1 -ne 'NESTEGG-PREREQS: PASS') {
    Done ("NESTEGG-INSTALL: FAIL - phase 1 ended '{0}'; phase 2 not started" -f $(if ($last1) { $last1 } else { 'with no result line' })) 1
}

Need-Free 'phase 2' 3
Write-Host "=== phase 2 of 4: code (the five repos at one release) ==="
$fc = Join-Path $here 'fetch_code.py'
if ($checkOnly) {
    $a2 = @('-3.13', '-I', $fc, 'verify', '--src', $Src)
} else {
    $a2 = @('-3.13', '-I', $fc, 'fetch', '--src', $Src)
    if ($Bundle) { $a2 += @('--bundle', $Bundle) }
    if ($DryRun) { $a2 += '--dry-run' }
}
& py @a2 | Keep-Rows
$rc = $LASTEXITCODE
if ($rc -eq 2) { $holds += 'phase 2 (code)' }
elseif ($rc -ne 0) { Done ("NESTEGG-INSTALL: FAIL - phase 2 exit {0} (see the FAIL rows above); phase 3 not started" -f $rc) 1 }

$missing = $repos | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Src $_) -PathType Container) }
if ($missing -and -not $DryRun) { Done ("NESTEGG-INSTALL: FAIL - source folders missing in {0}: {1}" -f $Src, ($missing -join ', ')) 1 }

# -Only re-runs get no credit (B2 is for the full-install figure); install_parts.py's per-part gates are unchanged.
Need-Free 'phase 3' ([math]::Max(5, $Phase3WorstGB - (Held-GB))) -CreditModels:(-not $Only)
Write-Host "=== phase 3 of 4: parts ==="
if ($missing) {
    Write-Host ("TODO  phase 3 dry run not run: the code is not in {0} yet (a dry run downloads nothing)" -f $Src)
} else {
    $a3 = @('-3.13', '-I', (Join-Path $here 'install_parts.py'), '--src', $Src, '--envs', $envs)
    if ($Only) { $a3 += @('--only', $Only) }
    if ($DryRun) { $a3 += '--dry-run' }
    & py @a3 | Keep-Rows
    $rc = $LASTEXITCODE
    if ($rc -eq 2) { $holds += 'phase 3 (parts)' }
    elseif ($rc -ne 0) { Done ("NESTEGG-INSTALL: FAIL - phase 3 exit {0} (see the FAIL rows above); phase 4 not started" -f $rc) 1 }
    if ($Only -and -not $DryRun) { $holds += ("phase 3 (partial re-run of {0}; other parts checked, not rebuilt)" -f $Only); Write-Host "NOTE  a partial run never ends PASS: every other part was checked, not rebuilt (see this run's NESTEGG-PARTS-ONLY line); a clean PASS needs a full run" }
}

$fin = Join-Path $here 'install_finish.py'
if ($Customized -and -not $DryRun) {
    Write-Host ''
    Write-Host '=== Customized: optional readers (each is OFF unless you turn it on; you can change this later in Settings) ==='
    $names = @()
    & py -3.13 -I $fin readers --root $InstallRoot | ForEach-Object { $s = "$_"; if ($s -match '^READER (\S+)$') { $names += $Matches[1] } elseif ($s) { Write-Host $s } }
    if ($LASTEXITCODE -ne 0) { Done 'NESTEGG-INSTALL: FAIL - the optional readers could not be listed (see above); phase 4 not started' 1 }
    for ($i = 0; $i -lt $names.Count; $i++) { Write-Host ("  {0}. {1}" -f ($i + 1), $names[$i]) }
    Write-Host '  A run with any of these ON is a research run.'
    $ans = Read-Host 'Type the numbers to turn ON, separated by commas, or just press Enter for none'
    $picked = @()
    foreach ($t in ($ans -split ',')) {
        $t = $t.Trim()
        if (-not $t) { continue }
        $n = 0
        if (-not [int]::TryParse($t, [ref]$n) -or $n -lt 1 -or $n -gt $names.Count) {
            Done ("NESTEGG-INSTALL: FAIL - '{0}' is not one of the numbers 1 to {1}; nothing was turned on, phase 4 not started" -f $t, $names.Count) 1
        }
        $picked += $names[$n - 1]
    }
    $ReadersOn = ($picked | Select-Object -Unique) -join ','
    Write-Host ("  turning ON: {0}" -f $(if ($ReadersOn) { $ReadersOn } else { 'none (all stay OFF)' }))
}

Need-Free 'phase 4' 2
Write-Host "=== phase 4 of 4: finish (Settings switches, shortcuts, inventory, start-up) ==="
$a4 = @('-3.13', '-I', $fin, 'finish', '--root', $InstallRoot)
if ($ReadersOn) { $a4 += @('--readers-on', $ReadersOn) }
if ($NoDesktop) { $a4 += '--no-desktop' }
if ($DryRun) { $a4 += '--dry-run' }
& py @a4 | Keep-Rows
$rc = $LASTEXITCODE
if ($rc -eq 2) { $holds += 'phase 4 (finish)' }
elseif ($rc -ne 0) { Done ("NESTEGG-INSTALL: FAIL - phase 4 exit {0} (see the FAIL rows above)" -f $rc) 1 }

if ($DryRun) { Done 'NESTEGG-INSTALL: DRY RUN - nothing installed (see the TODO rows above)' 0 }
if ($holds) {
    Done ("NESTEGG-INSTALL: HOLD - installed, but {0} ended HOLD: a draft release, parts that wait on a measurement or a decision, or a partial -Only run (see the HOLD rows above)" -f ($holds -join ', ')) 2
}
Done 'NESTEGG-INSTALL: PASS' 0

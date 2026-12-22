# Rebuilds the Workbench test environment and leaves it for the PC test kit.
#   Rebuild Workbench Test Env.cmd                      (default install folder: %USERPROFILE%\AdAstra)
#   Rebuild Workbench Test Env.cmd -InstallRoot D:\AdAstra
# What it does: runs install_parts.py for the one part 'workbench' with --keep-test-env. The part's own environment and its
# locked test environment (list _test_env_workbench_py3.13.txt) are installed with --require-hashes from the saved copies,
# the Workbench tests run in it, and <InstallRoot>\envs\workbench-test is kept (the default install removes it after the proof,
# Decision 50 A; this launcher is the only thing that asks to keep it). Nothing else is removed. No setting is changed.
# -Part names another part that has a test_env in parts.json (default workbench). Last line: WORKBENCH-TEST-ENV: PASS | FAIL (never a
# silent pass). PASS means the part built, its tests passed AND every package in the part's own locked test list is installed in the
# kept environment and pip check is clean (the list is the part's, so nothing is demanded that the part does not lock).
[CmdletBinding()]
param(
    [string]$InstallRoot = (Join-Path $env:USERPROFILE 'AdAstra'),
    [string]$Part = 'workbench'
)
if ($PSVersionTable.PSVersion.Major -lt 7) { Write-Host 'This launcher runs only under PowerShell 7 (use the .cmd).'; exit 1 }
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Join-Path $InstallRoot 'src'
$envs = Join-Path $InstallRoot 'envs'
function Done([string]$Line, [int]$Code) { Write-Host ''; Write-Host $Line; exit $Code }

$cfg = Get-Content -LiteralPath (Join-Path $here 'parts.json') -Raw | ConvertFrom-Json
$pt = @($cfg.parts | Where-Object { $_.name -eq $Part })
if ($pt.Count -ne 1 -or -not $pt[0].test_env) {
    $ok = (@($cfg.parts | Where-Object { $_.test_env } | ForEach-Object { $_.name }) -join ', ')
    Done ("WORKBENCH-TEST-ENV: FAIL - '{0}' is not a part with a locked test environment (these are: {1}); nothing was done" -f $Part, $ok) 1
}
foreach ($r in @('Conclave', 'atrium')) {
    if (-not (Test-Path -LiteralPath (Join-Path $Src $r) -PathType Container)) {
        Done ("WORKBENCH-TEST-ENV: FAIL - {0} is not in {1}; run Install AdAstra first (phases 1 and 2 put the code there); nothing was done" -f $r, $Src) 1
    }
}
$a = @('-3.13', '-I', (Join-Path $here 'install_parts.py'), '--src', $Src, '--envs', $envs, '--only', $Part, '--keep-test-env')
& py @a
$rc = $LASTEXITCODE
if ($rc -ne 0) {
    Done ("WORKBENCH-TEST-ENV: FAIL - install_parts.py ended {0} ({1}; see the rows above)" -f $rc, $(if ($rc -eq 2) { 'a HOLD: not a clean PASS' } else { 'a FAIL' })) 1
}
$py = Join-Path $envs ($Part + '-test\Scripts\python.exe')
if (-not (Test-Path -LiteralPath $py -PathType Leaf)) {
    Done ("WORKBENCH-TEST-ENV: FAIL - the part passed but {0} was not kept" -f $py) 1
}
function Norm([string]$n) { ($n.ToLowerInvariant() -replace '[-_.]+', '-') }
# the names THIS machine's installer installs (Linux-only packages such as nvidia-* and triton are not installed on Windows), never the raw list
$want = @(& py -3.13 -I (Join-Path $here 'install_parts.py') --src $Src --envs $envs --print-test-env-names $Part | ForEach-Object { Norm $_ })
if ($LASTEXITCODE -ne 0) { Done ("WORKBENCH-TEST-ENV: FAIL - could not read the names this machine installs for {0}" -f $Part) 1 }
$have = @(& $py -I -m pip list --format=json | ConvertFrom-Json | ForEach-Object { Norm $_.name })
$gone = @($want | Where-Object { $have -notcontains $_ })
if ($want.Count -eq 0 -or $gone.Count -gt 0) {
    Done ("WORKBENCH-TEST-ENV: FAIL - {0}: {1} of {2} locked packages are not installed (e.g. {3})" -f $py, $gone.Count, $want.Count, (($gone | Select-Object -First 5) -join ', ')) 1
}
& $py -I -m pip check
if ($LASTEXITCODE -ne 0) { Done ("WORKBENCH-TEST-ENV: FAIL - pip check is not clean in {0}" -f $py) 1 }
Done ("WORKBENCH-TEST-ENV: PASS - {0} is ready ({2} locked packages present, pip check clean); point the PC test kit at it with --env-root {1}" -f (Split-Path -Parent (Split-Path -Parent $py)), $InstallRoot, $want.Count) 0

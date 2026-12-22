# Rebuilds the Workbench test environment and leaves it for the PC test kit.
#   Rebuild Workbench Test Env.cmd                      (default install folder: %USERPROFILE%\AdAstra)
#   Rebuild Workbench Test Env.cmd -InstallRoot D:\AdAstra
# What it does: runs install_parts.py for the one part 'workbench' with --keep-test-env. The part's own environment and its
# locked test environment (list _test_env_workbench_py3.13.txt) are installed with --require-hashes from the saved copies,
# the Workbench tests run in it, and <InstallRoot>\envs\workbench-test is kept (the default install removes it after the proof,
# Decision 50 A; this launcher is the only thing that asks to keep it). Nothing else is removed. No setting is changed.
# Last line: WORKBENCH-TEST-ENV: PASS | FAIL (never a silent pass). PASS means the part built, its tests passed AND the kept
# environment imports pytest, pytestqt and lingua.
[CmdletBinding()]
param(
    [string]$InstallRoot = (Join-Path $env:USERPROFILE 'AdAstra')
)
if ($PSVersionTable.PSVersion.Major -lt 7) { Write-Host 'This launcher runs only under PowerShell 7 (use the .cmd).'; exit 1 }
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Join-Path $InstallRoot 'src'
$envs = Join-Path $InstallRoot 'envs'
function Done([string]$Line, [int]$Code) { Write-Host ''; Write-Host $Line; exit $Code }

foreach ($r in @('Conclave', 'atrium')) {
    if (-not (Test-Path -LiteralPath (Join-Path $Src $r) -PathType Container)) {
        Done ("WORKBENCH-TEST-ENV: FAIL - {0} is not in {1}; run Install AdAstra first (phases 1 and 2 put the code there); nothing was done" -f $r, $Src) 1
    }
}
$a = @('-3.13', '-I', (Join-Path $here 'install_parts.py'), '--src', $Src, '--envs', $envs, '--only', 'workbench', '--keep-test-env')
& py @a
$rc = $LASTEXITCODE
if ($rc -ne 0) {
    Done ("WORKBENCH-TEST-ENV: FAIL - install_parts.py ended {0} ({1}; see the rows above)" -f $rc, $(if ($rc -eq 2) { 'a HOLD: not a clean PASS' } else { 'a FAIL' })) 1
}
$py = Join-Path $envs 'workbench-test\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py -PathType Leaf)) {
    Done ("WORKBENCH-TEST-ENV: FAIL - the part passed but {0} was not kept" -f $py) 1
}
& $py -I -c 'import pytest, pytestqt, lingua'
if ($LASTEXITCODE -ne 0) { Done ("WORKBENCH-TEST-ENV: FAIL - {0} does not import pytest, pytestqt and lingua" -f $py) 1 }
Done ("WORKBENCH-TEST-ENV: PASS - {0} is ready (pytest, pytestqt, lingua import); point the PC test kit at it with --env-root {1}" -f (Split-Path -Parent (Split-Path -Parent $py)), $InstallRoot) 0

<#
.SYNOPSIS
  WhatsClaw installer for Windows 10 and 11.

.DESCRIPTION
  Run it from the WhatsClaw folder, in PowerShell:

      powershell -ExecutionPolicy Bypass -File .\install.ps1
      powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun     show what it would do, change nothing
      powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes        take the default answer to every yes/no question

  (The -ExecutionPolicy Bypass applies to this one run only; nothing about your PowerShell settings is changed.)

  What it does, in plain words:
    1. finds Python 3.9 or newer (offers to install it with winget if there is none)
    2. makes a private environment in .venv inside this folder and installs WhatsClaw into it
    3. runs `whatsclaw setup`, which installs Claude Code / Codex and the optional extras, adds your WhatsApp agent
       and checks it works. Everything it installs is shown first and needs your yes.
  It never asks for administrator rights itself, never writes your keys anywhere but .whatsclaw\keys in your user
  folder, and downloads only from claude.ai (Claude Code) and, through winget, Python.
  Any other option is passed on to `whatsclaw setup` (see: whatsclaw setup --help).

  Written for Windows PowerShell 5.1 (the one that ships with Windows) and PowerShell 7.

.PARAMETER DryRun
  Show every step and change nothing.
.PARAMETER Yes
  Take the default answer to every yes/no question (keys are still asked for).
.PARAMETER Minimal
  Skip the optional extras (LibreOffice, OCR, voice notes).
.PARAMETER SkipAi
  Do not install Claude Code or Codex.
.PARAMETER PinClaude
  Install the Claude Code version WhatsClaw was tested with.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$Yes,
    [switch]$Minimal,
    [switch]$SkipAi,
    [switch]$PinClaude,
    [switch]$Help,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Rest
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$script:MinMajor = 3
$script:MinMinor = 9
$script:AssumeYes = [bool]$Yes
$script:IsDryRun = [bool]$DryRun
$script:IsMinimal = [bool]$Minimal
$script:IsSkipAi = [bool]$SkipAi
$script:IsPinClaude = [bool]$PinClaude
$script:WantsHelp = [bool]$Help
$script:PassOn = @()

function Say([string]$Message) { Write-Host $Message }
function Warn([string]$Message) { Write-Host "warning: $Message" -ForegroundColor Yellow }

function Show-Usage {
    @(
        'WhatsClaw installer for Windows. Run it from the WhatsClaw folder:',
        '',
        '    powershell -ExecutionPolicy Bypass -File .\install.ps1',
        '    powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun    show what it would do, change nothing',
        '    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Yes       take the default answer to every yes/no question',
        '    options: -Minimal (skip extras)  -SkipAi (no Claude/Codex)  -PinClaude  -Help',
        '    The Mac spellings work too: --dry-run  --yes  --minimal  --skip-ai  --pin-claude  --help',
        '',
        'What it does:',
        '  1. finds Python 3.9 or newer (offers to install it with winget)',
        '  2. makes a private environment in .venv and installs WhatsClaw into it',
        '  3. runs whatsclaw setup, which installs Claude Code / Codex and the extras, adds your WhatsApp agent and checks it',
        'It never asks for administrator rights itself and shows everything before it installs it.'
    ) | ForEach-Object { Write-Host $_ }
}

# Read-YesNo: a yes/no question. With -Yes, in a dry run, or with no keyboard to answer on, the default is taken.
function Read-YesNo([string]$Question, [bool]$Default = $true) {
    if ($script:AssumeYes -or $script:IsDryRun -or [Console]::IsInputRedirected) { return $Default }
    $hint = if ($Default) { 'Y/n' } else { 'y/N' }
    while ($true) {
        $reply = (Read-Host "$Question [$hint]").Trim().ToLowerInvariant()
        if ($reply -eq '') { return $Default }
        if ($reply -eq 'y' -or $reply -eq 'yes') { return $true }
        if ($reply -eq 'n' -or $reply -eq 'no') { return $false }
        Say '  Please answer y or n.'
    }
}

# Test-RiskyFolder: true if the path is inside Downloads, Desktop, OneDrive or iCloud (synced or protected folders).
function Test-RiskyFolder([string]$Path) {
    return [bool]($Path -match '(?i)(^|[\\/])(Downloads|Desktop|OneDrive[^\\/]*|iCloud[^\\/]*)([\\/]|$)')
}

# Test-PythonOk: true if `Command Prefix... -c ...` runs and is Python of at least the minimum version.
function Test-PythonOk([string]$Command, [string[]]$Prefix = @()) {
    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) { return $false }
    $code = "import sys; sys.exit(0 if sys.version_info >= ($script:MinMajor, $script:MinMinor) else 1)"
    $global:LASTEXITCODE = 0
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Command @Prefix -c $code *> $null
        return ($global:LASTEXITCODE -eq 0)
    }
    catch { return $false }
    finally { $ErrorActionPreference = $saved }
}

# Find-Python: the first usable Python as @{ Command = ...; Prefix = ... }, or $null. WHATSCLAW_PYTHON overrides the search.
function Find-Python {
    $override = $env:WHATSCLAW_PYTHON
    if ($override) {
        if (Test-PythonOk $override @()) { return @{ Command = $override; Prefix = @() } }
        return $null
    }
    $candidates = New-Object System.Collections.ArrayList
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.13', '3.12', '3.11', '3.10', '3.9') { [void]$candidates.Add(@{ Command = 'py'; Prefix = @("-$v") }) }
        [void]$candidates.Add(@{ Command = 'py'; Prefix = @('-3') })
    }
    foreach ($n in 'python', 'python3') { [void]$candidates.Add(@{ Command = $n; Prefix = @() }) }
    foreach ($c in $candidates) {
        if (Test-PythonOk $c.Command $c.Prefix) { return $c }
    }
    return $null
}

function Get-PythonText($Python) {
    $global:LASTEXITCODE = 0
    try { return ((& $Python.Command @($Python.Prefix) -c 'import sys; print(sys.version.split()[0])') | Select-Object -First 1) }
    catch { return 'unknown' }
}

# Update-SessionPath: pick up programs installed a moment ago (winget changes PATH for new windows, not this one).
function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @($machine, $user, $env:Path) | Where-Object { $_ } | ForEach-Object { $_ -split ';' } | Where-Object { $_ }
    $env:Path = (($parts | Select-Object -Unique) -join ';')
}

function Install-PythonWithWinget {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw ("Python $script:MinMajor.$script:MinMinor or newer was not found and winget is not available to install it. " +
            "Install Python from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this again.")
    }
    $cmd = 'winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements'
    if ($script:IsDryRun) { Say "[dry run] would run: $cmd"; return $false }
    if (-not (Read-YesNo 'Install Python 3.12 with winget now?' $true)) {
        throw "Python $script:MinMajor.$script:MinMinor or newer is needed."
    }
    & winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw 'winget could not install Python. Install it from https://www.python.org/downloads/ and run this again.' }
    Update-SessionPath
    return $true
}

function Get-VenvPaths([string]$Root) {
    $windows = ([System.IO.Path]::DirectorySeparatorChar -eq '\')
    $dir = Join-Path (Join-Path $Root '.venv') $(if ($windows) { 'Scripts' } else { 'bin' })
    $ext = if ($windows) { '.exe' } else { '' }
    return @{ Dir = $dir; Python = (Join-Path $dir "python$ext"); WhatsClaw = (Join-Path $dir "whatsclaw$ext") }
}

function Test-VenvOk([string]$Root) {
    $p = Get-VenvPaths $Root
    if (-not (Test-Path $p.Python)) { return $false }
    return (Test-PythonOk $p.Python @())
}

function New-Venv([string]$Root, $Python) {
    if (Test-VenvOk $Root) { Say 'Using the existing environment in .venv'; return }
    $venv = Join-Path $Root '.venv'
    if (Test-Path $venv) {
        Say 'The environment in .venv is broken or too old, so I am making a new one.'
        Remove-Item -Recurse -Force $venv
    }
    Say 'Creating a private environment in .venv ...'
    $global:LASTEXITCODE = 0
    & $Python.Command @($Python.Prefix) -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the environment (python -m venv failed).' }
}

# Invoke-Retry: run a script block up to $Tries times, waiting between tries; true as soon as it returns true.
function Invoke-Retry([int]$Tries, [scriptblock]$Action) {
    $wait = 3
    if ($env:WHATSCLAW_RETRY_WAIT) { $wait = [int]$env:WHATSCLAW_RETRY_WAIT }
    for ($n = 1; $n -le $Tries; $n++) {
        if (& $Action) { return $true }
        if ($n -lt $Tries) {
            Say "  That did not work; trying again ($($n + 1) of $Tries) ..."
            Start-Sleep -Seconds $wait
        }
    }
    return $false
}

function Install-Package([string]$Root) {
    Say 'Installing WhatsClaw (this downloads a few small packages) ...'
    $p = Get-VenvPaths $Root
    $env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
    $outLog = [System.IO.Path]::GetTempFileName()
    $errLog = [System.IO.Path]::GetTempFileName()
    try {
        $upgrade = Start-Process -FilePath $p.Python -ArgumentList @('-m', 'pip', 'install', '--quiet', '--upgrade', 'pip') `
            -WorkingDirectory $Root -NoNewWindow -Wait -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog
        $done = Invoke-Retry 3 {
            $r = Start-Process -FilePath $p.Python -ArgumentList @('-m', 'pip', 'install', '-e', '.') `
                -WorkingDirectory $Root -NoNewWindow -Wait -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog
            return ($r.ExitCode -eq 0)
        }
        if (-not $done) {
            Say ''
            Say "pip could not install WhatsClaw. Its last lines:"
            foreach ($f in $errLog, $outLog) {
                Get-Content $f -Tail 12 -ErrorAction SilentlyContinue | ForEach-Object { Say "  $_" }
            }
            Say ''
            Say 'The usual reasons are no internet, a proxy, or a firewall. Check your connection and run this again.'
            throw 'Installation stopped.'
        }
    }
    finally {
        Remove-Item $outLog, $errLog -Force -ErrorAction SilentlyContinue
    }
}

# Invoke-Setup: run `whatsclaw setup` attached to this console. Start-Process keeps the console, so the program sees a real
# terminal (it refuses to run otherwise) and its output is shown as it happens, not collected as this function's result.
function Invoke-Setup([string]$Exe, [string[]]$Arguments, [string]$Root) {
    $all = @('setup') + @($Arguments)
    $r = Start-Process -FilePath $Exe -ArgumentList $all -WorkingDirectory $Root -NoNewWindow -Wait -PassThru
    $r.WaitForExit()
    return [int]$r.ExitCode
}

function Read-SharedOptions {
    # The same option spellings as install.sh and `whatsclaw setup` (--dry-run, --yes, ...) work here too, so one set
    # of instructions fits every system. Anything not recognised is passed on to `whatsclaw setup` untouched.
    $left = New-Object System.Collections.ArrayList
    foreach ($r in @($Rest)) {
        if (-not $r) { continue }
        switch -Exact ($r.ToLowerInvariant()) {
            '--dry-run' { $script:IsDryRun = $true }
            '--yes' { $script:AssumeYes = $true }
            '--minimal' { $script:IsMinimal = $true }
            '--skip-ai' { $script:IsSkipAi = $true }
            '--pin-claude' { $script:IsPinClaude = $true }
            '--help' { $script:WantsHelp = $true }
            default { [void]$left.Add($r) }
        }
    }
    $script:PassOn = @($left)
}

function Get-SetupArguments {
    Read-SharedOptions
    $list = New-Object System.Collections.ArrayList
    if ($script:IsDryRun) { [void]$list.Add('--dry-run') }
    if ($script:AssumeYes) { [void]$list.Add('--yes') }
    if ($script:IsMinimal) { [void]$list.Add('--minimal') }
    if ($script:IsSkipAi) { [void]$list.Add('--skip-ai') }
    if ($script:IsPinClaude) { [void]$list.Add('--pin-claude') }
    foreach ($r in @($script:PassOn)) { if ($r) { [void]$list.Add($r) } }
    return , @($list)
}

function Invoke-Main {
    Read-SharedOptions
    if ($script:WantsHelp) { Show-Usage; return 0 }
    $root = $PSScriptRoot
    if (-not (Test-Path (Join-Path $root 'pyproject.toml')) -or -not (Test-Path (Join-Path $root 'whatsclaw'))) {
        throw 'Run this from the WhatsClaw folder (the one with pyproject.toml).'
    }
    Set-Location $root
    Say 'WhatsClaw installer (Windows)'
    if (Test-RiskyFolder $root) {
        Warn "This folder ($root) is inside Downloads, Desktop, OneDrive or iCloud."
        Warn 'Cloud sync can lock files there. Moving it to your user folder first is safer, for example C:\Users\you\WhatsClaw.'
        if (-not (Read-YesNo 'Continue here anyway?' $false)) { throw 'Move the folder, then run this again.' }
    }

    $python = Find-Python
    if (-not $python) {
        Say "Python $script:MinMajor.$script:MinMinor or newer was not found."
        $installed = Install-PythonWithWinget
        if ($installed) { $python = Find-Python }
        if (-not $python -and -not $script:IsDryRun) {
            throw 'Python was installed but this window cannot find it yet. Open a new PowerShell window and run this again.'
        }
        if (-not $python) { $python = @{ Command = 'python'; Prefix = @() } }
    }
    Say "Using Python: $($python.Command) $($python.Prefix -join ' ') ($(Get-PythonText $python))"

    $setupArgs = Get-SetupArguments
    $p = Get-VenvPaths $root
    if ($script:IsDryRun) {
        Say '[dry run] would create .venv and run: .venv\Scripts\python.exe -m pip install -e .'
        if (Test-Path $p.WhatsClaw) {
            return (Invoke-Setup $p.WhatsClaw $setupArgs $root)
        }
        Say '[dry run] then run: whatsclaw setup --dry-run  (not possible before WhatsClaw is installed)'
        return 0
    }

    New-Venv $root $python
    Install-Package $root
    Say ''
    return (Invoke-Setup $p.WhatsClaw $setupArgs $root)
}

# Run only when this file is executed, not when a test or another script dot-sources it to use the functions.
if ($MyInvocation.InvocationName -ne '.') {
    try {
        $code = @(Invoke-Main)[-1]   # the last value is the exit code, whatever else a step printed
        exit ([int]$code)
    }
    catch {
        Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
}

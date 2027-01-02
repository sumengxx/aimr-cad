<#
.SYNOPSIS
    One-line auto-downloader & cross-agent installer for AIMR Mechanical CAD Plugin (aimr-cad).
.DESCRIPTION
    Downloads (git clone/pull or GitHub ZIP fallback), creates an isolated Python virtual
    environment, installs cross-platform dependencies (OpenCASCADE/Gmsh, SciPy, Matplotlib,
    Pillow, PyMuPDF, plus pywin32 on Windows), runs environment diagnostics, registers the
    plugin in your chosen AI Agent (Antigravity, DeepSeek DSH, Codex, Claude Code, or Cursor),
    and runs a live zero-COM MCP stdio smoke check.
.EXAMPLE
    irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
.EXAMPLE
    $env:AIMR_TARGET="dsh"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
.EXAMPLE
    $env:AIMR_TARGET="dsh"; $env:AIMR_PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
.EXAMPLE
    $env:AIMR_TARGET="codex"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
.EXAMPLE
    $env:AIMR_UPGRADE="1"; irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1 | iex
.EXAMPLE
    & ([scriptblock]::Create((irm https://raw.githubusercontent.com/sumengxx/aimr-cad/main/install.ps1))) -Target cursor -WorkspaceDir "D:\MyCADProject"
#>
param(
    [string]$Target = "",
    [string]$Profile = "",
    [string]$InstallDir = "",
    [string]$WorkspaceDir = "",
    [string]$DshProfile = "",
    [string]$PipIndexUrl = "",
    [string]$Ref = "",
    [switch]$Upgrade,
    [switch]$SkipSmoke
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

if (-not $Target) { $Target = if ($env:AIMR_TARGET) { $env:AIMR_TARGET } else { "antigravity" } }
if (-not $Profile) { $Profile = if ($env:AIMR_PROFILE) { $env:AIMR_PROFILE } else { "full" } }
if (-not $InstallDir) { $InstallDir = if ($env:AIMR_INSTALL_DIR) { $env:AIMR_INSTALL_DIR } else { Join-Path $env:USERPROFILE ".aimr-cad" } }
if (-not $WorkspaceDir -and $env:AIMR_WORKSPACE_DIR) { $WorkspaceDir = $env:AIMR_WORKSPACE_DIR }
if (-not $DshProfile) { $DshProfile = if ($env:AIMR_DSH_PROFILE) { $env:AIMR_DSH_PROFILE } else { "auto" } }
if (-not $PipIndexUrl -and $env:AIMR_PIP_INDEX_URL) { $PipIndexUrl = $env:AIMR_PIP_INDEX_URL }
if (-not $Ref) { $Ref = if ($env:AIMR_REF) { $env:AIMR_REF } else { "main" } }
if (-not $Upgrade -and $env:AIMR_UPGRADE -eq "1") { $Upgrade = $true }
if (-not $SkipSmoke -and $env:AIMR_SKIP_SMOKE -eq "1") { $SkipSmoke = $true }

$validTargets = @("antigravity", "dsh", "codex", "claude", "cursor", "print")
if ($validTargets -notcontains $Target) {
    throw "Invalid -Target '$Target'. Choose one of: $($validTargets -join ', ')"
}
$validProfiles = @("full", "open", "solidworks")
if ($validProfiles -notcontains $Profile) {
    throw "Invalid -Profile '$Profile'. Choose one of: $($validProfiles -join ', ')"
}
$validDshProfiles = @("auto", "global", "desktop", "web")
if ($validDshProfiles -notcontains $DshProfile) {
    throw "Invalid -DshProfile '$DshProfile'. Choose one of: $($validDshProfiles -join ', ')"
}

$RepoSlug = "sumengxx/aimr-cad"
$RepoUrl = "https://github.com/$RepoSlug.git"

function Write-Step([string]$Msg) {
    Write-Host ""
    Write-Host "==> $Msg" -ForegroundColor Cyan
}

function Find-Python311Plus {
    $candidates = @(
        @{ Exe = "py";      Prefix = @("-3.13") },
        @{ Exe = "py";      Prefix = @("-3.12") },
        @{ Exe = "py";      Prefix = @("-3.11") },
        @{ Exe = "py";      Prefix = @("-3") },
        @{ Exe = "python";  Prefix = @() },
        @{ Exe = "python3"; Prefix = @() }
    )
    foreach ($c in $candidates) {
        if (-not (Get-Command $c.Exe -ErrorAction SilentlyContinue)) {
            continue
        }
        try {
            $probeArgs = @($c.Prefix) + @("-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}|{sys.executable}')")
            $out = & $c.Exe @probeArgs 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $parts = ($out | Select-Object -First 1).Trim().Split("|")
                if ($parts.Length -eq 2) {
                    $ver = [version]$parts[0]
                    if ($ver -ge [version]"3.11") {
                        return @{ Version = $parts[0]; Executable = $parts[1] }
                    }
                }
            }
        } catch {
            continue
        }
    }
    throw "Python 3.11+ is required but was not found on PATH. Install it first (e.g. 'winget install Python.Python.3.13') and re-run."
}

$ModeLabel = if ($Upgrade) { "UPGRADE" } else { "INSTALL" }
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  AIMR Mechanical CAD Agent Plugin (aimr-cad) Auto-Installer" -ForegroundColor Green
Write-Host "  Mode: $ModeLabel | Target: $Target | Profile: $Profile | Ref: $Ref" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green

Write-Step "1/5 Locating Python 3.11+"
$pyInfo = Find-Python311Plus
Write-Host "Found Python $($pyInfo.Version): $($pyInfo.Executable)"

Write-Step "2/5 Downloading $RepoSlug ($Ref) -> $InstallDir"
$hasGit = [bool](Get-Command git -ErrorAction SilentlyContinue)
if ($hasGit) {
    if (Test-Path (Join-Path $InstallDir ".git")) {
        Write-Host "Updating existing git clone..."
        & git -C $InstallDir fetch --depth 1 origin $Ref
        if ($LASTEXITCODE -eq 0) {
            & git -C $InstallDir checkout -q $Ref
            & git -C $InstallDir pull --ff-only origin $Ref
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Git fast-forward skipped (local modifications or offline). Continuing with existing checkout."
        }
    } else {
        if (Test-Path $InstallDir) {
            $nonEmpty = Get-ChildItem -Force $InstallDir -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($nonEmpty -and -not (Test-Path (Join-Path $InstallDir "tools\install_agent_plugin.py"))) {
                throw "InstallDir '$InstallDir' already exists and is not an aimr-cad checkout. Pass a different -InstallDir."
            }
        }
        if (-not (Test-Path (Join-Path $InstallDir "tools\install_agent_plugin.py"))) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $InstallDir) | Out-Null
            & git clone --depth 1 --branch $Ref $RepoUrl $InstallDir
            if ($LASTEXITCODE -ne 0) { throw "git clone failed with exit code $LASTEXITCODE" }
        }
    }
} else {
    Write-Host "git not found; downloading GitHub ZIP archive..."
    $zipUrl = "https://github.com/$RepoSlug/archive/refs/heads/$Ref.zip"
    if ($Ref -match "^plugin-v" -or $Ref -match "^v[0-9]") {
        $zipUrl = "https://github.com/$RepoSlug/archive/refs/tags/$Ref.zip"
    }
    $tmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("aimr_cad_dl_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    $zipFile = Join-Path $tmpRoot "aimr-cad.zip"
    $extractDir = Join-Path $tmpRoot "extract"
    New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
    try {
        Invoke-WebRequest -Uri $zipUrl -OutFile $zipFile -UseBasicParsing
        Expand-Archive -Path $zipFile -DestinationPath $extractDir -Force
        $inner = Get-ChildItem -Directory $extractDir | Select-Object -First 1
        if (-not $inner) { throw "Downloaded archive was empty." }
        if (-not (Test-Path $InstallDir)) {
            New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
        }
        # Copy files over without wiping an existing .venv
        Get-ChildItem -Force $inner.FullName | ForEach-Object {
            Copy-Item -Path $_.FullName -Destination $InstallDir -Recurse -Force
        }
    } finally {
        Remove-Item -Recurse -Force $tmpRoot -ErrorAction SilentlyContinue
    }
}

Write-Step "3/5 Setting up isolated virtual environment (.venv) & dependencies"
$venvDir = Join-Path $InstallDir ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    & $pyInfo.Executable -m venv $venvDir
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment at $venvDir" }
}
$pipFlags = @("--disable-pip-version-check")
if ($PipIndexUrl) {
    Write-Host "Using custom PyPI index: $PipIndexUrl"
    $pipFlags += @("-i", $PipIndexUrl)
}
& $venvPy -m pip install --upgrade pip @pipFlags
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed" }
& $venvPy -m pip install -r (Join-Path $InstallDir "requirements-plugin.txt") @pipFlags
if ($LASTEXITCODE -ne 0) { throw "pip install -r requirements-plugin.txt failed" }

Write-Step "4/5 Running environment doctor & registering plugin for '$Target'"
$installerPy = Join-Path $InstallDir "tools\install_agent_plugin.py"
& $venvPy -B -X utf8 $installerPy --check
if ($LASTEXITCODE -ne 0) { throw "Plugin bundle doctor check failed" }

$installArgs = @("-B", "-X", "utf8", $installerPy, "--target", $Target, "--profile", $Profile, "--python-exe", $venvPy)
if ($Upgrade) {
    $installArgs += "--upgrade"
}
if ($Target -eq "codex") {
    $installArgs += "--write-codex-config"
}
if ($Target -eq "dsh") {
    $installArgs += @("--write-dsh-config", "--dsh-profile", $DshProfile)
}
if ($WorkspaceDir) {
    $installArgs += @("--workspace-dir", $WorkspaceDir)
}
& $venvPy @installArgs
if ($LASTEXITCODE -ne 0) { throw "Plugin registration failed" }

$installedVer = (& $venvPy -B -X utf8 $installerPy --version 2>$null | Select-Object -First 1)
if (-not $installedVer) { $installedVer = "aimr-cad" }

if (-not $SkipSmoke) {
    Write-Step "5/5 Running live zero-COM MCP stdio smoke check"
    & $venvPy -B -X utf8 (Join-Path $InstallDir "tools\mcp_smoke_client.py") --profile open
    if ($LASTEXITCODE -ne 0) { throw "Live MCP stdio smoke check failed" }
} else {
    Write-Step "5/5 Skipping MCP smoke check (-SkipSmoke)"
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  [OK] $installedVer installed and verified ($ModeLabel)!" -ForegroundColor Green
Write-Host "  Install Dir : $InstallDir" -ForegroundColor Green
Write-Host "  Target Host : $Target (profile: $Profile)" -ForegroundColor Green
if ($Target -eq "dsh") {
    Write-Host "  Next Step   : Restart DeepSeek Harness (dsh / dsh-desktop) or run 'dsh --dump-config' to verify." -ForegroundColor Green
} else {
    Write-Host "  Next Step   : Reload or restart $Target to activate aimr-cad." -ForegroundColor Green
}
Write-Host "============================================================" -ForegroundColor Green

[CmdletBinding()]
param(
    [string]$PluginDir = (Join-Path $env:USERPROFILE ".gemini\config\plugins\dsh-delegate"),
    [string]$Wheel = "",
    [string]$BackupDir = "",
    [switch]$Force
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot

function Get-NormalizedPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return "" }
    return [System.IO.Path]::GetFullPath($Path).TrimEnd("\")
}

function Assert-SafeTarget {
    param([string]$Path)
    $full = Get-NormalizedPath $Path
    if ([string]::IsNullOrWhiteSpace($full)) { return }
    $legacyRoot = Get-NormalizedPath (Join-Path $env:USERPROFILE ".dsh\mcp-bridge")
    $legacyServer = Get-NormalizedPath (Join-Path $env:USERPROFILE ".local\dsh_mcp_server.py")
    $mainConfig = Get-NormalizedPath (Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json")
    if ($full -ieq $legacyRoot -or $full.StartsWith($legacyRoot + "\", [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to touch the installed 2.0 runtime at $legacyRoot"
    }
    if ($full -ieq $legacyServer -or $full -ieq $mainConfig) {
        throw "Refusing to touch protected Antigravity or 2.0 files: $full"
    }
}

$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    Write-Error "Python was not found on PATH. Install Python 3.12 or newer and retry."
    exit 1
}
$python = $pythonCmd.Source

$dshHome = $env:DSH_HOME
if ([string]::IsNullOrWhiteSpace($dshHome)) {
    $dshHome = Join-Path $env:USERPROFILE ".dsh"
}
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
if ([string]::IsNullOrWhiteSpace($BackupDir)) {
    $BackupDir = Join-Path $env:USERPROFILE (".dsh\mcp-bridge-dev\backups\" + $stamp)
}

Assert-SafeTarget $PluginDir
Assert-SafeTarget $BackupDir

Write-Host "DSH MCP upgrader"
Write-Host ("Repository root: " + $repoRoot)
Write-Host ("Plugin directory: " + $PluginDir)
Write-Host ("Backup directory: " + $BackupDir)
if ([string]::IsNullOrWhiteSpace($Wheel)) {
    Write-Host ("Python package source: " + $repoRoot + " (pip install -U .)")
} else {
    Write-Host ("Python package wheel: " + $Wheel)
}
Write-Host ("Never touched (2.0 runtime): " + (Join-Path $env:USERPROFILE ".dsh\mcp-bridge"))
Write-Host ("Never touched (2.0 server): " + (Join-Path $env:USERPROFILE ".local\dsh_mcp_server.py"))
Write-Host "Never touched (Antigravity main config): mcp_config.json"
Write-Host "Stop active jobs and close the client before upgrading."

New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
$backupFull = Get-NormalizedPath $BackupDir

$policyPath = $env:DSH_MCP_POLICY
if ([string]::IsNullOrWhiteSpace($policyPath)) {
    $policyPath = Join-Path $dshHome "mcp-bridge-policy.json"
}
if (Test-Path -LiteralPath $policyPath -PathType Leaf) {
    Copy-Item -LiteralPath $policyPath -Destination (Join-Path $BackupDir "mcp-bridge-policy.json") -Force
    Write-Host ("Backed up policy: " + $policyPath)
} else {
    Write-Host ("Skip backup mcp-bridge-policy.json (not found at " + $policyPath + ")")
}

$stateDir = Join-Path $dshHome "mcp-bridge-dev"
foreach ($fileName in @("tasks.sqlite", "jobs.sqlite")) {
    $found = @()
    if (Test-Path -LiteralPath $stateDir -PathType Container) {
        $found = @(Get-ChildItem -LiteralPath $stateDir -Recurse -File -Filter $fileName -ErrorAction SilentlyContinue | Where-Object {
            $itemFull = Get-NormalizedPath $_.FullName
            -not ($itemFull.StartsWith($backupFull + "\", [System.StringComparison]::OrdinalIgnoreCase))
        })
    }
    if ($found.Count -eq 0) {
        Write-Host ("Skip backup " + $fileName + " (not found)")
    } else {
        foreach ($file in $found) {
            $prefix = $file.Directory.Name
            $targetName = $prefix + "-" + $fileName
            Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $BackupDir $targetName) -Force
            Write-Host ("Backed up: " + $file.FullName)
        }
    }
}

if (-not [string]::IsNullOrWhiteSpace($Wheel)) {
    if (-not (Test-Path -LiteralPath $Wheel -PathType Leaf)) {
        Write-Error ("Wheel file not found: " + $Wheel)
        exit 1
    }
    & $python -m pip install --no-deps --force-reinstall $Wheel
} else {
    Push-Location $repoRoot
    try {
        & $python -m pip install -U .
    } finally {
        Pop-Location
    }
}
if ($LASTEXITCODE -ne 0) {
    Write-Error ("Python package upgrade failed with exit code " + $LASTEXITCODE)
    exit $LASTEXITCODE
}

$packageArgs = @("-m", "ops.m0_package", $PluginDir, "--upgrade")
if ($Force) {
    $packageArgs += "--force"
}
Push-Location $repoRoot
try {
    & $python @packageArgs
} finally {
    Pop-Location
}
if ($LASTEXITCODE -ne 0) {
    Write-Error ("Plugin upgrade failed with exit code " + $LASTEXITCODE)
    exit $LASTEXITCODE
}

$cli = Get-Command dsh-mcp -ErrorAction SilentlyContinue
if ($cli) {
    & $cli.Source --version
} else {
    Push-Location $repoRoot
    try {
        & $python -m dsh_mcp --version
    } finally {
        Pop-Location
    }
}

$bundle = Join-Path $PluginDir "bundle_version.json"
if (Test-Path -LiteralPath $bundle -PathType Leaf) {
    Write-Host "bundle_version.json:"
    Get-Content -LiteralPath $bundle -Raw
} else {
    Write-Host ("bundle_version.json not found at " + $bundle)
}
Write-Host ("Backup directory: " + $BackupDir)
Write-Host "Upgrade complete. Restart the client, or disable and re-enable the dsh-delegate plugin."

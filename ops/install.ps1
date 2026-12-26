[CmdletBinding()]
param(
    [string]$PluginDir = (Join-Path $env:USERPROFILE ".gemini\config\plugins\dsh-delegate"),
    [string]$Wheel = "",
    [switch]$NoPlugin,
    [switch]$OpenDashboard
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

Write-Host "DSH MCP installer"
Write-Host ("Repository root: " + $repoRoot)
if ([string]::IsNullOrWhiteSpace($Wheel)) {
    Write-Host ("Python package source: " + $repoRoot + " (pip install .)")
} else {
    Write-Host ("Python package wheel: " + $Wheel)
}
if (-not $NoPlugin) {
    Write-Host ("Plugin directory: " + $PluginDir)
    Assert-SafeTarget $PluginDir
}
Write-Host ("Never touched (2.0 runtime): " + (Join-Path $env:USERPROFILE ".dsh\mcp-bridge"))
Write-Host ("Never touched (2.0 server): " + (Join-Path $env:USERPROFILE ".local\dsh_mcp_server.py"))
Write-Host ("Never touched (Antigravity main config): " + (Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"))

if (-not [string]::IsNullOrWhiteSpace($Wheel)) {
    if (-not (Test-Path -LiteralPath $Wheel -PathType Leaf)) {
        Write-Error ("Wheel file not found: " + $Wheel)
        exit 1
    }
    & $python -m pip install --no-deps --force-reinstall $Wheel
} else {
    Push-Location $repoRoot
    try {
        & $python -m pip install .
    } finally {
        Pop-Location
    }
}
if ($LASTEXITCODE -ne 0) {
    Write-Error ("Python package installation failed with exit code " + $LASTEXITCODE)
    exit $LASTEXITCODE
}

if (-not $NoPlugin) {
    Push-Location $repoRoot
    try {
        & $python -m ops.m0_package $PluginDir
    } finally {
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Error ("Plugin installation failed with exit code " + $LASTEXITCODE + ". For an existing plugin directory use ops\\upgrade.ps1.")
        exit $LASTEXITCODE
    }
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

if ($OpenDashboard) {
    if ($cli) {
        & $cli.Source dashboard --open
    } else {
        Push-Location $repoRoot
        try {
            & $python -m dsh_mcp dashboard --open
        } finally {
            Pop-Location
        }
    }
}

Write-Host "Install complete. Restart the client, or disable and re-enable the dsh-delegate plugin so the new version is loaded."

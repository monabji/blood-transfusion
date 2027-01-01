# Blood Transfusion - native Windows installer (no WSL required)
#
#   irm https://raw.githubusercontent.com/monabji/blood-transfusion/main/install.ps1 | iex
#   .\install.ps1 [-Version <tag>] [-Dir <install-dir>]
#
# Downloads the prebuilt Windows binary for the release, verifies its
# SHA-256 checksum against SHA256SUMS.txt, and adds the install directory
# to your user PATH.

param(
    [string]$Version = $(if ($env:TRANSFUSION_VERSION) { $env:TRANSFUSION_VERSION } else { "latest" }),
    [string]$Dir = $(if ($env:TRANSFUSION_INSTALL_DIR) { $env:TRANSFUSION_INSTALL_DIR } else { Join-Path $env:LOCALAPPDATA "blood-transfusion\bin" })
)

$ErrorActionPreference = "Stop"
$Repo = "monabji/blood-transfusion"

if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue)) {
    throw "curl.exe is required (ships with Windows 10 1803+). Update Windows or use: npx --yes github:$Repo"
}
if (-not (Get-Command tar.exe -ErrorAction SilentlyContinue)) {
    throw "tar.exe is required (ships with Windows 10 1803+). Update Windows or use: npx --yes github:$Repo"
}

$Tag = $Version
if ($Tag -eq "latest") {
    $location = (curl.exe -fsSI "https://github.com/$Repo/releases/latest" |
        Select-String -Pattern '^location:' | Select-Object -First 1).Line.Trim()
    $Tag = ($location -split '/tag/')[-1].Trim()
    if (-not $Tag) { throw "could not resolve the latest release tag" }
}

$Asset = "transfusion-$Tag-windows-x86_64.tar.gz"
$Base = "https://github.com/$Repo/releases/download/$Tag"
$Tmp = Join-Path $env:TEMP "transfusion-install-$Tag"
New-Item -ItemType Directory -Force $Tmp | Out-Null

try {
    Write-Host "[transfusion] downloading $Asset ($Tag)..."
    curl.exe -fsSL -o "$Tmp\$Asset" "$Base/$Asset"
    curl.exe -fsSL -o "$Tmp\SHA256SUMS.txt" "$Base/SHA256SUMS.txt"

    $Expected = $null
    foreach ($line in Get-Content "$Tmp\SHA256SUMS.txt") {
        $parts = $line.Trim() -split '\s+'
        if ($parts.Count -ge 2 -and $parts[1].TrimStart('*') -eq $Asset) { $Expected = $parts[0] }
    }
    if (-not $Expected) {
        throw "no Windows build in release $Tag yet. Use 'npx --yes github:$Repo' (it builds from source with Blood), or wait for the next release."
    }
    $Actual = (Get-FileHash "$Tmp\$Asset" -Algorithm SHA256).Hash.ToLower()
    if ($Actual -ne $Expected.ToLower()) {
        throw "SHA-256 mismatch for ${Asset}: expected $Expected, got $Actual (refusing to install)"
    }
    Write-Host "[transfusion] verified SHA-256 checksum ($Actual)"

    tar.exe -xzf "$Tmp\$Asset" -C $Tmp
    $Exe = Join-Path $Tmp "transfusion.exe"
    if (-not (Test-Path $Exe)) {
        $Exe = Get-ChildItem $Tmp -Recurse -Filter transfusion.exe | Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $Exe) { throw "archive $Asset did not contain transfusion.exe" }

    New-Item -ItemType Directory -Force $Dir | Out-Null
    $Target = Join-Path $Dir "transfusion.exe"
    Copy-Item $Exe $Target -Force
    & $Target --version
    if ($LASTEXITCODE -ne 0) {
        Remove-Item $Target -Force -ErrorAction SilentlyContinue
        throw "installed binary does not run ($Target --version exited $LASTEXITCODE); removed it. Your antivirus/SmartScreen may be blocking it."
    }

    $UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
    if (($UserPath -split ';') -notcontains $Dir) {
        [Environment]::SetEnvironmentVariable("PATH", "$UserPath;$Dir", "User")
        Write-Host "[transfusion] added $Dir to your user PATH (restart your terminal to pick it up)."
    }

    Write-Host ""
    Write-Host "Installed transfusion to $Target"
    Write-Host "  transfusion                # terminal app (switch, modes, stats)"
    Write-Host "  transfusion run -- omp     # proxy one Oh My Pi session"
    Write-Host "  transfusion on             # filter Claude Code, Codex, OpenCode, Oh My Pi from now on"
}
finally {
    Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
}

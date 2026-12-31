[CmdletBinding()]
param(
    [switch]$NoSync
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $ScriptDir

try {
    $ExtAppsDir = Join-Path $ScriptDir "node_modules\@modelcontextprotocol\ext-apps"
    $EsbuildDir = Join-Path $ScriptDir "node_modules\esbuild"

    if (-not (Test-Path $ExtAppsDir) -or -not (Test-Path $EsbuildDir)) {
        Write-Host "[video-studio] Installing frontend build dependencies..."
        & npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) {
            throw "npm install failed with exit code $LASTEXITCODE"
        }
    }

    Write-Host "[video-studio] Bundling dist/studio.html..."
    & node scripts/bundle.mjs
    if ($LASTEXITCODE -ne 0) {
        throw "node scripts/bundle.mjs failed with exit code $LASTEXITCODE"
    }

    $OutFile = Join-Path $ScriptDir "dist\studio.html"
    if (-not (Test-Path $OutFile)) {
        throw "Expected bundle not found: $OutFile"
    }

    $FileInfo = Get-Item $OutFile
    $SizeBytes = $FileInfo.Length
    $MaxBytes = 2097152
    if ($SizeBytes -le 0 -or $SizeBytes -ge $MaxBytes) {
        throw "dist/studio.html size out of bounds: $SizeBytes bytes (limit < $MaxBytes bytes)"
    }

    $Content = [System.IO.File]::ReadAllText($OutFile, [System.Text.Encoding]::UTF8)
    $AppSrc = [System.IO.File]::ReadAllText((Join-Path $ScriptDir "src\app.js"), [System.Text.Encoding]::UTF8)

    $BundleChecks = @(
        @{ Name = "external <script src>"; Pattern = '<script[^>]+src\s*=\s*["'']https?:' },
        @{ Name = "external <link href>"; Pattern = '<link[^>]+href\s*=\s*["'']https?:' },
        @{ Name = "CSS @import"; Pattern = '@import\s+(?:url\(|["''])' },
        @{ Name = "localStorage"; Pattern = '\blocalStorage\b' },
        @{ Name = "sessionStorage"; Pattern = '\bsessionStorage\b' },
        @{ Name = "indexedDB"; Pattern = '\bindexedDB\b' }
    )

    foreach ($Check in $BundleChecks) {
        if ($Content -match $Check.Pattern) {
            throw "CSP/Sandbox guard failed: found forbidden pattern '$($Check.Name)' in dist/studio.html"
        }
    }

    if ($AppSrc -match 'ui/resource-teardown|\bonteardown\b') {
        throw "Lifecycle guard failed: src/app.js must not use ui/resource-teardown / onteardown"
    }

    if ($Content -notmatch 'padding-bottom:\s*72px') {
        throw "Design guard failed: missing 'padding-bottom: 72px' in dist/studio.html"
    }
    if ($Content -notmatch '--color-background-inverse' -or $Content -notmatch '--color-text-inverse') {
        throw "Design guard failed: missing inverse CTA CSS variables in dist/studio.html"
    }

    $SizeKb = [Math]::Round($SizeBytes / 1024.0, 2)
    Write-Host "[video-studio] OK: dist/studio.html ready ($SizeKb KiB / $SizeBytes bytes) - all CSP & design guards passed."

    if (-not $NoSync) {
        $GlobalDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\video-studio"
        if (Test-Path $GlobalDir) {
            $SyncRelFiles = @(
                "dist\studio.html",
                "bin\studio-core.mjs",
                "bin\mcp-server.mjs",
                "bin\sidecar-server.mjs",
                "sidecars\studio\sidecar.json",
                "sidecars\studio\launch.mjs",
                "assets\logo.svg",
                "skills\video-studio\SKILL.md",
                "src\app.js",
                "src\styles.css",
                "src\template.html"
            )
            $CopiedCount = 0
            foreach ($Rel in $SyncRelFiles) {
                $SrcPath = Join-Path $ScriptDir $Rel
                if (-not (Test-Path $SrcPath)) { continue }
                $DstPath = Join-Path $GlobalDir $Rel
                $DstParent = Split-Path -Parent $DstPath
                if (-not (Test-Path $DstParent)) {
                    New-Item -ItemType Directory -Path $DstParent -Force | Out-Null
                }
                $NeedCopy = $true
                if (Test-Path $DstPath) {
                    $SrcHash = (Get-FileHash -Path $SrcPath -Algorithm SHA256).Hash
                    $DstHash = (Get-FileHash -Path $DstPath -Algorithm SHA256).Hash
                    if ($SrcHash -eq $DstHash) { $NeedCopy = $false }
                }
                if ($NeedCopy) {
                    Copy-Item -Path $SrcPath -Destination $DstPath -Force
                    $CopiedCount += 1
                }
            }
            if ($CopiedCount -gt 0) {
                Write-Host "[video-studio] Runtime sync OK: $GlobalDir ($CopiedCount file copiati)."
            } else {
                Write-Host "[video-studio] Runtime sync OK: $GlobalDir (già allineato)."
            }
        }
    }

    exit 0
}
finally {
    Pop-Location
}

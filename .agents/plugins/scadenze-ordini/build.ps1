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
        Write-Host "[scadenze-ordini] Installing frontend build dependencies..."
        & npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) {
            throw "npm install failed with exit code $LASTEXITCODE"
        }
    }

    Write-Host "[scadenze-ordini] Bundling dist/reconciliation.html..."
    & node scripts/bundle.mjs
    if ($LASTEXITCODE -ne 0) {
        throw "node scripts/bundle.mjs failed with exit code $LASTEXITCODE"
    }

    $MaxBytes = 1048576 # 1 MiB
    $OutFile = Join-Path $ScriptDir "dist\reconciliation.html"
    $EntryFile = Join-Path $ScriptDir "src\reconciliation.js"

    if (-not (Test-Path $OutFile)) {
        throw "[reconciliation] Expected bundle not found: $OutFile"
    }
    if (-not (Test-Path $EntryFile)) {
        throw "[reconciliation] Expected source entry not found: $EntryFile"
    }

    $FileInfo = Get-Item $OutFile
    $SizeBytes = $FileInfo.Length
    if ($SizeBytes -le 0 -or $SizeBytes -ge $MaxBytes) {
        throw "[reconciliation] dist\reconciliation.html size out of bounds: $SizeBytes bytes (limit < $MaxBytes bytes)"
    }

    $Content = [System.IO.File]::ReadAllText($OutFile, [System.Text.Encoding]::UTF8)
    $AppSrc = [System.IO.File]::ReadAllText($EntryFile, [System.Text.Encoding]::UTF8)

    $BundleChecks = @(
        @{ Name = "external <script src>"; Pattern = '<script\b[^>]*\bsrc\s*=\s*["'']https?:' },
        @{ Name = "external <link href>"; Pattern = '<link\b[^>]*\bhref\s*=\s*["'']https?:' },
        @{ Name = "CSS @import"; Pattern = '@import\s+(?:url\(|["''])' },
        @{ Name = "localStorage"; Pattern = '\blocalStorage\b' },
        @{ Name = "sessionStorage"; Pattern = '\bsessionStorage\b' },
        @{ Name = "indexedDB"; Pattern = '\bindexedDB\b' }
    )
    foreach ($Check in $BundleChecks) {
        if ($Content -match $Check.Pattern) {
            throw "[reconciliation] CSP/Sandbox guard failed: found forbidden pattern '$($Check.Name)' in dist\reconciliation.html"
        }
    }

    if ($AppSrc -match 'ui/resource-teardown|\bonteardown\b') {
        throw "[reconciliation] Source guard failed: src\reconciliation.js must not use ui/resource-teardown / onteardown"
    }

    if ($Content -notmatch 'padding-bottom:\s*72px') {
        throw "[reconciliation] Design guard failed: missing 'padding-bottom: 72px' in dist\reconciliation.html"
    }
    if ($Content -notmatch '--color-background-inverse' -or $Content -notmatch '--color-text-inverse') {
        throw "[reconciliation] Design guard failed: missing inverse CTA CSS variables in dist\reconciliation.html"
    }

    $SizeKb = [Math]::Round($SizeBytes / 1024.0, 2)
    Write-Host "[scadenze-ordini] OK: dist\reconciliation.html ready ($SizeKb KiB / $SizeBytes bytes) - all CSP, source & design guards passed."

    if (-not $NoSync) {
        $GlobalPluginsParent = Join-Path $env:USERPROFILE ".gemini\config\plugins"
        $GlobalDir = Join-Path $GlobalPluginsParent "scadenze-ordini"
        if (Test-Path $GlobalPluginsParent) {
            if (-not (Test-Path $GlobalDir)) {
                New-Item -ItemType Directory -Path $GlobalDir -Force | Out-Null
            }
            $SrcFiles = Get-ChildItem -Path $ScriptDir -Recurse -File | Where-Object {
                $_.FullName -notmatch '\\(node_modules|__pycache__|\.git|\.pytest_cache)\\' -and $_.Extension -ne '.pyc'
            }
            $CopiedCount = 0
            foreach ($Sf in $SrcFiles) {
                $Rel = $Sf.FullName.Substring($ScriptDir.Length + 1)
                $DstPath = Join-Path $GlobalDir $Rel
                $DstParent = Split-Path -Parent $DstPath
                if (-not (Test-Path $DstParent)) {
                    New-Item -ItemType Directory -Path $DstParent -Force | Out-Null
                }
                $NeedCopy = $true
                if (Test-Path $DstPath) {
                    $SrcHash = (Get-FileHash -Path $Sf.FullName -Algorithm SHA256).Hash
                    $DstHash = (Get-FileHash -Path $DstPath -Algorithm SHA256).Hash
                    if ($SrcHash -eq $DstHash) { $NeedCopy = $false }
                }
                if ($NeedCopy) {
                    if (Test-Path $DstPath) {
                        $DstItem = Get-Item -Path $DstPath -Force
                        if ($DstItem.IsReadOnly) { $DstItem.IsReadOnly = $false }
                    }
                    Copy-Item -Path $Sf.FullName -Destination $DstPath -Force
                    $CopiedCount += 1
                }
            }
            if ($CopiedCount -gt 0) {
                Write-Host "[scadenze-ordini] Global sync OK: $GlobalDir ($CopiedCount file aggiornati)."
            } else {
                Write-Host "[scadenze-ordini] Global sync OK: $GlobalDir (già allineato)."
            }
        }
    }

    exit 0
}
finally {
    Pop-Location
}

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
        Write-Host "[backoffice-suite] Installing frontend build dependencies..."
        & npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) {
            throw "npm install failed with exit code $LASTEXITCODE"
        }
    }

    Write-Host "[backoffice-suite] Bundling MCP Apps (draft_card + file_card + settings)..."
    & node scripts/bundle.mjs
    if ($LASTEXITCODE -ne 0) {
        throw "node scripts/bundle.mjs failed with exit code $LASTEXITCODE"
    }

    $MaxBytes = 1048576 # 1 MiB
    $Targets = @(
        @{ Name = "draft_card"; OutRel = "dist\draft-card.html"; EntryRel = "src\draft-card.js" },
        @{ Name = "settings"; OutRel = "dist\settings.html"; EntryRel = "src\settings.js" },
        @{ Name = "explorer"; OutRel = "dist\explorer.html"; EntryRel = "src\explorer.js" }
    )

    $BundleChecks = @(
        @{ Name = "external <script src>"; Pattern = '<script\b[^>]*\bsrc\s*=\s*["'']https?:' },
        @{ Name = "external <link href>"; Pattern = '<link\b[^>]*\bhref\s*=\s*["'']https?:' },
        @{ Name = "CSS @import"; Pattern = '@import\s+(?:url\(|["''])' },
        @{ Name = "localStorage"; Pattern = '\blocalStorage\b' },
        @{ Name = "sessionStorage"; Pattern = '\bsessionStorage\b' },
        @{ Name = "indexedDB"; Pattern = '\bindexedDB\b' }
    )

    $SourceChecks = @(
        @{ Name = "localStorage"; Pattern = '\blocalStorage\b' },
        @{ Name = "sessionStorage"; Pattern = '\bsessionStorage\b' },
        @{ Name = "indexedDB"; Pattern = '\bindexedDB\b' },
        @{ Name = "ui/resource-teardown / onteardown"; Pattern = 'ui/resource-teardown|\bonteardown\b' }
    )

    foreach ($Target in $Targets) {
        $OutFile = Join-Path $ScriptDir $Target.OutRel
        $EntryFile = Join-Path $ScriptDir $Target.EntryRel

        if (-not (Test-Path $OutFile)) {
            throw "[$($Target.Name)] Expected bundle not found: $OutFile"
        }
        if (-not (Test-Path $EntryFile)) {
            throw "[$($Target.Name)] Expected source entry not found: $EntryFile"
        }

        $FileInfo = Get-Item $OutFile
        $SizeBytes = $FileInfo.Length
        if ($SizeBytes -le 0 -or $SizeBytes -ge $MaxBytes) {
            throw "[$($Target.Name)] $($Target.OutRel) size out of bounds: $SizeBytes bytes (limit < $MaxBytes bytes / 1 MiB)"
        }

        $Content = [System.IO.File]::ReadAllText($OutFile, [System.Text.Encoding]::UTF8)
        $AppSrc = [System.IO.File]::ReadAllText($EntryFile, [System.Text.Encoding]::UTF8)

        foreach ($Check in $BundleChecks) {
            if ($Content -match $Check.Pattern) {
                throw "[$($Target.Name)] CSP/Sandbox guard failed: found forbidden pattern '$($Check.Name)' in $($Target.OutRel)"
            }
        }

        foreach ($Check in $SourceChecks) {
            if ($AppSrc -match $Check.Pattern) {
                throw "[$($Target.Name)] Source guard failed: found forbidden pattern '$($Check.Name)' in $($Target.EntryRel)"
            }
        }

        if ($Content -notmatch 'padding-bottom:\s*72px') {
            throw "[$($Target.Name)] Design guard failed: missing 'padding-bottom: 72px' in $($Target.OutRel)"
        }
        if ($Content -notmatch '--color-background-inverse' -or $Content -notmatch '--color-text-inverse') {
            throw "[$($Target.Name)] Design guard failed: missing inverse CTA CSS variables in $($Target.OutRel)"
        }

        $SizeKb = [Math]::Round($SizeBytes / 1024.0, 2)
        Write-Host "[backoffice-suite] OK [$($Target.Name)]: $($Target.OutRel) ready ($SizeKb KiB / $SizeBytes bytes) - all CSP, source & design guards passed."
    }

    Write-Host "[backoffice-suite] All $($Targets.Count) MCP App bundles validated successfully."

    # Guard: Antigravity enforces ^[a-zA-Z0-9_-]{1,64}$ on mcp_<plugin>_<server>_<tool>
    $PluginJson = Get-Content -Path (Join-Path $ScriptDir "plugin.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    $McpCfgJson = Get-Content -Path (Join-Path $ScriptDir "mcp_config.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    $PluginName = [string]$PluginJson.name
    $ServerNames = @($McpCfgJson.mcpServers.PSObject.Properties | ForEach-Object { $_.Name })
    $McpServerSrc = [System.IO.File]::ReadAllText((Join-Path $ScriptDir "bin\mcp-server.mjs"), [System.Text.Encoding]::UTF8)
    $ToolsMatch = [regex]::Match($McpServerSrc, '(?s)const TOOLS = \[(.*?)\r?\n\];')
    if (-not $ToolsMatch.Success) {
        throw "[backoffice-suite] MCP tool-name guard failed: could not locate 'const TOOLS = [ ... ];' in bin\mcp-server.mjs"
    }
    $ToolNameMatches = [regex]::Matches($ToolsMatch.Groups[1].Value, "(?m)^  \{\r?\n    name:\s*'([^']+)'")
    $ToolNames = @($ToolNameMatches | ForEach-Object { $_.Groups[1].Value })
    if ($ToolNames.Count -eq 0) {
        throw "[backoffice-suite] MCP tool-name guard failed: found 0 tool definitions in bin\mcp-server.mjs"
    }
    $InvalidTools = @()
    foreach ($SrvName in $ServerNames) {
        foreach ($TName in $ToolNames) {
            $FullName = "mcp_${PluginName}_${SrvName}_${TName}"
            if ($FullName -notmatch '^[a-zA-Z0-9_-]{1,64}$') {
                $InvalidTools += "$FullName (len=$($FullName.Length))"
            }
        }
    }
    if ($InvalidTools.Count -gt 0) {
        throw "[backoffice-suite] MCP tool-name guard failed (must match ^[a-zA-Z0-9_-]{1,64}$): $($InvalidTools -join ', ')"
    }
    Write-Host "[backoffice-suite] OK [mcp-tool-names]: $($ToolNames.Count) tools x $($ServerNames.Count) server(s) all within 64-char limit."

    if (-not $NoSync) {
        $GlobalPluginsParent = Join-Path $env:USERPROFILE ".gemini\config\plugins"
        $GlobalDir = Join-Path $GlobalPluginsParent "backoffice-suite"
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
                Write-Host "[backoffice-suite] Global sync OK: $GlobalDir ($CopiedCount file aggiornati)."
            } else {
                Write-Host "[backoffice-suite] Global sync OK: $GlobalDir (già allineato)."
            }
        }
    }

    exit 0
}
finally {
    Pop-Location
}

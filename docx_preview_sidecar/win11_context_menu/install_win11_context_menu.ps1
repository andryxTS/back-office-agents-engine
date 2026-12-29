<#
.SYNOPSIS
    Compila e registra (o disinstalla) il Sparse Package Windows 11 Context Menu per Antigravity Sidecar (:3016).
#>
[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::InputEncoding  = [System.Text.Encoding]::UTF8
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$ScriptDir    = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$Packages     = @(
    @{
        Name         = 'Antigravity.BackOfficeContextMenu'
        ManifestPath = Join-Path $ScriptDir 'AppxManifest.xml'
        AssetsDir    = Join-Path $ScriptDir 'assets'
    },
    @{
        Name         = 'Antigravity.BackOfficePreviewMenu'
        ManifestPath = Join-Path $ScriptDir 'pkg_preview\AppxManifest.xml'
        AssetsDir    = Join-Path $ScriptDir 'pkg_preview\assets'
    }
)
$ImplSource   = Join-Path $ScriptDir 'AntigravityShellImpl.cs'
$ImplDll      = Join-Path $ScriptDir 'AntigravityShellImpl.dll'
$ShimSource   = Join-Path $ScriptDir 'AntigravityShellShim.il'
$ShimDll      = Join-Path $ScriptDir 'AntigravityShellShim.dll'
$AssetsDir    = Join-Path $ScriptDir 'assets'

function New-ContextMenuPngAsset {
    param(
        [string]$OutPath,
        [int]$Size,
        [string]$SourceExePath
    )

    Add-Type -AssemblyName System.Drawing

    $bmp = New-Object System.Drawing.Bitmap($Size, $Size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $gfx = [System.Drawing.Graphics]::FromImage($bmp)
    try {
        $gfx.SmoothingMode     = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $gfx.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $gfx.Clear([System.Drawing.Color]::Transparent)

        $drawnFromExe = $false
        if ($SourceExePath -and (Test-Path -LiteralPath $SourceExePath -PathType Leaf)) {
            try {
                $ico = [System.Drawing.Icon]::ExtractAssociatedIcon($SourceExePath)
                if ($null -ne $ico) {
                    $icoBmp = $ico.ToBitmap()
                    try {
                        $gfx.DrawImage($icoBmp, 0, 0, $Size, $Size)
                        $drawnFromExe = $true
                    } finally {
                        $icoBmp.Dispose()
                        $ico.Dispose()
                    }
                }
            } catch {
                $drawnFromExe = $false
            }
        }

        if (-not $drawnFromExe) {
            $bgBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 24, 34, 56))
            $fgBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 255, 255, 255))
            $fontSize = [Math]::Max(10, [int]([Math]::Round($Size * 0.45)))
            $font = New-Object System.Drawing.Font('Segoe UI', $fontSize, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
            $fmt = New-Object System.Drawing.StringFormat
            $fmt.Alignment = [System.Drawing.StringAlignment]::Center
            $fmt.LineAlignment = [System.Drawing.StringAlignment]::Center
            try {
                $pad = [int]([Math]::Max(2, [Math]::Round($Size * 0.08)))
                $gfx.FillEllipse($bgBrush, $pad, $pad, $Size - ($pad * 2), $Size - ($pad * 2))
                $rect = New-Object System.Drawing.RectangleF(0, 0, $Size, $Size)
                $gfx.DrawString('A', $font, $fgBrush, $rect, $fmt)
            } finally {
                $fmt.Dispose()
                $font.Dispose()
                $fgBrush.Dispose()
                $bgBrush.Dispose()
            }
        }

        $bmp.Save($OutPath, [System.Drawing.Imaging.ImageFormat]::Png)
    } finally {
        $gfx.Dispose()
        $bmp.Dispose()
    }
}

function Stop-AntigravityDllHost {
    # Se un COM Surrogate (dllhost.exe) tiene bloccata la DLL, chiudi solo quel dllhost.exe (mai explorer.exe)
    try {
        foreach ($proc in @(Get-Process -Name dllhost -ErrorAction SilentlyContinue)) {
            try {
                $hasShim = @($proc.Modules | Where-Object { $_.ModuleName -like 'AntigravityShell*' }).Count -gt 0
                if ($hasShim) {
                    Write-Host "Rilascio COM Surrogate dllhost.exe (PID=$($proc.Id)) che blocca la DLL..." -ForegroundColor Yellow
                    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
                }
            } catch {
            }
        }
    } catch {
    }
}

if ($Uninstall) {
    Stop-AntigravityDllHost
    $removedAny = $false
    foreach ($pkgDef in $Packages) {
        $pName = $pkgDef.Name
        $existing = @(Get-AppxPackage -Name $pName -ErrorAction SilentlyContinue)
        if ($existing.Count -eq 0) {
            $existing = @(Get-AppxPackage -Name "*$pName*" -ErrorAction SilentlyContinue)
        }
        foreach ($pkg in $existing) {
            Write-Host "Rimozione pacchetto: $($pkg.PackageFullName)"
            try {
                Remove-AppxPackage -Package $pkg.PackageFullName -ErrorAction Stop
                $removedAny = $true
            } catch {
                if ($_.Exception.Message -match '0x80073CF1') {
                    Write-Host "AVVISO: pacchetto '$($pkg.PackageFullName)' gia' rimosso (0x80073CF1), proseguo..." -ForegroundColor Yellow
                } else {
                    throw "Impossibile rimuovere il pacchetto '$($pkg.PackageFullName)': $($_.Exception.Message)"
                }
            }
        }
    }
    if (-not $removedAny) {
        Write-Host "Nessun pacchetto Antigravity Context Menu registrato."
    } else {
        Write-Host "Disinstallazione completata."
    }
    exit 0
}

# Pre-flight: verifica Modalita Sviluppatore Windows 11 (obbligatoria per Add-AppxPackage Sparse Package)
$appModelUnlockPath = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock'
$devModeValue = $null
try {
    if (Test-Path -LiteralPath $appModelUnlockPath) {
        $appModelProps = Get-ItemProperty -LiteralPath $appModelUnlockPath -Name 'AllowDevelopmentWithoutDevLicense' -ErrorAction SilentlyContinue
        if ($null -ne $appModelProps) {
            $devModeValue = $appModelProps.AllowDevelopmentWithoutDevLicense
        }
    }
} catch {
    $devModeValue = $null
}

if ($devModeValue -ne 1) {
    Write-Host ''
    Write-Host '[ERRORE] Modalita Sviluppatore Windows 11 NON attiva (AllowDevelopmentWithoutDevLicense != 1).' -ForegroundColor Red
    Write-Host 'Per registrare il Sparse Package su Windows 11 e necessario attivare la Modalita Sviluppatore:' -ForegroundColor Yellow
    Write-Host '  Impostazioni -> Sistema -> Per sviluppatori -> Modalita sviluppatore = Attivato' -ForegroundColor Yellow
    Write-Host ''
    Write-Host 'Alternativa senza privilegi / Dev Mode (es. PC aziendali bloccati):' -ForegroundColor Yellow
    Write-Host '  Esegui "docx_preview_sidecar\install_sendto.ps1" per abilitare "Invia a > Aprilo in Antigravity".' -ForegroundColor Yellow
    Write-Host ''
    exit 1
}

foreach ($pkgDef in $Packages) {
    if (-not (Test-Path -LiteralPath $pkgDef.ManifestPath -PathType Leaf)) {
        throw "AppxManifest.xml non trovato: $($pkgDef.ManifestPath)"
    }
}

# Rilascia eventuali COM Surrogate dllhost.exe PRIMA di rimuovere i pacchetti (evita hang/timeout di Remove-AppxPackage)
Stop-AntigravityDllHost

# Pre-rimozione di eventuali pacchetti gia' registrati PRIMA della build (rilascia COM Surrogate / evita 0x80073D0B)
foreach ($pkgDef in $Packages) {
    $pName = $pkgDef.Name
    $existingPackages = @(Get-AppxPackage -Name $pName -ErrorAction SilentlyContinue)
    if ($existingPackages.Count -eq 0) {
        $existingPackages = @(Get-AppxPackage -Name "*$pName*" -ErrorAction SilentlyContinue)
    }
    foreach ($pkg in $existingPackages) {
        Write-Host "Rimozione pacchetto preesistente '$($pkg.PackageFullName)'..." -ForegroundColor Yellow
        try {
            Remove-AppxPackage -Package $pkg.PackageFullName -ErrorAction Stop
        } catch {
            if ($_.Exception.Message -match '0x80073CF1') {
                Write-Host "AVVISO: pacchetto '$($pkg.PackageFullName)' gia' rimosso (0x80073CF1), proseguo..." -ForegroundColor Yellow
            } else {
                throw "Impossibile rimuovere il pacchetto Appx esistente '$($pkg.PackageFullName)': $($_.Exception.Message)"
            }
        }
    }
}

Stop-AntigravityDllHost

if (-not $SkipBuild) {
    $fxDir = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
    $cscExe = Join-Path $fxDir 'csc.exe'
    $ilasmExe = Join-Path $fxDir 'ilasm.exe'

    if (-not (Test-Path -LiteralPath $cscExe -PathType Leaf)) {
        throw "csc.exe non trovato in: $cscExe"
    }
    if (-not (Test-Path -LiteralPath $ilasmExe -PathType Leaf)) {
        throw "ilasm.exe non trovato in: $ilasmExe"
    }
    if (-not (Test-Path -LiteralPath $ImplSource -PathType Leaf)) {
        throw "Sorgente C# non trovato: $ImplSource"
    }
    if (-not (Test-Path -LiteralPath $ShimSource -PathType Leaf)) {
        throw "Sorgente IL non trovato: $ShimSource"
    }

    Write-Host "Compilazione AntigravityShellImpl.dll (x64)..."
    & $cscExe /nologo /target:library /platform:x64 /optimize+ "/out:$ImplDll" $ImplSource
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $ImplDll -PathType Leaf)) {
        throw "Compilazione AntigravityShellImpl.dll fallita (exit=$LASTEXITCODE)."
    }

    Write-Host "Assemblaggio AntigravityShellShim.dll (x64)..."
    & $ilasmExe /NOLOGO /QUIET /DLL /X64 "/OUTPUT=$ShimDll" $ShimSource
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $ShimDll -PathType Leaf)) {
        throw "Assemblaggio AntigravityShellShim.dll fallito (exit=$LASTEXITCODE)."
    }
} else {
    if (-not (Test-Path -LiteralPath $ImplDll -PathType Leaf)) {
        throw "-SkipBuild attivo ma AntigravityShellImpl.dll mancante: $ImplDll"
    }
    if (-not (Test-Path -LiteralPath $ShimDll -PathType Leaf)) {
        throw "-SkipBuild attivo ma AntigravityShellShim.dll mancante: $ShimDll"
    }
}

# Generazione asset PNG richiesti da AppxManifest.xml
if (-not (Test-Path -LiteralPath $AssetsDir -PathType Container)) {
    New-Item -ItemType Directory -Path $AssetsDir -Force | Out-Null
}

$antigravityExe = Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'
$requiredAssets = @(
    @{ Name = 'Logo.png'; Size = 50 },
    @{ Name = 'Square44x44Logo.png'; Size = 44 },
    @{ Name = 'Square150x150Logo.png'; Size = 150 }
)

foreach ($asset in $requiredAssets) {
    $assetPath = Join-Path $AssetsDir $asset.Name
    if (-not (Test-Path -LiteralPath $assetPath -PathType Leaf)) {
        New-ContextMenuPngAsset -OutPath $assetPath -Size $asset.Size -SourceExePath $antigravityExe
        Write-Host "Generato asset PNG: $assetPath ($($asset.Size)x$($asset.Size))"
    }
}

# Copia asset PNG anche nei manifest secondari (es. pkg_preview\assets)
foreach ($pkgDef in $Packages) {
    if ($pkgDef.AssetsDir -ne $AssetsDir) {
        if (-not (Test-Path -LiteralPath $pkgDef.AssetsDir -PathType Container)) {
            New-Item -ItemType Directory -Path $pkgDef.AssetsDir -Force | Out-Null
        }
        foreach ($asset in $requiredAssets) {
            Copy-Item -LiteralPath (Join-Path $AssetsDir $asset.Name) -Destination (Join-Path $pkgDef.AssetsDir $asset.Name) -Force
        }
    }
}

# Validazione XML e registrazione di entrambi gli Sparse Package
foreach ($pkgDef in $Packages) {
    $pName = $pkgDef.Name
    $mPath = $pkgDef.ManifestPath

    [xml]$manifestXml = Get-Content -LiteralPath $mPath -Raw -Encoding UTF8
    $identityNode = $manifestXml.Package.Identity
    if (-not $identityNode -or $identityNode.Name -ne $pName) {
        throw "Identity.Name nel manifest non valido: atteso '$pName'."
    }

    $allowExt = $manifestXml.SelectSingleNode('//*[local-name()="AllowExternalContent"]')
    if (-not $allowExt -or $allowExt.InnerText.Trim().ToLowerInvariant() -ne 'true') {
        throw "AllowExternalContent=true mancante nel manifest '$mPath'."
    }

    Write-Host "Registrazione Sparse Package: $pName..."
    Add-AppxPackage -Register $mPath -ExternalLocation $ScriptDir -ForceUpdateFromAnyVersion

    $registered = @(Get-AppxPackage -Name $pName -ErrorAction SilentlyContinue)
    if ($registered.Count -eq 0) {
        throw "Registrazione completata senza errori ma Get-AppxPackage non trova '$pName'."
    }

    Write-Host "Registrazione completata con successo:"
    $registered | Select-Object Name, PackageFullName, Version, InstallLocation, Status | Format-List
}
exit 0

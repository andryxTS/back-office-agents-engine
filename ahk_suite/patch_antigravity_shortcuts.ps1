<#
.SYNOPSIS
    Utility manuale e facoltativa (sconsigliata di default) per aggiungere o rimuovere il flag '--force-prefers-reduced-motion' nei collegamenti (.lnk) di Antigravity.
.DESCRIPTION
    NOTA UX IMPORTANTE:
    L'uso del flag '--force-prefers-reduced-motion' e' sconsigliato di default perche', oltre a disabilitare le animazioni di
    transizione della finestra (risparmiando appena ~500ms solo ad avvio con pannello chiuso), blocca completamente gli spinner
    e gli indicatori visivi di progresso degli agenti al lavoro nell'interfaccia di Antigravity, degradando l'esperienza utente.
    
    Questo script funge da utility manuale autonoma (NON eseguita automaticamente in install_startup.ps1):
      - Senza parametri (o con -WhatIf): aggiunge il flag ai collegamenti Antigravity standard;
      - Con lo switch -Remove: rimuove il flag in modo idempotente dai collegamenti, preservando eventuali altri argomenti
        e impostando Arguments a stringa vuota ("") se il flag era l'unico argomento presente.
    
    Radici scansionate dinamicamente su Windows 10/11:
      - Desktop utente ([Environment]::GetFolderPath('Desktop'))
      - Desktop pubblico (CommonDesktopDirectory / C:\Users\Public\Desktop)
      - Menu Start utente ($env:APPDATA\Microsoft\Windows\Start Menu\Programs)
      - Menu Start comune ($env:ProgramData\Microsoft\Windows\Start Menu\Programs)
      - Taskbar pinned ($env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar)
    
    Filtra esclusivamente i collegamenti con TargetPath facente capo a 'Antigravity.exe',
    escludendo tassativamente 'Antigravity IDE' e qualsiasi collegamento di disinstallazione ('Uninstall' / 'Disinstalla').
.PARAMETER Remove
    Se specificato, rimuove il flag '--force-prefers-reduced-motion' da tutti i collegamenti Antigravity in modo idempotente.
.PARAMETER Quiet
    Sopprime i messaggi informativi a video (Write-Host).
.PARAMETER PassThru
    Restituisce sulla pipeline gli oggetti con i dettagli di ciascun collegamento analizzato.
.PARAMETER AdditionalRoots
    Percorsi cartella aggiuntivi facoltativi da scansionare per file .lnk.
.PARAMETER Flag
    Argomento da gestire (predefinito: '--force-prefers-reduced-motion').
.EXAMPLE
    .\patch_antigravity_shortcuts.ps1 -Remove -WhatIf
    Mostra i collegamenti da cui verrebbe rimosso il flag senza modificare il disco.
.EXAMPLE
    .\patch_antigravity_shortcuts.ps1 -Remove
    Rimuove il flag dai collegamenti Antigravity e verifica il risultato su disco.
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$Remove,
    [switch]$Quiet,
    [switch]$PassThru,
    [string[]]$AdditionalRoots = @(),
    [string]$Flag = '--force-prefers-reduced-motion'
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$flagPattern = '(?i)(?:^|\s)' + [regex]::Escape($Flag) + '(?:\s|$)'
$excludePattern = '(?i)(Antigravity\s+IDE|Uninstall|Disinstalla)'

# 1. Risoluzione dinamica radici standard Windows 10/11
$targetRoots = New-Object System.Collections.Generic.List[string]

# Desktop utente
$userDesktop = [Environment]::GetFolderPath('Desktop')
if (-not [string]::IsNullOrWhiteSpace($userDesktop)) { $targetRoots.Add($userDesktop) }

# Desktop pubblico
$commonDesktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
if (-not [string]::IsNullOrWhiteSpace($commonDesktop)) { $targetRoots.Add($commonDesktop) }
if (-not [string]::IsNullOrWhiteSpace($env:PUBLIC)) {
    $pubDesktop = Join-Path $env:PUBLIC 'Desktop'
    if (Test-Path -LiteralPath $pubDesktop -PathType Container) { $targetRoots.Add($pubDesktop) }
}
if (Test-Path -LiteralPath 'C:\Users\Public\Desktop' -PathType Container) {
    $targetRoots.Add('C:\Users\Public\Desktop')
}

# Menu Start utente
$userPrograms = [Environment]::GetFolderPath('Programs')
if (-not [string]::IsNullOrWhiteSpace($userPrograms)) { $targetRoots.Add($userPrograms) }
if (-not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
    $appDataPrograms = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
    if (Test-Path -LiteralPath $appDataPrograms -PathType Container) { $targetRoots.Add($appDataPrograms) }
}

# Menu Start comune
$commonPrograms = [Environment]::GetFolderPath('CommonPrograms')
if (-not [string]::IsNullOrWhiteSpace($commonPrograms)) { $targetRoots.Add($commonPrograms) }
if (-not [string]::IsNullOrWhiteSpace($env:ProgramData)) {
    $programDataPrograms = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs'
    if (Test-Path -LiteralPath $programDataPrograms -PathType Container) { $targetRoots.Add($programDataPrograms) }
}

# Taskbar pinned
if (-not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
    $taskbarPinned = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'
    if (Test-Path -LiteralPath $taskbarPinned -PathType Container) { $targetRoots.Add($taskbarPinned) }
}

# Radici aggiuntive facoltative
if ($null -ne $AdditionalRoots) {
    foreach ($ar in $AdditionalRoots) {
        if (-not [string]::IsNullOrWhiteSpace($ar) -and (Test-Path -LiteralPath $ar -PathType Container)) {
            $targetRoots.Add($ar)
        }
    }
}

# Deduplicazione e normalizzazione radici esistenti
$validRoots = New-Object System.Collections.Generic.List[string]
foreach ($r in $targetRoots) {
    if (-not [string]::IsNullOrWhiteSpace($r) -and (Test-Path -LiteralPath $r -PathType Container)) {
        try {
            $norm = [System.IO.Path]::GetFullPath($r).TrimEnd('\', '/')
            if (-not $validRoots.Contains($norm)) {
                $validRoots.Add($norm)
            }
        } catch {
            if (-not $validRoots.Contains($r)) {
                $validRoots.Add($r)
            }
        }
    }
}

$modeLabel = if ($Remove) { "rimozione di '$Flag'" } else { "aggiunta di '$Flag'" }
if (-not $Quiet) {
    Write-Host "Scansione scorciatoie Antigravity per $modeLabel in corso su $($validRoots.Count) percorsi radice..." -ForegroundColor Cyan
}

$processedShortcuts = New-Object System.Collections.Generic.HashSet[string]([System.StringComparer]::OrdinalIgnoreCase)
$results = New-Object System.Collections.Generic.List[PSCustomObject]
$wshShell = $null

try {
    $wshShell = New-Object -ComObject WScript.Shell

    foreach ($rootPath in $validRoots) {
        Write-Verbose "Analisi radice: $rootPath"
        $lnkFiles = Get-ChildItem -LiteralPath $rootPath -Filter '*.lnk' -Recurse -File -Force -ErrorAction SilentlyContinue
        if ($null -eq $lnkFiles) { continue }

        foreach ($file in $lnkFiles) {
            $lnkFullPath = $file.FullName
            if ($processedShortcuts.Contains($lnkFullPath)) {
                continue
            }
            [void]$processedShortcuts.Add($lnkFullPath)

            $sc = $null
            try {
                $sc = $wshShell.CreateShortcut($lnkFullPath)
            } catch {
                Write-Verbose "Impossibile leggere scorciatoia '$lnkFullPath': $_"
                continue
            }

            try {
                $targetPath = [string]$sc.TargetPath
                if ([string]::IsNullOrWhiteSpace($targetPath)) {
                    continue
                }

                $targetExe = ''
                try {
                    $targetExe = [System.IO.Path]::GetFileName($targetPath)
                } catch {
                    continue
                }

                # Filtra SOLO i .lnk con TargetPath = Antigravity.exe
                if ($targetExe -ine 'Antigravity.exe') {
                    continue
                }

                # Escludi Antigravity IDE e Uninstall/Disinstalla
                $lnkName = $file.BaseName
                $desc = [string]$sc.Description
                if ($lnkName -match $excludePattern -or
                    $lnkFullPath -match $excludePattern -or
                    $desc -match $excludePattern -or
                    $targetPath -match $excludePattern) {
                    Write-Verbose "Escluso per corrispondenza Antigravity IDE o Uninstall: $lnkFullPath"
                    continue
                }

                $currentArgs = if (-not [string]::IsNullOrWhiteSpace($sc.Arguments)) { $sc.Arguments.Trim() } else { '' }
                $hasFlag = $currentArgs -match $flagPattern

                if ($Remove) {
                    # --- MODALITA' RIMOZIONE ---
                    if (-not $hasFlag) {
                        if (-not $Quiet) {
                            Write-Host "  [GIA' PULITO] $lnkFullPath" -ForegroundColor DarkCyan
                            Write-Host "    Arguments: '$currentArgs'" -ForegroundColor Gray
                        }
                        $results.Add([PSCustomObject]@{
                            Path         = $lnkFullPath
                            Status       = 'AlreadyClean'
                            OldArguments = $currentArgs
                            NewArguments = $currentArgs
                            Verified     = $true
                        })
                        continue
                    }

                    # Rimozione pulita del flag preservando altri argomenti
                    $cleaned = ($currentArgs -replace $flagPattern, ' ').Trim()
                    $newArgs = ($cleaned -replace '\s+', ' ').Trim()
                    if ([string]::IsNullOrWhiteSpace($newArgs)) { $newArgs = '' }

                    $actionMsg = "Rimuovi argomento '$Flag' dagli Arguments del collegamento"
                    if ($PSCmdlet.ShouldProcess($lnkFullPath, $actionMsg)) {
                        $sc.Arguments = $newArgs
                        $sc.Save()

                        # Rilettura e verifica da disco
                        $verified = $false
                        $verifiedArgs = ''
                        $verifyWsh = $null
                        $verifySc = $null
                        try {
                            $verifyWsh = New-Object -ComObject WScript.Shell
                            $verifySc = $verifyWsh.CreateShortcut($lnkFullPath)
                            $verifiedArgs = if (-not [string]::IsNullOrWhiteSpace($verifySc.Arguments)) { $verifySc.Arguments.Trim() } else { '' }
                            if (-not ($verifiedArgs -match $flagPattern)) {
                                $verified = $true
                            }
                        } catch {
                            Write-Warning "Errore durante la verifica post-salvataggio su '$lnkFullPath': $_"
                        } finally {
                            if ($null -ne $verifySc -and [System.Runtime.InteropServices.Marshal]::IsComObject($verifySc)) {
                                [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($verifySc)
                            }
                            if ($null -ne $verifyWsh -and [System.Runtime.InteropServices.Marshal]::IsComObject($verifyWsh)) {
                                [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($verifyWsh)
                            }
                        }

                        if ($verified) {
                            if (-not $Quiet) {
                                Write-Host "  [FLAG RIMOSSO & VERIFICATO] $lnkFullPath" -ForegroundColor Green
                                Write-Host "    Nuovi Arguments: '$verifiedArgs'" -ForegroundColor Gray
                            }
                            $results.Add([PSCustomObject]@{
                                Path         = $lnkFullPath
                                Status       = 'Removed'
                                OldArguments = $currentArgs
                                NewArguments = $verifiedArgs
                                Verified     = $true
                            })
                        } else {
                            Write-Warning "Verifica fallita su '$lnkFullPath' (flag ancora presente: '$verifiedArgs')"
                            $results.Add([PSCustomObject]@{
                                Path         = $lnkFullPath
                                Status       = 'VerifyFailed'
                                OldArguments = $currentArgs
                                NewArguments = $verifiedArgs
                                Verified     = $false
                            })
                        }
                    } else {
                        if (-not $Quiet) {
                            Write-Host "  [DA RIMUOVERE (WHATIF)] $lnkFullPath" -ForegroundColor Yellow
                            Write-Host "    Attuali: '$currentArgs'" -ForegroundColor Gray
                            Write-Host "    Previsti: '$newArgs'" -ForegroundColor Gray
                        }
                        $results.Add([PSCustomObject]@{
                            Path         = $lnkFullPath
                            Status       = 'WhatIf'
                            OldArguments = $currentArgs
                            NewArguments = $newArgs
                            Verified     = $false
                        })
                    }
                } else {
                    # --- MODALITA' AGGIUNTA (MANUALE / FACOLTATIVA) ---
                    if ($hasFlag) {
                        if (-not $Quiet) {
                            Write-Host "  [GIA' CONFIGURATO] $lnkFullPath" -ForegroundColor DarkCyan
                            Write-Host "    Arguments: '$currentArgs'" -ForegroundColor Gray
                        }
                        $results.Add([PSCustomObject]@{
                            Path         = $lnkFullPath
                            Status       = 'AlreadyConfigured'
                            OldArguments = $currentArgs
                            NewArguments = $currentArgs
                            Verified     = $true
                        })
                        continue
                    }

                    $newArgs = if ([string]::IsNullOrWhiteSpace($currentArgs)) {
                        $Flag
                    } else {
                        "$currentArgs $Flag"
                    }

                    $actionMsg = "Aggiungi argomento '$Flag' agli Arguments del collegamento"
                    if ($PSCmdlet.ShouldProcess($lnkFullPath, $actionMsg)) {
                        $sc.Arguments = $newArgs
                        $sc.Save()

                        # Rilettura e verifica da disco
                        $verified = $false
                        $verifiedArgs = ''
                        $verifyWsh = $null
                        $verifySc = $null
                        try {
                            $verifyWsh = New-Object -ComObject WScript.Shell
                            $verifySc = $verifyWsh.CreateShortcut($lnkFullPath)
                            $verifiedArgs = if (-not [string]::IsNullOrWhiteSpace($verifySc.Arguments)) { $verifySc.Arguments.Trim() } else { '' }
                            if ($verifiedArgs -match $flagPattern) {
                                $verified = $true
                            }
                        } catch {
                            Write-Warning "Errore durante la verifica post-salvataggio su '$lnkFullPath': $_"
                        } finally {
                            if ($null -ne $verifySc -and [System.Runtime.InteropServices.Marshal]::IsComObject($verifySc)) {
                                [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($verifySc)
                            }
                            if ($null -ne $verifyWsh -and [System.Runtime.InteropServices.Marshal]::IsComObject($verifyWsh)) {
                                [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($verifyWsh)
                            }
                        }

                        if ($verified) {
                            if (-not $Quiet) {
                                Write-Host "  [PATCHATO & VERIFICATO] $lnkFullPath" -ForegroundColor Green
                                Write-Host "    Nuovi Arguments: '$verifiedArgs'" -ForegroundColor Gray
                            }
                            $results.Add([PSCustomObject]@{
                                Path         = $lnkFullPath
                                Status       = 'Patched'
                                OldArguments = $currentArgs
                                NewArguments = $verifiedArgs
                                Verified     = $true
                            })
                        } else {
                            Write-Warning "Verifica fallita su '$lnkFullPath' (argomenti su disco: '$verifiedArgs')"
                            $results.Add([PSCustomObject]@{
                                Path         = $lnkFullPath
                                Status       = 'VerifyFailed'
                                OldArguments = $currentArgs
                                NewArguments = $verifiedArgs
                                Verified     = $false
                            })
                        }
                    } else {
                        if (-not $Quiet) {
                            Write-Host "  [DA PATCHARE (WHATIF)] $lnkFullPath" -ForegroundColor Yellow
                            Write-Host "    Attuali: '$currentArgs'" -ForegroundColor Gray
                            Write-Host "    Previsti: '$newArgs'" -ForegroundColor Gray
                        }
                        $results.Add([PSCustomObject]@{
                            Path         = $lnkFullPath
                            Status       = 'WhatIf'
                            OldArguments = $currentArgs
                            NewArguments = $newArgs
                            Verified     = $false
                        })
                    }
                }
            } finally {
                if ($null -ne $sc -and [System.Runtime.InteropServices.Marshal]::IsComObject($sc)) {
                    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($sc)
                }
            }
        }
    }
} finally {
    if ($null -ne $wshShell -and [System.Runtime.InteropServices.Marshal]::IsComObject($wshShell)) {
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($wshShell)
    }
}

$alreadyConfiguredCount = @($results | Where-Object { $_.Status -eq 'AlreadyConfigured' }).Count
$alreadyCleanCount      = @($results | Where-Object { $_.Status -eq 'AlreadyClean' }).Count
$patchedCount           = @($results | Where-Object { $_.Status -eq 'Patched' }).Count
$removedCount           = @($results | Where-Object { $_.Status -eq 'Removed' }).Count
$whatIfCount            = @($results | Where-Object { $_.Status -eq 'WhatIf' }).Count
$failedCount            = @($results | Where-Object { $_.Status -eq 'VerifyFailed' }).Count
$totalFound             = @($results).Count

if (-not $Quiet) {
    $actionHeader = if ($Remove) { "RIMOZIONE FLAG" } else { "AGGIUNTA FLAG (MANUALE/OPZIONALE)" }
    Write-Host "`nRiepilogo Gestione Scorciatoie Antigravity ($actionHeader):" -ForegroundColor Cyan
    Write-Host "  Scorciatoie Antigravity trovate: $totalFound"
    if ($Remove) {
        Write-Host "  Gia' prive del flag (pulite)  : $alreadyCleanCount"
        Write-Host "  Flag rimosso con successo      : $removedCount"
    } else {
        Write-Host "  Gia' configurate               : $alreadyConfiguredCount"
        Write-Host "  Aggiornate con successo        : $patchedCount"
    }
    if ($whatIfCount -gt 0) {
        Write-Host "  Pianificate in dry-run (WhatIf): $whatIfCount" -ForegroundColor Yellow
    }
    if ($failedCount -gt 0) {
        Write-Host "  Errori di verifica            : $failedCount" -ForegroundColor Red
    }
}

if ($PassThru) {
    return $results
}

<#
.SYNOPSIS
    Back-Office Agents Suite — Installer GUI & Diagnostica Windows (PowerShell 5.1+ HttpListener Async + Edge --app).
.DESCRIPTION
    Avvia un mini-server HTTP locale su 127.0.0.1 (senza privilegi di amministratore) con esecuzione
    asincrona dei job e streaming live dei log, e apre Microsoft Edge in modalita' app (--app)
    con interfaccia grafica guidata (Step 0 panoramica cliente + 7 step) per installare, verificare o riparare l'ambiente Back-Office Agents.
.PARAMETER Port
    Porta TCP locale su 127.0.0.1. Default 0 = selezione automatica nel range 18900..18950.
.PARAMETER DryRun
    Modalita' simulazione/diagnostica: non modifica il sistema ma restituisce i comandi pianificati.
.PARAMETER NoBrowser
    Non apre Edge/browser automaticamente (utile per test automatizzati e dry-run headless).
.PARAMETER BaseDir
    Cartella base di installazione Back-Office (default: %USERPROFILE%\BackOffice).
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [switch]$DryRun,
    [switch]$NoBrowser,
    [string]$BaseDir = ''
)

$ErrorActionPreference = 'Stop'

try {
    [Console]::InputEncoding  = [System.Text.Encoding]::UTF8
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
}

$InstallerDir = if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$EngineRoot   = Split-Path -Parent $InstallerDir
$UiHtmlPath   = Join-Path $InstallerDir 'ui\index.html'
$InstallerIcoPath = Join-Path $InstallerDir 'ui\icon_installer.ico'
$InstallerPngPath = Join-Path $InstallerDir 'ui\icon_installer.png'
$BootstrapIcoPath = Join-Path $InstallerDir 'ui\icon_bootstrap.ico'
$IdentityScriptPath = Join-Path $InstallerDir 'set_window_identity.ps1'
$LogFilePath  = Join-Path $env:TEMP 'BackOfficeInstaller.log'

if ([string]::IsNullOrWhiteSpace($BaseDir)) {
    $BaseDir = Join-Path $env:USERPROFILE 'BackOffice'
}

if (-not (Test-Path -LiteralPath $UiHtmlPath -PathType Leaf)) {
    throw "File UI mancante: $UiHtmlPath"
}

function Write-InstallerLog {
    param([string]$Message)
    try {
        $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
        [System.IO.File]::AppendAllText($LogFilePath, "[$ts] $Message`r`n", (New-Object System.Text.UTF8Encoding($false)))
    } catch {
    }
}

function Add-JobLog {
    param([object]$LogList, [string]$Message)
    if ($null -ne $LogList) {
        [void]$LogList.Add($Message)
    }
    Write-InstallerLog $Message
}

function Set-JobProgress {
    param([hashtable]$JobRef, [string]$TaskLabel = '', [switch]$BumpState)
    if ($null -eq $JobRef) { return }
    if (-not [string]::IsNullOrWhiteSpace($TaskLabel)) {
        $JobRef['current_task'] = $TaskLabel
    }
    if ($BumpState) {
        $JobRef['state_version'] = ([int]$JobRef['state_version']) + 1
    }
}

function Refresh-ProcessPath {
    try {
        $machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
        $userPath    = [Environment]::GetEnvironmentVariable('Path', 'User')
        $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
        $merged = New-Object System.Collections.Generic.List[string]
        foreach ($chunk in @($env:Path, $machinePath, $userPath)) {
            if ([string]::IsNullOrWhiteSpace($chunk)) { continue }
            foreach ($seg in ($chunk -split ';')) {
                $clean = $seg.Trim()
                if (-not [string]::IsNullOrWhiteSpace($clean) -and $seen.Add($clean)) {
                    $merged.Add($clean)
                }
            }
        }
        if ($merged.Count -gt 0) {
            $env:Path = ($merged -join ';')
        }
    } catch {
    }
}

function Resolve-ExePath {
    param(
        [string[]]$Names,
        [string[]]$Candidates
    )
    foreach ($cand in $Candidates) {
        if (-not [string]::IsNullOrWhiteSpace($cand) -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
            return $cand
        }
    }
    foreach ($n in $Names) {
        $cmd = Get-Command -Name $n -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $cmd -and $null -ne $cmd.PSObject.Properties['Source']) {
            $src = [string]$cmd.Source
            if (-not [string]::IsNullOrWhiteSpace($src) -and (Test-Path -LiteralPath $src -PathType Leaf)) {
                return $src
            }
        }
    }
    return $null
}

function Test-RealPythonExe {
    param([string]$Candidate)
    if ([string]::IsNullOrWhiteSpace($Candidate)) { return $false }
    if ($Candidate -like '*\Microsoft\WindowsApps\*') { return $false }
    if (-not (Test-Path -LiteralPath $Candidate -PathType Leaf)) { return $false }
    try {
        $r = Invoke-ProcessCapture -FilePath $Candidate -Arguments @('--version') -TimeoutSec 6
        $txt = if (-not [string]::IsNullOrWhiteSpace($r.stdout)) { $r.stdout } else { $r.stderr }
        return ($r.ok -and $txt -match 'Python\s+3\.')
    } catch {
        return $false
    }
}

function Resolve-PythonExe {
    $cands = New-Object System.Collections.Generic.List[string]
    foreach ($ver in @('Python312', 'Python313', 'Python311', 'Python310')) {
        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            $cands.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\$ver\python.exe"))
        }
        if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
            $cands.Add((Join-Path $env:ProgramFiles "$ver\python.exe"))
        }
    }
    foreach ($c in $cands) {
        if (Test-RealPythonExe -Candidate $c) { return $c }
    }
    $pyLauncher = Resolve-ExePath -Names @('py.exe') -Candidates @(
        (Join-Path $env:WINDIR 'py.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Launcher\py.exe')
    )
    if ($pyLauncher) {
        try {
            $r = Invoke-ProcessCapture -FilePath $pyLauncher -Arguments @('-3', '-c', 'import sys; print(sys.executable)') -TimeoutSec 6
            if ($r.ok -and -not [string]::IsNullOrWhiteSpace($r.stdout)) {
                $resolved = ($r.stdout -split "`n")[0].Trim()
                if (Test-RealPythonExe -Candidate $resolved) { return $resolved }
            }
        } catch {
        }
    }
    foreach ($n in @('python.exe', 'python')) {
        $cmds = @(Get-Command -Name $n -All -ErrorAction SilentlyContinue)
        foreach ($cmd in $cmds) {
            if ($null -ne $cmd -and $null -ne $cmd.PSObject.Properties['Source']) {
                $src = [string]$cmd.Source
                if (Test-RealPythonExe -Candidate $src) { return $src }
            }
        }
    }
    return $null
}

function Resolve-PythonwExe {
    param([string]$PythonExeHint = '')
    if (-not [string]::IsNullOrWhiteSpace($PythonExeHint)) {
        try {
            $hintDir = Split-Path -Parent $PythonExeHint
            $sib = Join-Path $hintDir 'pythonw.exe'
            if ((Test-Path -LiteralPath $sib -PathType Leaf) -and ($sib -notmatch 'WindowsApps')) {
                return $sib
            }
        } catch {
        }
    }
    $cands = New-Object System.Collections.Generic.List[string]
    foreach ($ver in @('Python312', 'Python313', 'Python311', 'Python310')) {
        if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
            $cands.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\$ver\pythonw.exe"))
        }
        if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
            $cands.Add((Join-Path $env:ProgramFiles "$ver\pythonw.exe"))
        }
    }
    foreach ($c in $cands) {
        if ((Test-Path -LiteralPath $c -PathType Leaf) -and ($c -notmatch 'WindowsApps')) {
            return $c
        }
    }
    $cmds = @(Get-Command -Name 'pythonw.exe' -All -ErrorAction SilentlyContinue)
    foreach ($cmd in $cmds) {
        if ($null -ne $cmd -and $null -ne $cmd.PSObject.Properties['Source']) {
            $src = [string]$cmd.Source
            if ((Test-Path -LiteralPath $src -PathType Leaf) -and ($src -notmatch 'WindowsApps')) {
                return $src
            }
        }
    }
    return $null
}

function Repair-PythonEnvironment {
    param(
        [string]$PythonExe,
        [object]$LogList = $null
    )
    if ([string]::IsNullOrWhiteSpace($PythonExe) -or $PythonExe -like '*\Microsoft\WindowsApps\*') {
        return
    }
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
        return
    }
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        foreach ($stubName in @('python.exe', 'python3.exe')) {
            $stubPath = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\$stubName"
            if (Test-Path -LiteralPath $stubPath) {
                try {
                    $item = Get-Item -LiteralPath $stubPath -Force -ErrorAction Stop
                    if ($item.Length -eq 0) {
                        cmd /c "del /f /q `"$stubPath`"" 2>$null | Out-Null
                        if (Test-Path -LiteralPath $stubPath) {
                            Remove-Item -LiteralPath $stubPath -Force -ErrorAction SilentlyContinue
                        }
                        if (-not (Test-Path -LiteralPath $stubPath)) {
                            if ($null -ne $LogList) {
                                Add-JobLog -LogList $LogList -Message "OK: Rimosso alias Microsoft Store Python: $stubName"
                            }
                        }
                    }
                } catch {
                }
            }
        }
    }
    try {
        [Environment]::SetEnvironmentVariable('BACKOFFICE_PYTHON', $PythonExe, 'User')
        $env:BACKOFFICE_PYTHON = $PythonExe
        if ($null -ne $LogList) {
            Add-JobLog -LogList $LogList -Message "OK: BACKOFFICE_PYTHON impostato -> $PythonExe"
        }
    } catch {
        if ($null -ne $LogList) {
            Add-JobLog -LogList $LogList -Message "AVVISO: impossibile impostare BACKOFFICE_PYTHON: $($_.Exception.Message)"
        }
    }
}

function Resolve-NodeAndNpm {
    $nodeCands = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) {
        $nodeCands.Add((Join-Path $env:ProgramFiles 'nodejs\node.exe'))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $nodeCands.Add((Join-Path $env:LOCALAPPDATA 'Programs\nodejs\node.exe'))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:NVM_SYMLINK)) {
        $nodeCands.Add((Join-Path $env:NVM_SYMLINK 'node.exe'))
    }
    $nodeExe = Resolve-ExePath -Names @('node.exe', 'node') -Candidates $nodeCands.ToArray()
    if (-not $nodeExe -and -not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
        $fnmRoot = Join-Path $env:APPDATA 'fnm\node-versions'
        if (Test-Path -LiteralPath $fnmRoot -PathType Container) {
            $dirs = Get-ChildItem -LiteralPath $fnmRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending
            foreach ($d in $dirs) {
                $cand = Join-Path $d.FullName 'installation\node.exe'
                if (Test-Path -LiteralPath $cand -PathType Leaf) {
                    $nodeExe = $cand
                    break
                }
            }
        }
    }
    $npmExe = $null
    if ($nodeExe) {
        $sibNpm = Join-Path (Split-Path -Parent $nodeExe) 'npm.cmd'
        if (Test-Path -LiteralPath $sibNpm -PathType Leaf) {
            $npmExe = $sibNpm
        }
    }
    if (-not $npmExe) {
        $npmExe = Resolve-ExePath -Names @('npm.cmd', 'npm') -Candidates @(
            (Join-Path $env:ProgramFiles 'nodejs\npm.cmd'),
            (Join-Path $env:LOCALAPPDATA 'Programs\nodejs\npm.cmd')
        )
    }
    return @{ node = $nodeExe; npm = $npmExe }
}

function Add-DirToProcessPath {
    param([string]$ExePath)
    if ([string]::IsNullOrWhiteSpace($ExePath)) { return }
    try {
        $dir = Split-Path -Parent $ExePath
        if (-not [string]::IsNullOrWhiteSpace($dir) -and (Test-Path -LiteralPath $dir -PathType Container)) {
            $parts = @($env:Path -split ';')
            if ($parts -notcontains $dir) {
                $env:Path = "$dir;$env:Path"
            }
        }
    } catch {
    }
}

function Resolve-EffectiveEngineRoot {
    param([string]$CurrentBaseDir, [string]$FallbackEngineRoot = '')
    $refRoot = if (-not [string]::IsNullOrWhiteSpace($FallbackEngineRoot)) { $FallbackEngineRoot } else { $EngineRoot }
    if (-not [string]::IsNullOrWhiteSpace($refRoot) -and (Test-Path -LiteralPath (Join-Path $refRoot 'tools\setup_backoffice_env.py') -PathType Leaf)) {
        return $refRoot
    }
    return (Join-Path $CurrentBaseDir 'back-office-agents-suite')
}

function Get-AntigravityAppSettings {
    $res = @{ run_in_background = $false; keep_computer_awake = $false }
    if ([string]::IsNullOrWhiteSpace($env:APPDATA)) { return $res }
    $storagePath = Join-Path $env:APPDATA 'Antigravity\app_storage.json'
    if (-not (Test-Path -LiteralPath $storagePath -PathType Leaf)) { return $res }
    try {
        $obj = (Get-Content -LiteralPath $storagePath -Raw -Encoding UTF8) | ConvertFrom-Json
        if ($null -eq $obj) { return $res }
        foreach ($pair in @(
            @{ JsonKey = 'runInBackground'; OutKey = 'run_in_background' },
            @{ JsonKey = 'keepComputerAwake'; OutKey = 'keep_computer_awake' }
        )) {
            $prop = $obj.PSObject.Properties[$pair.JsonKey]
            if ($null -ne $prop -and $null -ne $prop.Value) {
                if ($prop.Value -is [bool]) {
                    $res[$pair.OutKey] = [bool]$prop.Value
                } else {
                    $res[$pair.OutKey] = (([string]$prop.Value).Trim().ToLowerInvariant() -eq 'true')
                }
            }
        }
    } catch {
    }
    return $res
}

function Test-AntigravityRunInBackground {
    return (Get-AntigravityAppSettings).run_in_background
}

function Test-AntigravityTaskbarPinned {
    if ([string]::IsNullOrWhiteSpace($env:APPDATA)) { return $false }
    $taskbarDir = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'
    if (-not (Test-Path -LiteralPath $taskbarDir -PathType Container)) { return $false }
    try {
        $hit = Get-ChildItem -LiteralPath $taskbarDir -Filter '*.lnk' -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '(?i)^antigravity' } |
            Select-Object -First 1
        return ($null -ne $hit)
    } catch {
        return $false
    }
}

function Test-ChromeDevToolsMcpConfigured {
    if ([string]::IsNullOrWhiteSpace($env:USERPROFILE)) { return $false }
    $mcpPath = Join-Path $env:USERPROFILE '.gemini\config\mcp_config.json'
    if (-not (Test-Path -LiteralPath $mcpPath -PathType Leaf)) { return $false }
    try {
        $obj = (Get-Content -LiteralPath $mcpPath -Raw -Encoding UTF8) | ConvertFrom-Json
        if ($null -eq $obj -or $null -eq $obj.mcpServers) { return $false }
        $prop = $obj.mcpServers.PSObject.Properties['chrome-devtools-mcp']
        if ($null -eq $prop -or $null -eq $prop.Value) { return $false }
        $argsVal = $prop.Value.args
        if ($null -eq $argsVal) { return $true }
        $joined = ($argsVal -join ' ')
        return ($joined -match '127\.0\.0\.1:9223' -or $joined -match 'chrome-devtools-mcp')
    } catch {
        return $false
    }
}

function Test-SuitePluginsEnabled {
    if ([string]::IsNullOrWhiteSpace($env:USERPROFILE)) { return $false }
    $cfgPath = Join-Path $env:USERPROFILE '.gemini\config\config.json'
    if (-not (Test-Path -LiteralPath $cfgPath -PathType Leaf)) { return $false }
    try {
        $obj = (Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8) | ConvertFrom-Json
        if ($null -eq $obj -or $null -eq $obj.plugins) { return $false }
        $bo = $obj.plugins.PSObject.Properties['backoffice-suite']
        return ($null -ne $bo -and $null -ne $bo.Value -and $null -ne $bo.Value.PSObject.Properties['enabled'] -and [bool]$bo.Value.enabled)
    } catch {
        return $false
    }
}

function Find-LocalPackageInstaller {
    param([string]$Key)
    if ([string]::IsNullOrWhiteSpace($Key) -or [string]::IsNullOrWhiteSpace($InstallerDir)) { return $null }
    $pkgRoot = Join-Path $InstallerDir 'packages'
    if (-not (Test-Path -LiteralPath $pkgRoot -PathType Container)) { return $null }

    $subDir = Join-Path $pkgRoot $Key
    if (Test-Path -LiteralPath $subDir -PathType Container) {
        $hit = Get-ChildItem -LiteralPath $subDir -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Extension -in @('.exe', '.msi') } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($null -ne $hit) { return $hit.FullName }
    }

    $patterns = @{
        'git'         = '*git*'
        'python'      = '*python*'
        'node'        = '*node*'
        'ahk'         = '*autohotkey*'
        'chrome'      = '*chrome*'
        'gdrive'      = '*googledrive*'
        'antigravity' = '*antigravity*'
    }
    $pat = $patterns[$Key]
    if (-not [string]::IsNullOrWhiteSpace($pat)) {
        $hit2 = Get-ChildItem -LiteralPath $pkgRoot -File -Filter $pat -ErrorAction SilentlyContinue |
            Where-Object { $_.Extension -in @('.exe', '.msi') } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($null -ne $hit2) { return $hit2.FullName }
    }
    return $null
}

function Invoke-ElevatedInstaller {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @(),
        [int]$TimeoutSec = 600,
        [object]$LiveLogs = $null,
        [switch]$Hidden
    )
    $escapedArgs = @()
    foreach ($a in $Arguments) {
        if ($null -eq $a -or $a.Length -eq 0) {
            $escapedArgs += '""'
        } elseif ($a -match '[\s"]') {
            $escapedArgs += ('"' + ($a -replace '"', '\"') + '"')
        } else {
            $escapedArgs += $a
        }
    }
    $argString = ($escapedArgs -join ' ')
    try {
        $spArgs = @{
            FilePath    = $FilePath
            Verb        = 'RunAs'
            Wait        = $true
            PassThru    = $true
            ErrorAction = 'Stop'
        }
        if ($Hidden) {
            $spArgs['WindowStyle'] = 'Hidden'
        }
        if (-not [string]::IsNullOrWhiteSpace($argString)) {
            $spArgs['ArgumentList'] = $argString
        }
        $proc = Start-Process @spArgs
        $code = if ($null -ne $proc) { [int]$proc.ExitCode } else { 0 }
        $isOk = ($code -eq 0 -or $code -eq 3010)
        if ($code -eq 3010 -and $null -ne $LiveLogs) {
            Add-JobLog -LogList $LiveLogs -Message 'INFO: installazione completata (exit 3010 - riavvio consigliato al termine).'
        }
        return @{
            ok        = $isOk
            exit_code = $code
            stdout    = ''
            stderr    = ''
        }
    } catch {
        $msg = $_.Exception.Message
        $isCanceled = ($msg -match '(?i)cancel|annullat|1223')
        $code = if ($isCanceled) { 1223 } else { 1 }
        if ($null -ne $LiveLogs) {
            Add-JobLog -LogList $LiveLogs -Message "AVVISO: avvio elevato UAC non riuscito ($msg)."
        }
        return @{
            ok        = $false
            exit_code = $code
            stdout    = ''
            stderr    = if ($isCanceled) { "UAC annullato dall'utente" } else { $msg }
        }
    }
}

function Install-LocalPackage {
    param(
        [string]$Key,
        [string]$PackagePath,
        [object]$LiveLogs = $null
    )
    $ext = [System.IO.Path]::GetExtension($PackagePath).ToLowerInvariant()
    $fileName = [System.IO.Path]::GetFileName($PackagePath)
    $isMachinePkg = ($ext -eq '.msi') -or ($fileName -match '(?i)_Machine_|Google\s*Drive|Node\.js') -or ($Key -in @('node', 'gdrive'))

    if ($ext -eq '.msi') {
        $msiExe = Join-Path $env:WINDIR 'System32\msiexec.exe'
        $msiArgs = @('/i', $PackagePath, '/qn', '/norestart')
        Add-JobLog -LogList $LiveLogs -Message "> [OFFLINE/UAC] msiexec /i `"$PackagePath`" /qn /norestart"
        return (Invoke-ElevatedInstaller -FilePath $msiExe -Arguments $msiArgs -TimeoutSec 600 -LiveLogs $LiveLogs)
    }

    $silentArgs = switch ($Key) {
        'git'         { @('/VERYSILENT', '/NORESTART', '/NOCANCEL', '/SP-', '/CLOSEAPPLICATIONS', '/RESTARTAPPLICATIONS') }
        'python'      { @('/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_test=0') }
        'ahk'         { @('/silent') }
        'chrome'      { @('/silent', '/install') }
        'gdrive'      { @('--silent', '--desktop_shortcut') }
        'antigravity' { @('/VERYSILENT', '/NORESTART') }
        default       { @('/SILENT', '/NORESTART') }
    }

    if ($isMachinePkg) {
        Add-JobLog -LogList $LiveLogs -Message "> [OFFLINE/UAC] `"$PackagePath`" $($silentArgs -join ' ')"
        return (Invoke-ElevatedInstaller -FilePath $PackagePath -Arguments $silentArgs -TimeoutSec 600 -LiveLogs $LiveLogs)
    }

    Add-JobLog -LogList $LiveLogs -Message "> [OFFLINE] `"$PackagePath`" $($silentArgs -join ' ')"
    try {
        $r = Invoke-ProcessCapture -FilePath $PackagePath -Arguments $silentArgs -TimeoutSec 600 -LiveLogs $LiveLogs
        if (-not $r.ok -and $r.exit_code -eq 1603) {
            Add-JobLog -LogList $LiveLogs -Message "AVVISO: richiesta elevazione UAC per $Key (exit 1603), rilancio con RunAs..."
            return (Invoke-ElevatedInstaller -FilePath $PackagePath -Arguments $silentArgs -TimeoutSec 600 -LiveLogs $LiveLogs)
        }
        if (-not $r.ok -and $r.exit_code -eq 3010) {
            return @{ ok = $true; exit_code = 3010; stdout = $r.stdout; stderr = $r.stderr }
        }
        return $r
    } catch {
        $errMsg = $_.Exception.Message
        $needsElev = ($errMsg -match '(?i)elevat|privilegi elevati|740')
        if (-not $needsElev -and $null -ne $_.Exception.InnerException) {
            $needsElev = ($_.Exception.InnerException.Message -match '(?i)elevat|privilegi elevati|740')
        }
        if ($needsElev) {
            Add-JobLog -LogList $LiveLogs -Message "AVVISO: richiesta elevazione UAC per $Key, rilancio con RunAs..."
            return (Invoke-ElevatedInstaller -FilePath $PackagePath -Arguments $silentArgs -TimeoutSec 600 -LiveLogs $LiveLogs)
        }
        return @{
            ok        = $false
            exit_code = 1
            stdout    = ''
            stderr    = $errMsg
        }
    }
}

function Get-WindowsBuildNumber {
    try {
        $raw = Get-ItemPropertyValue -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -Name 'CurrentBuildNumber' -ErrorAction SilentlyContinue
        if ($null -ne $raw) {
            $parsed = 0
            if ([int]::TryParse([string]$raw, [ref]$parsed) -and $parsed -gt 0) {
                return $parsed
            }
        }
    } catch {
    }
    try {
        return [int][System.Environment]::OSVersion.Version.Build
    } catch {
        return 0
    }
}

function Test-IsWindows11 {
    return ((Get-WindowsBuildNumber) -ge 22000)
}

function Test-DeveloperModeEnabled {
    try {
        $devVal = Get-ItemPropertyValue -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -Name 'AllowDevelopmentWithoutDevLicense' -ErrorAction SilentlyContinue
        if ($null -ne $devVal -and [int]$devVal -eq 1) {
            return $true
        }
    } catch {
    }
    return $false
}

function Get-WindowsUacStatus {
    $enableLua = 1
    $consent = 5
    $secureDesktop = 1
    try {
        $props = Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' -Name 'EnableLUA', 'ConsentPromptBehaviorAdmin', 'PromptOnSecureDesktop' -ErrorAction SilentlyContinue
        if ($null -ne $props) {
            if ($null -ne $props.PSObject.Properties['EnableLUA'] -and $null -ne $props.EnableLUA) {
                $enableLua = [int]$props.EnableLUA
            }
            if ($null -ne $props.PSObject.Properties['ConsentPromptBehaviorAdmin'] -and $null -ne $props.ConsentPromptBehaviorAdmin) {
                $consent = [int]$props.ConsentPromptBehaviorAdmin
            }
            if ($null -ne $props.PSObject.Properties['PromptOnSecureDesktop'] -and $null -ne $props.PromptOnSecureDesktop) {
                $secureDesktop = [int]$props.PromptOnSecureDesktop
            }
        }
    } catch {
    }

    $level = 'custom'
    $label = 'Personalizzato'
    if ($enableLua -eq 0 -or $consent -eq 0) {
        $level = 'off'
        $label = 'Disattivato (Non notificare mai)'
    } elseif ($consent -eq 5 -and $secureDesktop -eq 0) {
        $level = 'relaxed'
        $label = 'Meno restrittivo (Non oscura il desktop)'
    } elseif ($consent -eq 5 -and $secureDesktop -eq 1) {
        $level = 'default'
        $label = 'Predefinito Windows (Consigliato)'
    } elseif ($consent -eq 2) {
        $level = 'always'
        $label = 'Massimo (Notifica sempre)'
    }

    return [ordered]@{
        level             = $level
        label             = $label
        enable_lua        = $enableLua
        consent_behavior  = $consent
        secure_desktop    = $secureDesktop
        is_relaxed_or_off = ($level -in @('off', 'relaxed'))
        is_standard       = ($level -in @('default', 'always'))
    }
}

function Get-SmartAppControlStatus {
    $code = -1
    try {
        $props = Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -Name 'VerifiedAndReputablePolicyState' -ErrorAction SilentlyContinue
        if ($null -ne $props -and $null -ne $props.PSObject.Properties['VerifiedAndReputablePolicyState'] -and $null -ne $props.VerifiedAndReputablePolicyState) {
            $code = [int]$props.VerifiedAndReputablePolicyState
        }
    } catch {
        $code = -1
    }

    $state = 'unknown'
    $label = 'Non rilevato'
    $isBlocking = $false
    $isEval = $false
    switch ($code) {
        1 {
            $state = 'on'
            $label = 'Attivato (Blocca DLL/EXE locali e limita PowerShell)'
            $isBlocking = $true
            $isEval = $false
        }
        2 {
            $state = 'eval'
            $label = 'In valutazione (Windows 11)'
            $isBlocking = $false
            $isEval = $true
        }
        0 {
            $state = 'off'
            $label = 'Disattivato'
            $isBlocking = $false
            $isEval = $false
        }
        default {
            $state = 'unknown'
            $label = 'Non rilevato'
            $isBlocking = $false
            $isEval = $false
            $code = -1
        }
    }

    return [ordered]@{
        state       = $state
        code        = $code
        label       = $label
        is_blocking = $isBlocking
        is_eval     = $isEval
    }
}

function Enable-WindowsDeveloperMode {
    param(
        [object]$LiveLogs = $null
    )
    if (Test-DeveloperModeEnabled) {
        return @{
            ok              = $true
            already_enabled = $true
            exit_code       = 0
            stderr          = ''
        }
    }
    $psExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $psCmd = "New-Item -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -Force | Out-Null; New-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -Name 'AllowDevelopmentWithoutDevLicense' -Value 1 -PropertyType DWord -Force | Out-Null; New-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -Name 'AllowAllTrustedApps' -Value 1 -PropertyType DWord -Force | Out-Null"
    $r = Invoke-ElevatedInstaller -FilePath $psExe -Arguments @('-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass', '-Command', $psCmd) -TimeoutSec 60 -LiveLogs $LiveLogs -Hidden
    $nowOn = Test-DeveloperModeEnabled
    return @{
        ok              = $nowOn
        already_enabled = $false
        exit_code       = $r.exit_code
        stderr          = $r.stderr
    }
}

function Test-Win11ContextMenuInstalled {
    try {
        $regRoot = 'HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages'
        if (Test-Path -LiteralPath $regRoot) {
            $items = @(Get-ChildItem -LiteralPath $regRoot -ErrorAction SilentlyContinue)
            $hasChat = ($items | Where-Object { $_.PSChildName -like 'Antigravity.BackOfficeContextMenu*' } | Select-Object -First 1) -ne $null
            $hasPreview = ($items | Where-Object { $_.PSChildName -like 'Antigravity.BackOfficePreviewMenu*' } | Select-Object -First 1) -ne $null
            return ($hasChat -and $hasPreview)
        }
    } catch {
    }
    return $false
}

function Test-Win10ContextMenuInstalled {
    try {
        $kDocx = 'HKCU:\Software\Classes\SystemFileAssociations\.docx\shell\ApriloInAntigravity\command'
        $kXlsx = 'HKCU:\Software\Classes\SystemFileAssociations\.xlsx\shell\ApriloInAntigravity\command'
        $kChat = 'HKCU:\Software\Classes\*\shell\AllegaInChatAntigravity\command'
        return ((Test-Path -LiteralPath $kDocx) -and (Test-Path -LiteralPath $kXlsx) -and (Test-Path -LiteralPath $kChat))
    } catch {
    }
    return $false
}

function Install-ContextMenuIntegration {
    param(
        [string]$EffEngine,
        [bool]$IsDryRun = $false,
        [string]$Mode = 'sync_current',
        [bool]$AllowEnableDevMode = $false,
        [object]$LiveLogs = $null
    )
    $effMode = if ([string]::IsNullOrWhiteSpace($Mode)) { 'sync_current' } else { $Mode.Trim().ToLowerInvariant() }
    if ($effMode -eq 'sync_current' -and $AllowEnableDevMode) {
        $effMode = 'win11_enable_devmode'
    }
    if ($effMode -notin @('sync_current', 'win11_enable_devmode', 'fallback_only')) {
        $effMode = 'sync_current'
    }

    $isWin11 = Test-IsWindows11
    $devModeOn = Test-DeveloperModeEnabled
    $sacStatus = Get-SmartAppControlStatus
    $sacBlocking = [bool]$sacStatus.is_blocking
    $w11Dir = Join-Path $EffEngine 'docx_preview_sidecar\win11_context_menu'
    $w11Script = Join-Path $w11Dir 'install_win11_context_menu.ps1'
    $w10Script = Join-Path $EffEngine 'docx_preview_sidecar\win10_context_menu\install_win10_context_menu.ps1'
    $sndScript = Join-Path $EffEngine 'docx_preview_sidecar\install_sendto.ps1'

    if ($IsDryRun) {
        if (-not $isWin11) {
            Add-JobLog -LogList $LiveLogs -Message "[DRY-RUN] Windows 10 rilevato (mode=$effMode): esecuzione install_win10_context_menu.ps1 (senza privilegi Admin ne Modalita Sviluppatore)."
            return @{ ok = $true; mode = 'dry_run'; requested_mode = $effMode }
        }
        if ($sacBlocking -and $effMode -ne 'fallback_only') {
            Add-JobLog -LogList $LiveLogs -Message "[DRY-RUN] ATTENZIONE: Smart App Control attivo (VerifiedAndReputablePolicyState=1) — il menu Win11 di 1° livello verrebbe bloccato (0x800711C7). Verrebbe applicato il fallback classico finche' Smart App Control non viene disattivato."
            return @{ ok = $true; mode = 'dry_run'; requested_mode = $effMode; sac_blocked = $true }
        }
        if ($effMode -eq 'fallback_only') {
            Add-JobLog -LogList $LiveLogs -Message '[DRY-RUN] Modalita fallback_only: nessuna modifica a Modalita Sviluppatore / nessuna richiesta UAC; rimozione eventuali pacchetti Win11 residui + install_win10_context_menu.ps1 + install_sendto.ps1.'
        } elseif ($effMode -eq 'win11_enable_devmode') {
            if (-not $devModeOn) {
                Add-JobLog -LogList $LiveLogs -Message '[DRY-RUN] Modalita win11_enable_devmode: richiesta UAC per attivare Modalita Sviluppatore Windows 11 + install_win11_context_menu.ps1 (fallback: install_win10_context_menu.ps1 + install_sendto.ps1).'
            } else {
                Add-JobLog -LogList $LiveLogs -Message '[DRY-RUN] Modalita win11_enable_devmode (Dev Mode gia attiva): esecuzione install_win11_context_menu.ps1 e rimozione eventuali duplicati classici.'
            }
        } else {
            if ($devModeOn) {
                Add-JobLog -LogList $LiveLogs -Message '[DRY-RUN] Modalita sync_current (Dev Mode attiva): esecuzione install_win11_context_menu.ps1 e rimozione eventuali duplicati classici.'
            } else {
                Add-JobLog -LogList $LiveLogs -Message '[DRY-RUN] Modalita sync_current (Dev Mode spenta): nessuna richiesta UAC; rimozione eventuali pacchetti Win11 residui + install_win10_context_menu.ps1 + install_sendto.ps1.'
            }
        }
        return @{ ok = $true; mode = 'dry_run'; requested_mode = $effMode }
    }

    if ($isWin11) {
        $devModeFailed = $false
        $installFallback = {
            if ((Test-Win11ContextMenuInstalled) -and (Test-Path -LiteralPath $w11Script -PathType Leaf)) {
                Add-JobLog -LogList $LiveLogs -Message '> Rimozione pacchetti Win11 non coerenti con Dev Mode spenta / fallback...'
                $rUnW11 = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $w11Script, '-Uninstall') -TimeoutSec 45 -LiveLogs $LiveLogs
                if (-not $rUnW11.ok) {
                    Add-JobLog -LogList $LiveLogs -Message "AVVISO rimozione pacchetti Win11: exit $($rUnW11.exit_code)"
                }
            }
            $win10OkLocal = $false
            if (Test-Path -LiteralPath $w10Script -PathType Leaf) {
                Add-JobLog -LogList $LiveLogs -Message "> Fallback Menu Classico (Mostra altre opzioni): powershell -File `"$w10Script`""
                $rW10Local = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $w10Script) -TimeoutSec 30 -LiveLogs $LiveLogs
                $win10OkLocal = ($rW10Local.ok -and (Test-Win10ContextMenuInstalled))
                if (-not $win10OkLocal) { Add-JobLog -LogList $LiveLogs -Message "AVVISO Menu Classico: exit $($rW10Local.exit_code)" }
            }
            $sndOkLocal = $false
            if (Test-Path -LiteralPath $sndScript -PathType Leaf) {
                Add-JobLog -LogList $LiveLogs -Message "> Fallback SendTo: powershell -File `"$sndScript`""
                $rSndLocal = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $sndScript) -TimeoutSec 30 -LiveLogs $LiveLogs
                $sndOkLocal = [bool]$rSndLocal.ok
                if (-not $sndOkLocal) { Add-JobLog -LogList $LiveLogs -Message "AVVISO SendTo: exit $($rSndLocal.exit_code)" }
            }
            return ($win10OkLocal -or $sndOkLocal)
        }

        if ($effMode -eq 'fallback_only') {
            Add-JobLog -LogList $LiveLogs -Message '[INFO] Scelta senza Modalita Sviluppatore: nessuna modifica a Windows / nessuna richiesta UAC. Configurazione fallback classico ("Mostra altre opzioni" + "Invia a")...'
            $fbOk = & $installFallback
            return @{ ok = [bool]$fbOk; mode = 'fallback'; requested_mode = $effMode }
        }

        if ($sacBlocking) {
            Add-JobLog -LogList $LiveLogs -Message "[AVVISO] Smart App Control (Controllo intelligente delle app) e' ATTIVO (VerifiedAndReputablePolicyState=1): Windows blocca la DLL del menu contestuale Win11 di 1° livello (0x800711C7) e attiva la modalita' limitata di PowerShell."
            if ($effMode -eq 'win11_enable_devmode') {
                Add-JobLog -LogList $LiveLogs -Message 'Per usare il menu Win11 al 1° clic, seleziona "Disattiva" in Controllo intelligente delle app (windowsdefender://smartapp), poi riprova. Nel frattempo configuro il fallback classico ("Mostra altre opzioni" + "Invia a") funzionante anche con Smart App Control attivo.'
                $fbOk = & $installFallback
                return @{ ok = $false; mode = 'fallback'; requested_mode = $effMode; sac_blocked = $true; fallback_ok = [bool]$fbOk }
            }
            Add-JobLog -LogList $LiveLogs -Message 'Configurazione automatica del fallback classico ("Mostra altre opzioni" + "Invia a") compatibile con Smart App Control. Potrai passare al menu Win11 di 1° livello dopo aver disattivato Smart App Control.'
            $fbOk = & $installFallback
            return @{ ok = [bool]$fbOk; mode = 'fallback'; requested_mode = $effMode; sac_blocked = $true; fallback_ok = [bool]$fbOk }
        }

        if ($effMode -eq 'win11_enable_devmode' -and -not $devModeOn) {
            Add-JobLog -LogList $LiveLogs -Message '[INFO] Windows 11 rilevato con Modalita Sviluppatore disattivata: avvio richiesta UAC per attivarla e installare il Menu Contestuale in 1° livello (Apri in Anteprima + Allega in chat)...'
            $rDev = Enable-WindowsDeveloperMode -LiveLogs $LiveLogs
            $devModeOn = [bool]$rDev.ok
            if ($devModeOn) {
                Add-JobLog -LogList $LiveLogs -Message 'OK: Modalita Sviluppatore Windows 11 attivata.'
            } else {
                $devModeFailed = $true
                Add-JobLog -LogList $LiveLogs -Message 'AVVISO: Modalita Sviluppatore Windows 11 non attivata (UAC annullato o bloccato da policy IT). Passo al fallback classico (Mostra altre opzioni + Invia a).'
            }
        }

        if (-not $devModeOn) {
            if ($effMode -eq 'sync_current') {
                Add-JobLog -LogList $LiveLogs -Message '[INFO] Windows 11 con Modalita Sviluppatore spenta: nessuna richiesta UAC. Allineamento al fallback classico ("Mostra altre opzioni" + "Invia a")...'
            }
            $fbOk = & $installFallback
            return @{ ok = [bool]$fbOk; mode = 'fallback'; requested_mode = $effMode; dev_mode_failed = $devModeFailed }
        }

        $win11Ok = $false
        if ($devModeOn -and (Test-Path -LiteralPath $w11Script -PathType Leaf)) {
            $implDll = Join-Path $w11Dir 'AntigravityShellImpl.dll'
            $shimDll = Join-Path $w11Dir 'AntigravityShellShim.dll'
            $hasPrebuilt = (Test-Path -LiteralPath $implDll -PathType Leaf) -and (Test-Path -LiteralPath $shimDll -PathType Leaf)
            $w11Args = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $w11Script)
            if ($hasPrebuilt) { $w11Args += '-SkipBuild' }
            Add-JobLog -LogList $LiveLogs -Message "> powershell $($w11Args -join ' ')"
            $rW11 = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments $w11Args -TimeoutSec 90 -LiveLogs $LiveLogs
            if (-not $rW11.ok -and $hasPrebuilt) {
                Add-JobLog -LogList $LiveLogs -Message 'AVVISO: registrazione -SkipBuild non riuscita, riprovo con compilazione completa...'
                $w11ArgsFull = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $w11Script)
                $rW11 = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments $w11ArgsFull -TimeoutSec 90 -LiveLogs $LiveLogs
            }
            $win11Ok = ($rW11.ok -and (Test-Win11ContextMenuInstalled))
            if ($win11Ok) {
                if ((Test-Win10ContextMenuInstalled) -and (Test-Path -LiteralPath $w10Script -PathType Leaf)) {
                    $null = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $w10Script, '-Uninstall') -TimeoutSec 30
                }
                Add-JobLog -LogList $LiveLogs -Message 'OK: Menu Contestuale Windows 11 di 1° livello registrato ("Apri in Anteprima Antigravity" su Word/Excel/PDF/... + "Allega in chat Antigravity").'
                return @{ ok = $true; mode = 'win11'; requested_mode = $effMode }
            }
        }

        $fbOk = & $installFallback
        return @{ ok = [bool]$fbOk; mode = 'fallback'; requested_mode = $effMode; dev_mode_failed = $devModeFailed; win11_failed = $true }
    } else {
        Add-JobLog -LogList $LiveLogs -Message '[INFO] Windows 10 rilevato: registrazione diretta Menu Contestuale (senza privilegi Admin ne Modalita Sviluppatore)...'
        $win10Ok = $false
        if (Test-Path -LiteralPath $w10Script -PathType Leaf) {
            Add-JobLog -LogList $LiveLogs -Message "> powershell -File `"$w10Script`""
            $rW10 = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $w10Script) -TimeoutSec 30 -LiveLogs $LiveLogs
            $win10Ok = ($rW10.ok -and (Test-Win10ContextMenuInstalled))
            if ($win10Ok) {
                Add-JobLog -LogList $LiveLogs -Message 'OK: Menu Contestuale Windows 10 registrato ("Aprilo in Antigravity" su Word/Excel/PDF/... + "Allega in chat Antigravity").'
                return @{ ok = $true; mode = 'win10'; requested_mode = $effMode }
            }
            Add-JobLog -LogList $LiveLogs -Message "AVVISO Menu Win10: exit $($rW10.exit_code)"
        }
        $sndOk = $false
        if (Test-Path -LiteralPath $sndScript -PathType Leaf) {
            Add-JobLog -LogList $LiveLogs -Message "> Fallback SendTo: powershell -File `"$sndScript`""
            $rSnd = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $sndScript) -TimeoutSec 30 -LiveLogs $LiveLogs
            $sndOk = [bool]$rSnd.ok
            if (-not $sndOk) { Add-JobLog -LogList $LiveLogs -Message "AVVISO SendTo: exit $($rSnd.exit_code)" }
        }
        return @{ ok = $sndOk; mode = 'sendto'; requested_mode = $effMode }
    }
}

function Find-FreePort {
    param([int]$Preferred = 0)
    if ($Preferred -gt 0) {
        return $Preferred
    }
    for ($p = 18900; $p -le 18950; $p++) {
        $tcp = $null
        try {
            $tcp = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $p)
            $tcp.Start()
            $tcp.Stop()
            return $p
        } catch {
            if ($null -ne $tcp) {
                try { $tcp.Stop() } catch {}
            }
        }
    }
    throw "Nessuna porta libera trovata nel range 18900..18950."
}

function Invoke-ProcessCapture {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDirectory = '',
        [hashtable]$ExtraEnv = @{},
        [int]$TimeoutSec = 300,
        [object]$LiveLogs = $null
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $escapedArgs = @()
    foreach ($a in $Arguments) {
        if ($null -eq $a -or $a.Length -eq 0) {
            $escapedArgs += '""'
        } elseif ($a -match '[\s"]') {
            $escapedArgs += ('"' + ($a -replace '"', '\"') + '"')
        } else {
            $escapedArgs += $a
        }
    }
    $psi.Arguments = ($escapedArgs -join ' ')
    if (-not [string]::IsNullOrWhiteSpace($WorkingDirectory) -and (Test-Path -LiteralPath $WorkingDirectory -PathType Container)) {
        $psi.WorkingDirectory = $WorkingDirectory
    }
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    foreach ($k in $ExtraEnv.Keys) {
        if ($null -eq $ExtraEnv[$k]) {
            $psi.EnvironmentVariables.Remove($k)
        } else {
            $psi.EnvironmentVariables[$k] = [string]$ExtraEnv[$k]
        }
    }

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
    try { $proc.StandardInput.Close() } catch {}

    if ($null -ne $LiveLogs) {
        $outLines = New-Object System.Collections.Generic.List[string]
        $errLines = New-Object System.Collections.Generic.List[string]
        $outTask = $proc.StandardOutput.ReadLineAsync()
        $errTask = $proc.StandardError.ReadLineAsync()
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $lastOutSec = 0
        $timedOut = $false

        while ($true) {
            if ($null -ne $outTask -and $outTask.IsCompleted) {
                $line = $outTask.GetAwaiter().GetResult()
                if ($null -eq $line) {
                    $outTask = $null
                } else {
                    $outLines.Add($line)
                    Add-JobLog -LogList $LiveLogs -Message $line
                    $lastOutSec = [int]$sw.Elapsed.TotalSeconds
                    $outTask = $proc.StandardOutput.ReadLineAsync()
                }
            }
            if ($null -ne $errTask -and $errTask.IsCompleted) {
                $line = $errTask.GetAwaiter().GetResult()
                if ($null -eq $line) {
                    $errTask = $null
                } else {
                    $errLines.Add($line)
                    Add-JobLog -LogList $LiveLogs -Message $line
                    $lastOutSec = [int]$sw.Elapsed.TotalSeconds
                    $errTask = $proc.StandardError.ReadLineAsync()
                }
            }
            if ($null -eq $outTask -and $null -eq $errTask -and $proc.HasExited) {
                break
            }
            $nowSec = [int]$sw.Elapsed.TotalSeconds
            if (($nowSec - $lastOutSec) -ge 10 -and (-not $proc.HasExited)) {
                Add-JobLog -LogList $LiveLogs -Message "... operazione ancora in corso (${nowSec}s) ..."
                $lastOutSec = $nowSec
            }
            if ($sw.Elapsed.TotalSeconds -ge $TimeoutSec) {
                $timedOut = $true
                try { $proc.Kill() } catch {}
                break
            }
            Start-Sleep -Milliseconds 60
        }

        if ($timedOut) {
            $msg = "Timeout dopo ${TimeoutSec}s: $FilePath $($psi.Arguments)"
            [void]$LiveLogs.Add($msg)
            return @{
                ok        = $false
                exit_code = -1
                stdout    = ($outLines -join "`n").Trim()
                stderr    = $msg
            }
        }
        return @{
            ok        = ($proc.ExitCode -eq 0)
            exit_code = $proc.ExitCode
            stdout    = ($outLines -join "`n").Trim()
            stderr    = ($errLines -join "`n").Trim()
        }
    }

    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    $finished = $proc.WaitForExit($TimeoutSec * 1000)
    if (-not $finished) {
        try { $proc.Kill() } catch {}
        return @{
            ok        = $false
            exit_code = -1
            stdout    = ''
            stderr    = "Timeout dopo ${TimeoutSec}s: $FilePath $($psi.Arguments)"
        }
    }
    $outTxt = $stdoutTask.GetAwaiter().GetResult()
    $errTxt = $stderrTask.GetAwaiter().GetResult()
    return @{
        ok        = ($proc.ExitCode -eq 0)
        exit_code = $proc.ExitCode
        stdout    = ($outTxt -replace "`r`n", "`n").Trim()
        stderr    = ($errTxt -replace "`r`n", "`n").Trim()
    }
}

function Get-CommandVersionLine {
    param([string]$Exe, [string[]]$CmdArgs)
    if ([string]::IsNullOrWhiteSpace($Exe)) { return '' }
    try {
        $r = Invoke-ProcessCapture -FilePath $Exe -Arguments $CmdArgs -TimeoutSec 8
        $txt = if (-not [string]::IsNullOrWhiteSpace($r.stdout)) { $r.stdout } else { $r.stderr }
        if ([string]::IsNullOrWhiteSpace($txt)) { return '' }
        return ($txt -split "`n")[0].Trim()
    } catch {
        return ''
    }
}

function Get-InstallerState {
    param([string]$CurrentBaseDir)
    Refresh-ProcessPath

    $wingetExe = Resolve-ExePath -Names @('winget.exe', 'winget') -Candidates @()
    $gitExe    = Resolve-ExePath -Names @('git.exe', 'git') -Candidates @(
        (Join-Path $env:ProgramFiles 'Git\cmd\git.exe')
    )
    $pyExe     = Resolve-PythonExe
    $nodeInfo  = Resolve-NodeAndNpm
    $nodeExe   = $nodeInfo.node
    $npmExe    = $nodeInfo.npm
    $ahkExe    = Resolve-ExePath -Names @('AutoHotkey64.exe') -Candidates @(
        (Join-Path $env:ProgramFiles 'AutoHotkey\v2\AutoHotkey64.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2\AutoHotkey64.exe')
    )
    $chromeExe = Resolve-ExePath -Names @('chrome.exe') -Candidates @(
        (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
        (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
    )
    $agyExe    = Resolve-ExePath -Names @('Antigravity.exe') -Candidates @(
        (Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'),
        (Join-Path $env:ProgramFiles 'Antigravity\Antigravity.exe')
    )
    $gdrivePath = $null
    $gdriveVer  = ''
    $gdriveRoot = if (-not [string]::IsNullOrWhiteSpace($env:ProgramFiles)) { Join-Path $env:ProgramFiles 'Google\Drive File Stream' } else { '' }
    if (-not [string]::IsNullOrWhiteSpace($gdriveRoot) -and (Test-Path -LiteralPath $gdriveRoot -PathType Container)) {
        $verDirs = Get-ChildItem -LiteralPath $gdriveRoot -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^\d+\.\d+' } | Sort-Object Name -Descending
        foreach ($vd in $verDirs) {
            $exeCand = Join-Path $vd.FullName 'GoogleDriveFS.exe'
            if (Test-Path -LiteralPath $exeCand -PathType Leaf) {
                $gdrivePath = $exeCand
                $gdriveVer  = $vd.Name
                break
            }
        }
        if (-not $gdrivePath) {
            $launchBat = Join-Path $gdriveRoot 'launch.bat'
            if (Test-Path -LiteralPath $launchBat -PathType Leaf) {
                $gdrivePath = $launchBat
            }
        }
    }

    $effEngine = Resolve-EffectiveEngineRoot -CurrentBaseDir $CurrentBaseDir -FallbackEngineRoot $EngineRoot
    $enginePresent = Test-Path -LiteralPath (Join-Path $effEngine 'tools\setup_backoffice_env.py') -PathType Leaf

    $engineBranch = ''
    if ($gitExe -and $enginePresent -and (Test-Path -LiteralPath (Join-Path $effEngine '.git'))) {
        $br = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $effEngine, 'rev-parse', '--abbrev-ref', 'HEAD') -TimeoutSec 8
        if ($br.ok) { $engineBranch = $br.stdout }
    }

    $userRepos = @()
    if (Test-Path -LiteralPath $CurrentBaseDir -PathType Container) {
        Get-ChildItem -LiteralPath $CurrentBaseDir -Directory -Filter 'back-office-utente-*' -ErrorAction SilentlyContinue | ForEach-Object {
            $userRepos += $_.FullName
        }
    }

    $pinFile = Join-Path $effEngine '.backoffice_workspace.json'
    $pwPkg   = Join-Path $env:USERPROFILE '.antigravity-tools\node_modules\playwright\package.json'
    $gaFile  = Join-Path $env:USERPROFILE '.gemini\config\AGENTS.md'
    $sidecarServer = Join-Path $effEngine 'docx_preview_sidecar\server.mjs'
    $pluginSettings = Join-Path $effEngine '.agents\plugins\backoffice-suite\dist\settings.html'
    $pluginMcp = Join-Path $effEngine '.agents\plugins\backoffice-suite\bin\mcp-server.mjs'
    $sidecarReady = (Test-Path -LiteralPath $sidecarServer -PathType Leaf) -and (Test-Path -LiteralPath $pluginSettings -PathType Leaf) -and (Test-Path -LiteralPath $pluginMcp -PathType Leaf)
    $engineSshPub = Join-Path $env:USERPROFILE '.ssh\backoffice_engine_readonly_ed25519.pub'
    $engineSshKeyOk = Test-Path -LiteralPath $engineSshPub -PathType Leaf
    $engineSshPubText = if ($engineSshKeyOk) { (Get-Content -LiteralPath $engineSshPub -Raw -Encoding UTF8 -ErrorAction SilentlyContinue).Trim() } else { '' }
    $cuPrebuilt = Join-Path $effEngine '.agents\plugins\computer-use\bin\prebuilt\ComputerUseWorker.exe'
    $cuCacheDir = Join-Path $effEngine '.agents\plugins\computer-use\bin\cache'
    $cuReady = (Test-Path -LiteralPath $cuPrebuilt -PathType Leaf)
    if (-not $cuReady -and (Test-Path -LiteralPath $cuCacheDir -PathType Container)) {
        $cuHit = Get-ChildItem -LiteralPath $cuCacheDir -File -Filter 'ComputerUseWorker_*.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $cuHit) { $cuReady = $true }
    }
    $startupDir = [Environment]::GetFolderPath('Startup')
    $ahkLnk  = if ($startupDir) { Join-Path $startupDir 'BackOfficeSuiteAHK.lnk' } else { '' }
    $agyLnk  = if ($startupDir) { Join-Path $startupDir 'AntigravityTrayAutostart.lnk' } else { '' }
    $sendToLnk  = Join-Path $env:APPDATA 'Microsoft\Windows\SendTo\Aprilo in Antigravity.lnk'
    $sendToOk   = Test-Path -LiteralPath $sendToLnk -PathType Leaf
    $winBuild   = Get-WindowsBuildNumber
    $isWin11    = ($winBuild -ge 22000)
    $devModeOn     = Test-DeveloperModeEnabled
    $uacStatus     = Get-WindowsUacStatus
    $sacStatus     = Get-SmartAppControlStatus
    $sacBlocking   = [bool]$sacStatus.is_blocking
    $win11CtxOk    = Test-Win11ContextMenuInstalled
    $win10CtxOk    = Test-Win10ContextMenuInstalled
    $ctxFallbackOk = ($win10CtxOk -or $sendToOk)
    $ctxMode = if ($isWin11) {
        if ($win11CtxOk -and $devModeOn -and $sacBlocking) { 'win11_blocked_by_sac' }
        elseif ($win11CtxOk -and $devModeOn) { 'win11' }
        elseif ($win11CtxOk -and -not $devModeOn) { 'win11_without_devmode' }
        elseif ($ctxFallbackOk) { 'fallback' }
        else { 'none' }
    } else {
        if ($win10CtxOk) { 'win10' }
        elseif ($sendToOk) { 'sendto' }
        else { 'none' }
    }
    $ctxMismatch = ($isWin11 -and (($win11CtxOk -and (-not $devModeOn -or $sacBlocking)) -or ($devModeOn -and -not $sacBlocking -and -not $win11CtxOk)))
    $ctxOk = if ($isWin11) {
        if ($sacBlocking) {
            ((-not $win11CtxOk) -and $ctxFallbackOk)
        } elseif ($devModeOn) {
            $win11CtxOk
        } else {
            ((-not $win11CtxOk) -and $ctxFallbackOk)
        }
    } else {
        $ctxFallbackOk
    }
    $agySettings = Get-AntigravityAppSettings
    $agyRunInBg = [bool]$agySettings.run_in_background
    $agyKeepAwake = [bool]$agySettings.keep_computer_awake
    $agyTaskbarPinned = Test-AntigravityTaskbarPinned
    $chromeMcpOk = Test-ChromeDevToolsMcpConfigured
    $globalPluginsDir = Join-Path $env:USERPROFILE '.gemini\config\plugins'
    $suitePluginsSynced = (Test-Path -LiteralPath (Join-Path $globalPluginsDir 'backoffice-suite\plugin.json') -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $globalPluginsDir 'computer-use\plugin.json') -PathType Leaf)
    $suitePluginsEnabled = Test-SuitePluginsEnabled

    $vaultGmailPass = $false
    $vaultGmailEmail = ''
    $vaultTgToken = $false
    $vaultTgAllowedCount = 0
    $vaultTgAllowedLabels = @()
    $vaultBridgeSaved = $false
    $vaultBridgeUrl = ''
    $oauthClientSecretOk = $false
    $oauthClientSecretPath = ''
    $oauthGdocsPresent = $false
    $oauthGdocsOk = $false
    $oauthGdocsMissingScopes = @()
    $oauthGcalOk = $false
    if ($pyExe -and $enginePresent) {
        try {
            $vCode = "import json; from tools import credentials_manager as cm, workspace_paths as wp; c = cm.load_secrets_cache() or {}; env = c.get('env') or {}; cfg_d = wp.get_user_config_dir(); prof_p = cfg_d / 'profilo_azienda.json'; prof = json.loads(prof_p.read_text(encoding='utf-8')) if prof_p.exists() else {}; accs = (prof.get('canali') or {}).get('email') or (prof.get('canali_comunicazione') or {}).get('email_accounts') or prof.get('email_accounts') or []; gm = next((a.get('email','') for a in accs if isinstance(a, dict) and (a.get('alias')=='gmail_principale' or a.get('provider')=='gmail')), ''); b_url = str(env.get('MAIL_BRIDGE_URL','')).strip(); b_tok = str(env.get('MAIL_BRIDGE_TOKEN','')).strip(); tu_p = cfg_d / 'telegram_users.json'; tu = json.loads(tu_p.read_text(encoding='utf-8')) if tu_p.exists() else {}; al = [u for u in (tu.get('allowed') or []) if isinstance(u, dict) and str(u.get('id') or '').strip()]; labels = [((str(u.get('nome') or '').strip() + ' (' + str(u.get('id')).strip() + ')').strip()) for u in al[:5]]; print(json.dumps({'gmail_pass': bool(str(env.get('EMAIL_PASS_GMAIL_PRINCIPALE','')).strip()), 'gmail_email': gm, 'tg_token': bool(str(env.get('TELEGRAM_BOT_TOKEN','')).strip()), 'tg_allowed_count': len(al), 'tg_allowed_labels': labels, 'mail_bridge_saved': bool(b_url and b_tok), 'mail_bridge_url': b_url}))"
            $rV = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $vCode) -WorkingDirectory $effEngine -TimeoutSec 6
            if ($rV.ok -and -not [string]::IsNullOrWhiteSpace($rV.stdout)) {
                $vObj = $rV.stdout | ConvertFrom-Json
                if ($null -ne $vObj) {
                    $vaultGmailPass = [bool]$vObj.gmail_pass
                    if ($null -ne $vObj.gmail_email) { $vaultGmailEmail = [string]$vObj.gmail_email }
                    $vaultTgToken = [bool]$vObj.tg_token
                    if ($null -ne $vObj.tg_allowed_count) { $vaultTgAllowedCount = [int]$vObj.tg_allowed_count }
                    if ($null -ne $vObj.tg_allowed_labels) { $vaultTgAllowedLabels = @($vObj.tg_allowed_labels) }
                    $vaultBridgeSaved = [bool]$vObj.mail_bridge_saved
                    if ($null -ne $vObj.mail_bridge_url) { $vaultBridgeUrl = [string]$vObj.mail_bridge_url }
                }
            }
        } catch {
        }
        try {
            $oCode = "import json; from pathlib import Path; from tools.workspace_paths import resolve_oauth_file; req = ('documents','spreadsheets','drive'); cs = resolve_oauth_file('client_secret.json', for_write=False); cs_ok = cs.is_file(); tok = resolve_oauth_file('token.json', for_write=False); p_docs = Path.home()/'.gemini'/'antigravity'/'plugin_data'/'gdocs'/'token.json'; p_sheets = Path.home()/'.gemini'/'antigravity'/'plugin_data'/'gsheets'/'token.json'; tok_p = tok if tok.is_file() else (p_docs if p_docs.is_file() else (p_sheets if p_sheets.is_file() else None)); tok_present = tok_p is not None; missing = []; tok_ok = False
if tok_present:
    try:
        d = json.loads(tok_p.read_text(encoding='utf-8'))
        sc = d.get('scopes') or d.get('scope') or []
        sc_txt = ' '.join(sc) if isinstance(sc, list) else str(sc)
        missing = [s for s in req if s not in sc_txt]
        tok_ok = len(missing) == 0
    except Exception:
        missing = list(req)
cal = resolve_oauth_file('calendar_token.json', for_write=False); p_cal = Path.home()/'.gemini'/'antigravity'/'plugin_data'/'gcalendar'/'token.json'; cal_ok = cal.is_file() or p_cal.is_file(); print(json.dumps({'client_secret_ok': cs_ok, 'client_secret_path': str(cs), 'gdocs_token_present': tok_present, 'gdocs_token_ok': tok_ok, 'gdocs_missing_scopes': missing, 'gcalendar_token_ok': cal_ok}))"
            $rO = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $oCode) -WorkingDirectory $effEngine -TimeoutSec 6
            if ($rO.ok -and -not [string]::IsNullOrWhiteSpace($rO.stdout)) {
                $oObj = $rO.stdout | ConvertFrom-Json
                if ($null -ne $oObj) {
                    $oauthClientSecretOk = [bool]$oObj.client_secret_ok
                    if ($null -ne $oObj.client_secret_path) { $oauthClientSecretPath = [string]$oObj.client_secret_path }
                    $oauthGdocsPresent = [bool]$oObj.gdocs_token_present
                    $oauthGdocsOk = [bool]$oObj.gdocs_token_ok
                    if ($null -ne $oObj.gdocs_missing_scopes) { $oauthGdocsMissingScopes = @($oObj.gdocs_missing_scopes) }
                    $oauthGcalOk = [bool]$oObj.gcalendar_token_ok
                }
            }
        } catch {
        }
    }

    $locGit    = Find-LocalPackageInstaller 'git'
    $locPy     = Find-LocalPackageInstaller 'python'
    $locNode   = Find-LocalPackageInstaller 'node'
    $locAhk    = Find-LocalPackageInstaller 'ahk'
    $locChrome = Find-LocalPackageInstaller 'chrome'
    $locGdrive = Find-LocalPackageInstaller 'gdrive'
    $locAgy    = Find-LocalPackageInstaller 'antigravity'

    $agyCliExe = Resolve-ExePath -Names @('agy.exe', 'agy') -Candidates @(
        (Join-Path $env:LOCALAPPDATA 'agy\bin\agy.exe'),
        (Join-Path $env:USERPROFILE '.gemini\bin\agy.exe'),
        (Join-Path $env:USERPROFILE '.local\bin\agy.exe')
    )
    $agyCliVer = ''
    $agyCliAuth = $false
    if ($agyCliExe) {
        $agyCliVer = Get-CommandVersionLine $agyCliExe @('--version')
        $rAgyAuth = Invoke-ProcessCapture -FilePath $agyCliExe -Arguments @('login', '--status') -TimeoutSec 8
        if ($rAgyAuth.ok) { $agyCliAuth = $true }
    }

    $wordTaskOk = $false
    $engineAutoUpdateTaskOk = $false
    try {
        $t = Get-ScheduledTask -TaskName 'AntigravityWordServer' -ErrorAction SilentlyContinue
        if ($null -ne $t) { $wordTaskOk = $true }
        $te = Get-ScheduledTask -TaskName 'AntigravityEngineAutoUpdate' -ErrorAction SilentlyContinue
        if ($null -ne $te) { $engineAutoUpdateTaskOk = $true }
    } catch {
    }

    $sidecarOnline = $false
    try {
        $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:3016/api/list-docs' -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { $sidecarOnline = $true }
    } catch {
    }

    $primaryUserRepo = if ($userRepos.Count -gt 0) { $userRepos[0] } else { '' }
    $userSlug = ''
    $userRepoName = ''
    if ($primaryUserRepo) {
        $userRepoName = [System.IO.Path]::GetFileName($primaryUserRepo)
        if ($userRepoName -match '^back-office-utente-(.+)$') {
            $userSlug = $Matches[1]
        }
    }
    $userSshPub = if ($userSlug) { Join-Path $env:USERPROFILE ".ssh\backoffice_user_${userSlug}_ed25519.pub" } else { '' }
    $userSshKeyOk = (-not [string]::IsNullOrWhiteSpace($userSshPub) -and (Test-Path -LiteralPath $userSshPub -PathType Leaf))
    $userSshPubText = if ($userSshKeyOk) { (Get-Content -LiteralPath $userSshPub -Raw -Encoding UTF8 -ErrorAction SilentlyContinue).Trim() } else { '' }
    $userRemoteUrl = ''
    $userGithubOwner = ''
    $userGithubRepoName = $userRepoName
    $userFirstPushOk = $false
    if ($gitExe -and $primaryUserRepo -and (Test-Path -LiteralPath (Join-Path $primaryUserRepo '.git'))) {
        $rRem = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $primaryUserRepo, 'remote', 'get-url', 'origin') -TimeoutSec 6
        if ($rRem.ok -and -not [string]::IsNullOrWhiteSpace($rRem.stdout)) {
            $userRemoteUrl = $rRem.stdout.Trim()
            if ($userRemoteUrl -match '[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$') {
                $userGithubOwner = $Matches[1]
                $userGithubRepoName = $Matches[2]
            }
        }
        $rHead = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $primaryUserRepo, 'rev-parse', '--verify', 'refs/remotes/origin/main') -TimeoutSec 6
        if ($rHead.ok) { $userFirstPushOk = $true }
    }
    $userAutosyncTaskOk = $false
    try {
        $tu = Get-ScheduledTask -TaskName 'AntigravityUserGitAutoSync' -ErrorAction SilentlyContinue
        if ($null -ne $tu) { $userAutosyncTaskOk = $true }
    } catch {
    }
    $userSecretsKeyOk = (-not [string]::IsNullOrWhiteSpace($primaryUserRepo) -and (Test-Path -LiteralPath (Join-Path $primaryUserRepo 'config\secrets.key') -PathType Leaf))

    $commStyle = [ordered]@{
        register = 'default'
        title    = ''
        enabled  = $false
        preview  = 'Comportamento predefinito (tono cordiale del tu — nessuna istruzione aggiuntiva).'
    }
    if ($pyExe -and $enginePresent -and -not [string]::IsNullOrWhiteSpace($primaryUserRepo)) {
        try {
            $csCode = "import json, sys; from pathlib import Path; from tools.communication_style import read_communication_style; print(json.dumps(read_communication_style(Path(sys.argv[1])), ensure_ascii=False))"
            $rCs = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $csCode, $primaryUserRepo) -WorkingDirectory $effEngine -TimeoutSec 6
            if ($rCs.ok -and -not [string]::IsNullOrWhiteSpace($rCs.stdout)) {
                $csObj = $rCs.stdout | ConvertFrom-Json
                if ($null -ne $csObj) {
                    $commStyle = [ordered]@{
                        register = if ($null -ne $csObj.register) { [string]$csObj.register } else { 'default' }
                        title    = if ($null -ne $csObj.title) { [string]$csObj.title } else { '' }
                        enabled  = [bool]$csObj.enabled
                        preview  = if ($null -ne $csObj.preview) { [string]$csObj.preview } else { '' }
                    }
                }
            }
        } catch {
        }
    }

    $pyDepsOk = $false
    if ($pyExe) {
        $chk = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', 'import importlib.util; mods=["cryptography","openpyxl","fitz","fastembed"]; print("OK" if all(importlib.util.find_spec(m) for m in mods) else "MISSING")') -TimeoutSec 10
        if ($chk.ok -and $chk.stdout -match 'OK') { $pyDepsOk = $true }
    }

    return [ordered]@{
        ok                    = $true
        dry_run               = [bool]$DryRun
        log_file              = $LogFilePath
        base_dir              = $CurrentBaseDir
        engine_root           = $effEngine
        effective_engine_root = $effEngine
        engine_present        = $enginePresent
        engine_branch         = $engineBranch
        engine_ssh_key        = $engineSshKeyOk
        engine_ssh_pubkey     = $engineSshPubText
        user_repos            = $userRepos
        prereqs     = [ordered]@{
            winget      = [ordered]@{ ok = [bool]$wingetExe; path = $wingetExe; version = (Get-CommandVersionLine $wingetExe @('--version')) }
            git         = [ordered]@{ ok = [bool]$gitExe;    path = $gitExe;    version = (Get-CommandVersionLine $gitExe @('--version')); winget_id = 'Git.Git'; key = 'git'; local_installer = $(if ($locGit) { [System.IO.Path]::GetFileName($locGit) } else { '' }) }
            python      = [ordered]@{ ok = [bool]$pyExe;     path = $pyExe;     version = (Get-CommandVersionLine $pyExe @('--version')); winget_id = 'Python.Python.3.12'; key = 'python'; local_installer = $(if ($locPy) { [System.IO.Path]::GetFileName($locPy) } else { '' }) }
            node        = [ordered]@{ ok = [bool]$nodeExe;   path = $nodeExe;   version = (Get-CommandVersionLine $nodeExe @('--version')); winget_id = 'OpenJS.NodeJS.LTS'; key = 'node'; local_installer = $(if ($locNode) { [System.IO.Path]::GetFileName($locNode) } else { '' }) }
            npm         = [ordered]@{ ok = [bool]$npmExe;    path = $npmExe }
            ahk         = [ordered]@{ ok = [bool]$ahkExe;    path = $ahkExe;    winget_id = 'AutoHotkey.AutoHotkey'; key = 'ahk'; local_installer = $(if ($locAhk) { [System.IO.Path]::GetFileName($locAhk) } else { '' }) }
            chrome      = [ordered]@{ ok = [bool]$chromeExe; path = $chromeExe; winget_id = 'Google.Chrome'; key = 'chrome'; local_installer = $(if ($locChrome) { [System.IO.Path]::GetFileName($locChrome) } else { '' }) }
            gdrive      = [ordered]@{ ok = [bool]$gdrivePath; path = $gdrivePath; version = $gdriveVer; winget_id = 'Google.GoogleDrive'; key = 'gdrive'; local_installer = $(if ($locGdrive) { [System.IO.Path]::GetFileName($locGdrive) } else { '' }) }
            antigravity = [ordered]@{ ok = [bool]$agyExe;    path = $agyExe;    key = 'antigravity'; local_installer = $(if ($locAgy) { [System.IO.Path]::GetFileName($locAgy) } else { '' }) }
            agy_cli     = [ordered]@{ ok = [bool]$agyCliExe; path = $agyCliExe; version = $agyCliVer; authenticated = [bool]$agyCliAuth; key = 'agy_cli'; auto_install = $true }
        }
        deps        = [ordered]@{
            python_packages    = $pyDepsOk
            sidecar_ready      = $sidecarReady
            playwright_js      = (Test-Path -LiteralPath $pwPkg -PathType Leaf)
            computer_use_ready = $cuReady
        }
        windows     = [ordered]@{
            workspace_pin          = (Test-Path -LiteralPath $pinFile -PathType Leaf)
            global_agents          = (Test-Path -LiteralPath $gaFile -PathType Leaf)
            word_server_task       = $wordTaskOk
            engine_autoupdate_task = $engineAutoUpdateTaskOk
            ahk_startup            = (-not [string]::IsNullOrWhiteSpace($ahkLnk) -and (Test-Path -LiteralPath $ahkLnk -PathType Leaf))
            antigravity_tray           = (-not [string]::IsNullOrWhiteSpace($agyLnk) -and (Test-Path -LiteralPath $agyLnk -PathType Leaf))
            antigravity_run_in_bg      = $agyRunInBg
            antigravity_keep_awake     = $agyKeepAwake
            antigravity_taskbar_pinned = $agyTaskbarPinned
            chrome_devtools_mcp    = $chromeMcpOk
            suite_plugins_synced   = $suitePluginsSynced
            suite_plugins_enabled  = $suitePluginsEnabled
            is_win11                 = $isWin11
            win_build                = $winBuild
            dev_mode_enabled         = $devModeOn
            uac_level                = $uacStatus.level
            uac_label                = $uacStatus.label
            uac_is_relaxed_or_off    = [bool]$uacStatus.is_relaxed_or_off
            uac_is_standard          = [bool]$uacStatus.is_standard
            smart_app_control_state    = $sacStatus.state
            smart_app_control_code     = $sacStatus.code
            smart_app_control_label    = $sacStatus.label
            smart_app_control_blocking = $sacBlocking
            smart_app_control_eval     = [bool]$sacStatus.is_eval
            win11_context_menu       = $win11CtxOk
            win10_context_menu       = $win10CtxOk
            sendto_shortcut          = $sendToOk
            context_menu_fallback_ok = $ctxFallbackOk
            context_menu_mode        = $ctxMode
            context_menu_mismatch    = $ctxMismatch
            context_menu_ok          = $ctxOk
        }
        vault       = [ordered]@{
            gmail_app_password_saved = $vaultGmailPass
            gmail_email              = $vaultGmailEmail
            telegram_bot_token_saved = $vaultTgToken
            telegram_allowed_count   = $vaultTgAllowedCount
            telegram_allowed_labels  = @($vaultTgAllowedLabels)
            mail_bridge_saved        = $vaultBridgeSaved
            mail_bridge_url          = $vaultBridgeUrl
        }
        oauth       = [ordered]@{
            client_secret_ok     = $oauthClientSecretOk
            client_secret_path   = $oauthClientSecretPath
            gdocs_token_present  = $oauthGdocsPresent
            gdocs_token_ok       = $oauthGdocsOk
            gdocs_missing_scopes = $oauthGdocsMissingScopes
            gcalendar_token_ok   = $oauthGcalOk
        }
        health      = [ordered]@{
            sidecar_3016_online = $sidecarOnline
        }
        user_github = [ordered]@{
            slug                = $userSlug
            repo_name           = $userRepoName
            github_repo_name    = $userGithubRepoName
            user_repo_path      = $primaryUserRepo
            ssh_key_ok          = $userSshKeyOk
            ssh_pubkey          = $userSshPubText
            remote_url          = $userRemoteUrl
            github_owner        = $userGithubOwner
            first_push_ok       = $userFirstPushOk
            autosync_task       = $userAutosyncTaskOk
            secrets_key_present = $userSecretsKeyOk
        }
        communication_style = $commStyle
        second_pc_kit       = (Get-SecondPcKitInfo)
    }
}

function Get-SecondPcKitInfo {
    $candidates = @(
        (Join-Path (Split-Path -Parent $InstallerDir) 'second_pc_bundle'),
        (Join-Path $InstallerDir 'second_pc_bundle')
    )
    foreach ($cand in $candidates) {
        if ([string]::IsNullOrWhiteSpace($cand)) { continue }
        $manifestPath = Join-Path $cand 'second_pc_manifest.json'
        if (Test-Path -LiteralPath $manifestPath -PathType Leaf) {
            try {
                $raw = [System.IO.File]::ReadAllText($manifestPath, [System.Text.Encoding]::UTF8)
                $m = $raw | ConvertFrom-Json
                if ($null -ne $m) {
                    $oauthDir = Join-Path $cand 'oauth'
                    $oauthCount = 0
                    if (Test-Path -LiteralPath $oauthDir -PathType Container) {
                        $oauthCount = @(Get-ChildItem -LiteralPath $oauthDir -Filter '*.json' -File -ErrorAction SilentlyContinue).Count
                    }
                    $sshDir = Join-Path $cand 'ssh'
                    $hasSsh = $false
                    if ($null -ne $m.included -and $m.included.ssh_key_filename) {
                        $kName = [string]$m.included.ssh_key_filename
                        $hasSsh = (Test-Path -LiteralPath (Join-Path $sshDir $kName) -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $sshDir "$kName.pub") -PathType Leaf)
                    } elseif (Test-Path -LiteralPath $sshDir -PathType Container) {
                        $hasSsh = @(Get-ChildItem -LiteralPath $sshDir -Filter '*.pub' -File -ErrorAction SilentlyContinue).Count -gt 0
                    }
                    $hasSecretsKey = Test-Path -LiteralPath (Join-Path $cand 'secrets.key') -PathType Leaf
                    $hasDropKey = Test-Path -LiteralPath (Join-Path $cand 'optimizer_seed.json') -PathType Leaf
                    $snapDir = Join-Path $cand 'user_repo_snapshot'
                    $hasSnapshot = Test-Path -LiteralPath $snapDir -PathType Container
                    return [ordered]@{
                        detected           = $true
                        bundle_dir         = $cand
                        manifest_path      = $manifestPath
                        slug               = [string]$m.slug
                        client_label       = [string]$m.client_label
                        user_repo_name     = [string]$m.user_repo_name
                        user_remote_url    = [string]$m.user_remote_url
                        github_owner       = [string]$m.github_owner
                        github_repo_name   = [string]$m.github_repo_name
                        created_at_label   = [string]$m.created_at_label
                        has_secrets_key    = $hasSecretsKey
                        oauth_count        = $oauthCount
                        has_ssh_key        = $hasSsh
                        has_drop_key       = $hasDropKey
                        has_snapshot       = $hasSnapshot
                    }
                }
            } catch {
            }
        }
    }
    return [ordered]@{ detected = $false }
}

function Invoke-WizardStep {
    param(
        [string]$Step,
        [object]$Params,
        [string]$CurrentBaseDir,
        [bool]$IsDryRun = $false,
        [string]$FallbackEngineRoot = '',
        [object]$LiveLogs = $null,
        [hashtable]$JobRef = $null
    )
    Refresh-ProcessPath

    if ($null -ne $JobRef) {
        $logs = $JobRef['logs']
    } elseif ($null -ne $LiveLogs) {
        $logs = $LiveLogs
    } else {
        $logs = [System.Collections.ArrayList]::Synchronized((New-Object System.Collections.ArrayList))
    }
    $ok = $true
    $exitCode = 0

    $gitExe   = Resolve-ExePath -Names @('git.exe', 'git') -Candidates @((Join-Path $env:ProgramFiles 'Git\cmd\git.exe'))
    $pyExe    = Resolve-PythonExe
    $nodeInfo = Resolve-NodeAndNpm
    $npmExe   = $nodeInfo.npm
    Add-DirToProcessPath $gitExe
    Add-DirToProcessPath $pyExe
    Add-DirToProcessPath $nodeInfo.node
    Add-DirToProcessPath $npmExe

    $effEngine = Resolve-EffectiveEngineRoot -CurrentBaseDir $CurrentBaseDir -FallbackEngineRoot $FallbackEngineRoot
    $setupScript = Join-Path $effEngine 'tools\setup_backoffice_env.py'
    $WINGET_ALREADY_INSTALLED = -1978335189

    switch ($Step) {
        'install-prereq' {
            $wingetId = ''
            $pkgKey = ''
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['winget_id']) {
                $wingetId = [string]$Params.winget_id
            }
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['key']) {
                $pkgKey = [string]$Params.key
            }
            if ([string]::IsNullOrWhiteSpace($pkgKey) -and -not [string]::IsNullOrWhiteSpace($wingetId)) {
                $idToKey = @{
                    'Git.Git' = 'git'; 'Python.Python.3.12' = 'python'; 'OpenJS.NodeJS.LTS' = 'node';
                    'AutoHotkey.AutoHotkey' = 'ahk'; 'Google.Chrome' = 'chrome'; 'Google.GoogleDrive' = 'gdrive'
                }
                if ($idToKey.ContainsKey($wingetId)) { $pkgKey = $idToKey[$wingetId] }
            }
            $localPkg = if (-not [string]::IsNullOrWhiteSpace($pkgKey)) { Find-LocalPackageInstaller $pkgKey } else { $null }
            if ($localPkg) {
                Set-JobProgress -JobRef $JobRef -TaskLabel "Installazione offline $pkgKey..."
                if ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message "[DRY-RUN] Installazione offline simulata da: $localPkg"
                } else {
                    $r = Install-LocalPackage -Key $pkgKey -PackagePath $localPkg -LiveLogs $logs
                    $ok = $r.ok; $exitCode = $r.exit_code
                    Refresh-ProcessPath
                    if ($pkgKey -eq 'python') {
                        $pyAfter = Resolve-PythonExe
                        Repair-PythonEnvironment -PythonExe $pyAfter -LogList $logs
                    }
                }
                Set-JobProgress -JobRef $JobRef -BumpState
            } elseif ($pkgKey -eq 'agy_cli') {
                Set-JobProgress -JobRef $JobRef -TaskLabel 'Installazione Antigravity CLI (agy)...'
                if ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message '[DRY-RUN] Installazione simulata Antigravity CLI (https://antigravity.google/cli/install.ps1).'
                } else {
                    $agySetupPy = Join-Path $effEngine 'tools\agy_cli_setup.py'
                    if ($pyExe -and (Test-Path -LiteralPath $agySetupPy -PathType Leaf)) {
                        [void]$logs.Add("> python tools/agy_cli_setup.py install --json")
                        $rAgyCli = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($agySetupPy, 'install', '--json') -WorkingDirectory $effEngine -TimeoutSec 120 -LiveLogs $logs
                        $ok = [bool]$rAgyCli.ok; $exitCode = $rAgyCli.exit_code
                    } else {
                        $tmpAgy = Join-Path $env:TEMP 'install_agy_cli.ps1'
                        try {
                            Invoke-WebRequest -Uri 'https://antigravity.google/cli/install.ps1' -OutFile $tmpAgy -TimeoutSec 20 -UseBasicParsing
                            $rAgyCli = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $tmpAgy) -TimeoutSec 120 -LiveLogs $logs
                            $ok = [bool]$rAgyCli.ok; $exitCode = $rAgyCli.exit_code
                        } finally {
                            if (Test-Path -LiteralPath $tmpAgy) { Remove-Item -LiteralPath $tmpAgy -Force -ErrorAction SilentlyContinue }
                        }
                    }
                    Refresh-ProcessPath
                    if ($ok) {
                        Add-JobLog -LogList $logs -Message 'OK: Antigravity CLI (agy.exe) installata correttamente.'
                    }
                }
                Set-JobProgress -JobRef $JobRef -BumpState
            } elseif ($pkgKey -eq 'antigravity') {
                $dlUrl = 'https://antigravity.google/download'
                if ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura pagina download Antigravity: $dlUrl"
                } else {
                    Start-Process $dlUrl
                    Add-JobLog -LogList $logs -Message "Aperta pagina download Antigravity: $dlUrl. Installa Antigravity e poi clicca Aggiorna Stato."
                }
            } elseif ([string]::IsNullOrWhiteSpace($wingetId)) {
                Add-JobLog -LogList $logs -Message 'winget_id o pacchetto locale mancante.'
                return @{ ok = $false; step = $Step; dry_run = $IsDryRun; exit_code = 1; logs = @($logs) }
            } else {
                $wArgs = @('install', '--id', $wingetId, '-e', '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
                Add-JobLog -LogList $logs -Message "> winget $($wArgs -join ' ')"
                if ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message "[DRY-RUN] Comando simulato senza modifiche al sistema."
                } else {
                    $wingetExe = Resolve-ExePath -Names @('winget.exe', 'winget') -Candidates @()
                    if (-not $wingetExe) {
                        $ok = $false; $exitCode = 1; Add-JobLog -LogList $logs -Message 'ERRORE: winget non trovato su questo PC.'
                    } else {
                        $r = Invoke-ProcessCapture -FilePath $wingetExe -Arguments $wArgs -TimeoutSec 600 -LiveLogs $logs
                        if ($r.ok -or $r.exit_code -eq $WINGET_ALREADY_INSTALLED) {
                            $ok = $true; $exitCode = 0
                            if ($r.exit_code -eq $WINGET_ALREADY_INSTALLED) {
                                Add-JobLog -LogList $logs -Message "OK: $wingetId risulta gia' installato/aggiornato."
                            }
                        } else {
                            $ok = $false; $exitCode = $r.exit_code
                        }
                        Refresh-ProcessPath
                        if ($pkgKey -eq 'python') {
                            $pyAfter = Resolve-PythonExe
                            Repair-PythonEnvironment -PythonExe $pyAfter -LogList $logs
                        }
                    }
                }
                Set-JobProgress -JobRef $JobRef -BumpState
            }
        }
        'install-all-prereqs' {
            $stNow = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $pMap = $stNow.prereqs
            $keys = @('git', 'python', 'node', 'ahk', 'chrome', 'gdrive', 'antigravity', 'agy_cli')
            $missing = New-Object System.Collections.Generic.List[object]
            foreach ($k in $keys) {
                $item = $pMap[$k]
                if ($null -ne $item -and (-not [bool]$item.ok)) {
                    $hasLocal = -not [string]::IsNullOrWhiteSpace([string]$item.local_installer)
                    $hasWinget = ($null -ne $item.winget_id) -and (-not [string]::IsNullOrWhiteSpace([string]$item.winget_id))
                    $hasAuto = ($null -ne $item.auto_install) -and [bool]$item.auto_install
                    if ($hasLocal -or $hasWinget -or $hasAuto) {
                        $missing.Add($item)
                    }
                }
            }
            if ($missing.Count -eq 0) {
                Add-JobLog -LogList $logs -Message "Tutti i prerequisiti automatici sono gia' installati."
            } else {
                $wingetExe = Resolve-ExePath -Names @('winget.exe', 'winget') -Candidates @()
                $idxPkg = 0
                $totPkg = $missing.Count
                foreach ($m in $missing) {
                    $idxPkg++
                    $pKey = [string]$m.key
                    $wid = if ($null -ne $m.winget_id) { [string]$m.winget_id } else { '' }
                    $localPkg = Find-LocalPackageInstaller $pKey
                    try {
                        if ($localPkg) {
                            Set-JobProgress -JobRef $JobRef -TaskLabel "Installazione offline $pKey ($idxPkg/$totPkg)..."
                            if ($IsDryRun) {
                                Add-JobLog -LogList $logs -Message "[DRY-RUN] Installazione offline simulata per $pKey da $localPkg."
                            } else {
                                $r = Install-LocalPackage -Key $pKey -PackagePath $localPkg -LiveLogs $logs
                                $pkgOk = [bool]$r.ok
                                if (-not $pkgOk -and (-not [string]::IsNullOrWhiteSpace($wid)) -and $wingetExe) {
                                    Add-JobLog -LogList $logs -Message "AVVISO: installazione offline $pKey terminata con codice $($r.exit_code). Tento fallback winget..."
                                    $wArgsFb = @('install', '--id', $wid, '-e', '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
                                    Add-JobLog -LogList $logs -Message "> [FALLBACK WINGET] winget $($wArgsFb -join ' ')"
                                    $rFb = Invoke-ProcessCapture -FilePath $wingetExe -Arguments $wArgsFb -TimeoutSec 600 -LiveLogs $logs
                                    if ($rFb.ok -or $rFb.exit_code -eq $WINGET_ALREADY_INSTALLED) {
                                        $pkgOk = $true
                                    } else {
                                        $r = $rFb
                                    }
                                }
                                if (-not $pkgOk) {
                                    $ok = $false; $exitCode = $r.exit_code
                                    Add-JobLog -LogList $logs -Message "AVVISO: installazione $pKey terminata con codice $($r.exit_code) — proseguo con i pacchetti successivi."
                                }
                                Refresh-ProcessPath
                                if ($pKey -eq 'python') {
                                    $pyAfter = Resolve-PythonExe
                                    Repair-PythonEnvironment -PythonExe $pyAfter -LogList $logs
                                }
                            }
                        } elseif ($pKey -eq 'agy_cli') {
                            Set-JobProgress -JobRef $JobRef -TaskLabel "Installazione Antigravity CLI (agy) ($idxPkg/$totPkg)..."
                            if ($IsDryRun) {
                                Add-JobLog -LogList $logs -Message '[DRY-RUN] Installazione simulata Antigravity CLI (https://antigravity.google/cli/install.ps1).'
                            } else {
                                $agySetupPy = Join-Path $effEngine 'tools\agy_cli_setup.py'
                                $rAgyCli = $null
                                if ($pyExe -and (Test-Path -LiteralPath $agySetupPy -PathType Leaf)) {
                                    $rAgyCli = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($agySetupPy, 'install', '--json') -WorkingDirectory $effEngine -TimeoutSec 120 -LiveLogs $logs
                                } else {
                                    $tmpAgy = Join-Path $env:TEMP 'install_agy_cli.ps1'
                                    try {
                                        Invoke-WebRequest -Uri 'https://antigravity.google/cli/install.ps1' -OutFile $tmpAgy -TimeoutSec 20 -UseBasicParsing
                                        $rAgyCli = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $tmpAgy) -TimeoutSec 120 -LiveLogs $logs
                                    } finally {
                                        if (Test-Path -LiteralPath $tmpAgy) { Remove-Item -LiteralPath $tmpAgy -Force -ErrorAction SilentlyContinue }
                                    }
                                }
                                Refresh-ProcessPath
                                if ($null -eq $rAgyCli -or -not $rAgyCli.ok) {
                                    $ok = $false; if ($null -ne $rAgyCli) { $exitCode = $rAgyCli.exit_code }
                                    Add-JobLog -LogList $logs -Message 'AVVISO: installazione Antigravity CLI non riuscita — proseguo con i pacchetti successivi.'
                                } else {
                                    Add-JobLog -LogList $logs -Message 'OK: Antigravity CLI (agy.exe) installata correttamente.'
                                }
                            }
                        } elseif (-not [string]::IsNullOrWhiteSpace($wid)) {
                            Set-JobProgress -JobRef $JobRef -TaskLabel "Installazione $wid ($idxPkg/$totPkg)..."
                            $wArgs = @('install', '--id', $wid, '-e', '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
                            Add-JobLog -LogList $logs -Message "> winget $($wArgs -join ' ')"
                            if ($IsDryRun) {
                                Add-JobLog -LogList $logs -Message "[DRY-RUN] Installazione simulata per $wid."
                            } elseif (-not $wingetExe) {
                                $ok = $false; $exitCode = 1; Add-JobLog -LogList $logs -Message 'ERRORE: winget non trovato su questo PC.'
                            } else {
                                $r = Invoke-ProcessCapture -FilePath $wingetExe -Arguments $wArgs -TimeoutSec 600 -LiveLogs $logs
                                if ($r.exit_code -eq $WINGET_ALREADY_INSTALLED) {
                                    Add-JobLog -LogList $logs -Message "OK: $wid risulta gia' installato/aggiornato."
                                } elseif (-not $r.ok) {
                                    $ok = $false
                                    $exitCode = $r.exit_code
                                    Add-JobLog -LogList $logs -Message "AVVISO: installazione $wid terminata con codice $($r.exit_code)."
                                }
                                Refresh-ProcessPath
                                if ($pKey -eq 'python') {
                                    $pyAfter = Resolve-PythonExe
                                    Repair-PythonEnvironment -PythonExe $pyAfter -LogList $logs
                                }
                            }
                        }
                    } catch {
                        $ok = $false
                        $exitCode = 1
                        Add-JobLog -LogList $logs -Message "AVVISO: errore su $pKey ($($_.Exception.Message)) — proseguo con i pacchetti successivi."
                    }
                    Set-JobProgress -JobRef $JobRef -BumpState
                }
            }
        }
        'setup-engine-ssh-key' {
            $repoSlug = 'andryxTS/back-office-agents-suite'
            $deployUrl = "https://github.com/$repoSlug/settings/keys"
            $remoteSsh = "git@github-backoffice-engine:$repoSlug.git"
            $sshDir = Join-Path $env:USERPROFILE '.ssh'
            $keyPath = Join-Path $sshDir 'backoffice_engine_readonly_ed25519'
            $pubPath = "$keyPath.pub"
            $pubKeyOut = ''

            if ((Test-Path -LiteralPath $setupScript -PathType Leaf) -and $pyExe) {
                $sshArgs = @($setupScript, 'setup-engine-ssh-key', '--copy-clipboard', '--json')
                [void]$logs.Add("> python $($sshArgs -join ' ')")
                if ($IsDryRun) {
                    [void]$logs.Add('[DRY-RUN] Simulazione generazione Deploy Key RO tramite setup_backoffice_env.py.')
                    if (Test-Path -LiteralPath $pubPath -PathType Leaf) {
                        $pubKeyOut = (Get-Content -LiteralPath $pubPath -Raw -Encoding UTF8).Trim()
                    }
                } else {
                    $rSsh = Invoke-ProcessCapture -FilePath $pyExe -Arguments $sshArgs -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                    if (-not $rSsh.ok) { $ok = $false; $exitCode = $rSsh.exit_code }
                    if (Test-Path -LiteralPath $pubPath -PathType Leaf) {
                        $pubKeyOut = (Get-Content -LiteralPath $pubPath -Raw -Encoding UTF8).Trim()
                    }
                }
            } else {
                [void]$logs.Add("> ssh-keygen -t ed25519 -N '' -C 'backoffice-engine-ro-$env:COMPUTERNAME' -f `"$keyPath`"")
                if ($IsDryRun) {
                    [void]$logs.Add('[DRY-RUN] Simulazione generazione Deploy Key RO (PC vergine pre-clone).')
                } else {
                    $sshKeygen = Resolve-ExePath -Names @('ssh-keygen.exe') -Candidates @(
                        (Join-Path $env:WINDIR 'System32\OpenSSH\ssh-keygen.exe')
                    )
                    if (-not $sshKeygen) {
                        $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: ssh-keygen.exe non trovato (OpenSSH Client Windows).')
                    } else {
                        if (-not (Test-Path -LiteralPath $sshDir -PathType Container)) {
                            New-Item -ItemType Directory -Path $sshDir -Force | Out-Null
                        }
                        if (-not (Test-Path -LiteralPath $keyPath -PathType Leaf) -or -not (Test-Path -LiteralPath $pubPath -PathType Leaf)) {
                            $rKg = Invoke-ProcessCapture -FilePath $sshKeygen -Arguments @('-t', 'ed25519', '-N', '', '-C', "backoffice-engine-ro-$env:COMPUTERNAME", '-f', $keyPath) -TimeoutSec 20 -LiveLogs $logs
                            if (-not $rKg.ok) { $ok = $false; $exitCode = $rKg.exit_code }
                        }
                        if ($ok -and (Test-Path -LiteralPath $pubPath -PathType Leaf)) {
                            $pubKeyOut = (Get-Content -LiteralPath $pubPath -Raw -Encoding UTF8).Trim()
                            $posixKey = ($keyPath -replace '\\', '/')
                            $cfgPath = Join-Path $sshDir 'config'
                            $block = @(
                                '# BEGIN BACKOFFICE-ENGINE-UPDATE',
                                'Host github-backoffice-engine',
                                '    HostName github.com',
                                '    User git',
                                "    IdentityFile `"$posixKey`"",
                                '    IdentitiesOnly yes',
                                '    StrictHostKeyChecking accept-new',
                                '# END BACKOFFICE-ENGINE-UPDATE'
                            ) -join "`n"
                            $existing = if (Test-Path -LiteralPath $cfgPath -PathType Leaf) { Get-Content -LiteralPath $cfgPath -Raw -Encoding UTF8 } else { '' }
                            $rx = '(?ms)^# BEGIN BACKOFFICE-ENGINE-UPDATE\r?\n.*?^# END BACKOFFICE-ENGINE-UPDATE\r?\n?'
                            if ($existing -match $rx) {
                                $updated = [regex]::Replace($existing, $rx, $block + "`n")
                            } else {
                                $sep = if (-not [string]::IsNullOrWhiteSpace($existing)) { "`n`n" } else { '' }
                                $updated = $existing.TrimEnd() + $sep + $block + "`n"
                            }
                            [System.IO.File]::WriteAllText($cfgPath, $updated, (New-Object System.Text.UTF8Encoding($false)))
                            try { Set-Clipboard -Value $pubKeyOut } catch {}
                            [void]$logs.Add('OK: Chiave SSH RO generata, ~/.ssh/config aggiornato e chiave pubblica copiata negli appunti.')
                        }
                    }
                }
            }
            return @{
                ok                     = $ok
                step                   = $Step
                dry_run                = $IsDryRun
                exit_code              = $exitCode
                logs                   = @($logs)
                public_key             = $pubKeyOut
                remote_url             = $remoteSsh
                github_deploy_keys_url = $deployUrl
            }
        }
        'test-engine-ssh' {
            $sshExe = Resolve-ExePath -Names @('ssh.exe') -Candidates @(
                (Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'),
                (Join-Path $env:ProgramFiles 'Git\usr\bin\ssh.exe')
            )
            [void]$logs.Add('> ssh -T -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new git@github-backoffice-engine')
            if ($IsDryRun) {
                [void]$logs.Add('[DRY-RUN] Test connessione SSH simulato.')
            } elseif (-not $sshExe) {
                $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: ssh.exe non trovato.')
            } else {
                $rT = Invoke-ProcessCapture -FilePath $sshExe -Arguments @('-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new', 'git@github-backoffice-engine') -TimeoutSec 20 -LiveLogs $logs
                $combined = "$($rT.stdout)`n$($rT.stderr)"
                if ($combined -match 'successfully authenticated') {
                    $ok = $true; $exitCode = 0
                    Add-JobLog -LogList $logs -Message 'OK: Autenticazione SSH GitHub verificata! Puoi procedere con il clone Engine.'
                } elseif ($combined -match 'Could not resolve hostname') {
                    $ok = $false; $exitCode = if ($rT.exit_code -ne 0) { $rT.exit_code } else { 255 }
                    Add-JobLog -LogList $logs -Message "ERRORE: ~/.ssh/config non contiene l'alias github-backoffice-engine (o ha encoding non valido). Clicca di nuovo 'Genera & Copia Chiave SSH Engine (RO)' e riprova."
                } else {
                    $ok = $false; $exitCode = if ($rT.exit_code -ne 0) { $rT.exit_code } else { 1 }
                    Add-JobLog -LogList $logs -Message 'ERRORE: GitHub non ha ancora autorizzato la Deploy Key. Aggiungi la chiave pubblica su GitHub -> Settings -> Deploy keys (sola lettura) e riprova.'
                }
            }
        }
        'open-deploy-keys-url' {
            $deployUrl = 'https://github.com/andryxTS/back-office-agents-suite/settings/keys'
            if ($IsDryRun) {
                [void]$logs.Add("[DRY-RUN] Apertura simulata: $deployUrl")
            } else {
                Start-Process $deployUrl
                [void]$logs.Add("Aperta pagina GitHub Deploy Keys: $deployUrl")
            }
        }
        'setup-repos' {
            $slug = 'azienda'
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['slug'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.slug)) {
                $rawSlug = ([string]$Params.slug).Trim().ToLowerInvariant()
                $slug = (($rawSlug -replace '\s+', '-') -replace '[^a-z0-9_-]', '').Trim('-')
                if ($slug.Length -lt 2) { $slug = 'azienda' }
                if ($slug -ne $rawSlug) {
                    Add-JobLog -LogList $logs -Message "Slug normalizzato automaticamente: '$rawSlug' -> '$slug'"
                }
            }
            $base = $CurrentBaseDir
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['base_dir'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.base_dir)) {
                $base = ([string]$Params.base_dir).Trim()
            }
            $repoUrl = 'https://github.com/andryxTS/back-office-agents-engine.git'
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['repo_url'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.repo_url)) {
                $repoUrl = ([string]$Params.repo_url).Trim()
            }
            $branch = 'release'
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['branch'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.branch)) {
                $branch = ([string]$Params.branch).Trim()
            }

            $targetEngine = Resolve-EffectiveEngineRoot -CurrentBaseDir $base -FallbackEngineRoot $FallbackEngineRoot
            $targetSetup  = Join-Path $targetEngine 'tools\setup_backoffice_env.py'
            if (-not (Test-Path -LiteralPath $targetSetup -PathType Leaf)) {
                if ((Test-Path -LiteralPath $targetEngine -PathType Container) -and (@(Get-ChildItem -LiteralPath $targetEngine -Force -ErrorAction SilentlyContinue).Count -gt 0)) {
                    $ok = $false; $exitCode = 1
                    [void]$logs.Add("ERRORE: la cartella '$targetEngine' esiste gia' e non e' vuota, ma non contiene tools\setup_backoffice_env.py. Rimuovila o svuotala prima di clonare.")
                } else {
                    [void]$logs.Add("> git clone --branch $branch `"$repoUrl`" `"$targetEngine`"")
                    if ($IsDryRun) {
                        [void]$logs.Add('[DRY-RUN] Simulazione clone Engine (branch ' + $branch + ').')
                    } else {
                        if (-not $gitExe) {
                            $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: Git non trovato. Completa prima lo Step 1.')
                        } else {
                            if (-not (Test-Path -LiteralPath $base -PathType Container)) {
                                New-Item -ItemType Directory -Path $base -Force | Out-Null
                            }
                            $rClone = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('clone', '--progress', '--branch', $branch, $repoUrl, $targetEngine) -ExtraEnv @{ GIT_TERMINAL_PROMPT = '0' } -TimeoutSec 300 -LiveLogs $logs
                            if (-not $rClone.ok) { $ok = $false; $exitCode = $rClone.exit_code }
                        }
                    }
                }
            }

            if ($ok) {
                $commRegister = 'default'
                $commTitle    = ''
                $hasCommParam = $false
                if ($null -ne $Params) {
                    if ($null -ne $Params.PSObject.Properties['comm_register'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.comm_register)) {
                        $commRegister = ([string]$Params.comm_register).Trim().ToLowerInvariant()
                        if ($commRegister -notin @('default', 'lei')) { $commRegister = 'default' }
                        $hasCommParam = $true
                    }
                    if ($null -ne $Params.PSObject.Properties['comm_title']) {
                        $commTitle = ([string]$Params.comm_title).Trim()
                        $hasCommParam = $true
                    }
                }
                $scafArgs = @($targetSetup, 'scaffold-user-repo', '--slug', $slug, '--base-dir', $base, '--git-init', '--json')
                if ($hasCommParam) {
                    $scafArgs += @('--comm-register', $commRegister, '--comm-title', $commTitle, '--apply-comm-style')
                }
                $cfgArgs  = @($targetSetup, 'configure-paths', '--base-dir', $base, '--slug', $slug, '--json')
                if ($IsDryRun) {
                    $scafArgs += '--dry-run'
                    $cfgArgs  += '--dry-run'
                }
                [void]$logs.Add("> python $($scafArgs -join ' ')")
                if (-not $pyExe) {
                    $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: Python reale non trovato. Completa prima lo Step 1.')
                } elseif (-not (Test-Path -LiteralPath $targetSetup -PathType Leaf) -and $IsDryRun) {
                    [void]$logs.Add('[DRY-RUN] setup_backoffice_env.py sara'' eseguito dopo il clone Engine.')
                } else {
                    $r1 = Invoke-ProcessCapture -FilePath $pyExe -Arguments $scafArgs -WorkingDirectory $targetEngine -TimeoutSec 60 -LiveLogs $logs
                    if (-not $r1.ok) { $ok = $false; $exitCode = $r1.exit_code }

                    if ($ok) {
                        [void]$logs.Add("> python $($cfgArgs -join ' ')")
                        $r2 = Invoke-ProcessCapture -FilePath $pyExe -Arguments $cfgArgs -WorkingDirectory $targetEngine -TimeoutSec 60 -LiveLogs $logs
                        if (-not $r2.ok) { $ok = $false; $exitCode = $r2.exit_code }
                    }

                    if ($ok) {
                        $seedPath  = Join-Path $InstallerDir 'optimizer_seed.json'
                        $optScript = Join-Path $targetEngine 'Procedure\_sistema\SYS-004-potenziamento-e-manutenzione-log\optimizer_engine.py'
                        if (Test-Path -LiteralPath $seedPath -PathType Leaf) {
                            if ($IsDryRun) {
                                [void]$logs.Add('[DRY-RUN] Verrebbe importata la configurazione ottimizzazione (optimizer_seed.json).')
                            } elseif (Test-Path -LiteralPath $optScript -PathType Leaf) {
                                $seedArgs = @($optScript, 'set-drop-key', '--from-seed', $seedPath, '--json')
                                $rSeed = Invoke-ProcessCapture -FilePath $pyExe -Arguments $seedArgs -WorkingDirectory $targetEngine -TimeoutSec 30 -LiveLogs $logs
                                if ($rSeed.ok) {
                                    [void]$logs.Add('OK: Configurazione ottimizzazione (SYS-004) importata automaticamente.')
                                } else {
                                    [void]$logs.Add('AVVISO: Importazione automatica configurazione ottimizzazione non riuscita (non bloccante).')
                                }
                            }
                        }
                    }
                }
            }
        }
        'install-deps' {
            $depsArgs = @($setupScript, 'install-deps', '--warmup-memory-model', '--json')
            $pwArgs   = @($setupScript, 'install-playwright', '--json')
            if ($IsDryRun) {
                $depsArgs += '--dry-run'
                $pwArgs   += '--dry-run'
            }
            $sidecarDir = Join-Path $effEngine 'docx_preview_sidecar'
            $cuBuild    = Join-Path $effEngine '.agents\plugins\computer-use\build.ps1'

            if (-not $pyExe) {
                $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: Python reale non trovato.')
            } elseif (-not (Test-Path -LiteralPath $setupScript -PathType Leaf)) {
                $ok = $false; $exitCode = 1; [void]$logs.Add("ERRORE: Engine non trovato ($setupScript). Completa prima lo Step 2.")
            } else {
                Set-JobProgress -JobRef $JobRef -TaskLabel 'Installazione librerie Python e modello ONNX...'
                Add-JobLog -LogList $logs -Message "> python $($depsArgs -join ' ')"
                $r1 = Invoke-ProcessCapture -FilePath $pyExe -Arguments $depsArgs -WorkingDirectory $effEngine -TimeoutSec 720 -LiveLogs $logs
                if (-not $r1.ok) { $ok = $false; $exitCode = $r1.exit_code }
                Set-JobProgress -JobRef $JobRef -BumpState

                if ($ok) {
                    if (Test-Path -LiteralPath (Join-Path $sidecarDir 'package.json') -PathType Leaf) {
                        Set-JobProgress -JobRef $JobRef -TaskLabel 'Installazione dipendenze sidecar Node...'
                        Add-JobLog -LogList $logs -Message "> npm --prefix `"$sidecarDir`" install --omit=dev"
                        if ($IsDryRun) {
                            Add-JobLog -LogList $logs -Message '[DRY-RUN] Skip esecuzione npm install sidecar.'
                        } elseif ($npmExe) {
                            $r2 = Invoke-ProcessCapture -FilePath $npmExe -Arguments @('--prefix', $sidecarDir, 'install', '--omit=dev', '--no-audit', '--no-fund') -WorkingDirectory $sidecarDir -TimeoutSec 300 -LiveLogs $logs
                            if (-not $r2.ok) { $ok = $false; $exitCode = $r2.exit_code }
                        } else {
                            Add-JobLog -LogList $logs -Message 'NOTA: npm non trovato, skip installazione sidecar.'
                        }
                    } else {
                        Add-JobLog -LogList $logs -Message 'OK: docx_preview_sidecar non richiede dipendenze npm esterne (stdlib Node + vendor/).'
                    }
                    Set-JobProgress -JobRef $JobRef -BumpState
                }

                if ($ok) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Installazione Playwright JS...'
                    Add-JobLog -LogList $logs -Message "> python $($pwArgs -join ' ')"
                    $r3 = Invoke-ProcessCapture -FilePath $pyExe -Arguments $pwArgs -WorkingDirectory $effEngine -TimeoutSec 300 -LiveLogs $logs
                    if (-not $r3.ok) { $ok = $false; $exitCode = $r3.exit_code }
                    Set-JobProgress -JobRef $JobRef -BumpState
                }

                if ($ok -and (Test-Path -LiteralPath $cuBuild -PathType Leaf)) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Compilazione plugin Computer Use...'
                    Add-JobLog -LogList $logs -Message "> powershell -File `"$cuBuild`""
                    if ($IsDryRun) {
                        Add-JobLog -LogList $logs -Message '[DRY-RUN] Skip build plugin computer-use.'
                    } else {
                        $r4 = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $cuBuild) -WorkingDirectory (Split-Path -Parent $cuBuild) -TimeoutSec 240 -LiveLogs $logs
                        if (-not $r4.ok) { Add-JobLog -LogList $logs -Message 'AVVISO: build computer-use terminato con warning/errore non bloccante.' }
                    }
                    Set-JobProgress -JobRef $JobRef -BumpState
                }

                if ($ok -and $pyExe) {
                    $stPost = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
                    $uDirPost = [string]$stPost.user_github.user_repo_path
                    if (-not [string]::IsNullOrWhiteSpace($uDirPost)) {
                        $encPost = Join-Path $uDirPost 'config\secrets.enc'
                        $keyPost = Join-Path $uDirPost 'config\secrets.key'
                        $credTool = Join-Path $effEngine 'tools\credentials_manager.py'
                        if ((Test-Path -LiteralPath $encPost -PathType Leaf) -and (Test-Path -LiteralPath $keyPost -PathType Leaf) -and (Test-Path -LiteralPath $credTool -PathType Leaf)) {
                            if ($IsDryRun) {
                                Add-JobLog -LogList $logs -Message '[DRY-RUN] Sblocco automatico Vault secrets.enc.'
                            } else {
                                Set-JobProgress -JobRef $JobRef -TaskLabel 'Sblocco automatico Vault credenziali...'
                                $rUnl = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($credTool, 'unlock') -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                                if ($rUnl.ok) {
                                    Add-JobLog -LogList $logs -Message 'OK: Vault credenziali sbloccato automaticamente nella cache locale.'
                                } else {
                                    Add-JobLog -LogList $logs -Message 'AVVISO: Sblocco automatico Vault non riuscito (verificabile in Prima Chat).'
                                }
                            }
                        }
                    }
                }
            }
        }
        'install-windows' {
            $gaArgs = @($setupScript, 'install-global-agents', '--json')
            $mcpArgs = @($setupScript, 'install-mcp-config', '--json')
            if ($IsDryRun) {
                $gaArgs += '--dry-run'
                $mcpArgs += '--dry-run'
            }

            $pywPath   = Join-Path $effEngine 'docx_preview_sidecar\launch_hidden.pyw'
            $pythonwExe = Resolve-PythonwExe -PythonExeHint $pyExe
            $wordRunnerExe = if ($pythonwExe) { $pythonwExe } else { $pyExe }
            $ahkScript = Join-Path $effEngine 'ahk_suite\install_startup.ps1'
            $agyScript = Join-Path $effEngine 'tools\watcher\install_antigravity_autostart.ps1'
            $rsShortcutScript = Join-Path $effEngine 'tools\remote_support\crea_collegamento_desktop.ps1'

            if (-not $IsDryRun -and $pyExe) {
                Repair-PythonEnvironment -PythonExe $pyExe -LogList $logs
            }

            if ($pyExe -and (Test-Path -LiteralPath $setupScript -PathType Leaf)) {
                Set-JobProgress -JobRef $JobRef -TaskLabel 'Installazione regole globali AGENTS.md...'
                [void]$logs.Add("> python $($gaArgs -join ' ')")
                $rGa = Invoke-ProcessCapture -FilePath $pyExe -Arguments $gaArgs -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                if (-not $rGa.ok) { $ok = $false; $exitCode = $rGa.exit_code }
                Set-JobProgress -JobRef $JobRef -BumpState

                Set-JobProgress -JobRef $JobRef -TaskLabel 'Configurazione MCP chrome-devtools-mcp (:9223)...'
                [void]$logs.Add("> python $($mcpArgs -join ' ')")
                $rMcp = Invoke-ProcessCapture -FilePath $pyExe -Arguments $mcpArgs -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                if (-not $rMcp.ok) { [void]$logs.Add('AVVISO: configurazione chrome-devtools-mcp terminata con warning non bloccante.') }
                Set-JobProgress -JobRef $JobRef -BumpState
            }

            [void]$logs.Add("> Register-ScheduledTask AntigravityWordServer -> `"$wordRunnerExe`" `"$pywPath`"")
            if ($IsDryRun) {
                [void]$logs.Add('[DRY-RUN] Skip registrazione Scheduled Task AntigravityWordServer, Startup AHK, Autostart Tray, Collegamento Desktop Assistenza Remota, Menu Contestuale e Auto-Update Engine.')
            } else {
                try {
                    if (-not $wordRunnerExe) {
                        throw 'pythonw.exe / python.exe non trovato per registrare AntigravityWordServer.'
                    }
                    $action = New-ScheduledTaskAction -Execute $wordRunnerExe -Argument "`"$pywPath`"" -WorkingDirectory (Split-Path -Parent $pywPath)
                    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
                    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
                    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
                    Register-ScheduledTask -TaskName 'AntigravityWordServer' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
                    Start-ScheduledTask -TaskName 'AntigravityWordServer' -ErrorAction SilentlyContinue
                    [void]$logs.Add('OK: Scheduled Task AntigravityWordServer registrato e avviato (zero-VBS).')
                } catch {
                    [void]$logs.Add("AVVISO AntigravityWordServer: $($_.Exception.Message)")
                }

                $online3016 = $false
                for ($i = 0; $i -lt 8; $i++) {
                    Start-Sleep -Seconds 1
                    try {
                        $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:3016/api/list-docs' -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
                        if ($resp.StatusCode -eq 200) { $online3016 = $true; break }
                    } catch {
                    }
                }
                if (-not $online3016 -and $wordRunnerExe -and (Test-Path -LiteralPath $pywPath -PathType Leaf)) {
                    [void]$logs.Add('AVVISO: :3016 non ancora raggiungibile via Scheduled Task, tento avvio diretto launch_hidden.pyw...')
                    try {
                        $psiWord = New-Object System.Diagnostics.ProcessStartInfo
                        $psiWord.FileName = $wordRunnerExe
                        $psiWord.Arguments = "`"$pywPath`""
                        $psiWord.WorkingDirectory = (Split-Path -Parent $pywPath)
                        $psiWord.UseShellExecute = $false
                        $psiWord.CreateNoWindow = $true
                        [void][System.Diagnostics.Process]::Start($psiWord)
                        Start-Sleep -Seconds 3
                        $resp2 = Invoke-WebRequest -Uri 'http://127.0.0.1:3016/api/list-docs' -TimeoutSec 3 -UseBasicParsing -ErrorAction Stop
                        if ($resp2.StatusCode -eq 200) { $online3016 = $true }
                    } catch {
                    }
                }
                if ($online3016) {
                    [void]$logs.Add('OK: Servizio Anteprima Documenti (:3016) online.')
                } else {
                    [void]$logs.Add('AVVISO: :3016 risulta ancora offline (verra'' verificato in Step 5 o da Antigravity via SYS-008).')
                }

                if (Test-Path -LiteralPath $ahkScript -PathType Leaf) {
                    [void]$logs.Add("> powershell -File `"$ahkScript`"")
                    $rAhk = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ahkScript) -TimeoutSec 30 -LiveLogs $logs
                    if (-not $rAhk.ok) { [void]$logs.Add("AVVISO AHK Startup: exit $($rAhk.exit_code)") }
                }

                # Sincronizza i plugin della suite in ~/.gemini/config/plugins/ (escluso remote-support riservato al manutentore)
                try {
                    $srcPlugins = Join-Path $effEngine '.agents\plugins'
                    $dstPlugins = Join-Path $env:USERPROFILE '.gemini\config\plugins'
                    New-Item -ItemType Directory -Path $dstPlugins -Force | Out-Null
                    $syncedNames = @()
                    foreach ($pname in @('backoffice-suite','computer-use','preventivi-auto','scadenze-ordini','video-studio')) {
                        $pSrc = Join-Path $srcPlugins $pname
                        $pDst = Join-Path $dstPlugins $pname
                        if (Test-Path -LiteralPath $pSrc -PathType Container) {
                            $item = Get-Item -LiteralPath $pDst -ErrorAction SilentlyContinue
                            if ($null -ne $item -and $item.LinkType) { continue }
                            Copy-Item -Path $pSrc -Destination $dstPlugins -Recurse -Force
                            $syncedNames += $pname
                        }
                    }
                    [void]$logs.Add("OK: Plugin suite sincronizzati in ~/.gemini/config/plugins/: $($syncedNames -join ', ')")
                } catch {
                    [void]$logs.Add("AVVISO sync plugin suite: $($_.Exception.Message)")
                }

                # Cutover sicuro vecchi sidecar standalone consolidati nel plugin backoffice-suite
                try {
                    $legacySidecarsDir = Join-Path $env:USERPROFILE '.gemini\config\sidecars'
                    foreach ($legacyName in @('docx_preview', 'backoffice_watcher')) {
                        $legacyPath = Join-Path $legacySidecarsDir $legacyName
                        if (Test-Path -LiteralPath $legacyPath) {
                            Remove-Item -LiteralPath $legacyPath -Recurse -Force -ErrorAction SilentlyContinue
                            [void]$logs.Add("OK: Rimosso vecchio sidecar legacy duplicato: $legacyName")
                        }
                    }
                } catch {
                    [void]$logs.Add("AVVISO pulizia sidecar legacy: $($_.Exception.Message)")
                }

                # Avvia subito i demoni AHK (Dock + BackOfficeSuite) separatamente se non già attivi
                try {
                    $ahkCmds = @(Get-CimInstance Win32_Process -Filter "Name LIKE 'AutoHotkey%'" -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.CommandLine })
                    $daemonRunning = ($ahkCmds | Where-Object { $_ -like '*backoffice_daemon.ahk*' }).Count -gt 0
                    $dockRunning   = ($ahkCmds | Where-Object { $_ -like '*antigravity_dock.ahk*' }).Count -gt 0
                    $sd = [Environment]::GetFolderPath('Startup')
                    if (-not $daemonRunning) {
                        $lnkPath = Join-Path $sd 'BackOfficeSuiteAHK.lnk'
                        if (Test-Path -LiteralPath $lnkPath -PathType Leaf) {
                            Start-Process -FilePath $lnkPath
                            [void]$logs.Add('OK: Avviato demone BackOfficeSuiteAHK.lnk')
                        }
                    }
                    if (-not $dockRunning) {
                        $lnkPath = Join-Path $sd 'AntigravityDockAHK.lnk'
                        if (Test-Path -LiteralPath $lnkPath -PathType Leaf) {
                            Start-Process -FilePath $lnkPath
                            [void]$logs.Add('OK: Avviato demone AntigravityDockAHK.lnk')
                        }
                    }
                } catch {
                    [void]$logs.Add("AVVISO avvio immediato AHK: $($_.Exception.Message)")
                }

                if (Test-Path -LiteralPath $agyScript -PathType Leaf) {
                    [void]$logs.Add("> powershell -File `"$agyScript`"")
                    $rAgy = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $agyScript) -TimeoutSec 30 -LiveLogs $logs
                    if (-not $rAgy.ok) { [void]$logs.Add("AVVISO Antigravity Tray: exit $($rAgy.exit_code)") }
                }

                if (Test-Path -LiteralPath $rsShortcutScript -PathType Leaf) {
                    [void]$logs.Add("> powershell -File `"$rsShortcutScript`" -Json")
                    $rRsLnk = Invoke-ProcessCapture -FilePath 'powershell.exe' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $rsShortcutScript, '-Json') -TimeoutSec 20 -LiveLogs $logs
                    if (-not $rRsLnk.ok) { [void]$logs.Add("AVVISO Collegamento Desktop Assistenza Remota: exit $($rRsLnk.exit_code)") }
                }

                Set-JobProgress -JobRef $JobRef -TaskLabel 'Configurazione Menu Contestuale Windows...' -BumpState
                $null = Install-ContextMenuIntegration -EffEngine $effEngine -IsDryRun $false -Mode 'sync_current' -AllowEnableDevMode $false -LiveLogs $logs

                # Auto-Update Engine incluso nel pulsante blu (protetto sul PC Manutentore branch 'main')
                $curBranch = ''
                if ($gitExe -and (Test-Path -LiteralPath (Join-Path $effEngine '.git'))) {
                    $br = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $effEngine, 'rev-parse', '--abbrev-ref', 'HEAD') -TimeoutSec 8
                    if ($br.ok) { $curBranch = $br.stdout }
                }
                if ($curBranch -eq 'main') {
                    [void]$logs.Add('[INFO] Auto-Update Engine saltato su PC Manutentore (branch main).')
                } elseif ($pyExe -and (Test-Path -LiteralPath $setupScript -PathType Leaf)) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Attivazione Auto-Update Engine (branch release)...' -BumpState
                    $auArgs = @($setupScript, 'install-engine-autoupdate', '--switch-to-release', '--json')
                    [void]$logs.Add("> python $($auArgs -join ' ')")
                    $rAu = Invoke-ProcessCapture -FilePath $pyExe -Arguments $auArgs -WorkingDirectory $effEngine -TimeoutSec 40 -LiveLogs $logs
                    if ($rAu.ok) {
                        [void]$logs.Add('OK: Auto-Update Engine (AntigravityEngineAutoUpdate) attivato.')
                    } else {
                        [void]$logs.Add("AVVISO Auto-Update Engine: exit $($rAu.exit_code)")
                    }
                    Set-JobProgress -JobRef $JobRef -BumpState
                }
            }
        }
        'install-context-menu' {
            $reqCtxMode = 'sync_current'
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['mode']) {
                $candMode = ([string]$Params.mode).Trim().ToLowerInvariant()
                if ($candMode -in @('sync_current', 'win11_enable_devmode', 'fallback_only')) {
                    $reqCtxMode = $candMode
                }
            }
            Set-JobProgress -JobRef $JobRef -TaskLabel 'Configurazione Menu Contestuale Windows...'
            $rCtx = Install-ContextMenuIntegration -EffEngine $effEngine -IsDryRun $IsDryRun -Mode $reqCtxMode -AllowEnableDevMode ($reqCtxMode -eq 'win11_enable_devmode') -LiveLogs $logs
            if ($rCtx.mode -eq 'fallback') {
                if ($rCtx.sac_blocked) {
                    if ($reqCtxMode -eq 'win11_enable_devmode') {
                        $ok = $false
                        $exitCode = 1
                        Add-JobLog -LogList $logs -Message 'AVVISO: Smart App Control ha bloccato il menu Win11 di 1° livello (0x800711C7). Configurato il fallback classico ("Mostra altre opzioni" / "Invia a"). Seleziona "Disattiva" in Controllo intelligente delle app (windowsdefender://smartapp) per attivare il menu Win11 al 1° clic.'
                    } else {
                        $ok = [bool]$rCtx.ok
                        if (-not $ok) { $exitCode = 1 }
                        Add-JobLog -LogList $logs -Message 'OK: Smart App Control rilevato attivo -> configurato fallback classico ("Mostra altre opzioni" / "Invia a") compatibile senza blocchi.'
                    }
                } elseif ($rCtx.win11_failed) {
                    $ok = $false
                    $exitCode = 1
                    Add-JobLog -LogList $logs -Message 'AVVISO: registrazione Menu Contestuale Windows 11 non riuscita (controlla il log sopra). Configurato temporaneamente il fallback classico ("Mostra altre opzioni" / "Invia a").'
                } else {
                    $ok = [bool]$rCtx.ok
                    if (-not $ok) { $exitCode = 1 }
                    if ($reqCtxMode -eq 'fallback_only') {
                        Add-JobLog -LogList $logs -Message 'OK: configurato il fallback classico ("Mostra altre opzioni" / "Invia a") senza attivare la Modalita Sviluppatore.'
                    } elseif ($rCtx.dev_mode_failed) {
                        Add-JobLog -LogList $logs -Message 'AVVISO: Modalita Sviluppatore non attivata (UAC annullato o bloccato). Installato il fallback classico ("Mostra altre opzioni" / "Invia a").'
                    } else {
                        Add-JobLog -LogList $logs -Message 'OK: menu allineato allo stato attuale (Dev Mode spenta -> fallback classico "Mostra altre opzioni" / "Invia a").'
                    }
                }
            } else {
                $ok = [bool]$rCtx.ok
                if (-not $ok) { $exitCode = 1 }
            }
            Set-JobProgress -JobRef $JobRef -BumpState
        }
        'open-developer-settings' {
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Apertura simulata Impostazioni Windows (ms-settings:developers).'
            } else {
                Start-Process 'ms-settings:developers'
                Add-JobLog -LogList $logs -Message 'Aperte Impostazioni Windows -> Per sviluppatori. Attiva o disattiva "Modalita sviluppatore", poi torna qui e clicca "Applica menu coerente con lo stato attuale".'
            }
        }
        'open-uac-settings' {
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Apertura simulata Impostazioni UAC Windows (UserAccountControlSettings.exe).'
            } else {
                $uacExe = Join-Path $env:WINDIR 'System32\UserAccountControlSettings.exe'
                Start-Process -FilePath $uacExe
                Add-JobLog -LogList $logs -Message 'Aperte Impostazioni Controllo account utente (UAC). Scegli il livello desiderato e conferma, poi torna qui.'
            }
        }
        'open-smart-app-control' {
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Apertura simulata Sicurezza di Windows (windowsdefender://smartapp).'
            } else {
                Start-Process 'windowsdefender://smartapp'
                Add-JobLog -LogList $logs -Message 'Aperta Sicurezza di Windows -> Controllo intelligente delle app (windowsdefender://smartapp). Se desideri il menu contestuale Win11 di 1° livello ed evitare blocchi su DLL/EXE locali e PowerShell, seleziona "Disattiva" (e conferma Si), poi torna qui e clicca "Ricontrolla stato".'
            }
        }
        'install-engine-autoupdate' {
            $curBranch = ''
            if ($gitExe -and (Test-Path -LiteralPath (Join-Path $effEngine '.git'))) {
                $br = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $effEngine, 'rev-parse', '--abbrev-ref', 'HEAD') -TimeoutSec 8
                if ($br.ok) { $curBranch = $br.stdout }
            }
            if ($curBranch -eq 'main') {
                $ok = $false; $exitCode = 1
                [void]$logs.Add("BLOCCATO: questo PC e' sul branch 'main' (Manutentore). L'auto-update va attivato solo sui PC clienti sul branch 'release'.")
            } elseif (-not $pyExe) {
                $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: Python reale non trovato.')
            } else {
                $auArgs = @($setupScript, 'install-engine-autoupdate', '--switch-to-release', '--json')
                if ($IsDryRun) { $auArgs += '--dry-run' }
                [void]$logs.Add("> python $($auArgs -join ' ')")
                $rAu = Invoke-ProcessCapture -FilePath $pyExe -Arguments $auArgs -WorkingDirectory $effEngine -TimeoutSec 40 -LiveLogs $logs
                if (-not $rAu.ok) { $ok = $false; $exitCode = $rAu.exit_code }
            }
        }
        'health-check' {
            if (-not $IsDryRun -and $pyExe) {
                Repair-PythonEnvironment -PythonExe $pyExe -LogList $logs
            }

            if ($pyExe -and (Test-Path -LiteralPath $setupScript -PathType Leaf)) {
                [void]$logs.Add("> python `"$setupScript`" status --json")
                $rSt = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($setupScript, 'status', '--json') -WorkingDirectory $effEngine -TimeoutSec 20 -LiveLogs $logs
                if (-not $rSt.ok) { $ok = $false; $exitCode = $rSt.exit_code }
                $watcherScript = Join-Path $effEngine 'tools\watcher\backoffice_watcher.py'
                if (Test-Path -LiteralPath $watcherScript -PathType Leaf) {
                    [void]$logs.Add('> python tools/watcher/backoffice_watcher.py setup-project --json')
                    $null = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($watcherScript, 'setup-project', '--json') -WorkingDirectory $effEngine -TimeoutSec 15 -LiveLogs $logs
                }
            } else {
                $ok = $false; $exitCode = 1; [void]$logs.Add('ERRORE: Python reale o Engine non trovato.')
            }
        }
        'open-antigravity-download' {
            $dlUrl = 'https://antigravity.google/download'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $dlUrl"
            } else {
                Start-Process $dlUrl
                Add-JobLog -LogList $logs -Message "Aperta pagina download Antigravity: $dlUrl"
            }
        }
        'open-gdrive' {
            $stG = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $gdExe = $stG.prereqs.gdrive.path
            if (-not $gdExe) {
                $ok = $false; $exitCode = 1; Add-JobLog -LogList $logs -Message 'Google Drive for Desktop non risulta ancora installato.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Avvio simulato Google Drive: $gdExe"
            } else {
                Start-Process -FilePath $gdExe
                Add-JobLog -LogList $logs -Message "Google Drive for Desktop avviato: $gdExe"
            }
        }
        'login-agy-cli' {
            $agyCliExe = Resolve-ExePath -Names @('agy.exe', 'agy') -Candidates @(
                (Join-Path $env:LOCALAPPDATA 'agy\bin\agy.exe'),
                (Join-Path $env:USERPROFILE '.gemini\bin\agy.exe'),
                (Join-Path $env:USERPROFILE '.local\bin\agy.exe')
            )
            if (-not $agyCliExe) {
                $ok = $false; $exitCode = 1; [void]$logs.Add('Antigravity CLI (agy.exe) non trovata. Esegui prima Installa (Auto).')
            } elseif ($IsDryRun) {
                [void]$logs.Add("[DRY-RUN] Avvio simulato login: $agyCliExe login")
            } else {
                Start-Process -FilePath $agyCliExe -ArgumentList @('login')
                [void]$logs.Add('Aperto accesso Google per Antigravity CLI (agy). Completa il clic nel browser e poi clicca Aggiorna Stato.')
            }
        }
        'open-antigravity' {
            $agyExe = Resolve-ExePath -Names @('Antigravity.exe') -Candidates @(
                (Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'),
                (Join-Path $env:LOCALAPPDATA 'Programs\Antigravity\Antigravity.exe'),
                (Join-Path $env:ProgramFiles 'Antigravity\Antigravity.exe')
            )
            if (-not $agyExe) {
                $ok = $false; $exitCode = 1; [void]$logs.Add('Antigravity.exe non trovato nei percorsi standard.')
            } elseif ($IsDryRun) {
                [void]$logs.Add("[DRY-RUN] Avvio simulato: $agyExe")
            } else {
                Start-Process -FilePath $agyExe
                [void]$logs.Add("Antigravity avviato: $agyExe")
            }
        }
        'save-gmail-app-password' {
            $gEmail = ''
            $gPassRaw = ''
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['email']) {
                $gEmail = [string]$Params.email
            }
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['app_password']) {
                $gPassRaw = [string]$Params.app_password
            }
            $gEmail = $gEmail.Trim()
            $gPassClean = ($gPassRaw -replace '\s+', '')
            if ([string]::IsNullOrWhiteSpace($gEmail) -or -not ($gEmail -match '^[^@\s]+@[^@\s]+\.[^@\s]+$')) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Inserisci un indirizzo email Gmail valido (es. nome@gmail.com).'
            } elseif ($gPassClean.Length -ne 16) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message "La Password per le app deve avere esattamente 16 caratteri (spazi esclusi; ricevuti $($gPassClean.Length))."
            } elseif (-not $pyExe -or -not (Test-Path -LiteralPath $effEngine -PathType Container)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python o cartella Engine non trovati: completa prima gli Step 1-3.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Registrazione simulata Gmail ($gEmail) nel Vault cifrato + test IMAP."
            } else {
                $qbScript = Join-Path $effEngine 'Procedure\_sistema\SYS-000-quickboot-azienda\quickboot_manager.py'
                $credScript = Join-Path $effEngine 'tools\credentials_manager.py'
                $emailScript = Join-Path $effEngine 'email_tool.py'
                Set-JobProgress -JobRef $JobRef -TaskLabel "Registrazione casella $gEmail..."
                [void]$logs.Add("> python quickboot_manager.py add-email-account --alias gmail_principale --email $gEmail --provider gmail")
                $rAdd = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                    $qbScript, 'add-email-account',
                    '--alias', 'gmail_principale',
                    '--email', $gEmail,
                    '--imap-host', 'imap.gmail.com', '--imap-port', '993', '--imap-ssl', 'true',
                    '--smtp-host', 'smtp.gmail.com', '--smtp-port', '465', '--smtp-ssl', 'true',
                    '--tipo', 'standard', '--provider', 'gmail'
                ) -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                if (-not $rAdd.ok) {
                    $ok = $false; $exitCode = $rAdd.exit_code
                } else {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Inizializzazione chiave Vault e salvataggio cifrato...'
                    $initKeyCode = 'import secrets; from pathlib import Path; from tools.workspace_paths import get_user_root; kp = get_user_root() / "config" / "secrets.key"; kp.parent.mkdir(parents=True, exist_ok=True); (not kp.exists()) and kp.write_text(secrets.token_hex(32), encoding="utf-8"); print("KEY_READY")'
                    $rKey = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $initKeyCode) -WorkingDirectory $effEngine -TimeoutSec 15 -LiveLogs $logs
                    if (-not $rKey.ok) {
                        $ok = $false; $exitCode = $rKey.exit_code
                    } else {
                        [void]$logs.Add('> python tools/credentials_manager.py set --section env --name EMAIL_PASS_GMAIL_PRINCIPALE --value ****** --sync-cache --portable')
                        $rCred = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                            $credScript, 'set', '--section', 'env', '--name', 'EMAIL_PASS_GMAIL_PRINCIPALE', '--value', $gPassClean, '--sync-cache', '--portable'
                        ) -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                        if (-not $rCred.ok) {
                            $ok = $false; $exitCode = $rCred.exit_code
                        } else {
                            Set-JobProgress -JobRef $JobRef -TaskLabel 'Verifica connessione IMAP/SMTP Gmail...'
                            [void]$logs.Add('> python email_tool.py doctor gmail_principale --transport direct')
                            $rDoc = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                                $emailScript, 'doctor', 'gmail_principale', '--transport', 'direct'
                            ) -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                            if (-not $rDoc.ok) {
                                $ok = $false; $exitCode = $rDoc.exit_code
                                Add-JobLog -LogList $logs -Message 'Password salvata nel Vault, ma il test IMAP ha segnalato un errore: verifica indirizzo e Password per le app.'
                            } else {
                                Add-JobLog -LogList $logs -Message "Gmail ($gEmail) salvata nel Vault cifrato e connessione IMAP verificata!"
                            }
                        }
                    }
                }
            }
        }
        'open-chrome-backoffice' {
            $cbScript = Join-Path $effEngine 'tools\chrome_backoffice.py'
            $cbUrl = ''
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['url'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.url)) {
                $candUrl = ([string]$Params.url).Trim()
                if ($candUrl -match '^https://') {
                    $cbUrl = $candUrl
                }
            }
            if (-not $pyExe -or -not (Test-Path -LiteralPath $cbScript -PathType Leaf)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'chrome_backoffice.py o Python non trovati.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Avvio simulato ChromeBackOffice (:9223).'
            } else {
                $cbArgs = @($cbScript, 'show', '--foreground', '--no-dock')
                if (-not [string]::IsNullOrWhiteSpace($cbUrl)) {
                    $cbArgs += @('--url', $cbUrl)
                    [void]$logs.Add("> python tools/chrome_backoffice.py show --foreground --no-dock --url $cbUrl")
                } else {
                    [void]$logs.Add('> python tools/chrome_backoffice.py show --foreground --no-dock')
                }
                $rCb = Invoke-ProcessCapture -FilePath $pyExe -Arguments $cbArgs -WorkingDirectory $effEngine -TimeoutSec 20 -LiveLogs $logs
                if (-not $rCb.ok) { $ok = $false; $exitCode = $rCb.exit_code }
                else { Add-JobLog -LogList $logs -Message 'ChromeBackOffice aperto.' }
            }
        }
        'save-telegram-bot-token' {
            $tgTok = ''
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['token']) {
                $tgTok = ([string]$Params.token).Trim()
            }
            if ([string]::IsNullOrWhiteSpace($tgTok) -or -not ($tgTok -match '^\d+:[A-Za-z0-9_-]{20,}$')) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Token Bot Telegram non valido (formato atteso da @BotFather: 123456789:ABCdef...).'
            } elseif (-not $pyExe -or -not (Test-Path -LiteralPath $effEngine -PathType Container)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python o cartella Engine non trovati: completa prima gli Step 1-3.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Salvataggio simulato TELEGRAM_BOT_TOKEN nel Vault cifrato.'
            } else {
                $credScript = Join-Path $effEngine 'tools\credentials_manager.py'
                $initKeyCode = 'import secrets; from pathlib import Path; from tools.workspace_paths import get_user_root; kp = get_user_root() / "config" / "secrets.key"; kp.parent.mkdir(parents=True, exist_ok=True); (not kp.exists()) and kp.write_text(secrets.token_hex(32), encoding="utf-8"); print("KEY_READY")'
                $rKey = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $initKeyCode) -WorkingDirectory $effEngine -TimeoutSec 15 -LiveLogs $logs
                if (-not $rKey.ok) {
                    $ok = $false; $exitCode = $rKey.exit_code
                } else {
                    [void]$logs.Add('> python tools/credentials_manager.py set --section env --name TELEGRAM_BOT_TOKEN --value ****** --sync-cache --portable')
                    $rCred = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                        $credScript, 'set', '--section', 'env', '--name', 'TELEGRAM_BOT_TOKEN', '--value', $tgTok, '--sync-cache', '--portable'
                    ) -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                    if (-not $rCred.ok) {
                        $ok = $false; $exitCode = $rCred.exit_code
                    } else {
                        Add-JobLog -LogList $logs -Message 'Token Bot Telegram salvato nel Vault cifrato!'
                    }
                }
            }
        }
        'register-telegram-user' {
            $autoDetect = $false
            $tgUid = ''
            $tgNome = 'Titolare'
            $tgCognome = ''
            $tgNumero = ''
            if ($null -ne $Params) {
                if ($null -ne $Params.PSObject.Properties['auto_detect']) { $autoDetect = [bool]$Params.auto_detect }
                if ($null -ne $Params.PSObject.Properties['telegram_id']) { $tgUid = ([string]$Params.telegram_id).Trim() }
                if ($null -ne $Params.PSObject.Properties['nome'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.nome)) { $tgNome = ([string]$Params.nome).Trim() }
                if ($null -ne $Params.PSObject.Properties['cognome']) { $tgCognome = ([string]$Params.cognome).Trim() }
                if ($null -ne $Params.PSObject.Properties['numero']) { $tgNumero = ([string]$Params.numero).Trim() }
            }
            if (-not $pyExe -or -not (Test-Path -LiteralPath $effEngine -PathType Container)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python o cartella Engine non trovati: completa prima gli Step 1-3.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Registrazione simulata contatto autorizzato in telegram_users.json.'
            } else {
                $tuScript = Join-Path $effEngine 'tools\telegram_users_manager.py'
                if ($autoDetect -or [string]::IsNullOrWhiteSpace($tgUid)) {
                    [void]$logs.Add('> python tools/telegram_users_manager.py auto-add-from-bot --role titolare --no-git-pull --no-push --json')
                    $rTu = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($tuScript, 'auto-add-from-bot', '--role', 'titolare', '--no-git-pull', '--no-push', '--json') -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                    if (-not $rTu.ok) {
                        $ok = $false; $exitCode = $rTu.exit_code
                        if ($rTu.exit_code -eq 2) {
                            Add-JobLog -LogList $logs -Message 'Nessun messaggio trovato sul bot: apri Telegram, cerca il tuo bot, premi Avvia (/start) e riprova.'
                        }
                    } else {
                        Add-JobLog -LogList $logs -Message 'OK: contatto Telegram rilevato e autorizzato nella whitelist!'
                    }
                } elseif (-not ($tgUid -match '^\d{5,15}$')) {
                    $ok = $false; $exitCode = 1
                    Add-JobLog -LogList $logs -Message 'ID Telegram non valido: inserisci solo cifre (es. 123456789, ottenibile da @userinfobot).'
                } else {
                    [void]$logs.Add("> python tools/telegram_users_manager.py add-user --nome `"$tgNome`" --id $tgUid --role titolare --no-git-pull --no-push --json")
                    $rTu = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                        $tuScript, 'add-user', '--nome', $tgNome, '--cognome', $tgCognome, '--numero', $tgNumero, '--id', $tgUid, '--role', 'titolare', '--no-git-pull', '--no-push', '--json'
                    ) -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                    if (-not $rTu.ok) {
                        $ok = $false; $exitCode = $rTu.exit_code
                    } else {
                        Add-JobLog -LogList $logs -Message "OK: contatto $tgNome ($tgUid) aggiunto alla whitelist Telegram!"
                    }
                }
                Set-JobProgress -JobRef $JobRef -BumpState
            }
        }
        'save-mail-bridge' {
            $bUrl = ''
            $bTok = ''
            if ($null -ne $Params) {
                if ($null -ne $Params.PSObject.Properties['url']) { $bUrl = ([string]$Params.url).Trim().TrimEnd('/') }
                if ($null -ne $Params.PSObject.Properties['token']) { $bTok = ([string]$Params.token).Trim() }
            }
            if ([string]::IsNullOrWhiteSpace($bUrl) -or -not ($bUrl -match '^https://[A-Za-z0-9._-]+(?:/.*)?$')) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'URL Mail Bridge non valido (formato atteso: https://mail-bridge-<slug>.<subdominio>.workers.dev).'
            } elseif ([string]::IsNullOrWhiteSpace($bTok) -or $bTok.Length -lt 16) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Token Mail Bridge non valido (minimo 16 caratteri).'
            } elseif (-not $pyExe -or -not (Test-Path -LiteralPath $effEngine -PathType Container)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python o cartella Engine non trovati: completa prima gli Step 1-3.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Salvataggio simulato MAIL_BRIDGE_URL ($bUrl) e MAIL_BRIDGE_TOKEN nel Vault cifrato."
            } else {
                $credScript = Join-Path $effEngine 'tools\credentials_manager.py'
                $initKeyCode = 'import secrets; from pathlib import Path; from tools.workspace_paths import get_user_root; kp = get_user_root() / "config" / "secrets.key"; kp.parent.mkdir(parents=True, exist_ok=True); (not kp.exists()) and kp.write_text(secrets.token_hex(32), encoding="utf-8"); print("KEY_READY")'
                $rKey = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $initKeyCode) -WorkingDirectory $effEngine -TimeoutSec 15 -LiveLogs $logs
                if (-not $rKey.ok) {
                    $ok = $false; $exitCode = $rKey.exit_code
                } else {
                    [void]$logs.Add("> python tools/credentials_manager.py set --section env --name MAIL_BRIDGE_URL --value $bUrl --sync-cache --portable")
                    $rUrl = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                        $credScript, 'set', '--section', 'env', '--name', 'MAIL_BRIDGE_URL', '--value', $bUrl, '--sync-cache', '--portable'
                    ) -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                    [void]$logs.Add('> python tools/credentials_manager.py set --section env --name MAIL_BRIDGE_TOKEN --value ****** --sync-cache --portable')
                    $rTok = Invoke-ProcessCapture -FilePath $pyExe -Arguments @(
                        $credScript, 'set', '--section', 'env', '--name', 'MAIL_BRIDGE_TOKEN', '--value', $bTok, '--sync-cache', '--portable'
                    ) -WorkingDirectory $effEngine -TimeoutSec 25 -LiveLogs $logs
                    if (-not $rUrl.ok -or -not $rTok.ok) {
                        $ok = $false; $exitCode = if (-not $rUrl.ok) { $rUrl.exit_code } else { $rTok.exit_code }
                    } else {
                        Add-JobLog -LogList $logs -Message 'MAIL_BRIDGE_URL e MAIL_BRIDGE_TOKEN salvati nel Vault cifrato! Test Presence Heartbeat in corso...'
                        $hbCode = "import json, email_tool; r = email_tool.bridge_presence_heartbeat(owner='local_pc'); print(json.dumps({'ok': bool(r.get('ok')), 'kv_configured': bool(r.get('kv_configured')), 'error': r.get('error')}))"
                        $rHb = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $hbCode) -WorkingDirectory $effEngine -TimeoutSec 15 -LiveLogs $logs
                        if ($rHb.ok -and $rHb.stdout -match '"ok":\s*true' -and $rHb.stdout -match '"kv_configured":\s*true') {
                            Add-JobLog -LogList $logs -Message 'Presence Heartbeat + storage stato verificati con successo (PC <-> Telegram Remoto attivo)!'
                        } elseif ($rHb.ok -and $rHb.stdout -match '"ok":\s*true') {
                            $ok = $false; $exitCode = 1
                            Add-JobLog -LogList $logs -Message "ATTENZIONE: credenziali salvate e Worker raggiungibile, ma lo storage stato (BRIDGE_STATE_DO / BRIDGE_STATE_KV) NON risulta collegato (l'heartbeat di presenza non funzionera')."
                        } else {
                            $ok = $false; $exitCode = 1
                            Add-JobLog -LogList $logs -Message 'Credenziali salvate nel Vault, ma il test Presence non ha risposto ok (verifica URL/token o connessione internet).'
                        }
                    }
                }
            }
        }
        'open-cloudflare-signup' {
            $cfSignUpUrl = 'https://dash.cloudflare.com/sign-up'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $cfSignUpUrl"
            } else {
                $cbScript = Join-Path $effEngine 'tools\chrome_backoffice.py'
                $openedInCb = $false
                if ($pyExe -and (Test-Path -LiteralPath $cbScript -PathType Leaf)) {
                    [void]$logs.Add("> python tools/chrome_backoffice.py show --foreground --no-dock --url $cfSignUpUrl")
                    $rCb = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($cbScript, 'show', '--foreground', '--no-dock', '--url', $cfSignUpUrl) -WorkingDirectory $effEngine -TimeoutSec 20 -LiveLogs $logs
                    if ($rCb.ok) {
                        $openedInCb = $true
                        Add-JobLog -LogList $logs -Message "Aperta pagina registrazione/accesso Cloudflare in ChromeBackOffice (:9223): $cfSignUpUrl"
                    }
                }
                if (-not $openedInCb) {
                    Start-Process $cfSignUpUrl
                    Add-JobLog -LogList $logs -Message "Aperta pagina registrazione/accesso Cloudflare: $cfSignUpUrl"
                }
            }
        }
        'open-cloudflare-workers' {
            $cfWorkersUrl = 'https://dash.cloudflare.com/?to=/:account/workers/onboarding'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $cfWorkersUrl"
            } else {
                Start-Process $cfWorkersUrl
                Add-JobLog -LogList $logs -Message "Aperta pagina onboarding Cloudflare Workers (*.workers.dev): $cfWorkersUrl — conferma il sottodominio gratuito proposto (o scegline uno) e poi torna qui per il passo 3."
            }
        }
        'provision-mail-bridge' {
            $cfApiTok = ''
            $cfAccId = ''
            $cfHosts = ''
            $cfSlug = ''
            $useBrowserOAuth = $false
            if ($null -ne $Params) {
                if ($null -ne $Params.PSObject.Properties['api_token']) { $cfApiTok = ([string]$Params.api_token).Trim() }
                if ($null -ne $Params.PSObject.Properties['account_id']) { $cfAccId = ([string]$Params.account_id).Trim() }
                if ($null -ne $Params.PSObject.Properties['allowed_hosts'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.allowed_hosts)) {
                    $cfHosts = ([string]$Params.allowed_hosts).Trim()
                }
                if ($null -ne $Params.PSObject.Properties['slug']) { $cfSlug = ([string]$Params.slug).Trim() }
                if ($null -ne $Params.PSObject.Properties['use_browser_oauth']) { $useBrowserOAuth = [bool]$Params.use_browser_oauth }
            }
            $stCur = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $alreadyPushed = [bool]($null -ne $stCur.user_github -and $stCur.user_github.first_push_ok)
            if ([string]::IsNullOrWhiteSpace($cfSlug)) {
                if ($null -ne $stCur.user_github -and -not [string]::IsNullOrWhiteSpace([string]$stCur.user_github.slug)) {
                    $cfSlug = [string]$stCur.user_github.slug
                } else {
                    $cfSlug = 'cliente'
                }
            }
            if (-not $useBrowserOAuth -and [string]::IsNullOrWhiteSpace($cfApiTok)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Inserisci un CLOUDFLARE_API_TOKEN valido oppure usa il pulsante 3 (Autorizza Cloudflare dal Browser).'
            } elseif (-not $pyExe -or -not (Test-Path -LiteralPath $effEngine -PathType Container)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python o cartella Engine non trovati: completa prima gli Step 1-3.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Provisioning simulato Cloudflare Mail Bridge (slug=$cfSlug, hosts=$cfHosts, oauth=$useBrowserOAuth, Durable Object SQLite)."
            } else {
                $provScript = Join-Path $effEngine 'infra\cloudflare_mail_bridge\provision_worker.py'
                $bridgeDir = Join-Path $effEngine 'infra\cloudflare_mail_bridge'
                $npxCmd = $null
                if ($nodeInfo.node) {
                    $candNpx = Join-Path (Split-Path $nodeInfo.node -Parent) 'npx.cmd'
                    if (Test-Path -LiteralPath $candNpx -PathType Leaf) { $npxCmd = $candNpx }
                }
                if (-not $npxCmd) {
                    $npxCmd = Resolve-ExePath -Names @('npx.cmd', 'npx') -Candidates @()
                }
                if (-not $npxCmd) {
                    $ok = $false; $exitCode = 1
                    Add-JobLog -LogList $logs -Message 'Node.js / npx non trovato: completa prima lo Step 1.'
                } else {
                    $initKeyCode = 'import secrets; from pathlib import Path; from tools.workspace_paths import get_user_root; kp = get_user_root() / "config" / "secrets.key"; kp.parent.mkdir(parents=True, exist_ok=True); (not kp.exists()) and kp.write_text(secrets.token_hex(32), encoding="utf-8"); print("KEY_READY")'
                    $rKey = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $initKeyCode) -WorkingDirectory $effEngine -TimeoutSec 15 -LiveLogs $logs
                    if (-not $rKey.ok) {
                        $ok = $false; $exitCode = $rKey.exit_code
                    } else {
                        $cfExtraEnv = @{}
                        if ($useBrowserOAuth) {
                            $cfExtraEnv['CLOUDFLARE_API_TOKEN'] = $null
                        } else {
                            $cfExtraEnv['CLOUDFLARE_API_TOKEN'] = $cfApiTok
                        }
                        if (-not [string]::IsNullOrWhiteSpace($cfAccId)) {
                            $cfExtraEnv['CLOUDFLARE_ACCOUNT_ID'] = $cfAccId
                        }

                        $oauthReady = $true
                        if ($useBrowserOAuth) {
                            Set-JobProgress -JobRef $JobRef -TaskLabel 'Verifica / preparazione Cloudflare Wrangler...'
                            Add-JobLog -LogList $logs -Message 'Verifica sessione Cloudflare Wrangler (alla prima esecuzione puo'' scaricare Wrangler da npm)...'
                            $rWho = Invoke-ProcessCapture -FilePath $npxCmd -Arguments @('--yes', 'wrangler', 'whoami') -WorkingDirectory $bridgeDir -ExtraEnv $cfExtraEnv -TimeoutSec 120 -LiveLogs $logs
                            $whoComb = ("$($rWho.stdout)`n$($rWho.stderr)" -replace '\x1b\[[0-9;]*[A-Za-z]', '')
                            if (-not $rWho.ok -or ($whoComb -match 'not authenticated|not logged in|please run.*wrangler login')) {
                                Set-JobProgress -JobRef $JobRef -TaskLabel 'In attesa autorizzazione Cloudflare nel browser...'
                                Add-JobLog -LogList $logs -Message "Apertura browser per autorizzare Cloudflare (clicca Allow / Consenti nella pagina che si apre; se hai fatto login in un altro browser, copia l'URL OAuth qui sotto)..."
                                $rLog = Invoke-ProcessCapture -FilePath $npxCmd -Arguments @('--yes', 'wrangler', 'login') -WorkingDirectory $bridgeDir -ExtraEnv $cfExtraEnv -TimeoutSec 180 -LiveLogs $logs
                                if (-not $rLog.ok) {
                                    $oauthReady = $false
                                    $ok = $false; $exitCode = $rLog.exit_code
                                    Add-JobLog -LogList $logs -Message 'Accesso OAuth Cloudflare non completato nel browser. Riprova dopo aver effettuato login su Cloudflare.'
                                }
                            }
                        }
                        if ($oauthReady) {
                            Set-JobProgress -JobRef $JobRef -TaskLabel "Deploy Cloudflare Worker + Durable Object per '$cfSlug'..."
                            $provArgs = @($provScript, '--slug', $cfSlug, '--allowed-hosts', $cfHosts, '--json')
                            if (-not $useBrowserOAuth) { $provArgs += '--logout-after' }
                            if (-not [string]::IsNullOrWhiteSpace($cfAccId)) { $provArgs += @('--account-id', $cfAccId) }
                            Add-JobLog -LogList $logs -Message "Avvio provisioning Cloudflare Mail Bridge (Durable Object SQLite) per '$cfSlug'..."
                            $rProv = Invoke-ProcessCapture -FilePath $pyExe -Arguments $provArgs -WorkingDirectory $effEngine -ExtraEnv $cfExtraEnv -TimeoutSec 240 -LiveLogs $logs
                            if (-not $rProv.ok) {
                                $ok = $false; $exitCode = $rProv.exit_code
                                Add-JobLog -LogList $logs -Message 'Provisioning Cloudflare non riuscito: se e'' un account nuovo, verifica prima di aver confermato l''email Cloudflare e attivato il sottodominio gratuito *.workers.dev (passo 2), poi riprova.'
                            } else {
                                if ($useBrowserOAuth) {
                                    $null = Invoke-ProcessCapture -FilePath $npxCmd -Arguments @('--yes', 'wrangler', 'logout') -WorkingDirectory $bridgeDir -ExtraEnv $cfExtraEnv -TimeoutSec 30
                                    Add-JobLog -LogList $logs -Message 'Sessione OAuth Wrangler disconnessa in sicurezza.'
                                }
                                Add-JobLog -LogList $logs -Message 'Worker Cloudflare + Durable Object creati e salvati nel Vault cifrato! Verifica Presence Heartbeat (con attesa propagazione edge)...'
                                $hbCode = "import json, time, email_tool; r = {}; " +
                                    "for i in range(4): " +
                                    "    r = email_tool.bridge_presence_heartbeat(owner='local_pc', timeout=8); " +
                                    "    if r.get('ok') and r.get('kv_configured'): break; " +
                                    "    if i < 3: time.sleep(2.5); " +
                                    "print(json.dumps({'ok': bool(r.get('ok')), 'kv_configured': bool(r.get('kv_configured')), 'error': r.get('error')}))"
                                $rHb = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $hbCode) -WorkingDirectory $effEngine -TimeoutSec 45 -LiveLogs $logs
                                if ($rHb.ok -and $rHb.stdout -match '"ok":\s*true' -and $rHb.stdout -match '"kv_configured":\s*true') {
                                    Add-JobLog -LogList $logs -Message 'OK: Worker Cloudflare + Durable Object + Presence Heartbeat verificati (PC <-> Telegram Remoto attivo)!'
                                } elseif ($rHb.ok -and $rHb.stdout -match '"ok":\s*true') {
                                    $ok = $false; $exitCode = 1
                                    Add-JobLog -LogList $logs -Message 'ERRORE: Worker attivo ma storage stato Durable Object (BRIDGE_STATE_DO) non collegato.'
                                } else {
                                    $ok = $false; $exitCode = 1
                                    Add-JobLog -LogList $logs -Message 'ATTENZIONE: Worker creato e salvato nel Vault, ma il test Presence Heartbeat non ha risposto ok dopo i tentativi di propagazione.'
                                }
                                if ($alreadyPushed) {
                                    Add-JobLog -LogList $logs -Message 'NOTA: Il repository GitHub utente era gia'' stato sincronizzato (Step 6.4). Torna allo Step 6.4 e clicca di nuovo per inviare subito le nuove credenziali Cloudflare anche in Remoto.'
                                }
                            }
                        }
                    }
                }
            }
        }
        'open-antigravity-web' {
            $agyWebUrl = 'https://antigravity.google.com/'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $agyWebUrl"
            } else {
                Start-Process $agyWebUrl
                Add-JobLog -LogList $logs -Message "Aperta interfaccia web Antigravity Remote: $agyWebUrl"
            }
        }
        'open-gcp-console' {
            $gcpUrl = 'https://console.cloud.google.com/apis/dashboard'
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['url'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.url)) {
                $candUrl = ([string]$Params.url).Trim()
                if ($candUrl -match '^https://console\.(cloud|developers)\.google\.com/') {
                    $gcpUrl = $candUrl
                }
            }
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata Google Cloud Console: $gcpUrl"
            } else {
                Start-Process $gcpUrl
                Add-JobLog -LogList $logs -Message "Aperta Google Cloud Console: $gcpUrl"
            }
        }
        'save-google-client-secret' {
            $rawJson = ''
            $cid = ''
            $csec = ''
            $projId = ''
            if ($null -ne $Params) {
                if ($null -ne $Params.PSObject.Properties['raw_json']) { $rawJson = ([string]$Params.raw_json).Trim() }
                if ($null -ne $Params.PSObject.Properties['client_id']) { $cid = ([string]$Params.client_id).Trim() }
                if ($null -ne $Params.PSObject.Properties['client_secret']) { $csec = ([string]$Params.client_secret).Trim() }
                if ($null -ne $Params.PSObject.Properties['project_id']) { $projId = ([string]$Params.project_id).Trim() }
            }
            $finalObj = $null
            if (-not [string]::IsNullOrWhiteSpace($rawJson)) {
                try {
                    $parsed = $rawJson | ConvertFrom-Json
                    $sectionKey = if ($null -ne $parsed.PSObject.Properties['web']) { 'web' } elseif ($null -ne $parsed.PSObject.Properties['installed']) { 'installed' } else { '' }
                    if ([string]::IsNullOrWhiteSpace($sectionKey)) {
                        $ok = $false; $exitCode = 1
                        Add-JobLog -LogList $logs -Message 'JSON OAuth non valido: deve contenere la chiave "web" o "installed" (file scaricato da Google Cloud Console).'
                    } else {
                        $sec = $parsed.$sectionKey
                        $pCid = [string]$sec.client_id
                        $pCsec = [string]$sec.client_secret
                        if ([string]::IsNullOrWhiteSpace($pCid) -or [string]::IsNullOrWhiteSpace($pCsec)) {
                            $ok = $false; $exitCode = 1
                            Add-JobLog -LogList $logs -Message 'JSON OAuth incompleto: mancano client_id o client_secret.'
                        } else {
                            $rUris = @()
                            if ($null -ne $sec.PSObject.Properties['redirect_uris'] -and $null -ne $sec.redirect_uris) {
                                $rUris = @($sec.redirect_uris | ForEach-Object { [string]$_ })
                            }
                            if ($rUris -notcontains 'http://localhost:8085/oauth/callback') {
                                $rUris += 'http://localhost:8085/oauth/callback'
                            }
                            $finalObj = [ordered]@{
                                web = [ordered]@{
                                    client_id                   = $pCid
                                    project_id                  = $(if (-not [string]::IsNullOrWhiteSpace([string]$sec.project_id)) { [string]$sec.project_id } else { 'back-office-agents' })
                                    auth_uri                    = $(if (-not [string]::IsNullOrWhiteSpace([string]$sec.auth_uri)) { [string]$sec.auth_uri } else { 'https://accounts.google.com/o/oauth2/auth' })
                                    token_uri                   = $(if (-not [string]::IsNullOrWhiteSpace([string]$sec.token_uri)) { [string]$sec.token_uri } else { 'https://oauth2.googleapis.com/token' })
                                    auth_provider_x509_cert_url = $(if (-not [string]::IsNullOrWhiteSpace([string]$sec.auth_provider_x509_cert_url)) { [string]$sec.auth_provider_x509_cert_url } else { 'https://www.googleapis.com/oauth2/v1/certs' })
                                    client_secret               = $pCsec
                                    redirect_uris               = $rUris
                                }
                            }
                        }
                    }
                } catch {
                    $ok = $false; $exitCode = 1
                    Add-JobLog -LogList $logs -Message "Errore parsing JSON OAuth: $($_.Exception.Message)"
                }
            } elseif (-not [string]::IsNullOrWhiteSpace($cid) -and -not [string]::IsNullOrWhiteSpace($csec)) {
                $finalObj = [ordered]@{
                    web = [ordered]@{
                        client_id                   = $cid
                        project_id                  = $(if (-not [string]::IsNullOrWhiteSpace($projId)) { $projId } else { 'back-office-agents' })
                        auth_uri                    = 'https://accounts.google.com/o/oauth2/auth'
                        token_uri                   = 'https://oauth2.googleapis.com/token'
                        auth_provider_x509_cert_url = 'https://www.googleapis.com/oauth2/v1/certs'
                        client_secret               = $csec
                        redirect_uris               = @('https://antigravity.google/oauth-callback', 'http://localhost:8085/oauth/callback')
                    }
                }
            } else {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Incolla il JSON scaricato da Google Cloud Console oppure inserisci sia Client ID che Client Secret.'
            }
            if ($ok -and $null -ne $finalObj) {
                $oauthDir = Join-Path $env:APPDATA 'backoffice\oauth'
                $csPath = Join-Path $oauthDir 'client_secret.json'
                if ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message "[DRY-RUN] Salvataggio simulato client_secret.json in: $csPath (client_secret nascosto)."
                } else {
                    try {
                        New-Item -ItemType Directory -Path $oauthDir -Force | Out-Null
                        $jsonOut = $finalObj | ConvertTo-Json -Depth 6
                        [System.IO.File]::WriteAllText($csPath, $jsonOut, (New-Object System.Text.UTF8Encoding($false)))
                        Add-JobLog -LogList $logs -Message "OK: client_secret.json salvato in sicurezza in $csPath (client_secret non registrato nei log)."
                        Set-JobProgress -JobRef $JobRef -BumpState
                    } catch {
                        $ok = $false; $exitCode = 1
                        Add-JobLog -LogList $logs -Message "Errore salvataggio client_secret.json: $($_.Exception.Message)"
                    }
                }
            }
        }
        'run-google-oauth' {
            $target = 'workspace'
            if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['target'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.target)) {
                $target = ([string]$Params.target).Trim().ToLowerInvariant()
            }
            $authScriptName = if ($target -eq 'calendar') { 'auth_gcalendar.py' } else { 'auth_gdocs.py' }
            $authLabel = if ($target -eq 'calendar') { 'Sensore Calendario Watcher' } else { 'Anteprime Google Docs/Sheets/Drive' }
            $authScriptPath = Join-Path $effEngine $authScriptName
            $csDefault = Join-Path $env:APPDATA 'backoffice\oauth\client_secret.json'
            $csLegacy = Join-Path $effEngine 'client_secret.json'
            if (-not $pyExe -or -not (Test-Path -LiteralPath $authScriptPath -PathType Leaf)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message "Python o script $authScriptName non trovato: completa prima gli Step 1-3."
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Flusso OAuth simulato per $authLabel ($authScriptName --open-browser --timeout 180)."
            } elseif (-not (Test-Path -LiteralPath $csDefault -PathType Leaf) -and -not (Test-Path -LiteralPath $csLegacy -PathType Leaf)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message "File client_secret.json non trovato ($csDefault). Salva prima le credenziali OAuth del progetto Google Cloud qui sopra."
            } else {
                Set-JobProgress -JobRef $JobRef -TaskLabel "Autorizzazione OAuth Google: $authLabel..."
                Add-JobLog -LogList $logs -Message "Avvio autorizzazione OAuth per $authLabel (si aprira' il browser: accedi, clicca Avanzate -> Continua e spunta tutti i permessi)..."
                $rAuth = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-u', $authScriptPath, '--open-browser', '--timeout', '180') -WorkingDirectory $effEngine -TimeoutSec 200 -LiveLogs $logs
                if ($rAuth.ok -and $rAuth.stdout -match 'TOKEN_SAVED_SUCCESS') {
                    Add-JobLog -LogList $logs -Message "OK: Token OAuth salvato con successo per $authLabel!"
                    Set-JobProgress -JobRef $JobRef -BumpState
                } else {
                    $ok = $false; $exitCode = if ($rAuth.exit_code -ne 0) { $rAuth.exit_code } else { 1 }
                    Add-JobLog -LogList $logs -Message "Autorizzazione OAuth per $authLabel non completata (verifica che il redirect URI http://localhost:8085/oauth/callback sia presente in GCP e che l'app sia pubblicata 'In Produzione')."
                }
            }
        }
        'open-gmail-apppasswords' {
            $appPwUrl = 'https://myaccount.google.com/apppasswords'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $appPwUrl"
            } else {
                Start-Process $appPwUrl
                Add-JobLog -LogList $logs -Message "Aperta pagina Google App Passwords: $appPwUrl"
            }
        }
        'apply-second-pc-kit' {
            $kit = Get-SecondPcKitInfo
            if (-not $kit.detected) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'ERRORE: Nessun Kit 2° PC (second_pc_bundle\second_pc_manifest.json) trovato accanto all''Installer.'
            } else {
                $bundleDir = [string]$kit.bundle_dir
                $kSlug = if (-not [string]::IsNullOrWhiteSpace([string]$kit.slug)) { ([string]$kit.slug).Trim().ToLowerInvariant() } else { 'azienda' }
                $base = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['base_dir'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.base_dir)) {
                    ([string]$Params.base_dir).Trim()
                } else {
                    $CurrentBaseDir
                }
                $repoUrl = 'https://github.com/andryxTS/back-office-agents-engine.git'
                if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['repo_url'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.repo_url)) {
                    $repoUrl = ([string]$Params.repo_url).Trim()
                }
                $branch = 'release'
                if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['branch'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.branch)) {
                    $branch = ([string]$Params.branch).Trim()
                }

                $targetEngine = Resolve-EffectiveEngineRoot -CurrentBaseDir $base -FallbackEngineRoot $FallbackEngineRoot
                $targetSetup  = Join-Path $targetEngine 'tools\setup_backoffice_env.py'
                $userDirName  = if (-not [string]::IsNullOrWhiteSpace([string]$kit.user_repo_name)) { [string]$kit.user_repo_name } else { "back-office-utente-$kSlug" }
                $targetUser   = Join-Path $base $userDirName

                Add-JobLog -LogList $logs -Message "=== RIPRISTINO DA KIT 2° PC: $($kit.client_label) ($kSlug) ==="
                if (-not (Test-Path -LiteralPath $base -PathType Container)) {
                    if (-not $IsDryRun) { New-Item -ItemType Directory -Path $base -Force | Out-Null }
                }

                # 1. Clone Engine se assente
                if (-not (Test-Path -LiteralPath $targetSetup -PathType Leaf)) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Clone Engine Back-Office (branch release)...'
                    Add-JobLog -LogList $logs -Message "> git clone --branch $branch `"$repoUrl`" `"$targetEngine`""
                    if ($IsDryRun) {
                        Add-JobLog -LogList $logs -Message '[DRY-RUN] Simulazione clone Engine.'
                    } elseif (-not $gitExe) {
                        $ok = $false; $exitCode = 1; Add-JobLog -LogList $logs -Message 'ERRORE: Git non trovato. Completa prima lo Step 1.'
                    } else {
                        $rClone = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('clone', '--progress', '--branch', $branch, $repoUrl, $targetEngine) -ExtraEnv @{ GIT_TERMINAL_PROMPT = '0' } -TimeoutSec 300 -LiveLogs $logs
                        if (-not $rClone.ok) { $ok = $false; $exitCode = $rClone.exit_code }
                    }
                } else {
                    Add-JobLog -LogList $logs -Message "OK: Engine già presente in $targetEngine."
                }

                # 2. Ripristino chiave SSH Deploy Key + verifica
                $sshOk = $false
                if ($ok -and $kit.has_ssh_key) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Ripristino chiave SSH GitHub...'
                    $srcSsh = Join-Path $bundleDir 'ssh'
                    $dstSsh = Join-Path $env:USERPROFILE '.ssh'
                    if ($IsDryRun) {
                        Add-JobLog -LogList $logs -Message "[DRY-RUN] Copia chiavi SSH da $srcSsh a $dstSsh."
                        $sshOk = $true
                    } else {
                        if (-not (Test-Path -LiteralPath $dstSsh -PathType Container)) {
                            New-Item -ItemType Directory -Path $dstSsh -Force | Out-Null
                        }
                        Copy-Item -Path (Join-Path $srcSsh '*') -Destination $dstSsh -Force
                        if ($pyExe -and (Test-Path -LiteralPath $targetSetup -PathType Leaf)) {
                            $null = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($targetSetup, 'setup-ssh-key', '--slug', $kSlug, '--json') -WorkingDirectory $targetEngine -TimeoutSec 25 -LiveLogs $logs
                        }
                        $sshExe = Resolve-ExePath -Names @('ssh.exe') -Candidates @(
                            (Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'),
                            (Join-Path $env:ProgramFiles 'Git\usr\bin\ssh.exe')
                        )
                        if ($sshExe) {
                            $rSshTest = Invoke-ProcessCapture -FilePath $sshExe -Arguments @('-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new', "git@github-backoffice-$kSlug") -TimeoutSec 20 -LiveLogs $logs
                            $sshComb = "$($rSshTest.stdout)`n$($rSshTest.stderr)"
                            if ($sshComb -match 'successfully authenticated') {
                                $sshOk = $true
                                Add-JobLog -LogList $logs -Message 'OK: Chiave SSH ripristinata e verificata su GitHub.'
                            } else {
                                Add-JobLog -LogList $logs -Message 'AVVISO: Chiave SSH copiata ma verifica GitHub non riuscita (userò eventuale snapshot).'
                            }
                        }
                    }
                }

                # 3. Clone o aggiornamento repo utente
                if ($ok) {
                    $uGitDir = Join-Path $targetUser '.git'
                    $uRemote = [string]$kit.user_remote_url
                    if (-not (Test-Path -LiteralPath $uGitDir -PathType Container)) {
                        if ($sshOk -and -not [string]::IsNullOrWhiteSpace($uRemote)) {
                            Set-JobProgress -JobRef $JobRef -TaskLabel 'Clone repository utente da GitHub...'
                            Add-JobLog -LogList $logs -Message "> git clone `"$uRemote`" `"$targetUser`""
                            if ($IsDryRun) {
                                Add-JobLog -LogList $logs -Message '[DRY-RUN] Simulazione clone repo utente.'
                            } elseif ($gitExe) {
                                if (Test-Path -LiteralPath $targetUser -PathType Container) {
                                    $remItems = @(Get-ChildItem -LiteralPath $targetUser -Force -ErrorAction SilentlyContinue)
                                    if ($remItems.Count -eq 0) {
                                        Remove-Item -LiteralPath $targetUser -Force -ErrorAction SilentlyContinue
                                    }
                                }
                                $rUClone = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('clone', '--progress', $uRemote, $targetUser) -ExtraEnv @{ GIT_TERMINAL_PROMPT = '0' } -TimeoutSec 120 -LiveLogs $logs
                                if ($rUClone.ok) {
                                    Add-JobLog -LogList $logs -Message "OK: Repository utente clonato da GitHub in $targetUser."
                                } else {
                                    Add-JobLog -LogList $logs -Message 'AVVISO: Clone GitHub non riuscito, passo a scaffold/snapshot locale.'
                                }
                            }
                        }
                        if (-not $IsDryRun -and -not (Test-Path -LiteralPath $uGitDir -PathType Container)) {
                            if ($pyExe -and (Test-Path -LiteralPath $targetSetup -PathType Leaf)) {
                                $null = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($targetSetup, 'scaffold-user-repo', '--slug', $kSlug, '--base-dir', $base, '--git-init', '--json') -WorkingDirectory $targetEngine -TimeoutSec 60 -LiveLogs $logs
                            }
                            $snapSrc = Join-Path $bundleDir 'user_repo_snapshot'
                            if (Test-Path -LiteralPath $snapSrc -PathType Container) {
                                Add-JobLog -LogList $logs -Message 'Copia snapshot offline del profilo utente nella cartella locale...'
                                Copy-Item -Path (Join-Path $snapSrc '*') -Destination $targetUser -Recurse -Force
                                Add-JobLog -LogList $logs -Message 'OK: Snapshot utente ripristinato.'
                            }
                        }
                    } elseif (-not $IsDryRun -and $gitExe) {
                        $rDirty = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $targetUser, 'status', '--porcelain') -TimeoutSec 10
                        if ($rDirty.ok -and [string]::IsNullOrWhiteSpace($rDirty.stdout) -and $sshOk) {
                            $null = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $targetUser, 'pull', '--rebase', 'origin', 'main') -ExtraEnv @{ GIT_TERMINAL_PROMPT = '0' } -TimeoutSec 45 -LiveLogs $logs
                        }
                    }
                }

                # 4. Scaffold idempotente + configure-paths
                if ($ok -and $pyExe -and (Test-Path -LiteralPath $targetSetup -PathType Leaf)) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Configurazione percorsi e cartelle locali...'
                    $scafArgs = @($targetSetup, 'scaffold-user-repo', '--slug', $kSlug, '--base-dir', $base, '--json')
                    $cfgArgs  = @($targetSetup, 'configure-paths', '--base-dir', $base, '--slug', $kSlug, '--json')
                    if ($IsDryRun) { $scafArgs += '--dry-run'; $cfgArgs += '--dry-run' }
                    $null = Invoke-ProcessCapture -FilePath $pyExe -Arguments $scafArgs -WorkingDirectory $targetEngine -TimeoutSec 60 -LiveLogs $logs
                    $rCfg = Invoke-ProcessCapture -FilePath $pyExe -Arguments $cfgArgs -WorkingDirectory $targetEngine -TimeoutSec 60 -LiveLogs $logs
                    if (-not $rCfg.ok) { $ok = $false; $exitCode = $rCfg.exit_code }
                }

                # 5. Ripristino secrets.key + sblocco best-effort Vault
                if ($ok -and $kit.has_secrets_key) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Ripristino chiave Vault (secrets.key)...'
                    $skSrc = Join-Path $bundleDir 'secrets.key'
                    $skDst = Join-Path $targetUser 'config\secrets.key'
                    if ($IsDryRun) {
                        Add-JobLog -LogList $logs -Message "[DRY-RUN] Copia secrets.key in $skDst."
                    } else {
                        New-Item -ItemType Directory -Path (Split-Path -Parent $skDst) -Force | Out-Null
                        Copy-Item -LiteralPath $skSrc -Destination $skDst -Force
                        Add-JobLog -LogList $logs -Message 'OK: Chiave Vault (secrets.key) ripristinata.'
                        $credTool = Join-Path $targetEngine 'tools\credentials_manager.py'
                        if ($pyExe -and (Test-Path -LiteralPath $credTool -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $targetUser 'config\secrets.enc') -PathType Leaf)) {
                            $rUnl = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($credTool, 'unlock') -WorkingDirectory $targetEngine -TimeoutSec 25 -LiveLogs $logs
                            if ($rUnl.ok) {
                                Add-JobLog -LogList $logs -Message 'OK: Vault credenziali sbloccato subito!'
                            } else {
                                Add-JobLog -LogList $logs -Message 'NOTA: Lo sblocco automatico del Vault verra'' ripetuto al termine dello Step 3 (Dipendenze).'
                            }
                        }
                    }
                }

                # 6. Ripristino token OAuth Google
                if ($ok -and $kit.oauth_count -gt 0) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Ripristino token OAuth Google...'
                    $oauthSrc = Join-Path $bundleDir 'oauth'
                    $oauthDst = Join-Path $env:APPDATA 'backoffice\oauth'
                    if ($IsDryRun) {
                        Add-JobLog -LogList $logs -Message "[DRY-RUN] Copia $($kit.oauth_count) file OAuth in $oauthDst."
                    } else {
                        New-Item -ItemType Directory -Path $oauthDst -Force | Out-Null
                        Copy-Item -Path (Join-Path $oauthSrc '*.json') -Destination $oauthDst -Force
                        Add-JobLog -LogList $logs -Message "OK: Token OAuth Google ($($kit.oauth_count) file) ripristinati in $oauthDst."
                    }
                }

                # 7. Ripristino drop_key SYS-004
                if ($ok -and $kit.has_drop_key) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Configurazione telemetria drop_key...'
                    $seedPath = Join-Path $bundleDir 'optimizer_seed.json'
                    $optScript = Join-Path $targetEngine 'Procedure\_sistema\SYS-004-potenziamento-e-manutenzione-log\optimizer_engine.py'
                    if (-not $IsDryRun -and $pyExe -and (Test-Path -LiteralPath $optScript -PathType Leaf)) {
                        $rSeed = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($optScript, 'set-drop-key', '--from-seed', $seedPath, '--json') -WorkingDirectory $targetEngine -TimeoutSec 30 -LiveLogs $logs
                        if ($rSeed.ok) {
                            Add-JobLog -LogList $logs -Message 'OK: Telemetria SYS-004 (drop_key) configurata.'
                        }
                    }
                }

                # 8. Attivazione Auto-Sync Git 3h se SSH/remote ok
                if ($ok -and $sshOk -and $pyExe -and (Test-Path -LiteralPath $targetSetup -PathType Leaf) -and -not $IsDryRun) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Attivazione Auto-Sync Git 3h...'
                    $rAu = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($targetSetup, 'install-autosync', '--interval-hours', '3', '--login-delay-minutes', '2', '--json') -WorkingDirectory $targetEngine -TimeoutSec 30 -LiveLogs $logs
                    if ($rAu.ok) {
                        Add-JobLog -LogList $logs -Message 'OK: Auto-Sync Git 3h attivato anche sul 2° PC.'
                    }
                }

                if ($ok) {
                    Add-JobLog -LogList $logs -Message '=== KIT 2° PC APPLICATO! Prosegui con Step 3 (Dipendenze), Step 4 (Windows) e Step 5 (Antigravity locale). ==='
                }
            }
        }
        'cleanup-second-pc-kit' {
            $kit = Get-SecondPcKitInfo
            if (-not $kit.detected) {
                Add-JobLog -LogList $logs -Message 'Nessuna cartella second_pc_bundle rilevata (gia'' rimossa).'
            } else {
                $bDir = [string]$kit.bundle_dir
                $leaf = [System.IO.Path]::GetFileName($bDir)
                $manifestCheck = Join-Path $bDir 'second_pc_manifest.json'
                if ($leaf -ne 'second_pc_bundle' -or -not (Test-Path -LiteralPath $manifestCheck -PathType Leaf)) {
                    $ok = $false; $exitCode = 1
                    Add-JobLog -LogList $logs -Message "ERRORE sicurezza: percorso non valido per rimozione ($bDir)."
                } elseif ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message "[DRY-RUN] Rimozione simulata di $bDir."
                } else {
                    try {
                        Remove-Item -LiteralPath $bDir -Recurse -Force
                        Add-JobLog -LogList $logs -Message "OK: Dati sensibili rimossi in sicurezza dalla chiavetta ($bDir)."
                    } catch {
                        $ok = $false; $exitCode = 1
                        Add-JobLog -LogList $logs -Message "ERRORE rimozione $bDir : $($_.Exception.Message)"
                    }
                }
            }
        }
        'open-github-login' {
            $ghLoginUrl = 'https://github.com/login'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $ghLoginUrl"
            } else {
                Start-Process $ghLoginUrl
                Add-JobLog -LogList $logs -Message "Aperta pagina GitHub Login: scegli 'Continue with Google' con l'account Google del cliente per accedere o creare l'account."
            }
        }
        'open-user-github-new' {
            $stU = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $rName = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['repo_name'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.repo_name)) {
                ([string]$Params.repo_name).Trim()
            } elseif ($stU.user_github.repo_name) {
                [string]$stU.user_github.repo_name
            } else {
                'back-office-utente-azienda'
            }
            $ghNewUrl = "https://github.com/new?name=$([Uri]::EscapeDataString($rName))&visibility=private"
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $ghNewUrl"
            } else {
                Start-Process $ghNewUrl
                Add-JobLog -LogList $logs -Message "Aperta pagina creazione repo privato GitHub: $ghNewUrl"
            }
        }
        'setup-user-github-ssh' {
            $owner = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['owner']) { ([string]$Params.owner).Trim() } else { '' }
            $stU = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $uSlug = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['slug'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.slug)) {
                ([string]$Params.slug).Trim().ToLowerInvariant()
            } else {
                [string]$stU.user_github.slug
            }
            $targetRepoName = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['repo_name'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.repo_name)) {
                ([string]$Params.repo_name).Trim()
            } elseif ($stU.user_github.github_repo_name) {
                [string]$stU.user_github.github_repo_name
            } else {
                "back-office-utente-$uSlug"
            }
            if ([string]::IsNullOrWhiteSpace($owner) -or -not ($owner -match '^[A-Za-z0-9_.-]+$')) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Inserisci uno username GitHub valido (es. mario-rossi).'
            } elseif (-not ($targetRepoName -match '^[A-Za-z0-9_.-]+$')) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Nome repository GitHub non valido (usa solo lettere, numeri, - o _).'
            } elseif ([string]::IsNullOrWhiteSpace($uSlug)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Repository utente non trovato: completa prima lo Step 2.'
            } elseif (-not $pyExe -or -not (Test-Path -LiteralPath $setupScript -PathType Leaf)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python o setup_backoffice_env.py non trovati.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Generazione simulata Deploy Key RW per $owner/$targetRepoName."
            } else {
                $repoSsh = "$owner/$targetRepoName"
                [void]$logs.Add("> python tools/setup_backoffice_env.py setup-ssh-key --slug $uSlug --repo-ssh $repoSsh --json")
                $rSsh = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($setupScript, 'setup-ssh-key', '--slug', $uSlug, '--repo-ssh', $repoSsh, '--json') -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                if (-not $rSsh.ok) {
                    $ok = $false; $exitCode = $rSsh.exit_code
                } else {
                    $pubKeyPath = Join-Path $env:USERPROFILE ".ssh\backoffice_user_${uSlug}_ed25519.pub"
                    if (Test-Path -LiteralPath $pubKeyPath -PathType Leaf) {
                        $pubTxt = (Get-Content -LiteralPath $pubKeyPath -Raw -Encoding UTF8).Trim()
                        try { Set-ClipboardTextSafe -Text $pubTxt } catch {}
                        Add-JobLog -LogList $logs -Message "OK: Chiave RW generata e GIA' COPIATA negli appunti! Ora clicca '2. Apri Deploy Keys su GitHub', incollala e spunta 'Allow write access'."
                    }
                }
            }
        }
        'open-user-deploy-keys' {
            $owner = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['owner']) { ([string]$Params.owner).Trim() } else { '' }
            $stU = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $rName = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['repo_name'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.repo_name)) {
                ([string]$Params.repo_name).Trim()
            } elseif (-not [string]::IsNullOrWhiteSpace([string]$stU.user_github.github_repo_name)) {
                [string]$stU.user_github.github_repo_name
            } else {
                [string]$stU.user_github.repo_name
            }
            if ([string]::IsNullOrWhiteSpace($owner) -or [string]::IsNullOrWhiteSpace($rName)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Inserisci lo username GitHub del cliente per aprire le Deploy Keys del repo.'
            } else {
                $dkUrl = "https://github.com/$owner/$rName/settings/keys"
                if ($IsDryRun) {
                    Add-JobLog -LogList $logs -Message "[DRY-RUN] Apertura simulata: $dkUrl"
                } else {
                    Start-Process $dkUrl
                    Add-JobLog -LogList $logs -Message "Aperta pagina Deploy Keys: $dkUrl (ricorda di spuntare 'Allow write access')."
                }
            }
        }
        'push-and-autosync-user-repo' {
            $owner = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['owner']) { ([string]$Params.owner).Trim() } else { '' }
            $reqRepoName = if ($null -ne $Params -and $null -ne $Params.PSObject.Properties['repo_name']) { ([string]$Params.repo_name).Trim() } else { '' }
            $stU = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
            $uDir = [string]$stU.user_github.user_repo_path
            $uSlug = [string]$stU.user_github.slug
            $targetRepoName = if (-not [string]::IsNullOrWhiteSpace($reqRepoName)) { $reqRepoName } elseif ($stU.user_github.github_repo_name) { [string]$stU.user_github.github_repo_name } else { "back-office-utente-$uSlug" }
            if ([string]::IsNullOrWhiteSpace($uDir) -or [string]::IsNullOrWhiteSpace($uSlug)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Repository utente non trovato: completa prima lo Step 2.'
            } elseif (-not $gitExe -or -not $pyExe) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Git o Python non trovati.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message "[DRY-RUN] Verifica SSH, push iniziale e installazione AntigravityUserGitAutoSync per $uSlug ($targetRepoName)."
            } else {
                $sshExe = Resolve-ExePath -Names @('ssh.exe') -Candidates @(
                    (Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'),
                    (Join-Path $env:ProgramFiles 'Git\usr\bin\ssh.exe')
                )
                $curRem = [string]$stU.user_github.remote_url
                if (-not [string]::IsNullOrWhiteSpace($owner) -and ($owner -match '^[A-Za-z0-9_.-]+$') -and ($targetRepoName -match '^[A-Za-z0-9_.-]+$') -and ([string]::IsNullOrWhiteSpace($curRem) -or -not ($curRem -like "*$owner/$targetRepoName*"))) {
                    $rSsh = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($setupScript, 'setup-ssh-key', '--slug', $uSlug, '--repo-ssh', "$owner/$targetRepoName", '--json') -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                    if (-not $rSsh.ok) { $ok = $false; $exitCode = $rSsh.exit_code }
                }
                if ($ok) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Verifica connessione SSH GitHub repo utente...'
                    $sshHost = "github-backoffice-$uSlug"
                    $rTest = Invoke-ProcessCapture -FilePath $sshExe -Arguments @('-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=accept-new', "git@$sshHost") -TimeoutSec 20 -LiveLogs $logs
                    $comb = "$($rTest.stdout)`n$($rTest.stderr)"
                    if (-not ($comb -match 'successfully authenticated')) {
                        $ok = $false; $exitCode = 1
                        Add-JobLog -LogList $logs -Message "ERRORE SSH: aggiungi la Deploy Key su GitHub con 'Allow write access' spuntato e riprova."
                    }
                }
                if ($ok) {
                    $encP = Join-Path $uDir 'config\secrets.enc'
                    $keyP = Join-Path $uDir 'config\secrets.key'
                    if ((Test-Path -LiteralPath $encP -PathType Leaf) -and (Test-Path -LiteralPath $keyP -PathType Leaf)) {
                        $portCode = 'from pathlib import Path; from tools import credentials_manager as cm; vp = Path(r"' + $encP + '"); kp = Path(r"' + $keyP + '"); pp = kp.read_text(encoding="utf-8").strip(); cm.save_vault(vp, cm.load_vault(vp, pp), pp, portable=True); print("PORTABLE_OK")'
                        $null = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $portCode) -WorkingDirectory $effEngine -TimeoutSec 20 -LiveLogs $logs
                    }
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Primo commit e push su GitHub privato...'
                    $rSt = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $uDir, 'status', '--porcelain') -TimeoutSec 15
                    if ($rSt.ok -and -not [string]::IsNullOrWhiteSpace($rSt.stdout)) {
                        $null = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $uDir, 'add', '-A') -TimeoutSec 20 -LiveLogs $logs
                        $null = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $uDir, '-c', 'user.name=Back-Office User', '-c', 'user.email=backoffice-user@local', 'commit', '-m', 'chore: initial back-office user backup') -TimeoutSec 20 -LiveLogs $logs
                    }
                    $null = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $uDir, 'branch', '-M', 'main') -TimeoutSec 10
                    $rPush = Invoke-ProcessCapture -FilePath $gitExe -Arguments @('-C', $uDir, 'push', '-u', 'origin', 'main') -ExtraEnv @{ GIT_TERMINAL_PROMPT = '0' } -TimeoutSec 45 -LiveLogs $logs
                    if (-not $rPush.ok) {
                        $ok = $false; $exitCode = $rPush.exit_code
                        Add-JobLog -LogList $logs -Message 'ERRORE push: verifica che la Deploy Key abbia "Allow write access" spuntato su GitHub.'
                    }
                }
                if ($ok) {
                    Set-JobProgress -JobRef $JobRef -TaskLabel 'Attivazione Auto-Sync 3h...'
                    $rAu = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($setupScript, 'install-autosync', '--interval-hours', '3', '--login-delay-minutes', '2', '--json') -WorkingDirectory $effEngine -TimeoutSec 30 -LiveLogs $logs
                    if (-not $rAu.ok) {
                        $ok = $false; $exitCode = $rAu.exit_code
                    } else {
                        $autosyncPy = Join-Path $effEngine 'tools\user_git_autosync.py'
                        if (Test-Path -LiteralPath $autosyncPy -PathType Leaf) {
                            $null = Invoke-ProcessCapture -FilePath $pyExe -Arguments @($autosyncPy, '--dry-run', '--json') -WorkingDirectory $effEngine -TimeoutSec 20 -LiveLogs $logs
                        }
                        Add-JobLog -LogList $logs -Message 'Repository privato sincronizzato su GitHub e Auto-Sync 3h attivato!'
                    }
                }
            }
        }
        'copy-remote-setup-script' {
            Set-JobProgress -JobRef $JobRef -TaskLabel 'Generazione e copia Setup Script...'
            $uDir = ''
            if (-not [string]::IsNullOrWhiteSpace($CurrentBaseDir) -and (Test-Path -LiteralPath $CurrentBaseDir -PathType Container)) {
                $candU = Get-ChildItem -LiteralPath $CurrentBaseDir -Directory -Filter 'back-office-utente-*' -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($candU) { $uDir = $candU.FullName }
            }
            if ([string]::IsNullOrWhiteSpace($uDir)) {
                $stU = Get-InstallerState -CurrentBaseDir $CurrentBaseDir
                $uDir = [string]$stU.user_github.user_repo_path
            }
            if ([string]::IsNullOrWhiteSpace($uDir)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Repository utente non trovato.'
            } elseif (-not $pyExe) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message 'Python non trovato.'
            } elseif ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Generazione e copia negli appunti del Setup Script per Antigravity Remote.'
            } else {
                $initKeyCode = 'import secrets; from pathlib import Path; kp = Path(r"' + $uDir + '") / "config" / "secrets.key"; kp.parent.mkdir(parents=True, exist_ok=True); (not kp.exists()) and kp.write_text(secrets.token_hex(32), encoding="utf-8"); print("KEY_READY")'
                $rKey = Invoke-ProcessCapture -FilePath $pyExe -Arguments @('-c', $initKeyCode) -WorkingDirectory $effEngine -TimeoutSec 15
                $keyPath = Join-Path $uDir 'config\secrets.key'
                if (-not $rKey.ok -or -not (Test-Path -LiteralPath $keyPath -PathType Leaf)) {
                    $ok = $false; $exitCode = 1
                    Add-JobLog -LogList $logs -Message 'Impossibile leggere o inizializzare config/secrets.key.'
                } else {
                    $secVal = (Get-Content -LiteralPath $keyPath -Raw -Encoding UTF8).Trim()
                    $secValSafe = $secVal -replace "'", "'`"'`"'"
                    $setupBash = @(
                        'LOG="/tmp/backoffice_setup.log"',
                        'echo "ts=$(date -u +%FT%TZ) user=$(whoami) home=$HOME pwd=$PWD" > "$LOG"',
                        'CM=$(find /home/antigravity "$PWD" -maxdepth 4 -path "*/tools/credentials_manager.py" 2>/dev/null | head -n 1)',
                        'if [ -z "$CM" ]; then',
                        '  USER_REPO=$(find /home/antigravity "$PWD" -maxdepth 4 -name ".backoffice-user.json" 2>/dev/null | head -n 1 | xargs -r dirname)',
                        '  ENG_DIR="${USER_REPO:+$(dirname "$USER_REPO")/back-office-agents-engine}"',
                        '  ENG_DIR="${ENG_DIR:-$HOME/back-office-agents-engine}"',
                        '  git clone --depth 1 --branch release --single-branch https://github.com/andryxTS/back-office-agents-engine.git "$ENG_DIR" >> "$LOG" 2>&1 || true',
                        '  CM="$ENG_DIR/tools/credentials_manager.py"',
                        'else',
                        '  ENG_DIR="$(dirname "$(dirname "$CM")")"',
                        'fi',
                        'echo "eng=$ENG_DIR cm=$CM" >> "$LOG"',
                        'if [ -f "$ENG_DIR/AGENTS.md" ]; then',
                        '  mkdir -p "$HOME/.gemini"',
                        '  cp "$ENG_DIR/AGENTS.md" "$HOME/.gemini/AGENTS.md" 2>> "$LOG" || true',
                        'fi',
                        'if [ -f "$CM" ]; then',
                        "  BACKOFFICE_SECRETS_KEY='$secValSafe' python3 `"`$CM`" unlock >> `"`$LOG`" 2>&1",
                        'fi',
                        'python3 -m pip install --user --break-system-packages -q pymupdf openpyxl python-docx >> "$LOG" 2>&1 || true'
                    ) -join "`n"
                    try {
                        Set-ClipboardTextSafe -Text $setupBash
                        Add-JobLog -LogList $logs -Message 'Setup Script copiato negli appunti! Incollalo su Antigravity Web in Back-Office Remoto -> Project Settings -> Environment -> Setup script -> Save.'
                    } catch {
                        $ok = $false; $exitCode = 1
                        Add-JobLog -LogList $logs -Message "Errore copia negli appunti: $($_.Exception.Message)"
                    }
                }
            }
        }
        'copy-telegram-automations-prompt' {
            Set-JobProgress -JobRef $JobRef -TaskLabel 'Lettura e copia Prompt Staffetta Telegram...'
            $skillPath = Join-Path $effEngine 'Skills\SKILL_TELEGRAM_BRIDGE.md'
            if ($IsDryRun) {
                Add-JobLog -LogList $logs -Message '[DRY-RUN] Lettura e copia negli appunti del Prompt Ufficiale 4 Automazioni Telegram da SKILL_TELEGRAM_BRIDGE.md.'
            } elseif (-not (Test-Path -LiteralPath $skillPath -PathType Leaf)) {
                $ok = $false; $exitCode = 1
                Add-JobLog -LogList $logs -Message "File non trovato: $skillPath"
            } else {
                $rawSkill = Get-Content -LiteralPath $skillPath -Raw -Encoding UTF8
                $m = [regex]::Match($rawSkill, '(?s)####\s+Template Prompt Ufficiale Cloud Automations.*?````text\r?\n(.*?)\r?\n````')
                if (-not $m.Success -or [string]::IsNullOrWhiteSpace($m.Groups[1].Value)) {
                    $ok = $false; $exitCode = 1
                    Add-JobLog -LogList $logs -Message 'Impossibile estrarre il Template Prompt Ufficiale da SKILL_TELEGRAM_BRIDGE.md.'
                } else {
                    $promptTxt = $m.Groups[1].Value.Trim()
                    try {
                        Set-ClipboardTextSafe -Text $promptTxt
                        Add-JobLog -LogList $logs -Message 'Prompt Ufficiale Staffetta Telegram copiato negli appunti! Incollalo nelle 4 Automazioni (08:00, 12:00, 16:00, 20:00 — Remote — Back-Office Remoto — Flash), poi clicca il pulsante in alto nella schermata Automations per connettere l''account (credenziali per avvio autonomo remoto).'
                    } catch {
                        $ok = $false; $exitCode = 1
                        Add-JobLog -LogList $logs -Message "Errore copia negli appunti: $($_.Exception.Message)"
                    }
                }
            }
        }
        'set-communication-style' {
            Set-JobProgress -JobRef $JobRef -TaskLabel 'Salvataggio stile di comunicazione...'
            $commRegister = 'default'
            $commTitle    = ''
            $base         = $CurrentBaseDir
            $slug         = ''
            $uDir         = ''
            if ($null -ne $Params) {
                if ($null -ne $Params.PSObject.Properties['comm_register'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.comm_register)) {
                    $commRegister = ([string]$Params.comm_register).Trim().ToLowerInvariant()
                } elseif ($null -ne $Params.PSObject.Properties['register'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.register)) {
                    $commRegister = ([string]$Params.register).Trim().ToLowerInvariant()
                }
                if ($commRegister -notin @('default', 'lei')) { $commRegister = 'default' }

                if ($null -ne $Params.PSObject.Properties['comm_title']) {
                    $commTitle = ([string]$Params.comm_title).Trim()
                } elseif ($null -ne $Params.PSObject.Properties['title']) {
                    $commTitle = ([string]$Params.title).Trim()
                }

                if ($null -ne $Params.PSObject.Properties['base_dir'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.base_dir)) {
                    $base = ([string]$Params.base_dir).Trim()
                }
                if ($null -ne $Params.PSObject.Properties['slug'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.slug)) {
                    $slug = ([string]$Params.slug).Trim().ToLowerInvariant()
                }
                if ($null -ne $Params.PSObject.Properties['user_dir'] -and -not [string]::IsNullOrWhiteSpace([string]$Params.user_dir)) {
                    $uDir = ([string]$Params.user_dir).Trim()
                }
            }
            $targetEngine = Resolve-EffectiveEngineRoot -CurrentBaseDir $base -FallbackEngineRoot $FallbackEngineRoot
            $targetSetup  = Join-Path $targetEngine 'tools\setup_backoffice_env.py'
            if (-not $pyExe) {
                $ok = $false; $exitCode = 1; Add-JobLog -LogList $logs -Message 'ERRORE: Python reale non trovato. Completa prima lo Step 1.'
            } elseif (-not (Test-Path -LiteralPath $targetSetup -PathType Leaf)) {
                $ok = $false; $exitCode = 1; Add-JobLog -LogList $logs -Message "ERRORE: Engine non trovato ($targetSetup). Completa prima lo Step 2."
            } else {
                $csArgs = @($targetSetup, 'set-communication-style', '--register', $commRegister, '--title', $commTitle, '--base-dir', $base, '--json')
                if (-not [string]::IsNullOrWhiteSpace($uDir)) {
                    $csArgs += @('--user-dir', $uDir)
                } elseif (-not [string]::IsNullOrWhiteSpace($slug)) {
                    $csArgs += @('--slug', $slug)
                }
                if ($IsDryRun) {
                    $csArgs += '--dry-run'
                }
                Add-JobLog -LogList $logs -Message "> python $($csArgs -join ' ')"
                $rCs = Invoke-ProcessCapture -FilePath $pyExe -Arguments $csArgs -WorkingDirectory $targetEngine -TimeoutSec 30 -LiveLogs $logs
                if (-not $rCs.ok) {
                    $ok = $false; $exitCode = $rCs.exit_code
                } else {
                    Add-JobLog -LogList $logs -Message 'OK: Stile di comunicazione aggiornato (attivo dalla prossima chat).'
                }
            }
            Set-JobProgress -JobRef $JobRef -BumpState
        }
        default {
            $ok = $false; $exitCode = 1; [void]$logs.Add("Step sconosciuto: $Step")
        }
    }

    return @{
        ok        = $ok
        step      = $Step
        dry_run   = $IsDryRun
        exit_code = $exitCode
        logs      = @($logs)
    }
}

function Set-ClipboardTextSafe {
    param([string]$Text)
    try {
        Set-Clipboard -Value $Text -ErrorAction Stop
    } catch {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue
        [System.Windows.Forms.Clipboard]::SetText($Text)
    }
}

$script:Jobs = [hashtable]::Synchronized(@{})

$WorkerFunctionNames = @(
    'Write-InstallerLog',
    'Add-JobLog',
    'Set-JobProgress',
    'Set-ClipboardTextSafe',
    'Refresh-ProcessPath',
    'Resolve-ExePath',
    'Test-RealPythonExe',
    'Resolve-PythonExe',
    'Resolve-PythonwExe',
    'Repair-PythonEnvironment',
    'Resolve-NodeAndNpm',
    'Add-DirToProcessPath',
    'Resolve-EffectiveEngineRoot',
    'Get-AntigravityAppSettings',
    'Test-AntigravityRunInBackground',
    'Test-AntigravityTaskbarPinned',
    'Test-ChromeDevToolsMcpConfigured',
    'Test-SuitePluginsEnabled',
    'Find-LocalPackageInstaller',
    'Invoke-ElevatedInstaller',
    'Install-LocalPackage',
    'Get-WindowsBuildNumber',
    'Test-IsWindows11',
    'Test-DeveloperModeEnabled',
    'Enable-WindowsDeveloperMode',
    'Test-Win11ContextMenuInstalled',
    'Test-Win10ContextMenuInstalled',
    'Install-ContextMenuIntegration',
    'Invoke-ProcessCapture',
    'Get-CommandVersionLine',
    'Get-InstallerState',
    'Invoke-WizardStep'
)

$script:AllScriptFunctionNames = @()
if (-not [string]::IsNullOrWhiteSpace($PSCommandPath) -and (Test-Path -LiteralPath $PSCommandPath -PathType Leaf)) {
    try {
        $astTokens = $null
        $astErrors = $null
        $astRoot = [System.Management.Automation.Language.Parser]::ParseFile($PSCommandPath, [ref]$astTokens, [ref]$astErrors)
        if ($null -ne $astRoot) {
            $script:AllScriptFunctionNames = @(
                $astRoot.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true) |
                    ForEach-Object { $_.Name } |
                    Where-Object { $_ -and $_ -notin @('Start-AsyncWizardJob') } |
                    Select-Object -Unique
            )
        }
    } catch {
        $script:AllScriptFunctionNames = @()
    }
}

function Start-AsyncWizardJob {
    param(
        [string]$Step,
        [object]$Params,
        [string]$CurrentBaseDir
    )
    $jobId = [Guid]::NewGuid().ToString('N').Substring(0, 12)
    $job = [hashtable]::Synchronized(@{
        id            = $jobId
        step          = $Step
        status        = 'running'
        current_task  = $Step
        state_version = 0
        started_at    = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        logs          = [System.Collections.ArrayList]::Synchronized((New-Object System.Collections.ArrayList))
        result        = $null
        ps            = $null
        runspace      = $null
        handle        = $null
    })
    $script:Jobs[$jobId] = $job

    $iss = [System.Management.Automation.Runspaces.InitialSessionState]::CreateDefault()
    $exportNames = @($WorkerFunctionNames + $script:AllScriptFunctionNames | Where-Object { $_ } | Select-Object -Unique)
    foreach ($fnName in $exportNames) {
        $cmdInfo = Get-Command -Name $fnName -CommandType Function -ErrorAction SilentlyContinue
        if ($null -ne $cmdInfo) {
            $entry = New-Object System.Management.Automation.Runspaces.SessionStateFunctionEntry($fnName, $cmdInfo.Definition)
            $iss.Commands.Add($entry)
        }
    }
    $rs = [System.Management.Automation.Runspaces.RunspaceFactory]::CreateRunspace($iss)
    $rs.ApartmentState = [System.Threading.ApartmentState]::STA
    $rs.ThreadOptions = [System.Management.Automation.Runspaces.PSThreadOptions]::ReuseThread
    $rs.Open()
    $rs.SessionStateProxy.SetVariable('DryRun', [bool]$DryRun)
    $rs.SessionStateProxy.SetVariable('EngineRoot', $EngineRoot)
    $rs.SessionStateProxy.SetVariable('InstallerDir', $InstallerDir)
    $rs.SessionStateProxy.SetVariable('LogFilePath', $LogFilePath)

    $ps = [PowerShell]::Create()
    $ps.Runspace = $rs
    [void]$ps.AddScript({
        param($JobObj, $StepName, $StepParams, $CurBase, $IsDry, $FallbackEng)
        try {
            $res = Invoke-WizardStep -Step $StepName -Params $StepParams -CurrentBaseDir $CurBase -IsDryRun $IsDry -FallbackEngineRoot $FallbackEng -JobRef $JobObj
            $JobObj.result = $res
            $JobObj.status = if ($res.ok) { 'done' } else { 'error' }
        } catch {
            $errMsg = "ERRORE INTERNO STEP $StepName`: $($_.Exception.Message) | $($_.ScriptStackTrace)"
            [void]$JobObj.logs.Add($errMsg)
            Write-InstallerLog $errMsg
            $JobObj.result = @{
                ok        = $false
                step      = $StepName
                dry_run   = $IsDry
                exit_code = 1
                logs      = @($JobObj.logs)
            }
            $JobObj.status = 'error'
        }
    }).AddArgument($job).AddArgument($Step).AddArgument($Params).AddArgument($CurrentBaseDir).AddArgument([bool]$DryRun).AddArgument($EngineRoot)

    $job.ps = $ps
    $job.runspace = $rs
    $job.handle = $ps.BeginInvoke()
    Write-InstallerLog "Job avviato: id=$jobId step=$Step"
    return $jobId
}

function Send-HttpBytes {
    param(
        [System.Net.HttpListenerResponse]$Response,
        [int]$StatusCode,
        [string]$ContentType,
        [byte[]]$Bytes
    )
    try {
        $Response.StatusCode = $StatusCode
        if (-not [string]::IsNullOrWhiteSpace($ContentType)) {
            $Response.ContentType = $ContentType
        }
        $Response.ContentLength64 = $Bytes.Length
        if ($Bytes.Length -gt 0) {
            $Response.OutputStream.Write($Bytes, 0, $Bytes.Length)
        }
    } catch {
        Write-InstallerLog "Send-HttpBytes warning: $($_.Exception.Message)"
    } finally {
        try { $Response.OutputStream.Close() } catch {}
        try { $Response.Close() } catch {}
    }
}

function Send-JsonResponse {
    param(
        [System.Net.HttpListenerResponse]$Response,
        [int]$StatusCode,
        [object]$Payload
    )
    $json = $Payload | ConvertTo-Json -Depth 8 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    Send-HttpBytes -Response $Response -StatusCode $StatusCode -ContentType 'application/json; charset=utf-8' -Bytes $bytes
}

function Launch-WizardBrowser {
    param(
        [string]$Url,
        [string]$ProfileName = 'BackOfficeInstallerEdge',
        [string]$AppId = 'BackOffice.Installer',
        [string]$DisplayName = 'Back-Office Installer',
        [string]$IconPath = '',
        [string]$TitleMatch = 'Installer & Diagnostica'
    )
    $winW = 1040
    $winH = 700
    if ([string]::IsNullOrWhiteSpace($IconPath)) {
        $IconPath = $InstallerIcoPath
    }
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue
        $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
        if ($null -ne $wa -and $wa.Width -gt 400 -and $wa.Height -gt 400) {
            $winW = [Math]::Min(1080, [Math]::Max(760, [int]($wa.Width - 60)))
            $winH = [Math]::Min(780, [Math]::Max(560, [int]($wa.Height - 40)))
        }
    } catch {
    }
    $edgeExe = Resolve-ExePath -Names @('msedge.exe') -Candidates @(
        (Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe'),
        (Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe')
    )
    $profileDir = Join-Path $env:TEMP $ProfileName
    $launchedProc = $null
    if ($edgeExe) {
        $launchedProc = Start-Process -PassThru -FilePath $edgeExe -ArgumentList @("--app=$Url", "--window-size=$winW,$winH", '--window-position=40,16', "--user-data-dir=$profileDir", '--no-first-run', '--disable-default-apps')
    } else {
        $chromeExe = Resolve-ExePath -Names @('chrome.exe') -Candidates @(
            (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
            (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe')
        )
        if ($chromeExe) {
            $chromeProfileDir = Join-Path $env:TEMP ($ProfileName + '_Chrome')
            $launchedProc = Start-Process -PassThru -FilePath $chromeExe -ArgumentList @("--app=$Url", "--window-size=$winW,$winH", '--window-position=40,16', "--user-data-dir=$chromeProfileDir", '--no-first-run', '--disable-default-apps')
        } else {
            Start-Process $Url
        }
    }
    if ($null -ne $launchedProc -and (Test-Path -LiteralPath $IdentityScriptPath -PathType Leaf)) {
        try {
            $idArgs = @(
                '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
                '-File', "`"$IdentityScriptPath`"",
                '-TargetPid', "$($launchedProc.Id)",
                '-TitleMatch', "`"$TitleMatch`"",
                '-AppId', "`"$AppId`"",
                '-DisplayName', "`"$DisplayName`"",
                '-IconPath', "`"$IconPath`""
            )
            Start-Process -FilePath 'powershell.exe' -ArgumentList $idArgs -WindowStyle Hidden | Out-Null
        } catch {
        }
    }
}

$SelectedPort = Find-FreePort -Preferred $Port
$Prefix = "http://127.0.0.1:${SelectedPort}/"
$Listener = New-Object System.Net.HttpListener
$Listener.Prefixes.Add($Prefix)
$Listener.Start()

Write-InstallerLog "BACKOFFICE_INSTALLER_READY $Prefix (DryRun=$([bool]$DryRun))"
Write-Output "BACKOFFICE_INSTALLER_READY $Prefix (DryRun=$([bool]$DryRun))"

if (-not $NoBrowser) {
    Launch-WizardBrowser -Url $Prefix
}

$Running = $true
try {
    while ($Running -and $Listener.IsListening) {
        $context = $Listener.GetContext()
        $req = $context.Request
        $res = $context.Response
        $path = $req.Url.AbsolutePath

        try {
            if ($req.HttpMethod -eq 'OPTIONS') {
                Send-HttpBytes -Response $res -StatusCode 204 -ContentType '' -Bytes ([byte[]]@())
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/favicon.ico') {
                if (Test-Path -LiteralPath $InstallerIcoPath -PathType Leaf) {
                    $res.Headers['Cache-Control'] = 'no-store'
                    $icoBytes = [System.IO.File]::ReadAllBytes($InstallerIcoPath)
                    Send-HttpBytes -Response $res -StatusCode 200 -ContentType 'image/x-icon' -Bytes $icoBytes
                } else {
                    Send-HttpBytes -Response $res -StatusCode 204 -ContentType '' -Bytes ([byte[]]@())
                }
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/favicon.png') {
                if (Test-Path -LiteralPath $InstallerPngPath -PathType Leaf) {
                    $res.Headers['Cache-Control'] = 'no-store'
                    $pngBytes = [System.IO.File]::ReadAllBytes($InstallerPngPath)
                    Send-HttpBytes -Response $res -StatusCode 200 -ContentType 'image/png' -Bytes $pngBytes
                } else {
                    Send-HttpBytes -Response $res -StatusCode 404 -ContentType 'text/plain' -Bytes ([byte[]]@())
                }
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/manifest.webmanifest') {
                $manifestObj = @{
                    name       = 'Back-Office Installer'
                    short_name = 'BO Installer'
                    display    = 'standalone'
                    start_url  = '/'
                    icons      = @(
                        @{ src = '/favicon.png'; sizes = '128x128'; type = 'image/png' }
                    )
                }
                $manifestBytes = [System.Text.Encoding]::UTF8.GetBytes(($manifestObj | ConvertTo-Json -Depth 5 -Compress))
                $res.Headers['Cache-Control'] = 'no-store'
                Send-HttpBytes -Response $res -StatusCode 200 -ContentType 'application/manifest+json; charset=utf-8' -Bytes $manifestBytes
            } elseif ($req.HttpMethod -eq 'GET' -and ($path -eq '/' -or $path -eq '/index.html')) {
                $htmlBytes = [System.IO.File]::ReadAllBytes($UiHtmlPath)
                Send-HttpBytes -Response $res -StatusCode 200 -ContentType 'text/html; charset=utf-8' -Bytes $htmlBytes
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/api/health') {
                Send-JsonResponse -Response $res -StatusCode 200 -Payload @{ ok = $true }
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/api/state') {
                $st = Get-InstallerState -CurrentBaseDir $BaseDir
                Send-JsonResponse -Response $res -StatusCode 200 -Payload $st
            } elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/run-step') {
                $reader = New-Object System.IO.StreamReader($req.InputStream, [System.Text.Encoding]::UTF8)
                $bodyRaw = $reader.ReadToEnd()
                $reader.Close()
                $bodyObj = if (-not [string]::IsNullOrWhiteSpace($bodyRaw)) { $bodyRaw | ConvertFrom-Json } else { $null }
                $stepName = if ($null -ne $bodyObj -and $null -ne $bodyObj.PSObject.Properties['step']) { [string]$bodyObj.step } else { '' }
                $stepParams = if ($null -ne $bodyObj -and $null -ne $bodyObj.PSObject.Properties['params']) { $bodyObj.params } else { $null }
                if ($stepName -eq 'setup-repos' -and $null -ne $stepParams -and $null -ne $stepParams.PSObject.Properties['base_dir'] -and -not [string]::IsNullOrWhiteSpace([string]$stepParams.base_dir)) {
                    $BaseDir = ([string]$stepParams.base_dir).Trim()
                }
                $isSync = ($req.QueryString['sync'] -eq '1')
                if ($isSync) {
                    $stepRes = Invoke-WizardStep -Step $stepName -Params $stepParams -CurrentBaseDir $BaseDir -IsDryRun ([bool]$DryRun) -FallbackEngineRoot $EngineRoot
                    Send-JsonResponse -Response $res -StatusCode 200 -Payload $stepRes
                } else {
                    $jid = Start-AsyncWizardJob -Step $stepName -Params $stepParams -CurrentBaseDir $BaseDir
                    Send-JsonResponse -Response $res -StatusCode 202 -Payload @{ ok = $true; job_id = $jid; status = 'running'; step = $stepName }
                }
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/api/job') {
                $jid = $req.QueryString['id']
                $offset = 0
                [void][int]::TryParse($req.QueryString['offset'], [ref]$offset)
                if ([string]::IsNullOrWhiteSpace($jid) -or -not $script:Jobs.ContainsKey($jid)) {
                    Send-JsonResponse -Response $res -StatusCode 404 -Payload @{ ok = $false; error = "Job non trovato: $jid" }
                } else {
                    $job = $script:Jobs[$jid]
                    $allLogs = @($job.logs.ToArray())
                    $total = $allLogs.Count
                    $slice = New-Object System.Collections.Generic.List[string]
                    for ($idx = $offset; $idx -lt $total; $idx++) {
                        $slice.Add([string]$allLogs[$idx])
                    }
                    $elapsedSec = [Math]::Max(0, [int]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [long]$job.started_at))
                    $payload = @{
                        ok            = $true
                        job_id        = $jid
                        step          = $job.step
                        status        = $job.status
                        current_task  = [string]$job.current_task
                        state_version = [int]$job.state_version
                        elapsed_sec   = $elapsedSec
                        logs          = $slice.ToArray()
                        next_offset   = $total
                        result        = if ($job.status -ne 'running') { $job.result } else { $null }
                    }
                    if ($job.status -ne 'running' -and $null -ne $job.ps) {
                        try { $job.ps.Dispose() } catch {}
                        try { $job.runspace.Close(); $job.runspace.Dispose() } catch {}
                        $job.ps = $null
                        $job.runspace = $null
                    }
                    Send-JsonResponse -Response $res -StatusCode 200 -Payload $payload
                }
            } elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/job-cancel') {
                $jid = $req.QueryString['id']
                if ([string]::IsNullOrWhiteSpace($jid) -or -not $script:Jobs.ContainsKey($jid)) {
                    Send-JsonResponse -Response $res -StatusCode 404 -Payload @{ ok = $false; error = "Job non trovato: $jid" }
                } else {
                    $job = $script:Jobs[$jid]
                    if ($job.status -eq 'running') {
                        try { if ($null -ne $job.ps) { $job.ps.Stop() } } catch {}
                        $job.status = 'cancelled'
                        [void]$job.logs.Add('--- Operazione annullata dall''utente ---')
                        $job.result = @{ ok = $false; step = $job.step; dry_run = [bool]$DryRun; exit_code = -2; logs = @($job.logs.ToArray()) }
                    }
                    Send-JsonResponse -Response $res -StatusCode 200 -Payload @{ ok = $true; job_id = $jid; status = $job.status }
                }
            } elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/open-terminal') {
                if (-not (Test-Path -LiteralPath $LogFilePath -PathType Leaf)) {
                    Write-InstallerLog 'Log live inizializzato.'
                }
                if (-not $DryRun) {
                    $tailCmd = "`$Host.UI.RawUI.WindowTitle = 'Back-Office Installer — Log Live'; Get-Content -LiteralPath '$LogFilePath' -Wait -Tail 50"
                    Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoExit', '-NoProfile', '-Command', $tailCmd)
                }
                Send-JsonResponse -Response $res -StatusCode 200 -Payload @{ ok = $true; log_file = $LogFilePath }
            } elseif ($req.HttpMethod -eq 'GET' -and $path -eq '/api/remote-support-status') {
                $bsStateFile = Join-Path $env:TEMP 'backoffice_remote_bootstrap_state.json'
                $bsRunning = $false
                $bsPayload = @{ ok = $true; running = $false; status = 'idle'; code = $null; mode = $null; url = $null; port = 0; log_file = $LogFilePath }
                if (Test-Path -LiteralPath $bsStateFile -PathType Leaf) {
                    try {
                        $bsRaw = [System.IO.File]::ReadAllText($bsStateFile, [System.Text.Encoding]::UTF8)
                        $bsObj = $bsRaw | ConvertFrom-Json
                        if ($null -ne $bsObj -and $null -ne $bsObj.pid) {
                            $bsProc = Get-Process -Id ([int]$bsObj.pid) -ErrorAction SilentlyContinue
                            if ($null -ne $bsProc) {
                                $bsRunning = $true
                                $bsPayload = @{
                                    ok       = $true
                                    running  = $true
                                    status   = [string]$bsObj.status
                                    code     = $bsObj.code
                                    mode     = [string]$bsObj.mode
                                    url      = [string]$bsObj.url
                                    port     = [int]$bsObj.port
                                    log_file = $LogFilePath
                                }
                            }
                        }
                    } catch {}
                }
                Send-JsonResponse -Response $res -StatusCode 200 -Payload $bsPayload
            } elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/remote-support-open') {
                $bsStateFile = Join-Path $env:TEMP 'backoffice_remote_bootstrap_state.json'
                $bsScript = Join-Path $InstallerDir 'bootstrap_remote_support.mjs'
                $existing = $null
                if (Test-Path -LiteralPath $bsStateFile -PathType Leaf) {
                    try {
                        $bsRaw = [System.IO.File]::ReadAllText($bsStateFile, [System.Text.Encoding]::UTF8)
                        $bsObj = $bsRaw | ConvertFrom-Json
                        if ($null -ne $bsObj -and $null -ne $bsObj.pid) {
                            $bsProc = Get-Process -Id ([int]$bsObj.pid) -ErrorAction SilentlyContinue
                            if ($null -ne $bsProc -and -not [string]::IsNullOrWhiteSpace([string]$bsObj.url)) {
                                $existing = $bsObj
                            }
                        }
                    } catch {}
                }
                if ($null -ne $existing) {
                    if (-not $DryRun) {
                        Launch-WizardBrowser -Url ([string]$existing.url) -ProfileName 'BackOfficeBootstrapEdge' -AppId 'BackOffice.RemoteBootstrap' -DisplayName 'Assistenza Remota' -IconPath $BootstrapIcoPath -TitleMatch 'Assistenza Remota Bootstrap'
                    }
                    Send-JsonResponse -Response $res -StatusCode 200 -Payload @{
                        ok              = $true
                        running         = $true
                        already_running = $true
                        status          = [string]$existing.status
                        code            = $existing.code
                        mode            = [string]$existing.mode
                        url             = [string]$existing.url
                        port            = [int]$existing.port
                    }
                } elseif (-not (Test-Path -LiteralPath $bsScript -PathType Leaf)) {
                    Send-JsonResponse -Response $res -StatusCode 404 -Payload @{ ok = $false; error = "Script bootstrap non trovato: $bsScript" }
                } else {
                    $portableNode = Join-Path $InstallerDir 'packages\node_portable\node.exe'
                    $nodeExe = if (Test-Path -LiteralPath $portableNode -PathType Leaf) { $portableNode } else { (Resolve-NodeAndNpm).node }
                    if (-not $nodeExe) {
                        Send-JsonResponse -Response $res -StatusCode 500 -Payload @{ ok = $false; error = 'node.exe non trovato (né portabile in installer\packages\node_portable\node.exe né di sistema).' }
                    } else {
                        $extraArgs = if ($DryRun) { ' --auto-start --mode full --no-browser' } else { ' --auto-start --mode full' }
                        $psi = New-Object System.Diagnostics.ProcessStartInfo
                        $psi.FileName = $nodeExe
                        $psi.WorkingDirectory = $EngineRoot
                        $psi.UseShellExecute = $false
                        $psi.CreateNoWindow = $true
                        $psi.Arguments = "`"$bsScript`"$extraArgs"
                        [void][System.Diagnostics.Process]::Start($psi)
                        $startedObj = $null
                        for ($i = 0; $i -lt 20; $i++) {
                            Start-Sleep -Milliseconds 250
                            if (Test-Path -LiteralPath $bsStateFile -PathType Leaf) {
                                try {
                                    $bsRaw = [System.IO.File]::ReadAllText($bsStateFile, [System.Text.Encoding]::UTF8)
                                    $cand = $bsRaw | ConvertFrom-Json
                                    if ($null -ne $cand -and $cand.port -gt 0 -and $cand.code) {
                                        $startedObj = $cand
                                        break
                                    }
                                } catch {}
                            }
                        }
                        if ($null -ne $startedObj) {
                            Send-JsonResponse -Response $res -StatusCode 200 -Payload @{
                                ok              = $true
                                running         = $true
                                already_running = $false
                                status          = [string]$startedObj.status
                                code            = $startedObj.code
                                mode            = [string]$startedObj.mode
                                url             = [string]$startedObj.url
                                port            = [int]$startedObj.port
                            }
                        } else {
                            Send-JsonResponse -Response $res -StatusCode 200 -Payload @{
                                ok      = $true
                                running = $true
                                status  = 'starting'
                                code    = $null
                            }
                        }
                    }
                }
            } elseif ($req.HttpMethod -eq 'POST' -and $path -eq '/api/shutdown') {
                $Running = $false
                Send-JsonResponse -Response $res -StatusCode 200 -Payload @{ ok = $true; message = 'Chiusura installer in corso.' }
            } else {
                Send-JsonResponse -Response $res -StatusCode 404 -Payload @{ ok = $false; error = "Endpoint non trovato: $path" }
            }
        } catch {
            Write-InstallerLog "HTTP handler error on $path`: $($_.Exception.Message)"
            try {
                Send-JsonResponse -Response $res -StatusCode 500 -Payload @{ ok = $false; error = $_.Exception.Message }
            } catch {
            }
        }
    }
} finally {
    foreach ($k in @($script:Jobs.Keys)) {
        $j = $script:Jobs[$k]
        try { if ($null -ne $j.ps) { $j.ps.Stop(); $j.ps.Dispose() } } catch {}
        try { if ($null -ne $j.runspace) { $j.runspace.Close(); $j.runspace.Dispose() } } catch {}
    }
    try { $Listener.Stop() } catch {}
    try { $Listener.Close() } catch {}
    Write-InstallerLog 'Installer terminato.'
}

exit 0

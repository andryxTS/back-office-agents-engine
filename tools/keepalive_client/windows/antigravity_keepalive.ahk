#Requires AutoHotkey v2.0
#SingleInstance Force
Persistent

; ============================================================================
; Antigravity Back-Office Keep-Alive (Windows AutoHotkey v2)
; Difesa in profondità a 4 livelli per mantenere attiva la uVM remota:
; 1) Hot-reload ~/.gemini/keepalive_config.json (flag `enabled` + parametri)
; 2) Cadenza adattiva pomeridiana (180m <14:00 -> 90m 14-17 -> 60m >=17:00)
; 3) Intercettazione nativa spegnimento/riavvio (WM_QUERYENDSESSION +
;    ShutdownBlockReasonCreate + eod --fast ~12s) con debounce intelligente
; 4) Intercettazione blocco schermo (WTS_SESSION_LOCK), risveglio da
;    sospensione (WM_POWERBROADCAST) e chiusura di Antigravity.exe
; ============================================================================

global KeepAliveScript := A_ScriptDir "\..\agy_keepalive.py"
global PythonExe := "pythonw.exe" ; Sottosistema GUI: evita finestre console lampo all'avvio/ping
global GeminiDir := EnvGet("USERPROFILE") "\.gemini"
global ConfigPath := GeminiDir "\keepalive_config.json"
global StatePath := GeminiDir "\keepalive_state.json"
global LogFilePath := GeminiDir "\logs\agy_keepalive.log"

; Configurazione caricata da keepalive_config.json (con hot-reload su mtime)
global ConfigEnabled := true
global AdaptiveSchedule := true
global MorningIntervalMin := 180
global AfternoonIntervalMin := 90
global EveningIntervalMin := 60
global EodMinGapMin := 25
global LastConfigMtime := ""

; Stato runtime
global IsBusy := false
global IsPaused := false
global ShutdownInProgress := false
global WasAgyRunning := ProcessExist("Antigravity.exe") != 0
global AuthAlertShown := false
global LastSuccessEpoch := 0
global LastRunDate := ""
global CoverageUntilStr := ""

; Priorità anticipata allo spegnimento Windows (prima della chiusura rete/app standard)
try DllCall("kernel32\SetProcessShutdownParameters", "UInt", 0x3FF, "UInt", 0, "Int")

; Finestra top-level nascosta dedicata per ShutdownBlockReasonCreate e WTS notifications
global ShutdownGui := Gui("+ToolWindow -Caption", "Back-Office Keep-Alive")
ShutdownGui.AddText("w320", "Invio ultimo segnale di continuità al Bot Telegram...")
ShutdownGui.Show("Hide")
global ShutdownHwnd := ShutdownGui.Hwnd

; Registrazione notifiche sessione Windows (blocco/sblocco schermo)
global WtsRegistered := false
try {
    WtsRegistered := DllCall("wtsapi32\WTSRegisterSessionNotification", "Ptr", ShutdownHwnd, "UInt", 0, "Int") != 0
}

; Hook messaggi Windows
OnMessage(0x0011, OnQueryEndSession)   ; WM_QUERYENDSESSION
OnMessage(0x0016, OnEndSession)        ; WM_ENDSESSION
OnMessage(0x02B1, OnWtsSessionChange)  ; WM_WTSSESSION_CHANGE
OnMessage(0x0218, OnPowerBroadcast)    ; WM_POWERBROADCAST
OnExit(OnScriptExit)

; Caricamento iniziale config e stato
ReloadConfigIfChanged(true)
LoadInitialState()

; Costruzione Tray Menu in Italiano
A_TrayMenu.Delete()
A_TrayMenu.Add("Controlla adesso", MenuPingNow)
A_TrayMenu.Add("Avvia giornata (start_day)", MenuStartDay)
A_TrayMenu.Add("Chiudi turno (+6h eod)", MenuEod)
A_TrayMenu.Add()
A_TrayMenu.Add("Pausa / Riprendi", MenuTogglePause)
A_TrayMenu.Add("Apri log", MenuOpenLog)
A_TrayMenu.Add()
A_TrayMenu.Add("Esci", MenuExit)
A_TrayMenu.Default := "Controlla adesso"
UpdateTrayTip()

; Timer:
; 1) Avvio giornata 30 secondi dopo il logon (attesa stabilizzazione rete Windows)
SetTimer(TimerStartDay, -30000)
; 2) Scheduler adattivo leggero ogni 60 secondi (hot-reload config + cadenza 180/90/60m)
SetTimer(CheckAdaptiveSchedule, 60000)
; 3) Monitor leggero chiusura Antigravity.exe ogni 10 secondi
SetTimer(CheckAgyProcess, 10000)

; ---- Utilità Config & Stato ----

GetUnixEpochNow() {
    return DateDiff(A_NowUTC, "19700101000000", "Seconds")
}

MinutesSinceLastSuccess() {
    global LastSuccessEpoch
    if (LastSuccessEpoch <= 0) {
        return 999999
    }
    diffSec := GetUnixEpochNow() - LastSuccessEpoch
    if (diffSec < 0) {
        return 0
    }
    return diffSec / 60.0
}

GetCurrentIntervalMinutes() {
    global AdaptiveSchedule, MorningIntervalMin, AfternoonIntervalMin, EveningIntervalMin
    if (!AdaptiveSchedule) {
        return Max(15, MorningIntervalMin)
    }
    curHour := Integer(FormatTime(, "H"))
    if (curHour < 14) {
        return Max(15, MorningIntervalMin)
    }
    if (curHour < 17) {
        return Max(15, AfternoonIntervalMin)
    }
    return Max(15, EveningIntervalMin)
}

ReloadConfigIfChanged(force := false) {
    global ConfigPath, LastConfigMtime
    global ConfigEnabled, AdaptiveSchedule, MorningIntervalMin, AfternoonIntervalMin, EveningIntervalMin, EodMinGapMin

    if (!FileExist(ConfigPath)) {
        if (force) {
            LastConfigMtime := ""
        }
        return
    }

    mtime := ""
    try mtime := FileGetTime(ConfigPath, "M")
    if (!force && mtime != "" && mtime = LastConfigMtime) {
        return
    }
    LastConfigMtime := mtime

    raw := ""
    try raw := FileRead(ConfigPath, "UTF-8")
    if (raw = "") {
        return
    }

    if (RegExMatch(raw, 'i)"enabled"\s*:\s*(true|false)', &m)) {
        ConfigEnabled := (StrLower(m[1]) = "true")
    }
    if (RegExMatch(raw, 'i)"adaptive_schedule"\s*:\s*(true|false)', &m)) {
        AdaptiveSchedule := (StrLower(m[1]) = "true")
    }
    if (RegExMatch(raw, 'i)"morning_interval_minutes"\s*:\s*(\d+)', &m)) {
        MorningIntervalMin := Max(15, Integer(m[1]))
    }
    if (RegExMatch(raw, 'i)"afternoon_interval_minutes"\s*:\s*(\d+)', &m)) {
        AfternoonIntervalMin := Max(15, Integer(m[1]))
    }
    if (RegExMatch(raw, 'i)"evening_interval_minutes"\s*:\s*(\d+)', &m)) {
        EveningIntervalMin := Max(15, Integer(m[1]))
    }
    if (RegExMatch(raw, 'i)"eod_min_gap_minutes"\s*:\s*(\d+)', &m)) {
        EodMinGapMin := Max(1, Integer(m[1]))
    }
    UpdateTrayTip()
}

LoadInitialState() {
    global StatePath, LastSuccessEpoch, LastRunDate, CoverageUntilStr
    if (!FileExist(StatePath)) {
        return
    }
    raw := ""
    try raw := FileRead(StatePath, "UTF-8")
    if (raw = "") {
        return
    }
    if (RegExMatch(raw, '"date"\s*:\s*"(\d{4}-\d{2}-\d{2})"', &m)) {
        LastRunDate := m[1]
    }
    if (RegExMatch(raw, '"last_run_ts"\s*:\s*([0-9]+(?:\.[0-9]+)?)', &m)) {
        LastSuccessEpoch := Integer(Float(m[1]))
    }
    if (RegExMatch(raw, '"coverage_until"\s*:\s*"(\d{2}:\d{2})"', &m)) {
        CoverageUntilStr := m[1]
    }
}

UpdateTrayTip() {
    global ConfigEnabled, IsPaused, CoverageUntilStr
    if (!ConfigEnabled) {
        A_IconTip := "Back-Office Keep-Alive (DISATTIVATO da config)"
        return
    }
    if (IsPaused) {
        A_IconTip := "Back-Office Keep-Alive (IN PAUSA)"
        return
    }
    intervalMin := GetCurrentIntervalMinutes()
    if (CoverageUntilStr != "") {
        A_IconTip := "Back-Office Keep-Alive | Ogni " intervalMin "m | Copertura: " CoverageUntilStr
    } else {
        A_IconTip := "Back-Office Keep-Alive | Ogni " intervalMin "m"
    }
}

; ---- Gestori Timer ----

TimerStartDay() {
    global IsPaused, ConfigEnabled
    ReloadConfigIfChanged()
    if (IsPaused || !ConfigEnabled) {
        return
    }
    RunKeepAlive("start_day", false)
}

CheckAdaptiveSchedule() {
    global IsPaused, ConfigEnabled, IsBusy, LastRunDate
    ReloadConfigIfChanged()
    UpdateTrayTip()
    if (IsPaused || !ConfigEnabled || IsBusy) {
        return
    }

    today := FormatTime(, "yyyy-MM-dd")
    if (LastRunDate != "" && LastRunDate != today) {
        RunKeepAlive("start_day", false)
        return
    }

    targetMin := GetCurrentIntervalMinutes()
    if (MinutesSinceLastSuccess() >= targetMin) {
        RunKeepAlive("ping", false)
    }
}

CheckAgyProcess() {
    global WasAgyRunning, IsPaused, ConfigEnabled, EodMinGapMin
    isNowRunning := ProcessExist("Antigravity.exe") != 0
    if (WasAgyRunning && !isNowRunning) {
        WasAgyRunning := false
        ReloadConfigIfChanged()
        if (!IsPaused && ConfigEnabled && MinutesSinceLastSuccess() >= EodMinGapMin) {
            RunKeepAlive("eod", true)
        }
        return
    }
    WasAgyRunning := isNowRunning
}

RunLockEod() {
    global IsPaused, ConfigEnabled, IsBusy, EodMinGapMin
    ReloadConfigIfChanged()
    if (IsPaused || !ConfigEnabled || IsBusy) {
        return
    }
    if (MinutesSinceLastSuccess() >= EodMinGapMin) {
        RunKeepAlive("eod", false)
    }
}

CheckResumeCatchUp() {
    global IsPaused, ConfigEnabled, IsBusy, LastRunDate
    ReloadConfigIfChanged()
    if (IsPaused || !ConfigEnabled || IsBusy) {
        return
    }
    today := FormatTime(, "yyyy-MM-dd")
    if (LastRunDate != today) {
        RunKeepAlive("start_day", false)
        return
    }
    if (MinutesSinceLastSuccess() >= GetCurrentIntervalMinutes()) {
        RunKeepAlive("ping", false)
    }
}

; ---- Hook Eventi Windows (Shutdown, Lock/Unlock, Sospensione/Risveglio) ----

OnQueryEndSession(wParam, lParam, msg, hwnd) {
    global ShutdownInProgress, ConfigEnabled, IsPaused, IsBusy, EodMinGapMin

    ReloadConfigIfChanged()
    if (ShutdownInProgress || !ConfigEnabled || IsPaused || IsBusy) {
        return 1
    }
    if (MinutesSinceLastSuccess() < EodMinGapMin) {
        return 1
    }

    ShutdownInProgress := true
    blockCreated := false
    try {
        blockCreated := DllCall(
            "user32\ShutdownBlockReasonCreate",
            "Ptr", hwnd,
            "WStr", "Invio ultimo segnale di continuità al Bot Telegram (~12s)...",
            "Int"
        ) != 0
    }

    try {
        RunKeepAlive("eod", false, true)
    } finally {
        if (blockCreated) {
            try DllCall("user32\ShutdownBlockReasonDestroy", "Ptr", hwnd, "Int")
        }
        ShutdownInProgress := false
    }
    return 1
}

OnEndSession(wParam, lParam, msg, hwnd) {
    global ShutdownInProgress
    if (wParam = 0) {
        ; Spegnimento annullato dall'utente: assicuriamo pulizia
        try DllCall("user32\ShutdownBlockReasonDestroy", "Ptr", hwnd, "Int")
        ShutdownInProgress := false
    }
    return 0
}

OnWtsSessionChange(wParam, lParam, msg, hwnd) {
    global ConfigEnabled, IsPaused, IsBusy, EodMinGapMin
    if (wParam = 0x7) {
        ; WTS_SESSION_LOCK (Win+L o blocco automatico schermo)
        ReloadConfigIfChanged()
        if (ConfigEnabled && !IsPaused && !IsBusy && MinutesSinceLastSuccess() >= EodMinGapMin) {
            SetTimer(RunLockEod, -1500)
        }
    } else if (wParam = 0x8) {
        ; WTS_SESSION_UNLOCK
        SetTimer(CheckResumeCatchUp, -5000)
    }
    return 0
}

OnPowerBroadcast(wParam, lParam, msg, hwnd) {
    if (wParam = 0x0012 || wParam = 0x0007) {
        ; PBT_APMRESUMEAUTOMATIC (0x12) o PBT_APMRESUMESUSPEND (0x07)
        SetTimer(CheckResumeCatchUp, -20000)
    }
    return 1
}

OnScriptExit(ExitReason, ExitCode) {
    global WtsRegistered, ShutdownHwnd
    if (WtsRegistered) {
        try DllCall("wtsapi32\WTSUnRegisterSessionNotification", "Ptr", ShutdownHwnd, "Int")
        WtsRegistered := false
    }
}

; ---- Gestori Tray Menu ----

MenuPingNow(*) {
    RunKeepAlive("ping", true, false, true)
}

MenuStartDay(*) {
    RunKeepAlive("start_day", true, false, true)
}

MenuEod(*) {
    RunKeepAlive("eod", true, false, true)
}

MenuTogglePause(*) {
    global IsPaused
    IsPaused := !IsPaused
    if (IsPaused) {
        A_TrayMenu.Check("Pausa / Riprendi")
        TrayTip("Timer keep-alive messi in pausa.", "Back-Office Keep-Alive", 1)
    } else {
        A_TrayMenu.Uncheck("Pausa / Riprendi")
        TrayTip("Timer keep-alive riattivati.", "Back-Office Keep-Alive", 1)
    }
    UpdateTrayTip()
}

MenuOpenLog(*) {
    global LogFilePath
    if (FileExist(LogFilePath)) {
        Run('notepad.exe "' LogFilePath '"')
    } else {
        MsgBox("Il file di log non esiste ancora:`n" LogFilePath, "Back-Office Keep-Alive", "Iconi")
    }
}

MenuExit(*) {
    ExitApp()
}

; ---- Core Execution ----

RunKeepAlive(mode, showFeedback := false, fastMode := false, forceRun := false) {
    global IsBusy, KeepAliveScript, PythonExe, AuthAlertShown
    global LastSuccessEpoch, LastRunDate, CoverageUntilStr

    if (IsBusy) {
        if (showFeedback) {
            TrayTip("Un controllo keep-alive è già in corso. Attendi qualche secondo.", "Back-Office Keep-Alive", 1)
        }
        return
    }

    if (!FileExist(KeepAliveScript)) {
        if (showFeedback) {
            MsgBox("Script Python non trovato:`n" KeepAliveScript, "Back-Office Keep-Alive - Errore", "Iconx")
        }
        return
    }

    IsBusy := true
    exitCode := -1
    extraFlags := ""
    if (fastMode) {
        extraFlags .= " --fast"
    }
    if (forceRun) {
        extraFlags .= " --force"
    }
    cmd := '"' PythonExe '" "' KeepAliveScript '" ' mode extraFlags

    try {
        exitCode := RunWait(cmd, , "Hide")
    } catch as err {
        IsBusy := false
        if (showFeedback) {
            TrayTip("Errore avvio Python: " err.Message, "Back-Office Keep-Alive", 3)
        }
        return
    }

    IsBusy := false

    if (exitCode = 0) {
        AuthAlertShown := false
        LastSuccessEpoch := GetUnixEpochNow()
        LastRunDate := FormatTime(, "yyyy-MM-dd")
        CoverageUntilStr := FormatTime(DateAdd(A_Now, 6, "Hours"), "HH:mm")
        UpdateTrayTip()

        if (mode = "eod" && !fastMode) {
            TrayTip(
                "Assistente remoto aggiornato: attivo per le prossime 6 ore (fino alle " CoverageUntilStr ")",
                "Back-Office Keep-Alive",
                1
            )
        } else if (showFeedback) {
            TrayTip(
                "Controllo (" mode ") riuscito. Copertura attiva fino alle " CoverageUntilStr ".",
                "Back-Office Keep-Alive",
                1
            )
        }
    } else if (exitCode = 10) {
        TrayTip(
            "Sessione agy scaduta! Apri il terminale ed esegui 'agy login' per riattivare l'assistente remoto.",
            "Back-Office Keep-Alive - Login Richiesto",
            3
        )
        if ((!AuthAlertShown || showFeedback) && !fastMode) {
            AuthAlertShown := true
            MsgBox(
                "La sessione di Antigravity CLI (agy) risulta scaduta o non autenticata (Exit Code 10).`n`n"
                . "Apri PowerShell o il Prompt dei comandi ed esegui:`n"
                . "    agy login`n`n"
                . "Dopodiché seleziona 'Controlla adesso' dall'icona nella barra di sistema.",
                "Back-Office Keep-Alive - Autenticazione Richiesta",
                "Icon!"
            )
        }
    } else if (exitCode = 2) {
        if (!fastMode) {
            TrayTip(
                "Modulo Python 'pywinpty' mancante. Esegui: pip install pywinpty",
                "Back-Office Keep-Alive - Dipendenza Mancante",
                3
            )
        }
    } else {
        if (showFeedback && !fastMode) {
            TrayTip(
                "Controllo (" mode ") terminato con errore (codice " exitCode "). Apri il log per i dettagli.",
                "Back-Office Keep-Alive",
                3
            )
        }
    }
}

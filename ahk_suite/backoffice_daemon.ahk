#Requires AutoHotkey v2.0
#SingleInstance Force
#NoTrayIcon
Persistent true

; ==============================================================================
; backoffice_daemon.ahk
; Persistent AutoHotkey v2 x64 daemon for Back-Office Agents Suite.
; Receives WM_COPYDATA IPC commands on hidden window "AntigravityBackOfficeAHKDaemon_IPC".
; ==============================================================================

global LOG_FILE := A_ScriptDir "\ahk_daemon.log"

#Include "%A_ScriptDir%\modules\sidecar_opener.ahk"
#Include "%A_ScriptDir%\modules\shell_drop_utils.ahk"
#Include "%A_ScriptDir%\modules\chat_injector.ahk"

global TRAY_UID := 0x424F ; 16975 (distinto dal 1028 nativo AHK per chiave NotifyIconSettings separata)
global TRAY_CALLBACK_MSG := 0x8001
global TRAY_TIP := "Back-Office Agents Suite — Automazioni"

global gIpcGui := 0
global gOpenQueue := []
global gIsProcessingOpen := false
global gInjectQueue := []
global gIsProcessingInject := false
global gInjectTextQueue := []
global gIsProcessingInjectText := false
global gTrayIconHandle := 0
global gTrayCustomActive := false
global gTaskbarCreatedMsg := 0

InitDaemon()

InitDaemon() {
    global gIpcGui, LOG_FILE

    try {
        DllCall("User32\SetProcessDpiAwarenessContext", "ptr", -4, "ptr")
    } catch {
    }

    SetMouseDelay(-1)
    SetKeyDelay(-1, -1)
    SetWinDelay(-1)
    CoordMode "Mouse", "Screen"
    CoordMode "ToolTip", "Screen"

    try {
        EnsureOleInitialized()
    } catch as err {
        LogMsg("WARN", "Failed to initialize OLE: " err.Message)
    }

    ; Pre-initialize IUIAutomation COM object + cached conditions once at startup
    try {
        EnsureUiaInitialized()
        LogMsg("INFO", "UIA COM object and snapshot conditions pre-initialized.")
    } catch as err {
        LogMsg("ERROR", "Failed to pre-initialize IUIAutomation: " err.Message)
    }

    ; Create hidden IPC window with exact title expected by AntigravityShellImpl.cs
    ; Expose the IPC title ONLY after SetupTray() and startup LogMsg() complete so
    ; FindWindowW/SendMessageW(WM_COPYDATA) cannot race with InitDaemon().
    gIpcGui := Gui("-Caption +ToolWindow", "AntigravityBackOfficeAHKDaemon_Booting")
    OnMessage(0x004A, OnCopyData)
    OnExit(OnDaemonExit)

    SetupTray()

    LogMsg("INFO", "Daemon ready | IPC_HWND=" gIpcGui.Hwnd " | Title='AntigravityBackOfficeAHKDaemon_IPC'")
    gIpcGui.Title := "AntigravityBackOfficeAHKDaemon_IPC"
    gIpcGui.Show("Hide")
}

SetupTray() {
    global TRAY_CALLBACK_MSG, gTaskbarCreatedMsg

    A_TrayMenu.Delete()
    A_TrayMenu.Add("Apri Home Launcher (:3016)", TrayOpenLauncher)
    A_TrayMenu.Add("Mostra Log", TrayOpenLog)
    A_TrayMenu.Add()
    A_TrayMenu.Add("Ricarica Script", (*) => Reload())
    A_TrayMenu.Add("Esci", (*) => ExitApp())
    A_TrayMenu.Default := "Apri Home Launcher (:3016)"

    OnMessage(TRAY_CALLBACK_MSG, OnTrayCallback)
    gTaskbarCreatedMsg := DllCall("User32\RegisterWindowMessageW", "Str", "TaskbarCreated", "UInt")
    if (gTaskbarCreatedMsg)
        OnMessage(gTaskbarCreatedMsg, OnTaskbarCreated)

    RegisterCustomTrayIcon()
}

LoadClassicAhkIcon() {
    cxSm := DllCall("User32\GetSystemMetrics", "Int", 49, "Int") ; SM_CXSMICON
    cySm := DllCall("User32\GetSystemMetrics", "Int", 50, "Int") ; SM_CYSMICON
    if (cxSm <= 0)
        cxSm := 16
    if (cySm <= 0)
        cySm := 16

    hMod := DllCall("Kernel32\GetModuleHandleW", "Ptr", 0, "Ptr")
    if (hMod) {
        hImg := DllCall("User32\LoadImageW", "Ptr", hMod, "UPtr", 159, "UInt", 1, "Int", cxSm, "Int", cySm, "UInt", 0, "Ptr")
        if (hImg)
            return hImg
    }

    hSmall := 0
    DllCall("Shell32\ExtractIconExW", "Str", A_AhkPath, "Int", 0, "Ptr*", 0, "Ptr*", &hSmall, "UInt", 1)
    return hSmall
}

BuildNotifyIconData(hwnd, uID, uFlags, uCallbackMessage, hIcon, tipText) {
    is64 := (A_PtrSize = 8)
    cbSize := is64 ? 976 : 956
    nid := Buffer(cbSize, 0)
    NumPut("UInt", cbSize, nid, 0)
    NumPut("Ptr", hwnd, nid, is64 ? 8 : 4)
    NumPut("UInt", uID, nid, is64 ? 16 : 8)
    NumPut("UInt", uFlags, nid, is64 ? 20 : 12)
    NumPut("UInt", uCallbackMessage, nid, is64 ? 24 : 16)
    NumPut("Ptr", hIcon, nid, is64 ? 32 : 20)
    if (tipText != "") {
        StrPut(SubStr(tipText, 1, 127), nid.Ptr + (is64 ? 40 : 24), 128, "UTF-16")
    }
    return nid
}

RegisterCustomTrayIcon() {
    global gIpcGui, gTrayIconHandle, gTrayCustomActive, TRAY_UID, TRAY_CALLBACK_MSG, TRAY_TIP

    if (!gIpcGui)
        return false

    if (!gTrayIconHandle)
        gTrayIconHandle := LoadClassicAhkIcon()

    if (gTrayIconHandle) {
        ; NIF_MESSAGE (0x01) | NIF_ICON (0x02) | NIF_TIP (0x04)
        nid := BuildNotifyIconData(gIpcGui.Hwnd, TRAY_UID, 0x07, TRAY_CALLBACK_MSG, gTrayIconHandle, TRAY_TIP)
        ok := DllCall("Shell32\Shell_NotifyIconW", "UInt", 0, "Ptr", nid.Ptr, "Int") ; NIM_ADD
        if (ok != 0) {
            gTrayCustomActive := true
            A_IconHidden := true
            LogMsg("INFO", "Custom tray icon registered via Shell_NotifyIconW (uID=" TRAY_UID ", hIcon=" gTrayIconHandle ").")
            return true
        }
        LogMsg("WARN", "Shell_NotifyIconW(NIM_ADD) failed (uID=" TRAY_UID ", lastErr=" A_LastError "); using native tray fallback.")
    } else {
        LogMsg("WARN", "LoadClassicAhkIcon returned 0; using native tray fallback.")
    }

    gTrayCustomActive := false
    A_IconTip := TRAY_TIP
    A_IconHidden := false
    try TraySetIcon(A_AhkPath, 1)
    return false
}

RemoveCustomTrayIcon() {
    global gIpcGui, gTrayIconHandle, gTrayCustomActive, TRAY_UID

    if (gTrayCustomActive && gIpcGui) {
        nid := BuildNotifyIconData(gIpcGui.Hwnd, TRAY_UID, 0, 0, 0, "")
        DllCall("Shell32\Shell_NotifyIconW", "UInt", 2, "Ptr", nid.Ptr, "Int") ; NIM_DELETE
        gTrayCustomActive := false
    }
    if (gTrayIconHandle) {
        DllCall("User32\DestroyIcon", "Ptr", gTrayIconHandle)
        gTrayIconHandle := 0
    }
}

OnTaskbarCreated(wParam, lParam, msg, hwnd) {
    LogMsg("INFO", "TaskbarCreated message received; re-registering tray icon.")
    SetTimer(RegisterCustomTrayIcon, -100)
    return 0
}

OnTrayCallback(wParam, lParam, msg, hwnd) {
    global gIpcGui
    static lastMenuTick := 0

    if (!gIpcGui || hwnd != gIpcGui.Hwnd)
        return 0

    notifMsg := lParam & 0xFFFF
    if (notifMsg = 0x0203) { ; WM_LBUTTONDBLCLK
        SetTimer(TrayOpenLauncher, -1)
        return 0
    }
    if (notifMsg = 0x0205 || notifMsg = 0x007B) { ; WM_RBUTTONUP or WM_CONTEXTMENU
        if ((A_TickCount - lastMenuTick) > 150) {
            lastMenuTick := A_TickCount
            SetTimer(ShowTrayContextMenu, -1)
        }
        return 0
    }
    return 0
}

ShowTrayContextMenu(*) {
    global gIpcGui
    if (gIpcGui)
        DllCall("User32\SetForegroundWindow", "Ptr", gIpcGui.Hwnd)
    A_TrayMenu.Show()
    if (gIpcGui)
        DllCall("User32\PostMessageW", "Ptr", gIpcGui.Hwnd, "UInt", 0x0000, "UPtr", 0, "Ptr", 0)
}

OnDaemonExit(ExitReason, ExitCode) {
    RemoveCustomTrayIcon()
    ShutdownOleIfNeeded()
    return 0
}

TrayOpenLauncher(*) {
    try Run("http://127.0.0.1:3016/")
}

TrayOpenLog(*) {
    global LOG_FILE
    if (FileExist(LOG_FILE)) {
        try Run('notepad.exe "' LOG_FILE '"')
    } else {
        LogMsg("INFO", "Log opened from tray (newly created).")
        try Run('notepad.exe "' LOG_FILE '"')
    }
}

OnCopyData(wParam, lParam, msg, hwnd) {
    global gIpcGui
    Critical("On")
    if (!lParam)
        return 0
    if (gIpcGui && hwnd != gIpcGui.Hwnd)
        return 0

    cbData := NumGet(lParam, A_PtrSize, "UInt")
    lpData := NumGet(lParam, A_PtrSize * 2, "Ptr")
    if (cbData < 2 || !lpData)
        return 0

    payload := StrGet(lpData, cbData // 2, "UTF-16")
    payload := RegExReplace(payload, "\x00.*$")

    if (payload == "PING") {
        LogMsg("INFO", "IPC PING received.")
        return 1
    }

    if (SubStr(payload, 1, 5) == "OPEN|") {
        filePath := SubStr(payload, 6)
        SetTimer(() => EnqueueOrOpenSidecar(filePath), -1)
        LogMsg("INFO", "IPC OPEN received: '" filePath "'")
        return 1
    }

    if (payload == "RELOAD") {
        LogMsg("INFO", "IPC RELOAD received.")
        SetTimer(() => Reload(), -50)
        return 1
    }

    if (SubStr(payload, 1, 12) == "INJECT_TEXT|") {
        rawText := SubStr(payload, 13)
        SetTimer(() => EnqueueOrInjectText(rawText), -1)
        LogMsg("INFO", "IPC INJECT_TEXT received (len=" StrLen(rawText) ")")
        return 1
    }

    if (SubStr(payload, 1, 12) == "INJECT_PATH|") {
        rawPaths := SubStr(payload, 13)
        SetTimer(() => EnqueueOrInjectChat(rawPaths), -1)
        LogMsg("INFO", "IPC INJECT_PATH received (len=" StrLen(rawPaths) ")")
        return 1
    }

    if (payload == "INJECT_EXPLORER_SELECTION") {
        SetTimer(() => HandleInjectExplorerSelection(), -1)
        LogMsg("INFO", "IPC INJECT_EXPLORER_SELECTION received.")
        return 1
    }

    LogMsg("WARN", "IPC unknown payload ignored (len=" StrLen(payload) ").")
    return 0
}

EnqueueOrOpenSidecar(filePath) {
    global gOpenQueue, gIsProcessingOpen

    clean := Trim(filePath, ' `"')
    if (clean = "")
        return

    prevCrit := Critical("On")
    gOpenQueue.Push(clean)
    if (gIsProcessingOpen) {
        Critical(prevCrit)
        return
    }
    gIsProcessingOpen := true
    Critical(prevCrit)

    try {
        while (true) {
            prevCritLoop := Critical("On")
            if (gOpenQueue.Length = 0) {
                gIsProcessingOpen := false
                Critical(prevCritLoop)
                break
            }
            nextPath := gOpenQueue.RemoveAt(1)
            Critical(prevCritLoop)
            try {
                openRes := HandleOpenInSidecar(nextPath)
                if (openRes && (openRes.ok || (openRes.HasProp("pane") && openRes.pane.ok))) {
                    NotifyDockManager("EXPAND_3016")
                }
            } catch as err {
                LogMsg("ERROR", "Unhandled error in HandleOpenInSidecar('" nextPath "'): " err.Message)
            }
        }
    } finally {
        prevCritFin := Critical("On")
        gIsProcessingOpen := false
        Critical(prevCritFin)
    }
}

EnqueueOrInjectChat(rawPaths) {
    global gInjectQueue, gIsProcessingInject

    clean := Trim(String(rawPaths), "`r`n`t ")
    if (clean = "")
        return

    prevCrit := Critical("On")
    gInjectQueue.Push(clean)
    if (gIsProcessingInject) {
        Critical(prevCrit)
        return
    }
    gIsProcessingInject := true
    Critical(prevCrit)

    try {
        while (true) {
            prevCritLoop := Critical("On")
            if (gInjectQueue.Length = 0) {
                gIsProcessingInject := false
                Critical(prevCritLoop)
                break
            }
            nextPayload := gInjectQueue.RemoveAt(1)
            Critical(prevCritLoop)
            try {
                HandleInjectPathsInChat(nextPayload)
            } catch as err {
                LogMsg("ERROR", "Unhandled error in HandleInjectPathsInChat: " err.Message)
            }
        }
    } finally {
        prevCritFin := Critical("On")
        gIsProcessingInject := false
        Critical(prevCritFin)
    }
}

EnqueueOrInjectText(rawText) {
    global gInjectTextQueue, gIsProcessingInjectText

    if (Trim(String(rawText), "`r`n`t ") = "")
        return

    prevCrit := Critical("On")
    gInjectTextQueue.Push(String(rawText))
    if (gIsProcessingInjectText) {
        Critical(prevCrit)
        return
    }
    gIsProcessingInjectText := true
    Critical(prevCrit)

    try {
        while (true) {
            prevCritLoop := Critical("On")
            if (gInjectTextQueue.Length = 0) {
                gIsProcessingInjectText := false
                Critical(prevCritLoop)
                break
            }
            nextText := gInjectTextQueue.RemoveAt(1)
            Critical(prevCritLoop)
            try {
                HandleInjectTextInChat(nextText)
            } catch as err {
                LogMsg("ERROR", "Unhandled error in HandleInjectTextInChat: " err.Message)
            }
        }
    } finally {
        prevCritFin := Critical("On")
        gIsProcessingInjectText := false
        Critical(prevCritFin)
    }
}

NotifyDockManager(cmd) {
    try {
        dockHwnd := DllCall("User32\FindWindowW", "Ptr", 0, "Str", "AntigravityDockManager_IPC", "Ptr")
        if (!dockHwnd)
            return
        cbData := (StrLen(cmd) + 1) * 2
        buf := Buffer(cbData, 0)
        StrPut(cmd, buf.Ptr, StrLen(cmd) + 1, "UTF-16")
        cds := Buffer(A_PtrSize * 3, 0)
        NumPut("UPtr", 0, cds, 0)
        NumPut("UInt", cbData, cds, A_PtrSize)
        NumPut("Ptr", buf.Ptr, cds, A_PtrSize * 2)
        resVal := 0
        DllCall("User32\SendMessageTimeoutW", "Ptr", dockHwnd, "UInt", 0x004A, "UPtr", 0, "Ptr", cds.Ptr, "UInt", 0x0002, "UInt", 150, "UPtr*", &resVal)
    } catch {
    }
}

#Requires AutoHotkey v2.0
#SingleInstance Force
#NoTrayIcon
Persistent true

; ==============================================================================
; antigravity_dock.ahk
; Lightweight AltSnap-lite + Smart Auto-Dock Window Manager for Antigravity 2.0.
; Keeps Antigravity in a lateral strip (default right, min 500 DIP, presets 28/36/44% or adapted on small/HiDPI screens) while work
; windows occupy the remaining space with Double-Maximize, Push-Out Never Stretch,
; Auto-Yield when Antigravity maximizes/minimizes, Fullscreen Guard, and :3016
; auto-expand IPC integration.
; ==============================================================================

global LOG_FILE := A_ScriptDir "\antigravity_dock.log"
global LOG_MAX_BYTES := 262144
global LOG_RETAIN_LINES := 200
global INI_FILE := A_ScriptDir "\dock_settings.ini"
global STATE_FILE := A_ScriptDir "\dock_state.json"
global CMD_FILE := A_ScriptDir "\dock_cmd.json"

#Include "%A_ScriptDir%\modules\shell_drop_utils.ahk"
#Include "%A_ScriptDir%\modules\drop_zone.ahk"

global TRAY_UID := 0x4251 ; 16977 (distinct from backoffice_daemon.ahk 0x424F)
global TRAY_CALLBACK_MSG := 0x8002
global TRAY_TIP_BASE := "Antigravity Dock"

global gIpcGui := 0
global gToastGui := 0
global gToastLabel := 0
global gTrayMenu := 0
global gTrayActive := false
global gTrayCreated := false
global gTaskbarCreatedMsg := 0
global gCurrentIconKey := ""
global gIcons := Map()

; Settings (persisted in dock_settings.ini) — Opt-in default OFF on fresh install
global gEnabled := false
global gWidthPct := 36
global gSide := "right" ; "right" | "left"
global gBottomGapPx := 0
global gAutoExpand3016 := true
global gPinOnTop := false
global gShowToast := true
global gBorderlessAgy := false
global gMiddleClickDrag := true
global gExcludedExes := Map()

; Runtime state
global gAgyHwnd := 0
global gAgyMon := 0
global gAgySnap := 0
global gAgyStyleStripped := false
global gAgyStyleHwnd := 0
global gAgyPausedByMax := false
global gAgyPausedByHidden := false
global gPausedByFullscreen := false
global gLastWorkHwnd := 0
global gExcludeCandidateExe := ""
global gPrevEffectiveState := ""
global gLastCmdId := ""
global gLastCmdResult := ""
global gMButtonDragging := false
global gGridSnapActive := false
global gGridOverlay := 0
global gGridOverlayVisible := false
global gGridOverlayRect := 0

; Tracked window states & geometry snapshots
global gWinState := Map()       ; hwnd -> "dock_fit" | "true_max" | "pushed" | "clamped" | "normal"
global gSnapshots := Map()      ; hwnd -> { l, t, w, h, wasMax }
global gLastZoomState := Map()  ; hwnd -> bool
global gInternalMoveMap := Map() ; hwnd -> A_TickCount
global gPendingShowQueue := Map() ; hwnd -> true

; WinEventHook handles & callbacks
global gHookHandles := []
global gWinEventCb := 0
global gHiddenWatchdogRunning := false
global gPendingEvalHwnds := Map()

InitDockManager()

EnsurePerMonitorDpi() {
    try {
        DllCall("User32\SetThreadDpiAwarenessContext", "Ptr", -4, "Ptr")
    } catch {
    }
}

InitDockManager() {
    global gIpcGui, gTaskbarCreatedMsg, gWinEventCb, gHookHandles, gEnabled

    try {
        DllCall("User32\SetProcessDpiAwarenessContext", "Ptr", -4, "Int")
    } catch {
    }
    EnsurePerMonitorDpi()
    dpiAw := -1
    try {
        ctx := DllCall("User32\GetThreadDpiAwarenessContext", "Ptr")
        dpiAw := DllCall("User32\GetAwarenessFromDpiAwarenessContext", "Ptr", ctx, "Int")
    } catch {
    }

    SetWinDelay(-1)
    SetMouseDelay(-1)
    SetKeyDelay(-1, -1)
    A_MenuMaskKey := "vkE8"
    CoordMode "Mouse", "Screen"
    CoordMode "ToolTip", "Screen"

    LoadSettings()

    gIpcGui := Gui("-Caption +ToolWindow", "AntigravityDockManager_Booting")
    OnMessage(0x004A, OnCopyData)
    OnMessage(TRAY_CALLBACK_MSG, OnTrayCallback)
    gTaskbarCreatedMsg := DllCall("User32\RegisterWindowMessageW", "Str", "TaskbarCreated", "UInt")
    if (gTaskbarCreatedMsg)
        OnMessage(gTaskbarCreatedMsg, OnTaskbarCreated)
    OnExit(OnDockExit)

    BuildTrayIcons()
    RegisterOrUpdateTrayIcon()
    SetTimer(PromoteTrayIconInRegistry, -1500)
    SetTimer(PromoteTrayIconInRegistry, -5000)

    InstallWinEventHooks()

    LogMsg("INFO", "Dock manager booting | Enabled=" (gEnabled ? 1 : 0) " WidthPct=" gWidthPct " Side=" gSide " AutoExpand3016=" (gAutoExpand3016 ? 1 : 0) " DpiAwareness=" dpiAw)
    gIpcGui.Title := "AntigravityDockManager_IPC"
    gIpcGui.Show("Hide")
    SetTimer(PollCommandFile, 150)

    if (gEnabled) {
        SetTimer(() => InitializeLayoutOnBoot(), -250)
    } else {
        RefreshRuntimeState()
    }
}

InitializeLayoutOnBoot() {
    global gEnabled
    if (!gEnabled) {
        RefreshRuntimeState()
        return
    }
    hwnd := EnsureAgyWindow()
    if (hwnd) {
        if (IsWindowZoomed(hwnd)) {
            EnterPausedByAgyMax(hwnd, false)
        } else if (IsWindowIconic(hwnd)) {
            EnterPausedByAgyHidden(false)
        } else {
            ApplyFullDockLayout(false)
        }
    } else {
        EnterPausedByAgyHidden(false)
    }
    RefreshRuntimeState()
}

; ==============================================================================
; Settings & State Persistence
; ==============================================================================

LoadSettings() {
    global INI_FILE, gEnabled, gWidthPct, gSide, gBottomGapPx, gAutoExpand3016, gPinOnTop, gShowToast, gBorderlessAgy, gMiddleClickDrag, gExcludedExes, gDropZoneEnabled

    if (!FileExist(INI_FILE)) {
        SaveSettings()
        return
    }

    try {
        gEnabled := (Integer(IniRead(INI_FILE, "Dock", "Enabled", "0")) != 0)
    } catch {
        gEnabled := false
    }
    try {
        w := Integer(IniRead(INI_FILE, "Dock", "WidthPct", "34"))
        gWidthPct := ClampInt(w, 18, 50)
    } catch {
        gWidthPct := 34
    }
    try {
        s := StrLower(Trim(IniRead(INI_FILE, "Dock", "Side", "right")))
        gSide := (s == "left") ? "left" : "right"
    } catch {
        gSide := "right"
    }
    try {
        bg := Integer(IniRead(INI_FILE, "Dock", "BottomGapPx", "0"))
        gBottomGapPx := ClampInt(bg, 0, 300)
    } catch {
        gBottomGapPx := 0
    }
    try {
        gAutoExpand3016 := (Integer(IniRead(INI_FILE, "Dock", "AutoExpand3016", "1")) != 0)
    } catch {
        gAutoExpand3016 := true
    }
    try {
        gPinOnTop := (Integer(IniRead(INI_FILE, "Dock", "PinOnTop", "0")) != 0)
    } catch {
        gPinOnTop := false
    }
    try {
        gShowToast := (Integer(IniRead(INI_FILE, "Dock", "ShowToast", "1")) != 0)
    } catch {
        gShowToast := true
    }
    try {
        gBorderlessAgy := (Integer(IniRead(INI_FILE, "Dock", "BorderlessAgy", "0")) != 0)
    } catch {
        gBorderlessAgy := false
    }
    try {
        gMiddleClickDrag := (Integer(IniRead(INI_FILE, "Dock", "MiddleClickDrag", "1")) != 0)
    } catch {
        gMiddleClickDrag := true
    }
    try {
        gDropZoneEnabled := (Integer(IniRead(INI_FILE, "Dock", "DropZoneEnabled", "1")) != 0)
    } catch {
        gDropZoneEnabled := true
    }

    gExcludedExes := Map()
    try {
        rawExcl := Trim(IniRead(INI_FILE, "Dock", "ExcludedExes", ""))
        if (rawExcl != "") {
            for part in StrSplit(rawExcl, ",") {
                exe := StrLower(Trim(part))
                if (exe != "")
                    gExcludedExes[exe] := true
            }
        }
    } catch {
    }
}

SaveSettings() {
    global INI_FILE, gEnabled, gWidthPct, gSide, gBottomGapPx, gAutoExpand3016, gPinOnTop, gShowToast, gBorderlessAgy, gMiddleClickDrag, gExcludedExes, gDropZoneEnabled

    exclList := ""
    for exe, _ in gExcludedExes {
        exclList .= (exclList = "" ? "" : ",") exe
    }
    try {
        IniWrite(gEnabled ? "1" : "0", INI_FILE, "Dock", "Enabled")
        IniWrite(String(gWidthPct), INI_FILE, "Dock", "WidthPct")
        IniWrite(gSide, INI_FILE, "Dock", "Side")
        IniWrite(String(gBottomGapPx), INI_FILE, "Dock", "BottomGapPx")
        IniWrite(gAutoExpand3016 ? "1" : "0", INI_FILE, "Dock", "AutoExpand3016")
        IniWrite(gPinOnTop ? "1" : "0", INI_FILE, "Dock", "PinOnTop")
        IniWrite(gShowToast ? "1" : "0", INI_FILE, "Dock", "ShowToast")
        IniWrite(gBorderlessAgy ? "1" : "0", INI_FILE, "Dock", "BorderlessAgy")
        IniWrite(gMiddleClickDrag ? "1" : "0", INI_FILE, "Dock", "MiddleClickDrag")
        IniWrite(gDropZoneEnabled ? "1" : "0", INI_FILE, "Dock", "DropZoneEnabled")
        IniWrite(exclList, INI_FILE, "Dock", "ExcludedExes")
    } catch as err {
        LogMsg("WARN", "SaveSettings failed: " err.Message)
    }
}

EffectiveState() {
    global gEnabled, gAgyPausedByMax, gAgyPausedByHidden, gPausedByFullscreen
    if (!gEnabled)
        return "off"
    if (gAgyPausedByHidden)
        return "paused_agy_hidden"
    if (gAgyPausedByMax)
        return "paused_agy_max"
    if (gPausedByFullscreen)
        return "paused_fullscreen"
    return "active"
}

WriteStateJson() {
    global STATE_FILE, gEnabled, gWidthPct, gSide, gBottomGapPx, gAutoExpand3016, gPinOnTop, gShowToast, gBorderlessAgy, gDropZoneEnabled
    global gAgyHwnd, gAgyMon, gWinState, gExcludedExes, gLastCmdId, gLastCmdResult, gLastWorkHwnd

    eff := EffectiveState()
    agyHwnd := EnsureAgyWindow()
    agyMax := (agyHwnd && IsWindowZoomed(agyHwnd)) ? true : false
    agyMin := (agyHwnd && IsWindowIconic(agyHwnd)) ? true : false

    dockFitCount := 0
    for _, st in gWinState {
        if (st == "dock_fit")
            dockFitCount += 1
    }

    exclJson := "["
    firstExcl := true
    for exe, _ in gExcludedExes {
        exclJson .= (firstExcl ? "" : ", ") '"' JsonEscape(exe) '"'
        firstExcl := false
    }
    exclJson .= "]"

    agyRectJson := "null"
    workRectJson := "null"
    monInfo := 0
    if (agyHwnd) {
        monInfo := GetMonitorInfoForWindow(agyHwnd)
        if (monInfo) {
            zones := ComputeZoneRects(monInfo)
            agyRectJson := Format('{"l": {1}, "t": {2}, "w": {3}, "h": {4}}', zones.agy.l, zones.agy.t, zones.agy.w, zones.agy.h)
            workRectJson := Format('{"l": {1}, "t": {2}, "w": {3}, "h": {4}}', zones.work.l, zones.work.t, zones.work.w, zones.work.h)
        }
    }
    presets := GetEffectivePresets(monInfo)

    lastWorkExe := ""
    lastWorkTitle := ""
    if (gLastWorkHwnd && WinExist("ahk_id " gLastWorkHwnd)) {
        try lastWorkExe := WinGetProcessName("ahk_id " gLastWorkHwnd)
        try lastWorkTitle := WinGetTitle("ahk_id " gLastWorkHwnd)
    }

    json := "{`n"
    json .= '  "ok": true,' "`n"
    json .= '  "running": true,' "`n"
    json .= '  "pid": ' DllCall("Kernel32\GetCurrentProcessId", "UInt") ',' "`n"
    json .= '  "enabled": ' (gEnabled ? "true" : "false") ',' "`n"
    json .= '  "effective_state": "' JsonEscape(eff) '",' "`n"
    json .= '  "width_pct": ' gWidthPct ',' "`n"
    json .= '  "presets": [' presets[1] ', ' presets[2] ', ' presets[3] '],' "`n"
    json .= '  "side": "' JsonEscape(gSide) '",' "`n"
    json .= '  "bottom_gap_px": ' gBottomGapPx ',' "`n"
    json .= '  "auto_expand_3016": ' (gAutoExpand3016 ? "true" : "false") ',' "`n"
    json .= '  "pin_on_top": ' (gPinOnTop ? "true" : "false") ',' "`n"
    json .= '  "show_toast": ' (gShowToast ? "true" : "false") ',' "`n"
    json .= '  "borderless_agy": ' (gBorderlessAgy ? "true" : "false") ',' "`n"
    json .= '  "drop_zone_enabled": ' (gDropZoneEnabled ? "true" : "false") ',' "`n"
    json .= '  "last_work_hwnd": ' (gLastWorkHwnd ? gLastWorkHwnd : 0) ',' "`n"
    json .= '  "last_work_exe": "' JsonEscape(lastWorkExe) '",' "`n"
    json .= '  "last_work_title": "' JsonEscape(lastWorkTitle) '",' "`n"
    json .= '  "agy_hwnd": ' (agyHwnd ? agyHwnd : 0) ',' "`n"
    json .= '  "agy_maximized": ' (agyMax ? "true" : "false") ',' "`n"
    json .= '  "agy_minimized": ' (agyMin ? "true" : "false") ',' "`n"
    json .= '  "dock_fit_count": ' dockFitCount ',' "`n"
    json .= '  "agy_rect": ' agyRectJson ',' "`n"
    json .= '  "work_rect": ' workRectJson ',' "`n"
    json .= '  "excluded_exes": ' exclJson ',' "`n"
    json .= '  "last_cmd_id": "' JsonEscape(gLastCmdId) '",' "`n"
    json .= '  "last_cmd_result": "' JsonEscape(gLastCmdResult) '",' "`n"
    json .= '  "updated_at": "' FormatTime(A_Now, "yyyy-MM-ddTHH:mm:ss") '"' "`n"
    json .= "}`n"

    tmpFile := STATE_FILE ".tmp"
    try {
        if (FileExist(tmpFile))
            FileDelete(tmpFile)
        FileAppend(json, tmpFile, "UTF-8-RAW")
        FileMove(tmpFile, STATE_FILE, 1)
    } catch as err {
        LogMsg("WARN", "WriteStateJson failed: " err.Message)
    }
}

RefreshRuntimeState() {
    global gPrevEffectiveState, gAgyPausedByHidden, gHiddenWatchdogRunning
    eff := EffectiveState()
    if (eff != gPrevEffectiveState) {
        LogMsg("INFO", "EffectiveState changed: '" gPrevEffectiveState "' -> '" eff "'")
        gPrevEffectiveState := eff
    }

    if (gAgyPausedByHidden && !gHiddenWatchdogRunning) {
        gHiddenWatchdogRunning := true
        SetTimer(HiddenWatchdogTick, 1500)
    } else if (!gAgyPausedByHidden && gHiddenWatchdogRunning) {
        gHiddenWatchdogRunning := false
        SetTimer(HiddenWatchdogTick, 0)
    }

    RegisterOrUpdateTrayIcon()
    WriteStateJson()
}

; ==============================================================================
; Tray Icon (Always Visible, Dynamic State Icons, Auto-Promote Win11)
; ==============================================================================

BuildTrayIcons() {
    global gIcons
    cx := DllCall("User32\GetSystemMetrics", "Int", 49, "Int") ; SM_CXSMICON
    cy := DllCall("User32\GetSystemMetrics", "Int", 50, "Int") ; SM_CYSMICON
    if (cx < 16)
        cx := 16
    if (cy < 16)
        cy := 16

    for key, cfg in Map(
        "active_right", Map("state", "active", "side", "right"),
        "active_left",  Map("state", "active", "side", "left"),
        "off_right",    Map("state", "off", "side", "right"),
        "off_left",     Map("state", "off", "side", "left"),
        "paused_right", Map("state", "paused", "side", "right"),
        "paused_left",  Map("state", "paused", "side", "left")
    ) {
        hIcon := CreateDockSplitIcon(cx, cy, cfg["state"], cfg["side"])
        if (hIcon)
            gIcons[key] := hIcon
    }
}

CreateDockSplitIcon(w, h, stateName, side) {
    bi := Buffer(40, 0)
    NumPut("UInt", 40, bi, 0)
    NumPut("Int", w, bi, 4)
    NumPut("Int", -h, bi, 8) ; top-down DIB
    NumPut("UShort", 1, bi, 12)
    NumPut("UShort", 32, bi, 14)
    NumPut("UInt", 0, bi, 16) ; BI_RGB

    pBits := 0
    hbmColor := DllCall("Gdi32\CreateDIBSection", "Ptr", 0, "Ptr", bi.Ptr, "UInt", 0, "Ptr*", &pBits, "Ptr", 0, "UInt", 0, "Ptr")
    if (!hbmColor || !pBits)
        return 0

    hbmMask := DllCall("Gdi32\CreateBitmap", "Int", w, "Int", h, "UInt", 1, "UInt", 1, "Ptr", 0, "Ptr")
    if (!hbmMask) {
        DllCall("Gdi32\DeleteObject", "Ptr", hbmColor)
        return 0
    }

    ; Colors (0xAARRGGBB)
    outerRim   := 0xEB0F172A
    frameColor := (stateName == "off") ? 0xE694A3B8 : 0xFFF1F5F9
    workBg     := (stateName == "off") ? 0x661E293B : 0xB81E293B
    if (stateName == "active") {
        stripFill := 0xFF10B981
        stripEdge := 0xFF34D399
    } else if (stateName == "paused") {
        stripFill := 0xFFF59E0B
        stripEdge := 0xFFFBBF24
    } else {
        stripFill := 0x66475569
        stripEdge := 0xCC94A3B8
    }

    pad := Max(1, Round(w / 16))
    border := Max(1, Round(w / 16))
    x0 := pad
    y0 := pad
    x1 := w - 1 - pad
    y1 := h - 1 - pad
    innerL := x0 + border
    innerT := y0 + border
    innerR := x1 - border
    innerB := y1 - border
    innerW := innerR - innerL + 1
    stripW := Max(3, Round(innerW * 0.38))
    dividerW := Max(1, Round(w / 16))

    if (side == "right") {
        stripL := innerR - stripW + 1
        stripR := innerR
        workL := innerL
        workR := stripL - dividerW - 1
        divL := stripL - dividerW
        divR := stripL - 1
    } else {
        stripL := innerL
        stripR := innerL + stripW - 1
        divL := stripR + 1
        divR := stripR + dividerW
        workL := divR + 1
        workR := innerR
    }

    loop h {
        py := A_Index - 1
        loop w {
            px := A_Index - 1
            argb := 0x00000000

            if (px >= x0 - 1 && px <= x1 + 1 && py >= y0 - 1 && py <= y1 + 1) {
                isOuter := (px = x0 - 1 || px = x1 + 1 || py = y0 - 1 || py = y1 + 1)
                isFrame := (px >= x0 && px <= x1 && py >= y0 && py <= y1) && (px < innerL || px > innerR || py < innerT || py > innerB)
                if (isOuter) {
                    ; Leave extreme corners transparent for crisp rounded look
                    isCorner := ((px = x0 - 1 || px = x1 + 1) && (py = y0 - 1 || py = y1 + 1))
                    argb := isCorner ? 0x00000000 : outerRim
                } else if (isFrame) {
                    argb := frameColor
                } else if (px >= divL && px <= divR && py >= innerT && py <= innerB) {
                    argb := frameColor
                } else if (px >= stripL && px <= stripR && py >= innerT && py <= innerB) {
                    if (stateName == "off") {
                        isStripBorder := (px = stripL || px = stripR || py = innerT || py = innerB)
                        argb := isStripBorder ? stripEdge : stripFill
                    } else {
                        argb := (px = stripL || py = innerT) ? stripEdge : stripFill
                    }
                } else if (px >= workL && px <= workR && py >= innerT && py <= innerB) {
                    argb := workBg
                }
            }

            NumPut("UInt", argb, pBits, (py * w + px) * 4)
        }
    }

    is64 := (A_PtrSize = 8)
    ii := Buffer(is64 ? 32 : 20, 0)
    NumPut("Int", 1, ii, 0) ; fIcon = TRUE
    NumPut("Ptr", hbmMask, ii, is64 ? 16 : 12)
    NumPut("Ptr", hbmColor, ii, is64 ? 24 : 16)
    hIcon := DllCall("User32\CreateIconIndirect", "Ptr", ii.Ptr, "Ptr")

    DllCall("Gdi32\DeleteObject", "Ptr", hbmColor)
    DllCall("Gdi32\DeleteObject", "Ptr", hbmMask)
    return hIcon
}

GetIconHandleForCurrentState() {
    global gIcons, gSide
    eff := EffectiveState()
    prefix := (eff == "active") ? "active" : ((eff == "off") ? "off" : "paused")
    key := prefix "_" gSide
    if (gIcons.Has(key))
        return gIcons[key]
    for _, h in gIcons {
        if (h)
            return h
    }
    return 0
}

BuildTooltipText() {
    global gWidthPct, gSide
    eff := EffectiveState()
    sideLabel := (gSide == "right") ? "Destra" : "Sinistra"
    if (eff == "active")
        return "Antigravity Dock ON · " gWidthPct "% (" sideLabel ")"
    if (eff == "off")
        return "Antigravity Dock OFF (Click sx per attivare)"
    if (eff == "paused_agy_max")
        return "Antigravity Dock PAUSA (Antigravity massimizzato)"
    if (eff == "paused_agy_hidden")
        return "Antigravity Dock PAUSA (In attesa di Antigravity)"
    if (eff == "paused_fullscreen")
        return "Antigravity Dock PAUSA (Schermo intero attivo)"
    return "Antigravity Dock"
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

RegisterOrUpdateTrayIcon(forceAdd := false) {
    global gIpcGui, gTrayActive, TRAY_UID, TRAY_CALLBACK_MSG

    if (!gIpcGui)
        return false

    hIcon := GetIconHandleForCurrentState()
    if (!hIcon) {
        hIcon := DllCall("User32\LoadIconW", "Ptr", 0, "UPtr", 32512, "Ptr") ; IDI_APPLICATION fallback
    }
    tip := BuildTooltipText()

    if (!gTrayActive || forceAdd) {
        ; NIF_MESSAGE (0x01) | NIF_ICON (0x02) | NIF_TIP (0x04)
        nid := BuildNotifyIconData(gIpcGui.Hwnd, TRAY_UID, 0x07, TRAY_CALLBACK_MSG, hIcon, tip)
        ok := DllCall("Shell32\Shell_NotifyIconW", "UInt", 0, "Ptr", nid.Ptr, "Int") ; NIM_ADD
        if (ok != 0) {
            gTrayActive := true
            return true
        }
    }

    nidMod := BuildNotifyIconData(gIpcGui.Hwnd, TRAY_UID, 0x07, TRAY_CALLBACK_MSG, hIcon, tip)
    okMod := DllCall("Shell32\Shell_NotifyIconW", "UInt", 1, "Ptr", nidMod.Ptr, "Int") ; NIM_MODIFY
    if (okMod != 0) {
        gTrayActive := true
        return true
    }

    ; Retry NIM_ADD if taskbar restarted or icon disappeared
    okRetry := DllCall("Shell32\Shell_NotifyIconW", "UInt", 0, "Ptr", nidMod.Ptr, "Int")
    gTrayActive := (okRetry != 0)
    return gTrayActive
}

RemoveTrayIconAndFree() {
    global gIpcGui, gTrayActive, TRAY_UID, gIcons

    if (gTrayActive && gIpcGui) {
        nid := BuildNotifyIconData(gIpcGui.Hwnd, TRAY_UID, 0, 0, 0, "")
        DllCall("Shell32\Shell_NotifyIconW", "UInt", 2, "Ptr", nid.Ptr, "Int") ; NIM_DELETE
        gTrayActive := false
    }
    for _, hIcon in gIcons {
        if (hIcon)
            DllCall("User32\DestroyIcon", "Ptr", hIcon)
    }
    gIcons := Map()
}

PromoteTrayIconInRegistry(*) {
    global TRAY_UID
    baseKey := "HKCU\Control Panel\NotifyIconSettings"
    uidStr := String(TRAY_UID)
    try {
        Loop Reg, baseKey, "K" {
            subKey := baseKey "\" A_LoopRegName
            try {
                uidVal := String(RegRead(subKey, "UID", ""))
                tipVal := String(RegRead(subKey, "InitialTooltip", ""))
                exeVal := String(RegRead(subKey, "ExecutablePath", ""))
                if (uidVal == uidStr || (InStr(tipVal, "Antigravity Dock") && InStr(exeVal, "AutoHotkey"))) {
                    currPromoted := RegRead(subKey, "IsPromoted", -1)
                    if (currPromoted != 1) {
                        RegWrite(1, "REG_DWORD", subKey, "IsPromoted")
                        LogMsg("INFO", "Tray icon promoted (IsPromoted=1) on " A_LoopRegName)
                    }
                }
            } catch {
            }
        }
    } catch {
    }
}

OnTaskbarCreated(wParam, lParam, msg, hwnd) {
    LogMsg("INFO", "TaskbarCreated received; re-registering Dock tray icon.")
    SetTimer(() => RegisterOrUpdateTrayIcon(true), -150)
    SetTimer(PromoteTrayIconInRegistry, -1600)
    return 0
}

OnTrayCallback(wParam, lParam, msg, hwnd) {
    global gIpcGui
    static lastLeftTick := 0
    static lastMenuTick := 0

    if (!gIpcGui || hwnd != gIpcGui.Hwnd)
        return 0

    notifMsg := lParam & 0xFFFF
    if (notifMsg = 0x0202) { ; WM_LBUTTONUP -> direct toggle ON/OFF
        if ((A_TickCount - lastLeftTick) > 200) {
            lastLeftTick := A_TickCount
            SetTimer(ToggleDockEnabled, -1)
        }
        return 0
    }
    if (notifMsg = 0x0205 || notifMsg = 0x007B) { ; WM_RBUTTONUP or WM_CONTEXTMENU
        if ((A_TickCount - lastMenuTick) > 150) {
            lastMenuTick := A_TickCount
            SetTimer(ShowDockTrayMenu, -1)
        }
        return 0
    }
    return 0
}

ShowDockTrayMenu(*) {
    global gIpcGui, gTrayMenu, gEnabled, gWidthPct, gSide, gAutoExpand3016, gPinOnTop, gShowToast, gBorderlessAgy
    global gExcludedExes, gLastWorkHwnd, gExcludeCandidateExe, gAgyHwnd, gBottomGapPx, gDropZoneEnabled

    ; Detect recent non-Antigravity app for quick 1-click exclusion (zero disk I/O)
    gExcludeCandidateExe := ""
    candHwnd := 0
    if (gLastWorkHwnd && WinExist("ahk_id " gLastWorkHwnd)) {
        candHwnd := gLastWorkHwnd
    } else {
        fg := DllCall("User32\GetForegroundWindow", "Ptr")
        if (fg && fg != gIpcGui.Hwnd && fg != gAgyHwnd)
            candHwnd := fg
    }
    if (candHwnd) {
        try {
            exe := StrLower(WinGetProcessName("ahk_id " candHwnd))
            if (exe != "" && exe != "antigravity.exe" && exe != "explorer.exe" && !gExcludedExes.Has(exe))
                gExcludeCandidateExe := exe
        } catch {
        }
    }

    if (gTrayMenu) {
        try gTrayMenu.Delete()
    } else {
        gTrayMenu := Menu()
    }

    agyHwnd := EnsureAgyWindow()
    monInfo := agyHwnd ? GetMonitorInfoForWindow(agyHwnd) : 0
    presets := GetEffectivePresets(monInfo)
    p1 := presets[1], p2 := presets[2], p3 := presets[3]
    lbl1 := "Larghezza " p1 "% — Compatta (Win+Alt+1)"
    lbl2 := "Larghezza " p2 "% — Bilanciata (Win+Alt+2)"
    lbl3 := "Larghezza " p3 "% — Larga (Win+Alt+3)"
    gTrayMenu.Add(lbl1, (*) => SetWidthPreset(p1))
    gTrayMenu.Add(lbl2, (*) => SetWidthPreset(p2))
    gTrayMenu.Add(lbl3, (*) => SetWidthPreset(p3))
    if (gWidthPct <= (p1 + p2) / 2.0)
        gTrayMenu.Check(lbl1)
    else if (gWidthPct <= (p2 + p3) / 2.0)
        gTrayMenu.Check(lbl2)
    else
        gTrayMenu.Check(lbl3)

    gTrayMenu.Add()

    eff := EffectiveState()
    statusSuffix := ""
    if (eff == "paused_agy_max")
        statusSuffix := " [Pausa: Espansa]"
    else if (eff == "paused_agy_hidden")
        statusSuffix := " [Pausa: Nascosta]"
    else if (eff == "paused_fullscreen")
        statusSuffix := " [Pausa: Schermo intero]"

    toggleLabel := "Modalità Dock Attiva (Win+Alt+D)" statusSuffix
    gTrayMenu.Add(toggleLabel, (*) => ToggleDockEnabled())
    if (gEnabled)
        gTrayMenu.Check(toggleLabel)

    if (agyHwnd && IsWindowZoomed(agyHwnd)) {
        gTrayMenu.Add("Riporta Antigravity nella striscia", (*) => CommandDockAntigravity())
    } else {
        gTrayMenu.Add("Massimizza Antigravity (Espandi)", (*) => CommandExpandAntigravity(true))
    }

    gTrayMenu.Add()

    moreMenu := Menu()
    moreMenu.Add("Riallinea finestre ora", (*) => CommandApplyNow())
    moreMenu.Add("Ripristina posizioni originali", (*) => CommandRestoreAll())

    moreMenu.Add()
    moreMenu.Add("Allega selezione Explorer in chat", (*) => SendIpcToBackofficeDaemon("INJECT_EXPLORER_SELECTION"))
    moreMenu.Add("Allega file recente / Download...", (*) => SetTimer(ShowRecentFilesPopupMenu, -1))

    moreMenu.Add()
    lblAuto3016 := "Auto-espandi Antigravity su :3016"
    moreMenu.Add(lblAuto3016, (*) => ToggleAutoExpand3016())
    if (gAutoExpand3016)
        moreMenu.Check(lblAuto3016)

    lblPin := "Mantieni Antigravity in primo piano (Pin)"
    moreMenu.Add(lblPin, (*) => TogglePinOnTop())
    if (gPinOnTop)
        moreMenu.Check(lblPin)

    sideLabel := (gSide == "right") ? "Sposta striscia a Sinistra" : "Sposta striscia a Destra"
    moreMenu.Add(sideLabel, (*) => ToggleDockSide())

    lblBottomGap := "Spazio inferiore (+80px dalla barra)"
    moreMenu.Add(lblBottomGap, (*) => ToggleBottomGap())
    if (gBottomGapPx > 0)
        moreMenu.Check(lblBottomGap)

    exclMenu := Menu()
    if (gExcludeCandidateExe != "") {
        candLabel := "Escludi '" gExcludeCandidateExe "'"
        exclMenu.Add(candLabel, (*) => AddExcludedExe(gExcludeCandidateExe))
    } else {
        exclMenu.Add("(Nessuna app recente escludibile)", (*) => 0)
        exclMenu.Disable("(Nessuna app recente escludibile)")
    }
    if (gExcludedExes.Count > 0) {
        exclMenu.Add()
        for exe, _ in gExcludedExes {
            itemText := "Rimuovi: " exe
            exclMenu.Add(itemText, MakeRemoveExcludedHandler(exe))
            exclMenu.Check(itemText)
        }
    }
    moreMenu.Add("App escluse", exclMenu)

    lblToast := "Mostra notifiche Toast"
    moreMenu.Add(lblToast, (*) => ToggleShowToast())
    if (gShowToast)
        moreMenu.Check(lblToast)

    lblDz := "Drop-Zone Magnetica (Drag && Drop)"
    moreMenu.Add(lblDz, (*) => ToggleDropZoneEnabled())
    if (gDropZoneEnabled)
        moreMenu.Check(lblDz)

    moreMenu.Add()
    moreMenu.Add("Mostra Log", (*) => TrayOpenLog())
    moreMenu.Add("Ricarica Script", (*) => Reload())
    moreMenu.Add("Esci", (*) => ExitApp())

    gTrayMenu.Add("Altre opzioni", moreMenu)

    if (gIpcGui)
        DllCall("User32\SetForegroundWindow", "Ptr", gIpcGui.Hwnd)
    gTrayMenu.Show()
    if (gIpcGui)
        DllCall("User32\PostMessageW", "Ptr", gIpcGui.Hwnd, "UInt", 0x0000, "UPtr", 0, "Ptr", 0)
}

ShowRecentFilesPopupMenu(*) {
    global gIpcGui
    recentMenu := Menu()
    recentFiles := GetRecentFilesForTray(8)
    if (recentFiles.Length > 0) {
        for rf in recentFiles {
            lbl := (StrLen(rf.name) > 48) ? (SubStr(rf.name, 1, 45) "...") : rf.name
            recentMenu.Add(lbl, MakeInjectRecentFileHandler(rf.path))
        }
    } else {
        recentMenu.Add("(Nessun file recente)", (*) => 0)
        recentMenu.Disable("(Nessun file recente)")
    }
    if (gIpcGui)
        DllCall("User32\SetForegroundWindow", "Ptr", gIpcGui.Hwnd)
    recentMenu.Show()
    if (gIpcGui)
        DllCall("User32\PostMessageW", "Ptr", gIpcGui.Hwnd, "UInt", 0x0000, "UPtr", 0, "Ptr", 0)
}

MakeRemoveExcludedHandler(exeName) {
    return (*) => RemoveExcludedExe(exeName)
}

MakeInjectRecentFileHandler(filePath) {
    return (*) => SendIpcToBackofficeDaemon("INJECT_PATH|" filePath)
}

ToggleDropZoneEnabled(*) {
    global gDropZoneEnabled
    gDropZoneEnabled := !gDropZoneEnabled
    if (!gDropZoneEnabled)
        StopDropZoneTracking()
    SaveSettings()
    WriteStateJson()
}

; ==============================================================================
; Menu / User Commands
; ==============================================================================

ToggleDockEnabled(*) {
    global gEnabled
    if (gEnabled) {
        SetDockEnabled(false, true)
    } else {
        SetDockEnabled(true, true)
    }
}

SetDockEnabled(enable, showOsd := true) {
    global gEnabled, gAgyPausedByMax, gAgyPausedByHidden, gPausedByFullscreen

    if (enable) {
        gEnabled := true
        gAgyPausedByMax := false
        gAgyPausedByHidden := false
        gPausedByFullscreen := false
        SaveSettings()

        hwnd := EnsureAgyWindow()
        if (hwnd) {
            EnsureAgySnapshotSaved(hwnd)
            if (IsWindowZoomed(hwnd)) {
                gInternalMoveMap[hwnd] := A_TickCount
                try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
                Sleep 40
            } else if (IsWindowIconic(hwnd)) {
                gInternalMoveMap[hwnd] := A_TickCount
                try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9)
                Sleep 40
            }
            ApplyFullDockLayout(true)
            if (showOsd)
                ShowToast("Dock ON · " gWidthPct "%")
        } else {
            gAgyPausedByHidden := true
            if (showOsd)
                ShowToast("Dock ON (in attesa di Antigravity)")
        }
        RefreshRuntimeState()
    } else {
        gEnabled := false
        gAgyPausedByMax := false
        gAgyPausedByHidden := false
        gPausedByFullscreen := false
        SaveSettings()
        ApplyPinToAgy(false)
        ApplyBorderlessToAgy(false)
        RestoreAllSnapshots(true)
        RefreshRuntimeState()
        if (showOsd)
            ShowToast("Dock OFF · Posizioni ripristinate")
    }
}

SetWidthPreset(pct, showOsd := true) {
    global gWidthPct, gEnabled, gAgyPausedByMax
    minPct := GetMinWidthPctForMonitor()
    gWidthPct := ClampInt(pct, minPct, 52)
    if (!gEnabled)
        gEnabled := true
    gAgyPausedByMax := false
    SaveSettings()

    hwnd := EnsureAgyWindow()
    if (hwnd) {
        EnsureAgySnapshotSaved(hwnd)
        if (IsWindowZoomed(hwnd) || IsWindowIconic(hwnd)) {
            gInternalMoveMap[hwnd] := A_TickCount
            try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9)
            Sleep 40
        }
        ApplyFullDockLayout(true)
        if (showOsd)
            ShowToast("Dock · " gWidthPct "%")
    } else {
        gAgyPausedByHidden := true
        if (showOsd)
            ShowToast("Larghezza impostata: " gWidthPct "%")
    }
    RefreshRuntimeState()
}

CommandExpandAntigravity(focusAgy := true, showOsd := true) {
    global gEnabled, gAgyPausedByMax
    hwnd := EnsureAgyWindow()
    if (!hwnd) {
        RefreshRuntimeState()
        if (showOsd)
            ShowToast("Antigravity non trovata")
        return false
    }

    if (IsWindowIconic(hwnd)) {
        gInternalMoveMap[hwnd] := A_TickCount
        try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9)
        Sleep 30
    }

    if (gEnabled) {
        gAgyPausedByMax := true
        ApplyPinToAgy(false)
    }
    ApplyBorderlessToAgy(false)
    gInternalMoveMap[hwnd] := A_TickCount
    try WinMaximize("ahk_id " hwnd)
    if (focusAgy) {
        try DllCall("User32\SetForegroundWindow", "Ptr", hwnd)
    }
    gLastZoomState[hwnd] := true
    RefreshRuntimeState()
    if (showOsd)
        ShowToast("Antigravity espansa (Dock in pausa)")
    return true
}

CommandDockAntigravity(showOsd := true) {
    global gEnabled, gAgyPausedByMax, gAgyPausedByHidden, gPausedByFullscreen
    gEnabled := true
    gAgyPausedByMax := false
    gAgyPausedByHidden := false
    gPausedByFullscreen := false
    SaveSettings()

    hwnd := EnsureAgyWindow()
    if (!hwnd) {
        gAgyPausedByHidden := true
        RefreshRuntimeState()
        return false
    }

    EnsureAgySnapshotSaved(hwnd)
    if (IsWindowZoomed(hwnd) || IsWindowIconic(hwnd)) {
        gInternalMoveMap[hwnd] := A_TickCount
        try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
        Sleep 40
    }
    gLastZoomState[hwnd] := false
    ApplyFullDockLayout(true)
    RefreshRuntimeState()
    if (showOsd)
        ShowToast("Dock ripreso · " gWidthPct "%")
    return true
}

CommandApplyNow() {
    global gEnabled
    if (!gEnabled) {
        SetDockEnabled(true, true)
        return
    }
    if (EffectiveState() != "active") {
        CommandDockAntigravity(true)
        return
    }
    ApplyFullDockLayout(true)
    RefreshRuntimeState()
    ShowToast("Finestre riallineate")
}

CommandRestoreAll() {
    RestoreAllSnapshots(false)
    RefreshRuntimeState()
    ShowToast("Posizioni originali ripristinate")
}

ToggleAutoExpand3016() {
    global gAutoExpand3016
    gAutoExpand3016 := !gAutoExpand3016
    SaveSettings()
    RefreshRuntimeState()
    ShowToast("Auto-espandi :3016 " (gAutoExpand3016 ? "ON" : "OFF"))
}

TogglePinOnTop() {
    global gPinOnTop
    gPinOnTop := !gPinOnTop
    SaveSettings()
    ApplyPinToAgy(gPinOnTop && EffectiveState() == "active")
    RefreshRuntimeState()
    ShowToast("Pin Antigravity " (gPinOnTop ? "ON" : "OFF"))
}

ToggleDockSide() {
    global gSide
    gSide := (gSide == "right") ? "left" : "right"
    SaveSettings()
    if (EffectiveState() == "active")
        ApplyFullDockLayout(true)
    RefreshRuntimeState()
    ShowToast("Striscia spostata a " (gSide == "right" ? "Destra" : "Sinistra"))
}

ToggleBottomGap() {
    global gBottomGapPx
    gBottomGapPx := (gBottomGapPx > 0) ? 0 : 80
    SaveSettings()
    if (EffectiveState() == "active")
        ApplyFullDockLayout(true)
    RefreshRuntimeState()
    ShowToast("Spazio inferiore: " (gBottomGapPx > 0 ? "+" gBottomGapPx "px" : "0px (a filo barra)"))
}

ToggleBorderlessAgy() {
    global gBorderlessAgy
    gBorderlessAgy := !gBorderlessAgy
    SaveSettings()
    if (!gBorderlessAgy)
        ApplyBorderlessToAgy(false)
    if (EffectiveState() == "active")
        ApplyFullDockLayout(true)
    RefreshRuntimeState()
    ShowToast("Bordo zero Antigravity: " (gBorderlessAgy ? "ON (Sperimentale)" : "OFF"))
}

ToggleShowToast() {
    global gShowToast
    gShowToast := !gShowToast
    SaveSettings()
    RefreshRuntimeState()
    if (gShowToast)
        ShowToast("Notifiche Toast attive")
}

AddExcludedExe(exeName) {
    global gExcludedExes
    clean := StrLower(Trim(exeName))
    if (clean = "")
        return
    gExcludedExes[clean] := true
    SaveSettings()
    RefreshRuntimeState()
    ShowToast("Esclusa: " clean)
}

RemoveExcludedExe(exeName) {
    global gExcludedExes
    clean := StrLower(Trim(exeName))
    if (gExcludedExes.Has(clean))
        gExcludedExes.Delete(clean)
    SaveSettings()
    if (EffectiveState() == "active")
        ApplyFullDockLayout(false)
    RefreshRuntimeState()
    ShowToast("Rimossa esclusione: " clean)
}

FocusPingPong(*) {
    global gAgyHwnd, gLastWorkHwnd
    agyHwnd := EnsureAgyWindow()
    if (!agyHwnd)
        return
    fg := DllCall("User32\GetForegroundWindow", "Ptr")
    if (fg == agyHwnd) {
        if (gLastWorkHwnd && WinExist("ahk_id " gLastWorkHwnd) && !IsWindowIconic(gLastWorkHwnd)) {
            try DllCall("User32\SetForegroundWindow", "Ptr", gLastWorkHwnd)
            return
        }
        ; Pick highest non-Antigravity manageable window in Z-order
        monInfo := GetMonitorInfoForWindow(agyHwnd)
        if (monInfo) {
            for id in WinGetList() {
                if (id != agyHwnd && IsManageableWindow(id, monInfo.hMon)) {
                    gLastWorkHwnd := id
                    try DllCall("User32\SetForegroundWindow", "Ptr", id)
                    return
                }
            }
        }
        return
    }
    if (fg && fg != agyHwnd) {
        try {
            cls := WinGetClass("ahk_id " fg)
            if (!IsShellIgnoreClass(cls))
                gLastWorkHwnd := fg
        } catch {
        }
    }
    if (IsWindowIconic(agyHwnd)) {
        gInternalMoveMap[agyHwnd] := A_TickCount
        try DllCall("User32\ShowWindow", "Ptr", agyHwnd, "Int", 9)
    }
    try DllCall("User32\SetForegroundWindow", "Ptr", agyHwnd)
}

; ==============================================================================
; Antigravity Detection, Monitor Geometry & DWM Frame Bounds
; ==============================================================================

EnsureAgyWindow() {
    global gAgyHwnd
    if (gAgyHwnd && WinExist("ahk_id " gAgyHwnd)) {
        try {
            if (DllCall("User32\IsWindowVisible", "Ptr", gAgyHwnd, "Int")
                && WinGetProcessName("ahk_id " gAgyHwnd) == "Antigravity.exe"
                && WinGetClass("ahk_id " gAgyHwnd) == "Chrome_WidgetWin_1"
                && DllCall("User32\GetWindow", "Ptr", gAgyHwnd, "UInt", 4, "Ptr") == 0) {
                return gAgyHwnd
            }
        } catch {
        }
    }
    gAgyHwnd := FindAntigravityMainWindow()
    return gAgyHwnd
}

FindAntigravityMainWindow() {
    bestHwnd := 0
    bestScore := -1
    bestArea := -1

    list := WinGetList("ahk_exe Antigravity.exe")
    for id in list {
        try {
            if (!DllCall("User32\IsWindowVisible", "Ptr", id, "Int"))
                continue
            if (DllCall("User32\GetWindow", "Ptr", id, "UInt", 4, "Ptr") != 0) ; GW_OWNER
                continue

            cls := WinGetClass("ahk_id " id)
            if (cls != "Chrome_WidgetWin_1")
                continue

            titleLen := DllCall("User32\GetWindowTextLengthW", "Ptr", id, "Int")
            if (titleLen <= 0)
                continue

            isIconic := DllCall("User32\IsIconic", "Ptr", id, "Int") != 0
            WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " id)
            if ((ww <= 120 || wh <= 120) && !isIconic)
                continue

            score := 1000
            if (!isIconic)
                score += 100
            area := (ww > 0 && wh > 0) ? (ww * wh) : 0
            if (score > bestScore || (score = bestScore && area > bestArea)) {
                bestScore := score
                bestArea := area
                bestHwnd := id
            }
        } catch {
            continue
        }
    }
    return bestHwnd
}

GetPrimaryMonitorHandle() {
    ; MONITOR_DEFAULTTOPRIMARY = 1 -> sempre il monitor principale Windows (m0, MONITORINFOF_PRIMARY)
    return DllCall("User32\MonitorFromPoint", "Int64", 0, "UInt", 1, "Ptr")
}

GetMonitorInfoForWindow(hwnd) {
    if (!hwnd)
        return 0
    hMon := DllCall("User32\MonitorFromWindow", "Ptr", hwnd, "UInt", 2, "Ptr") ; MONITOR_DEFAULTTONEAREST
    if (!hMon)
        return 0
    return GetMonitorInfoByHandle(hMon)
}

GetMonitorInfoByHandle(hMon) {
    if (!hMon)
        return 0
    mi := Buffer(40, 0)
    NumPut("UInt", 40, mi, 0)
    if (!DllCall("User32\GetMonitorInfoW", "Ptr", hMon, "Ptr", mi.Ptr, "Int"))
        return 0

    monL := NumGet(mi, 4, "Int")
    monT := NumGet(mi, 8, "Int")
    monR := NumGet(mi, 12, "Int")
    monB := NumGet(mi, 16, "Int")

    workL := NumGet(mi, 20, "Int")
    workT := NumGet(mi, 24, "Int")
    workR := NumGet(mi, 28, "Int")
    workB := NumGet(mi, 32, "Int")

    ; Preserve 2px edge if taskbar is auto-hide; otherwise ensure visible bottom taskbar is excluded from workB
    isAutoHide := false
    try {
        abd := Buffer(A_PtrSize = 8 ? 48 : 36, 0)
        NumPut("UInt", abd.Size, abd, 0)
        tbState := DllCall("Shell32\SHAppBarMessage", "UInt", 4, "Ptr", abd.Ptr, "UPtr") ; ABM_GETSTATE
        isAutoHide := ((tbState & 1) != 0)
        if (isAutoHide && workB = monB) {
            workB -= 2
        }
    } catch {
    }

    if (!isAutoHide && workB = monB) {
        try {
            for tbCls in ["Shell_SecondaryTrayWnd", "Shell_TrayWnd"] {
                for tbHwnd in WinGetList("ahk_class " tbCls) {
                    if (!DllCall("User32\IsWindowVisible", "Ptr", tbHwnd, "Int"))
                        continue
                    if (DllCall("User32\MonitorFromWindow", "Ptr", tbHwnd, "UInt", 2, "Ptr") != hMon)
                        continue
                    if (ReadRawRect(tbHwnd, &tbL, &tbT, &tbR, &tbB)) {
                        if (tbT > monT + ((monB - monT) // 2) && tbB >= monB - 2) {
                            workB := Min(workB, tbT)
                        }
                    }
                }
            }
        } catch {
        }
    }

    dpiX := 96
    dpiY := 96
    try {
        hrDpi := DllCall("Shcore\GetDpiForMonitor", "Ptr", hMon, "UInt", 0, "UInt*", &dpiX, "UInt*", &dpiY, "Int")
        if (hrDpi != 0 || dpiX < 48 || dpiX > 480)
            dpiX := 96
    } catch {
        dpiX := 96
    }

    return {
        hMon: hMon,
        monL: monL, monT: monT, monR: monR, monB: monB,
        monW: monR - monL, monH: monB - monT,
        workL: workL, workT: workT, workR: workR, workB: workB,
        workW: workR - workL, workH: workB - workT,
        dpi: dpiX,
        scale: dpiX / 96.0
    }
}

GetMinWidthPctForMonitor(monInfo := 0) {
    if (!monInfo) {
        agy := EnsureAgyWindow()
        if (agy)
            monInfo := GetMonitorInfoForWindow(agy)
        if (!monInfo) {
            hMon := DllCall("User32\MonitorFromPoint", "Int64", 0, "UInt", 1, "Ptr")
            if (hMon)
                monInfo := GetMonitorInfoByHandle(hMon)
        }
    }
    if (!monInfo || monInfo.workW <= 0)
        return 28
    scale := monInfo.HasProp("scale") ? monInfo.scale : 1.0
    minAgyW := Round(500 * scale)
    floorPct := Ceil(minAgyW * 100.0 / monInfo.workW)
    return ClampInt(Max(28, floorPct), 28, 48)
}

GetEffectivePresets(monInfo := 0) {
    if (!monInfo) {
        agy := EnsureAgyWindow()
        if (agy)
            monInfo := GetMonitorInfoForWindow(agy)
        if (!monInfo) {
            hMon := DllCall("User32\MonitorFromPoint", "Int64", 0, "UInt", 1, "Ptr")
            if (hMon)
                monInfo := GetMonitorInfoByHandle(hMon)
        }
    }
    minPct := GetMinWidthPctForMonitor(monInfo)
    if (minPct <= 28)
        return [28, 36, 44]
    p1 := minPct
    p3 := Max(p1 + 4, 50)
    if (p3 > 52)
        p3 := 52
    p2 := Round((p1 + p3) / 2.0)
    return [p1, p2, p3]
}

ComputeZoneRects(monInfo) {
    global gWidthPct, gSide, gBottomGapPx

    totalW := monInfo.workW
    totalH := monInfo.workH
    scale := monInfo.HasProp("scale") ? monInfo.scale : 1.0

    minAgyW := Round(500 * scale)
    minWorkW := Min(Round(640 * scale), Round(totalW * 0.50))
    agyW := Max(minAgyW, Round(totalW * gWidthPct / 100.0))
    if (totalW - agyW < minWorkW)
        agyW := Max(Round(440 * scale), totalW - minWorkW)
    workW := totalW - agyW

    effBottomGap := ClampInt(gBottomGapPx, 0, Max(0, monInfo.workH - 300))
    agyH := monInfo.workH - effBottomGap
    agyB := monInfo.workB - effBottomGap

    if (gSide == "left") {
        agy := { l: monInfo.workL, t: monInfo.workT, r: monInfo.workL + agyW, b: agyB, w: agyW, h: agyH }
        work := { l: agy.r, t: monInfo.workT, r: monInfo.workR, b: monInfo.workB, w: workW, h: totalH }
    } else {
        work := { l: monInfo.workL, t: monInfo.workT, r: monInfo.workR - agyW, b: monInfo.workB, w: workW, h: totalH }
        agy := { l: work.r, t: monInfo.workT, r: monInfo.workR, b: agyB, w: agyW, h: agyH }
    }
    return { agy: agy, work: work }
}

GetVisualRect(hwnd) {
    raw := Buffer(16, 0)
    if (!DllCall("User32\GetWindowRect", "Ptr", hwnd, "Ptr", raw.Ptr, "Int"))
        return 0

    rawL := NumGet(raw, 0, "Int")
    rawT := NumGet(raw, 4, "Int")
    rawR := NumGet(raw, 8, "Int")
    rawB := NumGet(raw, 12, "Int")

    ext := Buffer(16, 0)
    hr := DllCall("Dwmapi\DwmGetWindowAttribute", "Ptr", hwnd, "UInt", 9, "Ptr", ext.Ptr, "UInt", 16, "Int") ; DWMWA_EXTENDED_FRAME_BOUNDS
    if (hr = 0) {
        extL := NumGet(ext, 0, "Int")
        extT := NumGet(ext, 4, "Int")
        extR := NumGet(ext, 8, "Int")
        extB := NumGet(ext, 12, "Int")
    } else {
        extL := rawL, extT := rawT, extR := rawR, extB := rawB
    }

    padL := ClampInt(extL - rawL, 0, 24)
    padT := ClampInt(extT - rawT, 0, 24)
    padR := ClampInt(rawR - extR, 0, 24)
    padB := ClampInt(rawB - extB, 0, 24)

    return {
        l: extL, t: extT, r: extR, b: extB,
        w: extR - extL, h: extB - extT,
        rawL: rawL, rawT: rawT, rawR: rawR, rawB: rawB,
        rawW: rawR - rawL, rawH: rawB - rawT,
        padL: padL, padT: padT, padR: padR, padB: padB
    }
}

ReadRawRect(hwnd, &outL, &outT, &outR, &outB) {
    rc := Buffer(16, 0)
    if (!DllCall("User32\GetWindowRect", "Ptr", hwnd, "Ptr", rc.Ptr, "Int"))
        return false
    outL := NumGet(rc, 0, "Int")
    outT := NumGet(rc, 4, "Int")
    outR := NumGet(rc, 8, "Int")
    outB := NumGet(rc, 12, "Int")
    return true
}

MoveWindowVisualRect(hwnd, visL, visT, visW, visH) {
    global gInternalMoveMap, gAgyHwnd
    vr := GetVisualRect(hwnd)
    if (!vr)
        return false

    isAgy := (hwnd && hwnd == gAgyHwnd)
    topBias := 1
    if (isAgy) {
        ; Electron frameless (Antigravity.exe):
        ; Compensate 1px top border + ~9px invisible resize frame on left/right/bottom (DWM pad ~7 + bias 2/1).
        leftBias := 2
        rightBias := 2
        bottomBias := 1
        rawL := visL - vr.padL - leftBias
        rawT := visT - topBias
        rawW := Max(100, visW + vr.padL + leftBias + vr.padR + rightBias)
        rawH := Max(80, visH + topBias + vr.padB + bottomBias)
        targetB := visT + visH + vr.padB + bottomBias
    } else {
        rawL := visL - vr.padL
        rawW := Max(100, visW + vr.padL + vr.padR)
        rawT := visT - vr.padT - topBias
        rawH := Max(80, visH + vr.padT + vr.padB + topBias)
        targetB := visT + visH + vr.padB
    }

    gInternalMoveMap[hwnd] := A_TickCount
    try {
        ; When rawR crosses the right edge of the window's monitor into an adjacent mixed-DPI monitor (e.g. 125% m1),
        ; a single-shot SetWindowPos with both move+size triggers 1.25x height scaling (1032 -> 1290) in Windows/Electron,
        ; whereas sizing inside m0 first and sliding right with SWP_NOSIZE (like dragging the titlebar) keeps 1.00x height!
        ; Only apply crossesRight when the target center stays on the current monitor (tiny DWM right-edge overhang),
        ; never when intentionally moving the window to another monitor.
        monInfo := GetMonitorInfoForWindow(hwnd)
        tCx := visL + (visW // 2)
        tCy := visT + (visH // 2)
        tPt := (tCx & 0xFFFFFFFF) | (tCy << 32)
        targetMon := DllCall("User32\MonitorFromPoint", "Int64", tPt, "UInt", 2, "Ptr")
        isCrossMonitor := (monInfo && targetMon && targetMon != monInfo.hMon)
        crossesRight := (monInfo && !isCrossMonitor && (rawL + rawW) > monInfo.monR && rawL < monInfo.monR && ((rawL + rawW) - monInfo.monR) <= 36)
        mode := "direct"
        t1H := 0, t2H := 0, t3H := 0
        postRawL := 0, postRawT := 0, postRawR := 0, postRawB := 0, postRawH := 0
        ok := 0

        if (crossesRight) {
            safeL := monInfo.monR - rawW

            ; Tier 1: Size completely inside current monitor (rawR == monR), then slide right with SWP_NOSIZE|SWP_NOSENDCHANGING (0x0415)
            gInternalMoveMap[hwnd] := A_TickCount
            DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", safeL, "Int", rawT, "Int", rawW, "Int", rawH, "UInt", 0x0014, "Int")
            gInternalMoveMap[hwnd] := A_TickCount
            ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", 0, "Int", 0, "UInt", 0x0415, "Int")
            ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
            postRawH := postRawB - postRawT
            t1H := postRawH

            if (postRawH <= rawH + 10 && postRawR >= (rawL + rawW - 3)) {
                mode := "slide_nosend"
            } else {
                ; Tier 2: Size inside current monitor, then wrap slide with WM_ENTERSIZEMOVE / WM_EXITSIZEMOVE (exact mouse-drag sequence)
                gInternalMoveMap[hwnd] := A_TickCount
                DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", safeL, "Int", rawT, "Int", rawW, "Int", rawH, "UInt", 0x0014, "Int")
                dummy := 0
                DllCall("User32\SendMessageTimeoutW", "Ptr", hwnd, "UInt", 0x0231, "UPtr", 0, "Ptr", 0, "UInt", 0x0002, "UInt", 80, "UPtr*", &dummy)
                gInternalMoveMap[hwnd] := A_TickCount
                ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", 0, "Int", 0, "UInt", 0x0015, "Int")
                DllCall("User32\SendMessageTimeoutW", "Ptr", hwnd, "UInt", 0x0232, "UPtr", 0, "Ptr", 0, "UInt", 0x0002, "UInt", 80, "UPtr*", &dummy)
                ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
                postRawH := postRawB - postRawT
                t2H := postRawH

                if (postRawH <= rawH + 10 && postRawR >= (rawL + rawW - 3)) {
                    mode := "slide_sizemove"
                } else {
                    ; Tier 3: Direct SetWindowPos with SWP_NOSENDCHANGING (0x0414), followed by SWP_NOMOVE|SWP_NOSENDCHANGING (0x0416)
                    gInternalMoveMap[hwnd] := A_TickCount
                    ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", rawW, "Int", rawH, "UInt", 0x0414, "Int")
                    ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
                    postRawH := postRawB - postRawT
                    if (postRawH > rawH + 10) {
                        gInternalMoveMap[hwnd] := A_TickCount
                        DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", 0, "Int", 0, "Int", rawW, "Int", rawH, "UInt", 0x0416, "Int")
                        ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
                        postRawH := postRawB - postRawT
                    }
                    t3H := postRawH

                    if (postRawH <= rawH + 10 && postRawR >= (rawL + rawW - 3)) {
                        mode := "nosend_direct"
                    } else {
                        ; Tier 4 (Safety net): clamp rawR to monR so Antigravity can never jump under taskbar
                        clampedW := Max(100, monInfo.monR - rawL)
                        gInternalMoveMap[hwnd] := A_TickCount
                        ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", clampedW, "Int", rawH, "UInt", 0x0014, "Int")
                        ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
                        postRawH := postRawB - postRawT
                        mode := "clampR"
                    }
                }
            }
        } else if (isCrossMonitor) {
            mode := "cross_mon"
            ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", rawW, "Int", rawH, "UInt", 0x0014, "Int")
            vrPost := GetVisualRect(hwnd)
            if (vrPost) {
                if (isAgy) {
                    rawL := visL - vrPost.padL - leftBias
                    rawT := visT - topBias
                    rawW := Max(100, visW + vrPost.padL + leftBias + vrPost.padR + rightBias)
                    rawH := Max(80, visH + topBias + vrPost.padB + bottomBias)
                    targetB := visT + visH + vrPost.padB + bottomBias
                } else {
                    rawL := visL - vrPost.padL
                    rawW := Max(100, visW + vrPost.padL + vrPost.padR)
                    rawT := visT - vrPost.padT - topBias
                    rawH := Max(80, visH + vrPost.padT + vrPost.padB + topBias)
                    targetB := visT + visH + vrPost.padB
                }
                if (Abs(vrPost.l - visL) > 2 || Abs(vrPost.t - visT) > 2 || Abs(vrPost.w - visW) > 2 || Abs(vrPost.h - visH) > 2) {
                    gInternalMoveMap[hwnd] := A_TickCount
                    ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", rawW, "Int", rawH, "UInt", 0x0014, "Int")
                }
            }
            ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
            postRawH := postRawB - postRawT
        } else {
            ok := DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", rawW, "Int", rawH, "UInt", 0x0014, "Int")
            ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
            postRawH := postRawB - postRawT
        }

        overshoot := postRawB - targetB
        if (overshoot > 0 && overshoot <= 400) {
            corrH := Max(80, (postRawB - postRawT) - overshoot)
            gInternalMoveMap[hwnd] := A_TickCount
            DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", 0, "Int", 0, "Int", postRawR - postRawL, "Int", corrH, "UInt", 0x0416, "Int")
            ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
        }
        vrFinal := GetVisualRect(hwnd)
        if (vrFinal && vrFinal.b > (visT + visH + 1)) {
            visOver := vrFinal.b - (visT + visH)
            if (visOver > 0 && visOver <= 500) {
                corrH2 := Max(80, (postRawB - postRawT) - visOver)
                gInternalMoveMap[hwnd] := A_TickCount
                DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", 0, "Int", 0, "Int", postRawR - postRawL, "Int", corrH2, "UInt", 0x0416, "Int")
                ReadRawRect(hwnd, &postRawL, &postRawT, &postRawR, &postRawB)
                overshoot := Max(overshoot, visOver)
            }
        }
        if (isAgy) {
            LogMsg("INFO", Format("AgyMove mode={} target=({},{},{},{}) raw=({},{},{},{}) postRaw=({},{},{},{}) tH=({}/{}/{}) overshoot={}", mode, visL, visT, visW, visH, rawL, rawT, rawW, rawH, postRawL, postRawT, postRawR, postRawB, t1H, t2H, t3H, overshoot))
        } else if (mode == "clampR" || overshoot > 0) {
            LogMsg("INFO", Format("WinMove hwnd={} mode={} target=({},{},{},{}) raw=({},{},{},{}) postRaw=({},{},{},{}) tH=({}/{}/{}) overshoot={}", hwnd, mode, visL, visT, visW, visH, rawL, rawT, rawW, rawH, postRawL, postRawT, postRawR, postRawB, t1H, t2H, t3H, overshoot))
        }
        return ok != 0
    } catch {
        return false
    }
}

ApplyPinToAgy(pinActive) {
    hwnd := EnsureAgyWindow()
    if (!hwnd)
        return
    try {
        targetZ := pinActive ? -1 : -2 ; HWND_TOPMOST / HWND_NOTOPMOST
        DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", targetZ, "Int", 0, "Int", 0, "Int", 0, "Int", 0, "UInt", 0x0013) ; NOMOVE|NOSIZE|NOACTIVATE
    } catch {
    }
}

ApplyBorderlessToAgy(enable, hwnd := 0) {
    global gBorderlessAgy, gAgyStyleStripped, gAgyStyleHwnd, gAgyHwnd
    target := hwnd ? hwnd : (gAgyStyleHwnd ? gAgyStyleHwnd : gAgyHwnd)
    if (enable) {
        if (gBorderlessAgy && target && DllCall("User32\IsWindow", "Ptr", target, "Int") && !IsWindowZoomed(target)) {
            if (!gAgyStyleStripped || gAgyStyleHwnd != target) {
                try {
                    WinSetStyle("-0x40000", "ahk_id " target)
                    DllCall("User32\SetWindowPos", "Ptr", target, "Ptr", 0, "Int", 0, "Int", 0, "Int", 0, "Int", 0, "UInt", 0x0037)
                    gAgyStyleStripped := true
                    gAgyStyleHwnd := target
                } catch {
                }
            }
        }
    } else {
        if (gAgyStyleStripped) {
            if (target && DllCall("User32\IsWindow", "Ptr", target, "Int")) {
                try {
                    WinSetStyle("+0x40000", "ahk_id " target)
                    DllCall("User32\SetWindowPos", "Ptr", target, "Ptr", 0, "Int", 0, "Int", 0, "Int", 0, "UInt", 0x0037)
                } catch {
                }
            }
            gAgyStyleStripped := false
            gAgyStyleHwnd := 0
        }
    }
}

; ==============================================================================
; Window Filtering, Snapshots & "Push-Out, Never Stretch"
; ==============================================================================

IsShellIgnoreClass(cls) {
    static ignored := Map(
        "Progman", true,
        "WorkerW", true,
        "Shell_TrayWnd", true,
        "Shell_SecondaryTrayWnd", true,
        "NotifyIconOverflowWindow", true,
        "TopLevelWindowForOverflowXamlIsland", true,
        "TaskListThumbnailWnd", true,
        "MultitaskingViewFrame", true,
        "ForegroundStaging", true,
        "Xaml_WindowedPopupClass", true,
        "#32768", true,
        "tooltips_class32", true,
        "AutoHotkeyGUI", true,
        "EdgeUiInputTopWndClass", true,
        "DummyDWMListenerWindow", true,
        "ApplicationManager_DesktopShellWindow", true
    )
    return ignored.Has(cls)
}

IsWindowCloaked(hwnd) {
    cloaked := 0
    hr := DllCall("Dwmapi\DwmGetWindowAttribute", "Ptr", hwnd, "UInt", 14, "UInt*", &cloaked, "UInt", 4, "Int") ; DWMWA_CLOAKED
    return (hr = 0 && cloaked != 0)
}

IsWindowZoomed(hwnd) {
    return DllCall("User32\IsZoomed", "Ptr", hwnd, "Int") != 0
}

IsWindowIconic(hwnd) {
    return DllCall("User32\IsIconic", "Ptr", hwnd, "Int") != 0
}

IsManageableWindow(hwnd, agyMon := 0) {
    global gAgyHwnd, gExcludedExes
    static selfPid := DllCall("Kernel32\GetCurrentProcessId", "UInt")

    if (!hwnd || hwnd = gAgyHwnd)
        return false
    if (!DllCall("User32\IsWindow", "Ptr", hwnd, "Int"))
        return false
    if (!DllCall("User32\IsWindowVisible", "Ptr", hwnd, "Int"))
        return false
    if (IsWindowIconic(hwnd))
        return false
    if (IsWindowCloaked(hwnd))
        return false

    try {
        pid := WinGetPID("ahk_id " hwnd)
        if (pid = selfPid)
            return false

        style := WinGetStyle("ahk_id " hwnd)
        if (style & 0x40000000) ; WS_CHILD
            return false

        exStyle := WinGetExStyle("ahk_id " hwnd)
        if (exStyle & 0x00000080) ; WS_EX_TOOLWINDOW
            return false
        if (exStyle & 0x08000000) ; WS_EX_NOACTIVATE
            return false

        cls := WinGetClass("ahk_id " hwnd)
        if (IsShellIgnoreClass(cls))
            return false
        if (cls == "Windows.UI.Core.CoreWindow") {
            if (DllCall("User32\GetWindowTextLengthW", "Ptr", hwnd, "Int") <= 0)
                return false
        }

        exe := StrLower(WinGetProcessName("ahk_id " hwnd))
        if (exe == "antigravity.exe")
            return false
        if (gExcludedExes.Has(exe))
            return false

        if (agyMon) {
            wMon := DllCall("User32\MonitorFromWindow", "Ptr", hwnd, "UInt", 2, "Ptr")
            if (wMon != agyMon)
                return false
        }
    } catch {
        return false
    }
    return true
}

GetNormalPlacementRect(hwnd) {
    wp := Buffer(44, 0)
    NumPut("UInt", 44, wp, 0)
    if (!DllCall("User32\GetWindowPlacement", "Ptr", hwnd, "Ptr", wp.Ptr, "Int"))
        return 0
    l := NumGet(wp, 28, "Int")
    t := NumGet(wp, 32, "Int")
    r := NumGet(wp, 36, "Int")
    b := NumGet(wp, 40, "Int")
    return { l: l, t: t, r: r, b: b, w: r - l, h: b - t }
}

EnsureSnapshotSaved(hwnd, wasMaxOverride := -1) {
    global gSnapshots
    if (gSnapshots.Has(hwnd))
        return

    wasMax := (wasMaxOverride != -1) ? (wasMaxOverride != 0) : IsWindowZoomed(hwnd)
    if (wasMax) {
        nr := GetNormalPlacementRect(hwnd)
        if (nr && nr.w > 50 && nr.h > 50) {
            gSnapshots[hwnd] := { l: nr.l, t: nr.t, w: nr.w, h: nr.h, wasMax: true, isVisual: false }
            return
        }
    }

    vr := GetVisualRect(hwnd)
    if (vr && vr.w > 30 && vr.h > 30) {
        gSnapshots[hwnd] := { l: vr.l, t: vr.t, w: vr.w, h: vr.h, wasMax: wasMax, isVisual: true }
    }
}

EnsureAgySnapshotSaved(hwnd) {
    global gAgySnap
    if (gAgySnap)
        return
    wasMax := IsWindowZoomed(hwnd)
    if (wasMax) {
        nr := GetNormalPlacementRect(hwnd)
        if (nr && nr.w > 100 && nr.h > 100) {
            gAgySnap := { l: nr.l, t: nr.t, w: nr.w, h: nr.h, wasMax: true, isVisual: false }
            return
        }
    }
    vr := GetVisualRect(hwnd)
    if (vr && vr.w > 100 && vr.h > 100) {
        gAgySnap := { l: vr.l, t: vr.t, w: vr.w, h: vr.h, wasMax: wasMax, isVisual: true }
    }
}

RestoreSingleSnapshot(hwnd, snap) {
    global gInternalMoveMap
    if (!hwnd || !snap || !WinExist("ahk_id " hwnd))
        return
    try {
        if (snap.wasMax) {
            if (!IsWindowZoomed(hwnd)) {
                gInternalMoveMap[hwnd] := A_TickCount
                WinMaximize("ahk_id " hwnd)
            }
            return
        }
        if (IsWindowZoomed(hwnd)) {
            gInternalMoveMap[hwnd] := A_TickCount
            DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
            Sleep 40
        }
        resL := snap.l
        resT := snap.t
        resW := snap.w
        resH := snap.h
        monInfo := GetMonitorInfoForWindow(hwnd)
        if (monInfo) {
            resW := ClampInt(resW, Min(300, monInfo.workW), monInfo.workW)
            resH := ClampInt(resH, Min(200, monInfo.workH), monInfo.workH)
            resL := ClampInt(resL, monInfo.workL, Max(monInfo.workL, monInfo.workR - resW))
            resT := ClampInt(resT, monInfo.workT, Max(monInfo.workT, monInfo.workB - resH))
        }
        if (snap.isVisual) {
            MoveWindowVisualRect(hwnd, resL, resT, resW, resH)
        } else {
            gInternalMoveMap[hwnd] := A_TickCount
            DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", resL, "Int", resT, "Int", resW, "Int", resH, "UInt", 0x0014)
        }
    } catch {
    }
}

RestoreAllSnapshots(includeAgy := true) {
    global gSnapshots, gWinState, gAgyHwnd, gAgySnap, gLastZoomState

    for hwnd, snap in gSnapshots {
        RestoreSingleSnapshot(hwnd, snap)
        gWinState[hwnd] := "normal"
        gLastZoomState[hwnd] := snap.wasMax
    }
    gSnapshots := Map()

    if (includeAgy && gAgySnap && gAgyHwnd && WinExist("ahk_id " gAgyHwnd)) {
        RestoreSingleSnapshot(gAgyHwnd, gAgySnap)
        gLastZoomState[gAgyHwnd] := gAgySnap.wasMax
    }
    if (includeAgy)
        gAgySnap := 0
}

RectsOverlap(a, b) {
    return (a.l < b.r && a.r > b.l && a.t < b.b && a.b > b.t)
}

RectMatchesApprox(vr, target, tol := 22) {
    if (!vr || !target)
        return false
    return (Abs(vr.l - target.l) <= tol
        && Abs(vr.t - target.t) <= tol
        && Abs(vr.w - target.w) <= tol
        && Abs(vr.h - target.h) <= tol)
}

ApplyFullDockLayout(saveSnap := true) {
    global gAgyHwnd, gAgyMon, gWinState, gPinOnTop, gBorderlessAgy, gInternalMoveMap, gLastZoomState

    agyHwnd := EnsureAgyWindow()
    if (!agyHwnd)
        return false

    if (saveSnap)
        EnsureAgySnapshotSaved(agyHwnd)

    monInfo := GetMonitorInfoForWindow(agyHwnd)
    if (!monInfo)
        return false
    gAgyMon := monInfo.hMon
    zones := ComputeZoneRects(monInfo)

    ; Position Antigravity cleanly in its lateral strip
    if (IsWindowZoomed(agyHwnd)) {
        gInternalMoveMap[agyHwnd] := A_TickCount
        try DllCall("User32\ShowWindow", "Ptr", agyHwnd, "Int", 9)
        Sleep 40
    }
    ApplyBorderlessToAgy(false, agyHwnd)
    vrAgy := GetVisualRect(agyHwnd)
    agyNeedsMove := (!vrAgy || Abs(vrAgy.l - zones.agy.l) > 3 || Abs(vrAgy.r - zones.agy.r) > 3 || Abs(vrAgy.t - zones.agy.t) > 3 || Abs(vrAgy.b - zones.agy.b) > 3)
    if (agyNeedsMove) {
        MoveWindowVisualRect(agyHwnd, zones.agy.l, zones.agy.t, zones.agy.w, zones.agy.h)
    }
    gLastZoomState[agyHwnd] := false

    hasTrueMax := false
    for id in WinGetList() {
        if (!IsManageableWindow(id, monInfo.hMon))
            continue
        AdaptWindowToWorkArea(id, zones.work, zones.agy, saveSnap)
        if (gWinState.Get(id, "") == "true_max" && IsWindowZoomed(id))
            hasTrueMax := true
    }

    ApplyPinToAgy(gPinOnTop && !hasTrueMax)
    return true
}

AdaptWindowToWorkArea(hwnd, workRect, agyRect, saveSnap := true) {
    global gWinState, gInternalMoveMap, gLastZoomState, gSide

    vr := GetVisualRect(hwnd)
    if (!vr || vr.w <= 12 || vr.h <= 12)
        return

    try {
        style := WinGetStyle("ahk_id " hwnd)
        cls := WinGetClass("ahk_id " hwnd)
        owner := DllCall("User32\GetWindow", "Ptr", hwnd, "UInt", 4, "Ptr")
    } catch {
        return
    }

    isResizable := ((style & 0x00040000) != 0) && (owner == 0) && (cls != "#32770")
    curState := gWinState.Get(hwnd, "normal")

    if (IsWindowZoomed(hwnd)) {
        if (curState == "true_max") {
            gLastZoomState[hwnd] := true
            return
        }
        if (saveSnap)
            EnsureSnapshotSaved(hwnd, 1)
        gInternalMoveMap[hwnd] := A_TickCount
        try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
        Sleep 20
        MoveWindowVisualRect(hwnd, workRect.l, workRect.t, workRect.w, workRect.h)
        gWinState[hwnd] := "dock_fit"
        gLastZoomState[hwnd] := false
        return
    }

    if (curState == "dock_fit") {
        if (!RectMatchesApprox(vr, workRect, 3)) {
            MoveWindowVisualRect(hwnd, workRect.l, workRect.t, workRect.w, workRect.h)
        }
        gLastZoomState[hwnd] := false
        return
    }

    ; Push-Out, Never Stretch rule for non-resizable windows, dialogs, and small windows (e.g. Calculator)
    if (!isResizable || (vr.w <= workRect.w && vr.h <= workRect.h)) {
        if (!RectsOverlap(vr, agyRect))
            return

        if (saveSnap)
            EnsureSnapshotSaved(hwnd, 0)

        margin := 10
        if (gSide == "right") {
            newL := workRect.r - vr.w - margin
            if (newL < workRect.l)
                newL := workRect.l
        } else {
            newL := workRect.l + margin
            if (newL + vr.w > workRect.r)
                newL := Max(workRect.l, workRect.r - vr.w)
        }

        newT := vr.t
        if (newT + vr.h > workRect.b)
            newT := Max(workRect.t, workRect.b - vr.h)
        if (newT < workRect.t)
            newT := workRect.t

        MoveWindowVisualRect(hwnd, newL, newT, vr.w, vr.h)
        gWinState[hwnd] := "pushed"
        gLastZoomState[hwnd] := false
        return
    }

    ; Larger floating resizable window overlapping Antigravity or wider than workRect
    if (RectsOverlap(vr, agyRect) || vr.w > workRect.w || vr.h > workRect.h) {
        if (saveSnap)
            EnsureSnapshotSaved(hwnd, 0)
        newW := Min(vr.w, workRect.w)
        newH := Min(vr.h, workRect.h)
        newL := ClampInt(vr.l, workRect.l, workRect.r - newW)
        newT := ClampInt(vr.t, workRect.t, workRect.b - newH)
        MoveWindowVisualRect(hwnd, newL, newT, newW, newH)
        gWinState[hwnd] := "clamped"
        gLastZoomState[hwnd] := false
    }
}

; ==============================================================================
; WinEventHook State Machine (Double-Max, Agy Yield, Linked Split, Fullscreen)
; ==============================================================================

InstallWinEventHooks() {
    global gWinEventCb, gHookHandles
    gWinEventCb := CallbackCreate(OnWinEvent, "", 7) ; standard callback (never "Fast")
    if (!gWinEventCb) {
        LogMsg("ERROR", "CallbackCreate(OnWinEvent) failed.")
        return
    }

    ranges := [
        [0x0003, 0x0003], ; EVENT_SYSTEM_FOREGROUND
        [0x000A, 0x000B], ; EVENT_SYSTEM_MOVESIZESTART .. MOVESIZEEND
        [0x0016, 0x0017], ; EVENT_SYSTEM_MINIMIZESTART .. MINIMIZEEND
        [0x8001, 0x8002], ; EVENT_OBJECT_DESTROY .. SHOW
        [0x800B, 0x800B]  ; EVENT_OBJECT_LOCATIONCHANGE
    ]

    for r in ranges {
        h := DllCall("User32\SetWinEventHook", "UInt", r[1], "UInt", r[2], "Ptr", 0, "Ptr", gWinEventCb, "UInt", 0, "UInt", 0, "UInt", 0x0002, "Ptr") ; WINEVENT_OUTOFCONTEXT
        if (h)
            gHookHandles.Push(h)
        else
            LogMsg("WARN", Format("SetWinEventHook failed for 0x{1:X}-0x{2:X}", r[1], r[2]))
    }
    LogMsg("INFO", "Installed " gHookHandles.Length " WinEventHooks.")
}

UnhookAllWinEvents() {
    global gHookHandles, gWinEventCb
    for h in gHookHandles {
        if (h)
            DllCall("User32\UnhookWinEvent", "Ptr", h)
    }
    gHookHandles := []
    if (gWinEventCb) {
        CallbackFree(gWinEventCb)
        gWinEventCb := 0
    }
}

OnWinEvent(hWinEventHook, event, hwnd, idObject, idChild, dwEventThread, dwmsEventTime) {
    global gInternalMoveMap, gPendingEvalHwnds, gEnabled, gAgyHwnd, gAgyPausedByMax, gLastZoomState, gDropZoneEnabled

    if (idObject != 0 || idChild != 0 || !hwnd)
        return

    if (gDropZoneEnabled && (event = 0x8002 || event = 0x8001)) {
        DropZoneOnWinEvent(event, hwnd)
    }

    if (!gEnabled) {
        if (event = 0x0003)
            SetTimer(() => HandleForegroundChanged(hwnd), -20)
        return
    }

    if (event = 0x8001) { ; EVENT_OBJECT_DESTROY
        if (hwnd = gAgyHwnd) {
            SetTimer(CheckAgyPresenceAfterDestroy, -120)
        } else {
            CleanupTrackedHwnd(hwnd)
        }
        return
    }

    ; Ignore self-triggered programmatic moves within 220ms (except FOREGROUND / MOVESIZEEND / MINIMIZE)
    if (event = 0x800B || event = 0x8002) {
        if (gInternalMoveMap.Has(hwnd)) {
            if ((A_TickCount - gInternalMoveMap[hwnd]) < 220)
                return
            gInternalMoveMap.Delete(hwnd)
        }
    }

    if (event = 0x0003) { ; EVENT_SYSTEM_FOREGROUND
        SetTimer(() => HandleForegroundChanged(hwnd), -20)
        return
    }

    if (event = 0x000B) { ; EVENT_SYSTEM_MOVESIZEEND
        SetTimer(() => HandleMoveSizeEnd(hwnd), -15)
        return
    }

    if (event = 0x0016 || event = 0x0017) { ; MINIMIZESTART / MINIMIZEEND
        if (hwnd = gAgyHwnd || IsPotentialAgyWindow(hwnd)) {
            SetTimer(() => HandleAgyMinimizeEvent(hwnd, event = 0x0016), -20)
        }
        return
    }

    if (event = 0x8002) { ; EVENT_OBJECT_SHOW
        if (hwnd = gAgyHwnd || IsPotentialAgyWindow(hwnd)) {
            SetTimer(() => HandleAgyRestoredOrShown(), -80)
        } else {
            SetTimer(() => HandleWindowShown(hwnd), -70)
        }
        return
    }

    if (event = 0x800B) { ; EVENT_OBJECT_LOCATIONCHANGE
        nowZoom := IsWindowZoomed(hwnd)
        if (hwnd = gAgyHwnd) {
            if (nowZoom = gAgyPausedByMax)
                return
        } else {
            prevZoom := gLastZoomState.Get(hwnd, -1)
            if (prevZoom = -1) {
                if (!nowZoom) {
                    gLastZoomState[hwnd] := false
                    return
                }
            } else if (nowZoom = prevZoom) {
                return
            }
        }

        if (!gPendingEvalHwnds.Has(hwnd)) {
            gPendingEvalHwnds[hwnd] := true
            SetTimer(() => ProcessLocationChange(hwnd), -10)
        }
    }
}

IsPotentialAgyWindow(hwnd) {
    try {
        return (WinGetProcessName("ahk_id " hwnd) == "Antigravity.exe" && WinGetClass("ahk_id " hwnd) == "Chrome_WidgetWin_1")
    } catch {
        return false
    }
}

CleanupTrackedHwnd(hwnd) {
    global gWinState, gSnapshots, gLastZoomState, gInternalMoveMap, gPendingEvalHwnds, gLastWorkHwnd
    if (gWinState.Has(hwnd))
        gWinState.Delete(hwnd)
    if (gSnapshots.Has(hwnd))
        gSnapshots.Delete(hwnd)
    if (gLastZoomState.Has(hwnd))
        gLastZoomState.Delete(hwnd)
    if (gInternalMoveMap.Has(hwnd))
        gInternalMoveMap.Delete(hwnd)
    if (gPendingEvalHwnds.Has(hwnd))
        gPendingEvalHwnds.Delete(hwnd)
    if (gLastWorkHwnd = hwnd)
        gLastWorkHwnd := 0
}

CheckAgyPresenceAfterDestroy() {
    global gAgyHwnd, gAgyPausedByHidden, gAgyPausedByMax
    if (!gEnabled)
        return
    newHwnd := FindAntigravityMainWindow()
    if (!newHwnd) {
        gAgyHwnd := 0
        EnterPausedByAgyHidden(true)
    } else {
        gAgyHwnd := newHwnd
    }
}

EnterPausedByAgyMax(hwnd, showOsd := false) {
    global gAgyPausedByMax, gLastZoomState
    if (gAgyPausedByMax)
        return
    gAgyPausedByMax := true
    gLastZoomState[hwnd] := true
    ApplyPinToAgy(false)
    ApplyBorderlessToAgy(false)
    RefreshRuntimeState()
    if (showOsd)
        ShowToast("Antigravity massimizzata — Dock in pausa")
}

EnterPausedByAgyHidden(showOsd := false) {
    global gAgyPausedByHidden
    if (gAgyPausedByHidden)
        return
    gAgyPausedByHidden := true
    ApplyPinToAgy(false)
    RefreshRuntimeState()
    if (showOsd)
        ShowToast("Antigravity nascosta — Dock in pausa")
}

HiddenWatchdogTick() {
    global gEnabled, gAgyPausedByHidden
    if (!gEnabled || !gAgyPausedByHidden)
        return
    hwnd := EnsureAgyWindow()
    if (hwnd && !IsWindowIconic(hwnd)) {
        gAgyPausedByHidden := false
        if (IsWindowZoomed(hwnd)) {
            EnterPausedByAgyMax(hwnd, false)
        } else {
            ApplyFullDockLayout(true)
            RefreshRuntimeState()
        }
    }
}

HandleAgyMinimizeEvent(hwnd, isStart) {
    global gEnabled, gAgyPausedByHidden, gAgyPausedByMax
    if (!gEnabled)
        return
    if (isStart) {
        EnterPausedByAgyHidden(false)
    } else {
        agy := EnsureAgyWindow()
        if (agy && !IsWindowIconic(agy)) {
            gAgyPausedByHidden := false
            if (IsWindowZoomed(agy)) {
                EnterPausedByAgyMax(agy, false)
            } else {
                ApplyFullDockLayout(true)
                RefreshRuntimeState()
            }
        }
    }
}

HandleAgyRestoredOrShown() {
    global gEnabled, gAgyPausedByHidden
    if (!gEnabled || !gAgyPausedByHidden)
        return
    agy := EnsureAgyWindow()
    if (agy && !IsWindowIconic(agy)) {
        gAgyPausedByHidden := false
        if (IsWindowZoomed(agy)) {
            EnterPausedByAgyMax(agy, false)
        } else {
            ApplyFullDockLayout(true)
            RefreshRuntimeState()
        }
    }
}

IsWindowFullscreenOnMonitor(hwnd, hMon) {
    if (!hwnd || !hMon)
        return false
    if (!DllCall("User32\IsWindowVisible", "Ptr", hwnd, "Int") || IsWindowIconic(hwnd))
        return false
    if (IsWindowZoomed(hwnd))
        return false ; normal maximized window, not borderless fullscreen
    try {
        cls := WinGetClass("ahk_id " hwnd)
        if (IsShellIgnoreClass(cls))
            return false
        if (DllCall("User32\MonitorFromWindow", "Ptr", hwnd, "UInt", 2, "Ptr") != hMon)
            return false
        mi := GetMonitorInfoByHandle(hMon)
        if (!mi)
            return false
        WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " hwnd)
        return (wx <= mi.monL + 2 && wy <= mi.monT + 2 && (wx + ww) >= mi.monR - 2 && (wy + wh) >= mi.monB - 2)
    } catch {
        return false
    }
}

HandleForegroundChanged(hwnd) {
    global gEnabled, gAgyHwnd, gLastWorkHwnd, gPausedByFullscreen, gPinOnTop, gWinState
    if (!hwnd || !WinExist("ahk_id " hwnd))
        return

    agy := EnsureAgyWindow()
    if (hwnd != agy) {
        try {
            cls := WinGetClass("ahk_id " hwnd)
            if (!IsShellIgnoreClass(cls) && !IsWindowCloaked(hwnd)) {
                if (gLastWorkHwnd != hwnd) {
                    gLastWorkHwnd := hwnd
                    WriteStateJson()
                }
            }
        } catch {
        }
    }

    if (!gEnabled || !agy)
        return

    monInfo := GetMonitorInfoForWindow(agy)
    if (!monInfo)
        return

    isFs := (hwnd != agy) && IsWindowFullscreenOnMonitor(hwnd, monInfo.hMon)
    if (isFs != gPausedByFullscreen) {
        gPausedByFullscreen := isFs
        RefreshRuntimeState()
    }

    if (gPinOnTop && EffectiveState() == "active") {
        fgTrueMax := (hwnd != agy && gWinState.Get(hwnd, "") == "true_max" && IsWindowZoomed(hwnd))
        ApplyPinToAgy(!fgTrueMax && !isFs)
    }
}

HandleWindowShown(hwnd) {
    global gAgyHwnd
    if (EffectiveState() != "active")
        return
    agy := EnsureAgyWindow()
    if (!agy)
        return
    monInfo := GetMonitorInfoForWindow(agy)
    if (!monInfo)
        return
    if (!IsManageableWindow(hwnd, monInfo.hMon))
        return

    zones := ComputeZoneRects(monInfo)
    AdaptWindowToWorkArea(hwnd, zones.work, zones.agy, true)
    WriteStateJson()
}

ProcessLocationChange(hwnd) {
    global gPendingEvalHwnds, gAgyHwnd, gLastZoomState, gWinState, gEnabled
    global gAgyPausedByMax, gPausedByFullscreen, gPinOnTop, gInternalMoveMap

    if (gPendingEvalHwnds.Has(hwnd))
        gPendingEvalHwnds.Delete(hwnd)

    if (!gEnabled || !hwnd || !WinExist("ahk_id " hwnd))
        return

    agy := EnsureAgyWindow()
    if (!agy)
        return

    ; 1) Handle Antigravity Maximize / Unmaximize Yield
    if (hwnd = agy) {
        nowZoom := IsWindowZoomed(agy)
        gLastZoomState[agy] := nowZoom

        if (nowZoom && !gAgyPausedByMax) {
            EnterPausedByAgyMax(agy, true)
            return
        }
        if (!nowZoom && gAgyPausedByMax) {
            gAgyPausedByMax := false
            ApplyFullDockLayout(true)
            RefreshRuntimeState()
            ShowToast("Dock ripreso · " gWidthPct "%")
            return
        }
        return
    }

    ; 2) Check borderless fullscreen guard on foreground window
    fg := DllCall("User32\GetForegroundWindow", "Ptr")
    if (hwnd = fg) {
        monInfo := GetMonitorInfoForWindow(agy)
        if (monInfo) {
            isFs := IsWindowFullscreenOnMonitor(hwnd, monInfo.hMon)
            if (isFs != gPausedByFullscreen) {
                gPausedByFullscreen := isFs
                RefreshRuntimeState()
            }
        }
    }

    if (EffectiveState() != "active")
        return

    monInfo := GetMonitorInfoForWindow(agy)
    if (!monInfo || !IsManageableWindow(hwnd, monInfo.hMon))
        return

    nowZoom := IsWindowZoomed(hwnd)
    prevZoom := gLastZoomState.Get(hwnd, false)
    if (nowZoom = prevZoom)
        return

    gLastZoomState[hwnd] := nowZoom
    zones := ComputeZoneRects(monInfo)

    if (nowZoom && !prevZoom) {
        ; Transitioned to Maximized! Check if it was ALREADY Dock-Fit -> allow True Maximize!
        curState := gWinState.Get(hwnd, "normal")
        nr := GetNormalPlacementRect(hwnd)
        wasFittingWork := false
        if (curState == "dock_fit" && nr) {
            ; GetVisualRect returns the maximized rect now, so compare normal placement rect with workRect (allowing DWM pad)
            vrMax := GetVisualRect(hwnd)
            padX := vrMax ? (vrMax.padL + vrMax.padR) : 14
            padY := vrMax ? (vrMax.padT + vrMax.padB) : 7
            if (Abs(nr.l - (zones.work.l - (vrMax ? vrMax.padL : 7))) <= 24
                && Abs((nr.r - nr.l) - (zones.work.w + padX)) <= 28
                && Abs((nr.b - nr.t) - (zones.work.h + padY)) <= 28) {
                wasFittingWork := true
            } else if (RectMatchesApprox(nr, zones.work, 26)) {
                wasFittingWork := true
            }
        }

        if (wasFittingWork) {
            gWinState[hwnd] := "true_max"
            ApplyPinToAgy(false)
            ShowToast("Massimizzazione completa")
            WriteStateJson()
            return
        }

        ; 1st Maximize -> intercept into Dock-Fit!
        EnsureSnapshotSaved(hwnd, 1)
        gInternalMoveMap[hwnd] := A_TickCount
        try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
        Sleep 20
        MoveWindowVisualRect(hwnd, zones.work.l, zones.work.t, zones.work.w, zones.work.h)
        gWinState[hwnd] := "dock_fit"
        gLastZoomState[hwnd] := false
        WriteStateJson()
        return
    }

    if (!nowZoom && prevZoom) {
        ; Restored from true maximize: check if normal size matches workRect -> keep "dock_fit"
        if (gWinState.Get(hwnd, "") == "true_max") {
            vr := GetVisualRect(hwnd)
            if (vr && RectMatchesApprox(vr, zones.work, 24)) {
                gWinState[hwnd] := "dock_fit"
            } else {
                gWinState[hwnd] := "normal"
            }
            if (gPinOnTop)
                ApplyPinToAgy(true)
            WriteStateJson()
        }
    }
}

HandleMoveSizeEnd(hwnd) {
    global gEnabled, gWidthPct, gSide, gWinState, gAgyPausedByMax

    if (!gEnabled || !hwnd || !WinExist("ahk_id " hwnd))
        return

    agy := EnsureAgyWindow()
    if (!agy)
        return

    monInfo := GetMonitorInfoForWindow(agy)
    if (!monInfo)
        return

    if (hwnd = agy) {
        if (IsWindowZoomed(agy)) {
            EnterPausedByAgyMax(agy, false)
            return
        }
        if (gAgyPausedByMax) {
            gAgyPausedByMax := false
            ApplyFullDockLayout(true)
            RefreshRuntimeState()
            return
        }
        if (EffectiveState() != "active")
            return

        vr := GetVisualRect(agy)
        if (!vr)
            return

        ; Linked Split Resize when user adjusts Antigravity's inner edge
        anchored := (gSide == "right") ? (Abs(vr.r - monInfo.workR) <= 45) : (Abs(vr.l - monInfo.workL) <= 45)
        tallEnough := (vr.h >= Round(monInfo.workH * 0.72))
        if (anchored && tallEnough) {
            minPct := GetMinWidthPctForMonitor(monInfo)
            newPct := ClampInt(Round(vr.w * 100.0 / monInfo.workW), minPct, 52)
            if (newPct != gWidthPct) {
                gWidthPct := newPct
                SaveSettings()
            }
            ApplyFullDockLayout(false)
            RefreshRuntimeState()
            ShowToast("Larghezza Dock · " gWidthPct "%")
        }
        return
    }

    if (EffectiveState() != "active")
        return

    if (gWinState.Get(hwnd, "") == "dock_fit" && !IsWindowZoomed(hwnd)) {
        zones := ComputeZoneRects(monInfo)
        vr := GetVisualRect(hwnd)
        if (vr && !RectMatchesApprox(vr, zones.work, 20)) {
            gWinState[hwnd] := "normal"
            WriteStateJson()
        }
    }
}

; ==============================================================================
; Photoshop-Safe AltSnap-Lite (Win+Alt+Mouse) & Minimal Hotkeys
; ==============================================================================

GetRootManageableTargetUnderCursor(&outHwnd, &outExe) {
    outHwnd := 0
    outExe := ""
    MouseGetPos(, , &hwnd)
    if (!hwnd)
        return false
    root := DllCall("User32\GetAncestor", "Ptr", hwnd, "UInt", 2, "Ptr") ; GA_ROOT
    if (!root)
        root := hwnd
    try {
        cls := WinGetClass("ahk_id " root)
        if (IsShellIgnoreClass(cls))
            return false
        outExe := StrLower(WinGetProcessName("ahk_id " root))
        outHwnd := root
        return true
    } catch {
        return false
    }
}

#!LButton:: {
    global gWinState, gInternalMoveMap
    if (!GetRootManageableTargetUnderCursor(&hwnd, &exe))
        return

    if (IsWindowZoomed(hwnd))
        return

    vr := GetVisualRect(hwnd)
    if (!vr)
        return

    MouseGetPos(&startX, &startY)
    origVisL := vr.l
    origVisT := vr.t
    winW := vr.w
    winH := vr.h

    monInfo := GetMonitorInfoForWindow(hwnd)
    zones := (EffectiveState() == "active" && monInfo) ? ComputeZoneRects(monInfo) : 0

    lastMoveTick := 0
    while (GetKeyState("LButton", "P")) {
        if ((A_TickCount - lastMoveTick) >= 12) {
            MouseGetPos(&curX, &curY)
            newL := origVisL + (curX - startX)
            newT := origVisT + (curY - startY)

            if (zones) {
                snap := 10
                if (Abs(newL - zones.work.l) <= snap)
                    newL := zones.work.l
                else if (Abs((newL + winW) - zones.work.r) <= snap)
                    newL := zones.work.r - winW
                if (Abs(newT - zones.work.t) <= snap)
                    newT := zones.work.t
                else if (Abs((newT + winH) - zones.work.b) <= snap)
                    newT := zones.work.b - winH
            }

            rawL := newL - vr.padL
            rawT := newT - vr.padT
            gInternalMoveMap[hwnd] := A_TickCount
            try DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", rawL, "Int", rawT, "Int", 0, "Int", 0, "UInt", 0x0015) ; NOSIZE|NOZORDER|NOACTIVATE
            lastMoveTick := A_TickCount
        }
        Sleep 8
    }

    if (zones && gWinState.Get(hwnd, "") == "dock_fit") {
        vrEnd := GetVisualRect(hwnd)
        if (vrEnd && !RectMatchesApprox(vrEnd, zones.work, 18)) {
            gWinState[hwnd] := "normal"
            WriteStateJson()
        }
    }
}

#!RButton:: {
    global gAgyHwnd, gWidthPct, gSide, gWinState, gInternalMoveMap
    if (!GetRootManageableTargetUnderCursor(&hwnd, &exe))
        return

    if (IsWindowZoomed(hwnd))
        return

    agy := EnsureAgyWindow()

    ; Linked Split Drag on Antigravity while Dock active
    if (hwnd = agy && EffectiveState() == "active") {
        monInfo := GetMonitorInfoForWindow(agy)
        if (!monInfo)
            return

        MouseGetPos(&startX)
        startPct := gWidthPct
        lastDragTick := 0

        ; Pick top-most dock_fit window to resize smoothly in real time
        leadDockHwnd := 0
        for id in WinGetList() {
            if (gWinState.Get(id, "") == "dock_fit" && IsManageableWindow(id, monInfo.hMon)) {
                leadDockHwnd := id
                break
            }
        }

        while (GetKeyState("RButton", "P")) {
            if ((A_TickCount - lastDragTick) >= 16) {
                MouseGetPos(&curX)
                dx := curX - startX
                deltaW := (gSide == "right") ? -dx : dx
                targetW := Round(monInfo.workW * startPct / 100.0) + deltaW
                minPct := GetMinWidthPctForMonitor(monInfo)
                newPct := ClampInt(Round(targetW * 100.0 / monInfo.workW), minPct, 52)
                if (newPct != gWidthPct) {
                    gWidthPct := newPct
                    zones := ComputeZoneRects(monInfo)
                    MoveWindowVisualRect(agy, zones.agy.l, zones.agy.t, zones.agy.w, zones.agy.h)
                    if (leadDockHwnd && WinExist("ahk_id " leadDockHwnd))
                        MoveWindowVisualRect(leadDockHwnd, zones.work.l, zones.work.t, zones.work.w, zones.work.h)
                }
                lastDragTick := A_TickCount
            }
            Sleep 10
        }

        SaveSettings()
        ApplyFullDockLayout(false)
        RefreshRuntimeState()
        ShowToast("Larghezza Dock · " gWidthPct "%")
        return
    }

    ; Standard AltSnap-lite 4-quadrant resize on any floating window
    try {
        style := WinGetStyle("ahk_id " hwnd)
        if (!(style & 0x00040000)) ; not resizable
            return
    } catch {
        return
    }

    vr := GetVisualRect(hwnd)
    if (!vr)
        return

    MouseGetPos(&startX, &startY)
    resizeLeft := (startX < (vr.l + vr.w / 2))
    resizeTop := (startY < (vr.t + vr.h / 2))
    origL := vr.l, origT := vr.t, origW := vr.w, origH := vr.h
    minW := 220, minH := 140
    lastTick := 0

    while (GetKeyState("RButton", "P")) {
        if ((A_TickCount - lastTick) >= 14) {
            MouseGetPos(&curX, &curY)
            dx := curX - startX
            dy := curY - startY

            if (resizeLeft) {
                newW := Max(minW, origW - dx)
                newL := origL + (origW - newW)
            } else {
                newL := origL
                newW := Max(minW, origW + dx)
            }

            if (resizeTop) {
                newH := Max(minH, origH - dy)
                newT := origT + (origH - newH)
            } else {
                newT := origT
                newH := Max(minH, origH + dy)
            }

            MoveWindowVisualRect(hwnd, newL, newT, newW, newH)
            lastTick := A_TickCount
        }
        Sleep 8
    }

    if (gWinState.Get(hwnd, "") == "dock_fit") {
        gWinState[hwnd] := "normal"
        WriteStateJson()
    }
}

#!d::ToggleDockEnabled()
#!1::SetWidthPreset(GetEffectivePresets()[1])
#!2::SetWidthPreset(GetEffectivePresets()[2])
#!3::SetWidthPreset(GetEffectivePresets()[3])
#!Space::FocusPingPong()

; ==============================================================================
; MButton Window Drag + LButton Grid Snap Overlay (AltSnap-Style)
; ==============================================================================

#HotIf gMiddleClickDrag
$MButton::HandleMiddleClickDrag()
#HotIf gMButtonDragging
$LButton::ToggleGridSnapMode()
#HotIf

ToggleGridSnapMode() {
    global gGridSnapActive
    gGridSnapActive := !gGridSnapActive
}

IsMButtonDraggableWindow(hwnd) {
    global gGridOverlay, gIpcGui, gToastGui
    if (!hwnd || !DllCall("User32\IsWindow", "Ptr", hwnd, "Int"))
        return false
    if ((gGridOverlay && hwnd = gGridOverlay.Hwnd)
        || (gIpcGui && hwnd = gIpcGui.Hwnd)
        || (gToastGui && hwnd = gToastGui.Hwnd))
        return false
    try {
        cls := WinGetClass("ahk_id " hwnd)
        if (cls = "Progman" || cls = "WorkerW" || cls = "Shell_TrayWnd" || cls = "Shell_SecondaryTrayWnd" || cls = "#32768")
            return false
        return true
    } catch {
        return false
    }
}

HandleMiddleClickDrag() {
    global gMButtonDragging, gGridSnapActive, gInternalMoveMap, gAgyHwnd, gEnabled, gWinState

    EnsurePerMonitorDpi()
    CoordMode("Mouse", "Screen")
    MouseGetPos(&startX, &startY, &rawHwnd)
    hwnd := rawHwnd ? DllCall("User32\GetAncestor", "Ptr", rawHwnd, "UInt", 2, "Ptr") : 0
    if (!hwnd)
        hwnd := rawHwnd

    if (!IsMButtonDraggableWindow(hwnd)) {
        Send("{MButton down}")
        KeyWait("MButton")
        Send("{MButton up}")
        return
    }

    dragStarted := false
    gMButtonDragging := false
    gGridSnapActive := false
    lastSlot := 0
    origW := 800
    origH := 600
    isResizable := false
    winStartL := 0
    winStartT := 0
    dragPadT := 0
    startMon := 0
    lastDragMon := 0
    lastWinMon := 0
    liveAdaptUntilTick := 0
    lastLiveAdaptTick := 0
    dragOriginX := startX
    dragOriginY := startY

    while (GetKeyState("MButton", "P")) {
        MouseGetPos(&curX, &curY)

        if (!dragStarted && !gGridSnapActive) {
            if (Abs(curX - startX) > 6 || Abs(curY - startY) > 6) {
                dragStarted := true
                gMButtonDragging := true
                try {
                    if (DllCall("User32\GetForegroundWindow", "Ptr") != hwnd) {
                        WinActivate("ahk_id " hwnd)
                    }
                } catch {
                }
                try isResizable := ((WinGetStyle("ahk_id " hwnd) & 0x00040000) != 0)
                startMon := DllCall("User32\MonitorFromWindow", "Ptr", hwnd, "UInt", 2, "Ptr")
                vrOrig := GetVisualRect(hwnd)
                origW := vrOrig ? vrOrig.w : 800
                origH := vrOrig ? vrOrig.h : 600

                if (IsWindowZoomed(hwnd)) {
                    monCur := GetMonitorInfoForWindow(hwnd)
                    fracX := (monCur && monCur.workW > 0) ? ((curX - monCur.workL) / monCur.workW) : 0.5
                    if (fracX < 0.1)
                        fracX := 0.1
                    else if (fracX > 0.9)
                        fracX := 0.9
                    gInternalMoveMap[hwnd] := A_TickCount
                    try DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
                    Sleep 25
                    if (ReadRawRect(hwnd, &rl, &rt, &rr, &rb)) {
                        rw := rr - rl
                        rh := rb - rt
                        newL := curX - Round(rw * fracX)
                        newT := curY - Min(24, Round(rh / 4))
                        gInternalMoveMap[hwnd] := A_TickCount
                        try DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", newL, "Int", newT, "Int", 0, "Int", 0, "UInt", 0x0015)
                        vrAfter := GetVisualRect(hwnd)
                        if (vrAfter)
                            origW := vrAfter.w
                    }
                }

                if (ReadRawRect(hwnd, &wl, &wt, &wr, &wb)) {
                    winStartL := wl
                    winStartT := wt
                    vrNow := GetVisualRect(hwnd)
                    dragPadT := vrNow ? (vrNow.t - wt) : 0
                    if (vrNow) {
                        origW := vrNow.w
                        origH := vrNow.h
                    }
                }
                dragOriginX := curX
                dragOriginY := curY
                ptInit := (curX & 0xFFFFFFFF) | (curY << 32)
                lastDragMon := DllCall("User32\MonitorFromPoint", "Int64", ptInit, "UInt", 2, "Ptr")
                lastWinMon := startMon
            }
        }

        if (dragStarted) {
            newL := winStartL + (curX - dragOriginX)
            newT := winStartT + (curY - dragOriginY)

            pt := (curX & 0xFFFFFFFF) | (curY << 32)
            hMon := DllCall("User32\MonitorFromPoint", "Int64", pt, "UInt", 2, "Ptr")
            curMon := hMon ? GetMonitorInfoByHandle(hMon) : 0
            if (curMon) {
                minRawT := curMon.workT - dragPadT - 1
                if (newT < minRawT)
                    newT := minRawT
            }

            gInternalMoveMap[hwnd] := A_TickCount
            try DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", 0, "Int", newL, "Int", newT, "Int", 0, "Int", 0, "UInt", 0x0015)

            winMon := DllCall("User32\MonitorFromWindow", "Ptr", hwnd, "UInt", 2, "Ptr")
            if ((hMon && hMon != lastDragMon) || (winMon && winMon != lastWinMon)) {
                if (hMon)
                    lastDragMon := hMon
                if (winMon)
                    lastWinMon := winMon
                liveAdaptUntilTick := A_TickCount + 450
            }

            if (isResizable && !gGridSnapActive && curMon && liveAdaptUntilTick > A_TickCount && (A_TickCount - lastLiveAdaptTick) >= 40) {
                lastLiveAdaptTick := A_TickCount
                vrCur := GetVisualRect(hwnd)
                if (vrCur) {
                    maxW := Min(origW, curMon.workW)
                    maxH := curMon.workH
                    needsResize := (vrCur.w > maxW + 2 || vrCur.h > maxH + 2)
                    needsBottomClamp := (vrCur.b > curMon.workB && vrCur.h >= curMon.workH - 4)
                    if (needsResize || needsBottomClamp) {
                        adjW := Min(vrCur.w, maxW)
                        adjH := Min(vrCur.h, maxH)
                        adjL := vrCur.l
                        adjT := vrCur.t
                        if (adjT + adjH > curMon.workB)
                            adjT := Max(curMon.workT, curMon.workB - adjH)
                        if (adjT < curMon.workT)
                            adjT := curMon.workT
                        MoveWindowVisualRect(hwnd, adjL, adjT, adjW, adjH)
                        if (ReadRawRect(hwnd, &wl2, &wt2, &wr2, &wb2)) {
                            winStartL := wl2
                            winStartT := wt2
                            vrPost := GetVisualRect(hwnd)
                            dragPadT := vrPost ? (vrPost.t - wt2) : dragPadT
                            dragOriginX := curX
                            dragOriginY := curY
                        }
                    }
                }
            }

            if (gGridSnapActive) {
                slot := ComputeGridSnapSlot(curX, curY, origW)
                if (IsObject(slot)) {
                    lastSlot := slot
                    ShowGridSnapOverlay(slot.l, slot.t, slot.w, slot.h)
                }
            } else {
                HideGridSnapOverlay()
            }
        }

        Sleep 10
    }

    wasSnap := gGridSnapActive
    gMButtonDragging := false
    gGridSnapActive := false

    if (!dragStarted && !wasSnap) {
        Send("{MButton}")
        return
    }

    HideGridSnapOverlay()

    if (wasSnap && IsObject(lastSlot)) {
        ApplyGridSnapDrop(hwnd, lastSlot)
    } else if (dragStarted && startMon) {
        endMon := DllCall("User32\MonitorFromWindow", "Ptr", hwnd, "UInt", 2, "Ptr")
        if (endMon && endMon != startMon) {
            ClampWindowToMonitorWorkArea(hwnd, endMon)
            SetTimer(ClampWindowToMonitorWorkArea.Bind(hwnd, endMon), -150)
            SetTimer(ClampWindowToMonitorWorkArea.Bind(hwnd, endMon), -320)
        }
    }
}

ClampWindowToMonitorWorkArea(hwnd, hMon) {
    global gMButtonDragging
    EnsurePerMonitorDpi()
    if (gMButtonDragging || !hwnd || !hMon || !DllCall("User32\IsWindow", "Ptr", hwnd, "Int"))
        return
    if (IsWindowZoomed(hwnd) || IsWindowIconic(hwnd))
        return
    try {
        style := WinGetStyle("ahk_id " hwnd)
        if (!(style & 0x00040000)) ; not resizable
            return
    } catch {
        return
    }
    mi := GetMonitorInfoByHandle(hMon)
    vr := GetVisualRect(hwnd)
    if (!mi || !vr)
        return
    if (vr.b > mi.workB || vr.t < mi.workT) {
        newH := Min(vr.h, mi.workH)
        newT := ClampInt(vr.t, mi.workT, mi.workB - newH)
        newW := Min(vr.w, mi.workW)
        newL := ClampInt(vr.l, mi.workL, mi.workR - newW)
        MoveWindowVisualRect(hwnd, newL, newT, newW, newH)
    }
}

ApplyGridSnapDrop(hwnd, slot) {
    global gAgyHwnd, gEnabled, gWinState

    MoveWindowVisualRect(hwnd, slot.l, slot.t, slot.w, slot.h)
    Sleep 30
    vrCheck := GetVisualRect(hwnd)
    if (vrCheck && (Abs(vrCheck.w - slot.w) > 2 || Abs(vrCheck.h - slot.h) > 2
        || Abs(vrCheck.l - slot.l) > 2 || Abs(vrCheck.t - slot.t) > 2
        || vrCheck.b > (slot.t + slot.h + 1))) {
        MoveWindowVisualRect(hwnd, slot.l, slot.t, slot.w, slot.h)
    }

    ; Conferma differita post-WM_DPICHANGED (cross-DPI 100% <-> 125% su Electron/Chrome/Office)
    targetSlot := { l: slot.l, t: slot.t, w: slot.w, h: slot.h }
    SetTimer(ReapplyGridSnapDropIfNeeded.Bind(hwnd, targetSlot), -120)
    SetTimer(ReapplyGridSnapDropIfNeeded.Bind(hwnd, targetSlot), -320)

    isAgy := (hwnd && hwnd == gAgyHwnd)
    if (!isAgy) {
        if (slot.isPrimaryMon && slot.kind == "work" && gEnabled) {
            gWinState[hwnd] := "dock_fit"
            WriteStateJson()
        } else if (gWinState.Has(hwnd) && (!slot.isPrimaryMon || slot.kind != "work")) {
            gWinState.Delete(hwnd)
            WriteStateJson()
        }
    }
}

ReapplyGridSnapDropIfNeeded(hwnd, slot) {
    global gMButtonDragging
    EnsurePerMonitorDpi()
    if (gMButtonDragging || !hwnd || !DllCall("User32\IsWindow", "Ptr", hwnd, "Int"))
        return
    vrCheck := GetVisualRect(hwnd)
    if (vrCheck && (Abs(vrCheck.w - slot.w) > 2 || Abs(vrCheck.h - slot.h) > 2
        || Abs(vrCheck.l - slot.l) > 2 || Abs(vrCheck.t - slot.t) > 2
        || vrCheck.b > (slot.t + slot.h + 1))) {
        MoveWindowVisualRect(hwnd, slot.l, slot.t, slot.w, slot.h)
    }
}

ComputeGridSnapSlot(curX, curY, origW) {
    pt := (curX & 0xFFFFFFFF) | (curY << 32)
    hMon := DllCall("User32\MonitorFromPoint", "Int64", pt, "UInt", 2, "Ptr")
    monInfo := GetMonitorInfoByHandle(hMon)
    if (!monInfo)
        return 0

    ; La griglia a 2 slot (Area Operativa + Antigravity) vive SEMPRE sul Monitor Principale di Windows (m0)
    primaryMon := GetPrimaryMonitorHandle()
    if (primaryMon && hMon == primaryMon) {
        zones := ComputeZoneRects(monInfo)
        if (curX >= zones.agy.l && curX <= zones.agy.r) {
            return { l: zones.agy.l, t: zones.agy.t, w: zones.agy.w, h: zones.agy.h, kind: "agy", isPrimaryMon: true, isAgyMon: true }
        }
        return { l: zones.work.l, t: zones.work.t, w: zones.work.w, h: zones.work.h, kind: "work", isPrimaryMon: true, isAgyMon: true }
    }

    ; Monitor secondario (es. m1 @ 125% DPI): nessuno slot predefinito -> unico slot temporaneo ad hoc
    ; Altezza pieno schermo utile (workH), larghezza ESATTAMENTE la larghezza fisica originale (origW, mai scalata),
    ; ancorato al bordo confinante con il monitor principale (m0).
    slotH := monInfo.workH
    slotT := monInfo.workT
    slotW := Min(Max(200, origW), monInfo.workW)

    primaryMonInfo := primaryMon ? GetMonitorInfoByHandle(primaryMon) : 0
    if (primaryMonInfo && monInfo.monL >= primaryMonInfo.monR) {
        ; Monitor secondario a destra di m0 -> attaccato al bordo sinistro
        slotL := monInfo.workL
    } else if (primaryMonInfo && monInfo.monR <= primaryMonInfo.monL) {
        ; Monitor secondario a sinistra di m0 -> attaccato al bordo destro
        slotL := monInfo.workR - slotW
    } else {
        slotL := monInfo.workL
    }

    return { l: slotL, t: slotT, w: slotW, h: slotH, kind: "secondary", isPrimaryMon: false, isAgyMon: false }
}

ShowGridSnapOverlay(l, t, w, h) {
    global gGridOverlay, gGridOverlayVisible, gGridOverlayRect
    if (w <= 0 || h <= 0)
        return
    try {
        if (!gGridOverlay) {
            gGridOverlay := Gui("-Caption -DPIScale +AlwaysOnTop +ToolWindow +E0x20 +E0x08000000", "AntigravityDockGridOverlay")
            gGridOverlay.BackColor := "FFFFFF"
            gGridOverlay.Show("NA x" l " y" t " w" w " h" h)
            DllCall("User32\SetWindowPos", "Ptr", gGridOverlay.Hwnd, "Ptr", -1, "Int", l, "Int", t, "Int", w, "Int", h, "UInt", 0x0010) ; SWP_NOACTIVATE
            try WinSetTransparent(95, gGridOverlay.Hwnd)
            gGridOverlayVisible := true
            gGridOverlayRect := { l: l, t: t, w: w, h: h }
            return
        }

        if (gGridOverlayVisible && IsObject(gGridOverlayRect)
            && gGridOverlayRect.l = l && gGridOverlayRect.t = t
            && gGridOverlayRect.w = w && gGridOverlayRect.h = h) {
            return
        }

        if (gGridOverlayVisible) {
            DllCall("User32\SetWindowPos", "Ptr", gGridOverlay.Hwnd, "Ptr", -1, "Int", l, "Int", t, "Int", w, "Int", h, "UInt", 0x0010) ; SWP_NOACTIVATE
        } else {
            gGridOverlay.Show("NA x" l " y" t " w" w " h" h)
            DllCall("User32\SetWindowPos", "Ptr", gGridOverlay.Hwnd, "Ptr", -1, "Int", l, "Int", t, "Int", w, "Int", h, "UInt", 0x0010) ; SWP_NOACTIVATE
            try WinSetTransparent(95, gGridOverlay.Hwnd)
            gGridOverlayVisible := true
        }
        gGridOverlayRect := { l: l, t: t, w: w, h: h }
    } catch {
    }
}

HideGridSnapOverlay() {
    global gGridOverlay, gGridOverlayVisible, gGridOverlayRect
    if (gGridOverlay && gGridOverlayVisible) {
        try gGridOverlay.Hide()
    }
    gGridOverlayVisible := false
    gGridOverlayRect := 0
}

; ==============================================================================
; Non-Intrusive Click-Through Toast OSD
; ==============================================================================

ShowToast(text, durationMs := 1100) {
    global gShowToast, gToastGui, gToastLabel
    if (!gShowToast || text = "")
        return

    try {
        if (!gToastGui) {
            gToastGui := Gui("-Caption +AlwaysOnTop +ToolWindow +E0x20 +E0x08000000", "AntigravityDockToast")
            gToastGui.BackColor := "111827"
            gToastGui.SetFont("s9.5 w600 cF8FAFC", "Segoe UI")
            gToastGui.MarginX := 14
            gToastGui.MarginY := 8
            gToastLabel := gToastGui.AddText("Left", text)
        } else {
            gToastLabel.Text := text
        }

        gToastGui.Show("AutoSize Hide")
        gToastGui.GetPos(, , &gw, &gh)

        agy := EnsureAgyWindow()
        if (agy) {
            mi := GetMonitorInfoForWindow(agy)
        } else {
            mi := GetMonitorInfoByHandle(DllCall("User32\MonitorFromPoint", "Int64", 0, "UInt", 1, "Ptr"))
        }

        if (mi) {
            x := mi.workR - gw - 16
            y := mi.workB - gh - 16
        } else {
            MonitorGetWorkArea(, &wl, &wt, &wr, &wb)
            x := wr - gw - 16
            y := wb - gh - 16
        }

        gToastGui.Show("NA x" x " y" y)
        try WinSetTransparent(230, gToastGui.Hwnd)
        SetTimer(HideToast, -durationMs)
    } catch {
    }
}

HideToast(*) {
    global gToastGui
    if (gToastGui) {
        try gToastGui.Hide()
    }
}

; ==============================================================================
; IPC Handler (WM_COPYDATA + Cross-Desktop File Inbox "dock_cmd.json")
; ==============================================================================

PollCommandFile() {
    global CMD_FILE
    if (!FileExist(CMD_FILE))
        return

    raw := ""
    try {
        raw := FileRead(CMD_FILE, "UTF-8")
        FileDelete(CMD_FILE)
    } catch {
        return
    }
    if (Trim(raw) = "")
        return

    cmdId := ""
    cmd := ""
    if (RegExMatch(raw, '"id"\s*:\s*"((?:\\.|[^"\\])*)"', &mId))
        cmdId := JsonUnescape(mId[1])
    if (RegExMatch(raw, '"cmd"\s*:\s*"((?:\\.|[^"\\])*)"', &mCmd))
        cmd := JsonUnescape(mCmd[1])

    if (cmd != "")
        DispatchDockCommand(cmd, cmdId)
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
    return DispatchDockCommand(payload, "")
}

DispatchDockCommand(payload, cmdId := "") {
    global gAutoExpand3016, gLastCmdId, gLastCmdResult

    clean := Trim(RegExReplace(payload, "\x00.*$"))
    if (clean = "")
        return 0

    upper := StrUpper(clean)
    if (cmdId != "")
        gLastCmdId := cmdId

    if (upper == "PING") {
        gLastCmdResult := "ok"
        if (cmdId != "")
            SetTimer(WriteStateJson, -1)
        return 1
    }
    if (upper == "STATUS") {
        gLastCmdResult := "ok"
        SetTimer(WriteStateJson, -1)
        return 1
    }
    if (upper == "RELOAD") {
        gLastCmdResult := "ok"
        if (cmdId != "")
            WriteStateJson()
        SetTimer(() => Reload(), -50)
        return 1
    }
    if (upper == "RELOAD_DAEMON") {
        ok := SendIpcToBackofficeDaemon("RELOAD")
        gLastCmdResult := ok ? "ok" : "daemon_reload_failed"
        if (cmdId != "")
            SetTimer(WriteStateJson, -1)
        return ok ? 1 : 0
    }
    if (upper == "ON") {
        gLastCmdResult := "ok"
        SetTimer(() => SetDockEnabled(true, true), -1)
        return 1
    }
    if (upper == "OFF") {
        gLastCmdResult := "ok"
        SetTimer(() => SetDockEnabled(false, true), -1)
        return 1
    }
    if (upper == "TOGGLE") {
        gLastCmdResult := "ok"
        SetTimer(ToggleDockEnabled, -1)
        return 1
    }
    if (SubStr(upper, 1, 6) == "WIDTH|") {
        try {
            pct := Integer(Trim(SubStr(clean, 7)))
            gLastCmdResult := "ok"
            SetTimer(() => SetWidthPreset(pct, true), -1)
            return 1
        } catch {
            gLastCmdResult := "unknown"
            if (cmdId != "")
                SetTimer(WriteStateJson, -1)
            return 0
        }
    }
    if (upper == "EXPAND") {
        gLastCmdResult := "ok"
        SetTimer(() => CommandExpandAntigravity(true, true), -1)
        return 1
    }
    if (upper == "EXPAND_3016") {
        if (!gAutoExpand3016) {
            gLastCmdResult := "skipped_disabled"
            if (cmdId != "")
                SetTimer(WriteStateJson, -1)
            return 2
        }
        gLastCmdResult := "ok"
        SetTimer(() => CommandExpandAntigravity(false, false), -1)
        return 1
    }
    if (upper == "EXPAND_3016_IF_FOCUSED") {
        if (!gAutoExpand3016) {
            gLastCmdResult := "skipped_disabled"
            if (cmdId != "")
                SetTimer(WriteStateJson, -1)
            return 2
        }
        agy := EnsureAgyWindow()
        fg := DllCall("User32\GetForegroundWindow", "Ptr")
        if (!agy || fg != agy) {
            gLastCmdResult := "skipped_not_focused"
            if (cmdId != "")
                SetTimer(WriteStateJson, -1)
            return 3
        }
        gLastCmdResult := "ok"
        SetTimer(() => CommandExpandAntigravity(false, false), -1)
        return 1
    }
    if (upper == "DOCK") {
        gLastCmdResult := "ok"
        SetTimer(() => CommandDockAntigravity(true), -1)
        return 1
    }
    if (upper == "APPLY") {
        gLastCmdResult := "ok"
        SetTimer(CommandApplyNow, -1)
        return 1
    }
    if (upper == "RESTORE") {
        gLastCmdResult := "ok"
        SetTimer(CommandRestoreAll, -1)
        return 1
    }
    if (SubStr(upper, 1, 5) == "SIDE|") {
        s := StrLower(Trim(SubStr(clean, 6)))
        if (s == "right" || s == "left") {
            gLastCmdResult := "ok"
            SetTimer(() => SetSideFromIpc(s), -1)
            return 1
        }
        gLastCmdResult := "unknown"
        if (cmdId != "")
            SetTimer(WriteStateJson, -1)
        return 0
    }
    if (SubStr(upper, 1, 4) == "PIN|") {
        v := Trim(SubStr(clean, 5))
        pinVal := (v == "1" || StrLower(v) == "on" || StrLower(v) == "true")
        gLastCmdResult := "ok"
        SetTimer(() => SetPinFromIpc(pinVal), -1)
        return 1
    }
    if (SubStr(upper, 1, 11) == "BOTTOM_GAP|") {
        try {
            px := ClampInt(Integer(Trim(SubStr(clean, 12))), 0, 300)
            gLastCmdResult := "ok"
            SetTimer(() => SetBottomGapFromIpc(px), -1)
            return 1
        } catch {
            gLastCmdResult := "unknown"
            if (cmdId != "")
                SetTimer(WriteStateJson, -1)
            return 0
        }
    }

    gLastCmdResult := "unknown"
    if (cmdId != "")
        SetTimer(WriteStateJson, -1)
    LogMsg("WARN", "IPC unknown payload ignored: '" clean "'")
    return 0
}

SetSideFromIpc(sideVal) {
    global gSide
    gSide := sideVal
    SaveSettings()
    if (EffectiveState() == "active")
        ApplyFullDockLayout(true)
    RefreshRuntimeState()
}

SetPinFromIpc(pinVal) {
    global gPinOnTop
    gPinOnTop := pinVal
    SaveSettings()
    ApplyPinToAgy(gPinOnTop && EffectiveState() == "active")
    RefreshRuntimeState()
}

SetBottomGapFromIpc(pxVal) {
    global gBottomGapPx
    gBottomGapPx := ClampInt(pxVal, 0, 300)
    SaveSettings()
    if (EffectiveState() == "active")
        ApplyFullDockLayout(true)
    RefreshRuntimeState()
}

; ==============================================================================
; Utilities, Logging & Shutdown
; ==============================================================================

TrayOpenLog(*) {
    global LOG_FILE
    if (!FileExist(LOG_FILE))
        LogMsg("INFO", "Log opened from tray.")
    try Run('notepad.exe "' LOG_FILE '"')
}

OnDockExit(ExitReason, ExitCode) {
    global gEnabled
    LogMsg("INFO", "Dock manager exiting (Reason=" ExitReason ", Code=" ExitCode ").")
    HideGridSnapOverlay()
    SetTimer(PollCommandFile, 0)
    UnhookAllWinEvents()
    ApplyPinToAgy(false)
    ApplyBorderlessToAgy(false)
    if (gEnabled && (ExitReason == "Exit" || ExitReason == "Close" || ExitReason == "Menu")) {
        RestoreAllSnapshots(true)
    }
    CleanupDropZone()
    RemoveTrayIconAndFree()
    return 0
}

ClampInt(val, minV, maxV) {
    if (val < minV)
        return minV
    if (val > maxV)
        return maxV
    return val
}

JsonEscape(str) {
    s := StrReplace(str, "\", "\\")
    s := StrReplace(s, '"', '\"')
    s := StrReplace(s, "`r", "\r")
    s := StrReplace(s, "`n", "\n")
    s := StrReplace(s, "`t", "\t")
    return s
}

JsonUnescape(str) {
    s := StrReplace(str, "\/", "/")
    s := StrReplace(s, '\"', '"')
    s := StrReplace(s, "\r", "`r")
    s := StrReplace(s, "\n", "`n")
    s := StrReplace(s, "\t", "`t")
    s := StrReplace(s, "\\", "\")
    return s
}

LogMsg(level, msg) {
    global LOG_FILE, LOG_MAX_BYTES, LOG_RETAIN_LINES
    ts := FormatTime(A_Now, "yyyy-MM-dd HH:mm:ss")
    ms := Mod(A_TickCount, 1000)
    line := Format("{1}.{2:03d} [{3}] {4}`r`n", ts, ms, level, msg)

    try {
        if (FileExist(LOG_FILE) && FileGetSize(LOG_FILE) > LOG_MAX_BYTES) {
            content := FileRead(LOG_FILE, "UTF-8")
            lines := StrSplit(StrReplace(content, "`r`n", "`n"), "`n")
            startIdx := Max(1, lines.Length - LOG_RETAIN_LINES + 1)
            kept := ""
            loop (lines.Length - startIdx + 1) {
                ln := lines[startIdx + A_Index - 1]
                if (ln != "")
                    kept .= ln "`r`n"
            }
            FileDelete(LOG_FILE)
            if (kept != "")
                FileAppend(kept, LOG_FILE, "UTF-8")
        }
        FileAppend(line, LOG_FILE, "UTF-8")
    } catch {
    }
}

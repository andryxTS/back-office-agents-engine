#Requires AutoHotkey v2.0

; ==============================================================================
; drop_zone.ahk
; Magnetic Drag & Drop overlay for Antigravity 2.0 (2 separate -DPIScale GUIs:
; Left = Allega percorso in Chat, Right = Apri in Anteprima).
; Intercepts Windows shell drags via SysDragImage WinEventHook at 0% idle CPU,
; avoiding binary upload and the 20 MB limit.
; Designed to be #Include-d by antigravity_dock.ahk.
; ==============================================================================

global gDropZoneEnabled := true
global gDropZoneVisible := false
global gDropZoneTrackActive := false
global gDropZoneHoverSide := "" ; "" | "chat" | "preview"
global gDzLButtonUpTick := 0
global gDzLastUnoccludedTick := 0

global gDzChatGui := 0
global gDzChatTitle := 0
global gDzChatSub := 0
global gDzPreviewGui := 0
global gDzPreviewTitle := 0
global gDzPreviewSub := 0

global gDzLastChatRect := { x: 0, y: 0, w: 0, h: 0 }
global gDzLastPrevRect := { x: 0, y: 0, w: 0, h: 0 }

global DZ_COLOR_IDLE_CHAT := "1E293B"
global DZ_COLOR_IDLE_PREV := "162033"
global DZ_COLOR_ACTIVE := "2563EB"

global DZ_PREVIEW_EXTS := Map(
    ".docx", true, ".xlsx", true, ".csv", true, ".pdf", true,
    ".xml", true, ".p7m", true, ".eml", true, ".ics", true,
    ".vcf", true, ".sqlite", true, ".db", true
)

DropZoneOnWinEvent(event, hwnd) {
    global gDropZoneEnabled, gDropZoneTrackActive, gDzLButtonUpTick, gDzLastUnoccludedTick

    if (!gDropZoneEnabled || !hwnd)
        return

    ; Only start tracking on SysDragImage SHOW; ignore DESTROY because Windows
    ; temporarily destroys SysDragImage when entering a WS_EX_ACCEPTFILES window.
    if (event = 0x8002) { ; EVENT_OBJECT_SHOW
        if (gDropZoneTrackActive)
            return
        cls := ""
        try cls := WinGetClass("ahk_id " hwnd)
        if (cls == "SysDragImage") {
            gDropZoneTrackActive := true
            gDzLButtonUpTick := 0
            gDzLastUnoccludedTick := 0
            SetTimer(DropZoneTrackTick, 35)
        }
    }
}

StopDropZoneTracking() {
    global gDropZoneTrackActive, gDzLButtonUpTick, gDzLastUnoccludedTick
    gDropZoneTrackActive := false
    gDzLButtonUpTick := 0
    gDzLastUnoccludedTick := 0
    SetTimer(DropZoneTrackTick, 0)
    HideDropZone()
}

EnsureDropZoneGuis() {
    global gDzChatGui, gDzChatTitle, gDzChatSub
    global gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub
    global DZ_COLOR_IDLE_CHAT, DZ_COLOR_IDLE_PREV

    if (!gDzChatGui) {
        gDzChatGui := Gui("+AlwaysOnTop +ToolWindow -Caption +Border +E0x10 -DPIScale", "AntigravityDropZoneChat")
        gDzChatGui.BackColor := DZ_COLOR_IDLE_CHAT
        gDzChatGui.MarginX := 0
        gDzChatGui.MarginY := 0
        gDzChatGui.SetFont("s18 Bold cFFFFFF", "Segoe UI")
        gDzChatTitle := gDzChatGui.AddText("x10 y32 w260 h38 Center Background" DZ_COLOR_IDLE_CHAT, "Allega in Chat")
        gDzChatGui.SetFont("s11 Norm cE2E8F0", "Segoe UI")
        gDzChatSub := gDzChatGui.AddText("x10 y76 w260 h52 Center Background" DZ_COLOR_IDLE_CHAT, "Rilascia qui per file, cartelle e >20 MB`nZero upload · Alt per allegato nativo")
        gDzChatGui.OnEvent("DropFiles", OnDropChatFiles)
    }

    if (!gDzPreviewGui) {
        gDzPreviewGui := Gui("+AlwaysOnTop +ToolWindow -Caption +Border +E0x10 -DPIScale", "AntigravityDropZonePreview")
        gDzPreviewGui.BackColor := DZ_COLOR_IDLE_PREV
        gDzPreviewGui.MarginX := 0
        gDzPreviewGui.MarginY := 0
        gDzPreviewGui.SetFont("s18 Bold cFFFFFF", "Segoe UI")
        gDzPreviewTitle := gDzPreviewGui.AddText("x8 y32 w120 h38 Center Background" DZ_COLOR_IDLE_PREV, "Anteprima")
        gDzPreviewGui.SetFont("s10.5 Norm cE2E8F0", "Segoe UI")
        gDzPreviewSub := gDzPreviewGui.AddText("x8 y76 w120 h52 Center Background" DZ_COLOR_IDLE_PREV, "Word, Excel, PDF`nXML, EML, DB")
        gDzPreviewGui.OnEvent("DropFiles", OnDropPreviewFiles)
    }
}

PaintSingleDropGui(guiObj, titleCtrl, subCtrl, hexColor) {
    if (!guiObj)
        return
    try {
        guiObj.BackColor := hexColor
        titleCtrl.Opt("Background" hexColor)
        subCtrl.Opt("Background" hexColor)
        DllCall("User32\RedrawWindow", "Ptr", guiObj.Hwnd, "Ptr", 0, "Ptr", 0, "UInt", 0x0185) ; RDW_INVALIDATE|RDW_ERASE|RDW_ALLCHILDREN|RDW_UPDATENOW
    } catch {
    }
}

UpdateDropZoneHover(side) {
    global gDropZoneHoverSide
    global gDzChatGui, gDzChatTitle, gDzChatSub
    global gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub
    global DZ_COLOR_IDLE_CHAT, DZ_COLOR_IDLE_PREV, DZ_COLOR_ACTIVE

    if (side == gDropZoneHoverSide)
        return
    gDropZoneHoverSide := side

    chatCol := (side == "chat") ? DZ_COLOR_ACTIVE : DZ_COLOR_IDLE_CHAT
    prevCol := (side == "preview") ? DZ_COLOR_ACTIVE : DZ_COLOR_IDLE_PREV

    PaintSingleDropGui(gDzChatGui, gDzChatTitle, gDzChatSub, chatCol)
    PaintSingleDropGui(gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub, prevCol)
}

ShowDropZoneAt(agyRect, mx, my) {
    global gDropZoneVisible
    global gDzChatGui, gDzChatTitle, gDzChatSub
    global gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub
    global gDzLastChatRect, gDzLastPrevRect

    EnsureDropZoneGuis()

    margin := 14
    gap := 8
    totalW := Max(280, agyRect.w - (margin * 2))
    h := Min(190, Max(138, Round(agyRect.h * 0.25)))
    x := agyRect.l + margin
    y := agyRect.t + agyRect.h - h - margin

    leftW := Round((totalW - gap) * 0.68)
    rightW := totalW - gap - leftW
    rightX := x + leftW + gap

    chatMoved := (x != gDzLastChatRect.x || y != gDzLastChatRect.y || leftW != gDzLastChatRect.w || h != gDzLastChatRect.h)
    prevMoved := (rightX != gDzLastPrevRect.x || y != gDzLastPrevRect.y || rightW != gDzLastPrevRect.w || h != gDzLastPrevRect.h)

    if (chatMoved) {
        gDzLastChatRect := { x: x, y: y, w: leftW, h: h }
        titleY := Round(h * 0.20)
        gDzChatTitle.Move(10, titleY, Max(60, leftW - 20), 38)
        gDzChatSub.Move(10, titleY + 42, Max(60, leftW - 20), 52)
    }
    if (prevMoved) {
        gDzLastPrevRect := { x: rightX, y: y, w: rightW, h: h }
        titleY := Round(h * 0.20)
        gDzPreviewTitle.Move(8, titleY, Max(40, rightW - 16), 38)
        gDzPreviewSub.Move(8, titleY + 42, Max(40, rightW - 16), 52)
    }

    if (!gDropZoneVisible) {
        gDzChatGui.Show(Format("x{1} y{2} w{3} h{4} NoActivate", x, y, leftW, h))
        gDzPreviewGui.Show(Format("x{1} y{2} w{3} h{4} NoActivate", rightX, y, rightW, h))
        try WinSetTransparent(244, "ahk_id " gDzChatGui.Hwnd)
        try WinSetTransparent(244, "ahk_id " gDzPreviewGui.Hwnd)
        gDropZoneVisible := true
    } else {
        if (chatMoved)
            gDzChatGui.Move(x, y, leftW, h)
        if (prevMoved)
            gDzPreviewGui.Move(rightX, y, rightW, h)
    }

    ; Pixel-exact hover hit-testing against real GUI screen rects (keep state in 8px gap)
    inY := (my >= y - 6 && my <= y + h + 6)
    if (inY && mx >= rightX && mx <= rightX + rightW + 6) {
        UpdateDropZoneHover("preview")
    } else if (inY && mx >= x - 6 && mx <= x + leftW) {
        UpdateDropZoneHover("chat")
    } else if (!inY || mx < x - 6 || mx > rightX + rightW + 6) {
        UpdateDropZoneHover("")
    }
}

HideDropZone() {
    global gDzChatGui, gDzPreviewGui, gDropZoneVisible, gDropZoneHoverSide, gDzLastUnoccludedTick
    if (gDropZoneVisible) {
        if (gDzChatGui) {
            try gDzChatGui.Hide()
        }
        if (gDzPreviewGui) {
            try gDzPreviewGui.Hide()
        }
    }
    gDropZoneVisible := false
    gDropZoneHoverSide := ""
    gDzLastUnoccludedTick := 0
}

IsAgyMinimizedOrHidden(hwnd) {
    if (!hwnd || !DllCall("User32\IsWindow", "Ptr", hwnd, "Int"))
        return true
    if (!DllCall("User32\IsWindowVisible", "Ptr", hwnd, "Int"))
        return true
    if (IsWindowIconic(hwnd))
        return true
    if (IsWindowCloaked(hwnd))
        return true
    wp := Buffer(44, 0)
    NumPut("UInt", 44, wp, 0)
    if (DllCall("User32\GetWindowPlacement", "Ptr", hwnd, "Ptr", wp.Ptr, "Int")) {
        showCmd := NumGet(wp, 8, "UInt")
        if (showCmd = 0 || showCmd = 2 || showCmd = 6) ; SW_HIDE | SW_SHOWMINIMIZED | SW_MINIMIZE
            return true
    }
    return false
}

GetVirtualScreenRect() {
    vl := DllCall("User32\GetSystemMetrics", "Int", 76, "Int") ; SM_XVIRTUALSCREEN
    vt := DllCall("User32\GetSystemMetrics", "Int", 77, "Int") ; SM_YVIRTUALSCREEN
    vw := DllCall("User32\GetSystemMetrics", "Int", 78, "Int") ; SM_CXVIRTUALSCREEN
    vh := DllCall("User32\GetSystemMetrics", "Int", 79, "Int") ; SM_CYVIRTUALSCREEN
    if (vw <= 0 || vh <= 0)
        return 0
    return { l: vl, t: vt, r: vl + vw, b: vt + vh }
}

IsDropZoneIgnoreOccluderClass(cls, hwnd) {
    static ignored := Map(
        "SysDragImage", true,
        "tooltips_class32", true,
        "ForegroundStaging", true,
        "DummyDWMListenerWindow", true,
        "EdgeUiInputTopWndClass", true,
        "ApplicationManager_DesktopShellWindow", true,
        "NotifyIconOverflowWindow", true,
        "TopLevelWindowForOverflowXamlIsland", true,
        "TaskListThumbnailWnd", true,
        "MultitaskingViewFrame", true,
        "IME", true,
        "Default IME", true,
        "MSCTFIME UI", true,
    )
    if (ignored.Has(cls))
        return true
    ; WorkerW / Progman: ignore unless it hosts SHELLDLL_DefView (raised desktop during Win+D)
    if (cls == "WorkerW" || cls == "Progman") {
        return DllCall("User32\FindWindowExW", "Ptr", hwnd, "Ptr", 0, "Str", "SHELLDLL_DefView", "Ptr", 0, "Ptr") == 0
    }
    return false
}

CollectOccludersAbove(agyHwnd, agyRect) {
    global gDzChatGui, gDzPreviewGui
    static selfPid := DllCall("Kernel32\GetCurrentProcessId", "UInt")

    occluders := []
    chatHwnd := gDzChatGui ? gDzChatGui.Hwnd : 0
    prevHwnd := gDzPreviewGui ? gDzPreviewGui.Hwnd : 0
    agyPid := 0
    try agyPid := WinGetPID("ahk_id " agyHwnd)

    h := DllCall("User32\GetTopWindow", "Ptr", 0, "Ptr")
    guard := 0
    while (h && guard < 512) {
        guard += 1
        if (h = agyHwnd)
            break

        if (h = chatHwnd || h = prevHwnd) {
            h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr") ; GW_HWNDNEXT
            continue
        }

        if (!DllCall("User32\IsWindowVisible", "Ptr", h, "Int")
            || IsWindowIconic(h)
            || IsWindowCloaked(h)) {
            h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr")
            continue
        }

        pid := 0
        try pid := WinGetPID("ahk_id " h)
        if (pid = selfPid) {
            h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr")
            continue
        }

        if (agyPid && pid = agyPid) {
            owner := DllCall("User32\GetWindow", "Ptr", h, "UInt", 4, "Ptr") ; GW_OWNER
            if (owner = agyHwnd) {
                h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr")
                continue
            }
        }

        exStyle := (A_PtrSize = 8)
            ? DllCall("User32\GetWindowLongPtrW", "Ptr", h, "Int", -20, "Ptr")
            : DllCall("User32\GetWindowLongW", "Ptr", h, "Int", -20, "Int")
        if (exStyle & 0x20) { ; WS_EX_TRANSPARENT (click-through overlays / SysDragImage / HUDs)
            h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr")
            continue
        }
        if (exStyle & 0x80000) { ; WS_EX_LAYERED
            alpha := 255
            lFlags := 0
            if (DllCall("User32\GetLayeredWindowAttributes", "Ptr", h, "Ptr", 0, "UChar*", &alpha, "UInt*", &lFlags, "Int")) {
                if ((lFlags & 0x02) && alpha < 20) { ; LWA_ALPHA almost/fully transparent
                    h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr")
                    continue
                }
            }
        }

        cls := ""
        try cls := WinGetClass("ahk_id " h)
        if (IsDropZoneIgnoreOccluderClass(cls, h)) {
            h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr")
            continue
        }

        vr := GetVisualRect(h)
        if (vr && vr.w > 2 && vr.h > 2) {
            if (vr.r > agyRect.l && vr.l < agyRect.r && vr.b > agyRect.t && vr.t < agyRect.b) {
                occluders.Push({ l: vr.l, t: vr.t, r: vr.r, b: vr.b })
            }
        }

        h := DllCall("User32\GetWindow", "Ptr", h, "UInt", 2, "Ptr") ; GW_HWNDNEXT
    }
    return occluders
}

SubtractRectFromList(rects, cut, maxRects := 64) {
    out := []
    for r in rects {
        if (cut.r <= r.l || cut.l >= r.r || cut.b <= r.t || cut.t >= r.b) {
            out.Push(r)
            continue
        }
        cl := Max(r.l, cut.l)
        ct := Max(r.t, cut.t)
        cr := Min(r.r, cut.r)
        cb := Min(r.b, cut.b)

        ; Top strip
        if (ct - r.t >= 8 && r.r - r.l >= 8)
            out.Push({ l: r.l, t: r.t, r: r.r, b: ct })
        ; Bottom strip
        if (r.b - cb >= 8 && r.r - r.l >= 8)
            out.Push({ l: r.l, t: cb, r: r.r, b: r.b })
        ; Left strip
        if (cl - r.l >= 8 && cb - ct >= 8)
            out.Push({ l: r.l, t: ct, r: cl, b: cb })
        ; Right strip
        if (r.r - cr >= 8 && cb - ct >= 8)
            out.Push({ l: cr, t: ct, r: r.r, b: cb })

        if (out.Length >= maxRects)
            break
    }
    return out
}

EvaluateVisibleRects(rects, minEdge := 24, minArea := 1600) {
    meaningful := []
    totalArea := 0
    hasSubstantial := false
    for r in rects {
        w := r.r - r.l
        h := r.b - r.t
        if (w < 16 || h < 16)
            continue
        meaningful.Push(r)
        totalArea += (w * h)
        if (w >= minEdge && h >= minEdge)
            hasSubstantial := true
    }
    return {
        exposed: (hasSubstantial && totalArea >= minArea),
        rects: meaningful,
        area: totalArea
    }
}

ComputeVisibleAgyState(agyHwnd, agyRect) {
    baseL := agyRect.l
    baseT := agyRect.t
    baseR := agyRect.r
    baseB := agyRect.b

    vs := GetVirtualScreenRect()
    if (vs) {
        baseL := Max(baseL, vs.l)
        baseT := Max(baseT, vs.t)
        baseR := Min(baseR, vs.r)
        baseB := Min(baseB, vs.b)
    }
    if (baseR - baseL < 24 || baseB - baseT < 24)
        return { exposed: false, rects: [], area: 0 }

    visibleRects := [{ l: baseL, t: baseT, r: baseR, b: baseB }]
    occluders := CollectOccludersAbove(agyHwnd, { l: baseL, t: baseT, r: baseR, b: baseB })
    for occ in occluders {
        visibleRects := SubtractRectFromList(visibleRects, occ)
        if (visibleRects.Length = 0)
            return { exposed: false, rects: [], area: 0 }
    }
    return EvaluateVisibleRects(visibleRects)
}

IsPointInRects(mx, my, rects) {
    for r in rects {
        if (mx >= r.l && mx < r.r && my >= r.t && my < r.b)
            return true
    }
    return false
}

IsPointNearDropZoneOverlays(mx, my, pad := 22) {
    global gDzLastChatRect, gDzLastPrevRect
    if (gDzLastChatRect.w <= 0 || gDzLastChatRect.h <= 0 || gDzLastPrevRect.w <= 0 || gDzLastPrevRect.h <= 0)
        return false
    l := Min(gDzLastChatRect.x, gDzLastPrevRect.x) - pad
    t := Min(gDzLastChatRect.y, gDzLastPrevRect.y) - pad
    r := Max(gDzLastChatRect.x + gDzLastChatRect.w, gDzLastPrevRect.x + gDzLastPrevRect.w) + pad
    b := Max(gDzLastChatRect.y + gDzLastChatRect.h, gDzLastPrevRect.y + gDzLastPrevRect.h) + pad
    return (mx >= l && mx <= r && my >= t && my <= b)
}

DropZoneTrackTick() {
    global gDropZoneEnabled, gDropZoneVisible, gDzLButtonUpTick, gDzLastUnoccludedTick

    if (!gDropZoneEnabled || GetKeyState("Esc", "P")) {
        StopDropZoneTracking()
        return
    }

    lbtnDown := (DllCall("User32\GetAsyncKeyState", "Int", 0x01, "Short") & 0x8000) != 0
    if (!lbtnDown) {
        ; Grace period (140ms) so WM_DROPFILES arrives cleanly before hiding
        if (!gDzLButtonUpTick) {
            gDzLButtonUpTick := A_TickCount
            return
        }
        if ((A_TickCount - gDzLButtonUpTick) >= 140) {
            StopDropZoneTracking()
        }
        return
    }
    gDzLButtonUpTick := 0

    ; Escape hatch: hold Alt to allow native Antigravity drop
    if (GetKeyState("Alt", "P")) {
        HideDropZone()
        return
    }

    agyHwnd := EnsureAgyWindow()
    if (IsAgyMinimizedOrHidden(agyHwnd)) {
        HideDropZone()
        return
    }

    agyRect := GetVisualRect(agyHwnd)
    if (!agyRect || agyRect.w < 120 || agyRect.h < 120 || agyRect.r <= -10000 || agyRect.b <= -10000) {
        HideDropZone()
        return
    }

    vis := ComputeVisibleAgyState(agyHwnd, agyRect)
    if (!vis.exposed) {
        HideDropZone()
        return
    }

    CoordMode "Mouse", "Screen"
    MouseGetPos(&mx, &my)

    overVisibleAgy := IsPointInRects(mx, my, vis.rects)
    if (overVisibleAgy)
        gDzLastUnoccludedTick := A_TickCount

    if (!gDropZoneVisible) {
        if (overVisibleAgy) {
            ShowDropZoneAt(agyRect, mx, my)
        }
    } else {
        inOverlay := IsPointNearDropZoneOverlays(mx, my, 22)
        inAgyRect := (mx >= agyRect.l && mx <= agyRect.r && my >= agyRect.t && my <= agyRect.b)
        inAgyGrace := (inAgyRect && gDzLastUnoccludedTick > 0 && (A_TickCount - gDzLastUnoccludedTick) <= 550)

        if (overVisibleAgy || inOverlay || inAgyGrace) {
            ShowDropZoneAt(agyRect, mx, my)
        } else {
            HideDropZone()
        }
    }
}

OnDropChatFiles(guiObj, guiCtrl, fileArray, x, y) {
    StopDropZoneTracking()

    if (!IsObject(fileArray) || fileArray.Length = 0)
        return

    joined := ""
    for fp in fileArray {
        s := Trim(String(fp), " `"'")
        if (s != "")
            joined .= (joined = "" ? "" : "`n") s
    }
    if (joined != "") {
        SendIpcToBackofficeDaemon("INJECT_PATH|" joined)
    }
}

OnDropPreviewFiles(guiObj, guiCtrl, fileArray, x, y) {
    global DZ_PREVIEW_EXTS
    StopDropZoneTracking()

    if (!IsObject(fileArray) || fileArray.Length = 0)
        return

    if (fileArray.Length = 1) {
        fp := Trim(String(fileArray[1]), " `"'")
        SplitPath(fp, , , &ext)
        extDot := (ext != "") ? ("." StrLower(ext)) : ""
        if (DZ_PREVIEW_EXTS.Has(extDot) && !DirExist(fp)) {
            SendIpcToBackofficeDaemon("OPEN|" fp)
            return
        }
    }

    ; Fallback to chat path injection for folders, multi-file, or non-preview extensions
    joined := ""
    for fp in fileArray {
        s := Trim(String(fp), " `"'")
        if (s != "")
            joined .= (joined = "" ? "" : "`n") s
    }
    if (joined != "") {
        SendIpcToBackofficeDaemon("INJECT_PATH|" joined)
    }
}

SendIpcToBackofficeDaemon(payload) {
    try {
        ipcHwnd := DllCall("User32\FindWindowW", "Ptr", 0, "Str", "AntigravityBackOfficeAHKDaemon_IPC", "Ptr")
        if (!ipcHwnd) {
            daemonPath := A_ScriptDir "\backoffice_daemon.ahk"
            if (FileExist(daemonPath)) {
                try Run('"' A_AhkPath '" "' daemonPath '"', A_ScriptDir, "Hide")
                deadline := A_TickCount + 2000
                while (!ipcHwnd && A_TickCount < deadline) {
                    Sleep 50
                    ipcHwnd := DllCall("User32\FindWindowW", "Ptr", 0, "Str", "AntigravityBackOfficeAHKDaemon_IPC", "Ptr")
                }
            }
        }
        if (!ipcHwnd)
            return false

        DllCall("User32\AllowSetForegroundWindow", "Int", -1)
        cbData := (StrLen(payload) + 1) * 2
        buf := Buffer(cbData, 0)
        StrPut(payload, buf.Ptr, StrLen(payload) + 1, "UTF-16")
        cds := Buffer(A_PtrSize * 3, 0)
        NumPut("UPtr", 0, cds, 0)
        NumPut("UInt", cbData, cds, A_PtrSize)
        NumPut("Ptr", buf.Ptr, cds, A_PtrSize * 2)
        resVal := 0
        ok := DllCall("User32\SendMessageTimeoutW", "Ptr", ipcHwnd, "UInt", 0x004A, "UPtr", 0, "Ptr", cds.Ptr, "UInt", 0x0002, "UInt", 1500, "UPtr*", &resVal)
        return (ok != 0 && resVal != 0)
    } catch {
        return false
    }
}

GetRealDownloadsDir() {
    try {
        raw := RegRead("HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", "{374DE290-123F-4565-9164-39C4925E467B}")
        if (raw != "") {
            expanded := StrReplace(raw, "%USERPROFILE%", EnvGet("USERPROFILE"))
            if (DirExist(expanded))
                return expanded
        }
    } catch {
    }
    return EnvGet("USERPROFILE") "\Downloads"
}

GetRecentFilesForTray(maxItems := 8) {
    items := []
    seen := Map()

    dlDir := GetRealDownloadsDir()
    if (DirExist(dlDir)) {
        Loop Files, dlDir "\*", "F" {
            nm := A_LoopFileName
            if (SubStr(nm, 1, 1) = "." || nm = "desktop.ini" || nm = "Thumbs.db")
                continue
            ext := StrLower(A_LoopFileExt)
            if (ext = "tmp" || ext = "crdownload" || ext = "part")
                continue
            key := StrLower(A_LoopFileFullPath)
            if (!seen.Has(key)) {
                seen[key] := true
                items.Push({ path: A_LoopFileFullPath, name: nm, mtime: A_LoopFileTimeModified })
            }
        }
    }

    recentDir := EnvGet("APPDATA") "\Microsoft\Windows\Recent"
    if (DirExist(recentDir)) {
        Loop Files, recentDir "\*.lnk", "F" {
            try {
                FileGetShortcut(A_LoopFileFullPath, &targetPath)
                if (targetPath != "" && FileExist(targetPath) && !DirExist(targetPath)) {
                    key := StrLower(targetPath)
                    if (!seen.Has(key)) {
                        seen[key] := true
                        SplitPath(targetPath, &bn)
                        items.Push({ path: targetPath, name: bn, mtime: A_LoopFileTimeModified })
                    }
                }
            } catch {
            }
        }
    }

    ; Sort descending by mtime (YYYYMMDDHH24MISS string compare)
    n := items.Length
    loop n {
        i := A_Index
        j := i + 1
        while (j <= n) {
            if (items[j].mtime > items[i].mtime) {
                tmp := items[i]
                items[i] := items[j]
                items[j] := tmp
            }
            j += 1
        }
    }

    out := []
    limit := Min(maxItems, items.Length)
    loop limit {
        out.Push(items[A_Index])
    }
    return out
}

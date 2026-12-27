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
global gDzOleActiveSide := ""   ; "" | "chat" | "preview"
global gDzLButtonUpTick := 0
global gDzLastUnoccludedTick := 0

global gDzChatGui := 0
global gDzChatTitle := 0
global gDzChatSub := 0
global gDzChatDropTarget := 0
global gDzPreviewGui := 0
global gDzPreviewTitle := 0
global gDzPreviewSub := 0
global gDzPreviewDropTarget := 0

global gDzLastChatRect := { x: 0, y: 0, w: 0, h: 0 }
global gDzLastPrevRect := { x: 0, y: 0, w: 0, h: 0 }

global DZ_COLOR_IDLE_CHAT := "1E293B"
global DZ_COLOR_IDLE_PREV := "162033"
global DZ_COLOR_ACTIVE := "2563EB"
global DZ_ALPHA_IDLE := 218
global DZ_ALPHA_ACTIVE := 250

global DZ_CHAT_TITLE_IDLE := "Allega in Chat"
global DZ_CHAT_SUB_IDLE := "Trascina qui sopra per file, cartelle e >20 MB`nZero upload · Alt per allegato nativo"
global DZ_CHAT_TITLE_ACTIVE := "✓ Rilascia in Chat"
global DZ_CHAT_SUB_ACTIVE := "Pronto: incolla percorso senza upload`nRilascia ora per allegare in chat"
global DZ_PREV_TITLE_IDLE := "Anteprima"
global DZ_PREV_SUB_IDLE := "Word, Excel, PDF`nXML, EML, DB"
global DZ_PREV_TITLE_ACTIVE := "✓ Rilascia in Anteprima"
global DZ_PREV_SUB_ACTIVE := "Pronto: apre nella`nfinestra di anteprima"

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
    global gDzChatGui, gDzChatTitle, gDzChatSub, gDzChatDropTarget
    global gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub, gDzPreviewDropTarget
    global DZ_COLOR_IDLE_CHAT, DZ_COLOR_IDLE_PREV
    global DZ_CHAT_TITLE_IDLE, DZ_CHAT_SUB_IDLE, DZ_PREV_TITLE_IDLE, DZ_PREV_SUB_IDLE

    if (!gDzChatGui) {
        gDzChatGui := Gui("+AlwaysOnTop +ToolWindow -Caption +Border -DPIScale", "AntigravityDropZoneChat")
        gDzChatGui.BackColor := DZ_COLOR_IDLE_CHAT
        gDzChatGui.MarginX := 0
        gDzChatGui.MarginY := 0
        gDzChatGui.SetFont("s18 Bold cFFFFFF", "Segoe UI")
        gDzChatTitle := gDzChatGui.AddText("x10 y32 w260 h38 Center Background" DZ_COLOR_IDLE_CHAT, DZ_CHAT_TITLE_IDLE)
        gDzChatGui.SetFont("s11 Norm cE2E8F0", "Segoe UI")
        gDzChatSub := gDzChatGui.AddText("x10 y76 w260 h52 Center Background" DZ_COLOR_IDLE_CHAT, DZ_CHAT_SUB_IDLE)
        gDzChatDropTarget := OleDropTarget(gDzChatGui.Hwnd, OnDropChatPaths, () => OnDropZoneOleEnter("chat"), () => OnDropZoneOleLeave("chat"))
        hrChat := gDzChatDropTarget.Register()
        if (hrChat = 0) {
            LogMsg("INFO", "DropZone Chat OLE IDropTarget registered (hwnd=" gDzChatGui.Hwnd ").")
        } else {
            LogMsg("WARN", "DropZone Chat RegisterDragDrop failed (hr=" Format("0x{:08X}", hrChat & 0xFFFFFFFF) "); falling back to WM_DROPFILES.")
            gDzChatDropTarget.Dispose()
            gDzChatDropTarget := 0
            try WinSetExStyle("+0x10", "ahk_id " gDzChatGui.Hwnd)
            gDzChatGui.OnEvent("DropFiles", OnDropChatFiles)
        }
    }

    if (!gDzPreviewGui) {
        gDzPreviewGui := Gui("+AlwaysOnTop +ToolWindow -Caption +Border -DPIScale", "AntigravityDropZonePreview")
        gDzPreviewGui.BackColor := DZ_COLOR_IDLE_PREV
        gDzPreviewGui.MarginX := 0
        gDzPreviewGui.MarginY := 0
        gDzPreviewGui.SetFont("s18 Bold cFFFFFF", "Segoe UI")
        gDzPreviewTitle := gDzPreviewGui.AddText("x8 y32 w120 h38 Center Background" DZ_COLOR_IDLE_PREV, DZ_PREV_TITLE_IDLE)
        gDzPreviewGui.SetFont("s10.5 Norm cE2E8F0", "Segoe UI")
        gDzPreviewSub := gDzPreviewGui.AddText("x8 y76 w120 h52 Center Background" DZ_COLOR_IDLE_PREV, DZ_PREV_SUB_IDLE)
        gDzPreviewDropTarget := OleDropTarget(gDzPreviewGui.Hwnd, OnDropPreviewPaths, () => OnDropZoneOleEnter("preview"), () => OnDropZoneOleLeave("preview"))
        hrPrev := gDzPreviewDropTarget.Register()
        if (hrPrev = 0) {
            LogMsg("INFO", "DropZone Preview OLE IDropTarget registered (hwnd=" gDzPreviewGui.Hwnd ").")
        } else {
            LogMsg("WARN", "DropZone Preview RegisterDragDrop failed (hr=" Format("0x{:08X}", hrPrev & 0xFFFFFFFF) "); falling back to WM_DROPFILES.")
            gDzPreviewDropTarget.Dispose()
            gDzPreviewDropTarget := 0
            try WinSetExStyle("+0x10", "ahk_id " gDzPreviewGui.Hwnd)
            gDzPreviewGui.OnEvent("DropFiles", OnDropPreviewFiles)
        }
    }
}

OnDropZoneOleEnter(side) {
    global gDropZoneVisible, gDzOleActiveSide
    if (!gDropZoneVisible)
        return
    gDzOleActiveSide := side
    UpdateDropZoneHover(side)
}

OnDropZoneOleLeave(side) {
    global gDzOleActiveSide
    if (gDzOleActiveSide == side) {
        gDzOleActiveSide := ""
        UpdateDropZoneHover("")
    }
}

CleanupDropZone() {
    global gDzChatDropTarget, gDzPreviewDropTarget
    StopDropZoneTracking()
    if (gDzChatDropTarget) {
        gDzChatDropTarget.Dispose()
        gDzChatDropTarget := 0
    }
    if (gDzPreviewDropTarget) {
        gDzPreviewDropTarget.Dispose()
        gDzPreviewDropTarget := 0
    }
    ShutdownOleIfNeeded()
}

PaintSingleDropGui(guiObj, titleCtrl, subCtrl, hexColor, alpha, titleText, subText) {
    if (!guiObj)
        return
    try {
        if (titleCtrl.Value != titleText)
            titleCtrl.Value := titleText
        if (subCtrl.Value != subText)
            subCtrl.Value := subText
        guiObj.BackColor := hexColor
        titleCtrl.Opt("Background" hexColor)
        subCtrl.Opt("Background" hexColor)
        try WinSetTransparent(alpha, "ahk_id " guiObj.Hwnd)
        DllCall("User32\RedrawWindow", "Ptr", guiObj.Hwnd, "Ptr", 0, "Ptr", 0, "UInt", 0x0185) ; RDW_INVALIDATE|RDW_ERASE|RDW_ALLCHILDREN|RDW_UPDATENOW
    } catch {
    }
}

UpdateDropZoneHover(side, force := false) {
    global gDropZoneHoverSide
    global gDzChatGui, gDzChatTitle, gDzChatSub
    global gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub
    global DZ_COLOR_IDLE_CHAT, DZ_COLOR_IDLE_PREV, DZ_COLOR_ACTIVE
    global DZ_ALPHA_IDLE, DZ_ALPHA_ACTIVE
    global DZ_CHAT_TITLE_IDLE, DZ_CHAT_SUB_IDLE, DZ_CHAT_TITLE_ACTIVE, DZ_CHAT_SUB_ACTIVE
    global DZ_PREV_TITLE_IDLE, DZ_PREV_SUB_IDLE, DZ_PREV_TITLE_ACTIVE, DZ_PREV_SUB_ACTIVE

    if (!force && side == gDropZoneHoverSide)
        return
    gDropZoneHoverSide := side

    chatActive := (side == "chat")
    prevActive := (side == "preview")

    PaintSingleDropGui(
        gDzChatGui, gDzChatTitle, gDzChatSub,
        chatActive ? DZ_COLOR_ACTIVE : DZ_COLOR_IDLE_CHAT,
        chatActive ? DZ_ALPHA_ACTIVE : DZ_ALPHA_IDLE,
        chatActive ? DZ_CHAT_TITLE_ACTIVE : DZ_CHAT_TITLE_IDLE,
        chatActive ? DZ_CHAT_SUB_ACTIVE : DZ_CHAT_SUB_IDLE
    )
    PaintSingleDropGui(
        gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub,
        prevActive ? DZ_COLOR_ACTIVE : DZ_COLOR_IDLE_PREV,
        prevActive ? DZ_ALPHA_ACTIVE : DZ_ALPHA_IDLE,
        prevActive ? DZ_PREV_TITLE_ACTIVE : DZ_PREV_TITLE_IDLE,
        prevActive ? DZ_PREV_SUB_ACTIVE : DZ_PREV_SUB_IDLE
    )
}

SetOverlayExactTopmostRect(hwnd, x, y, w, h, showFlag := false) {
    if (!hwnd)
        return
    ; HWND_TOPMOST = -1, SWP_NOACTIVATE = 0x0010, SWP_SHOWWINDOW = 0x0040
    flags := showFlag ? 0x0050 : 0x0010
    DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", -1, "Int", x, "Int", y, "Int", w, "Int", h, "UInt", flags)
}

IsPointStrictlyInsideWindow(hwnd, mx, my) {
    if (!hwnd)
        return false
    rc := Buffer(16, 0)
    if (!DllCall("User32\GetWindowRect", "Ptr", hwnd, "Ptr", rc.Ptr, "Int"))
        return false
    l := NumGet(rc, 0, "Int")
    t := NumGet(rc, 4, "Int")
    r := NumGet(rc, 8, "Int")
    b := NumGet(rc, 12, "Int")
    return (mx >= l && mx < r && my >= t && my < b)
}

GetRootWindowAtPoint(mx, my) {
    if (A_PtrSize = 8) {
        pt64 := (mx & 0xFFFFFFFF) | ((my & 0xFFFFFFFF) << 32)
        hPt := DllCall("User32\WindowFromPoint", "Int64", pt64, "Ptr")
    } else {
        hPt := DllCall("User32\WindowFromPoint", "Int", mx, "Int", my, "Ptr")
    }
    if (!hPt)
        return 0
    hRoot := DllCall("User32\GetAncestor", "Ptr", hPt, "UInt", 2, "Ptr") ; GA_ROOT
    return hRoot ? hRoot : hPt
}

IsCursorOverOverlayHwnd(targetHwnd, mx, my) {
    if (!targetHwnd)
        return false
    if (!IsPointStrictlyInsideWindow(targetHwnd, mx, my))
        return false
    return (GetRootWindowAtPoint(mx, my) = targetHwnd)
}

ShowDropZoneAt(agyRect, mx, my) {
    global gDropZoneVisible, gDzOleActiveSide
    global gDzChatGui, gDzChatTitle, gDzChatSub, gDzChatDropTarget
    global gDzPreviewGui, gDzPreviewTitle, gDzPreviewSub, gDzPreviewDropTarget
    global gDzLastChatRect, gDzLastPrevRect
    global DZ_ALPHA_IDLE

    EnsureDropZoneGuis()

    margin := 10
    gap := 0
    totalW := Max(280, agyRect.w - (margin * 2))
    h := Min(190, Max(138, Round(agyRect.h * 0.25)))
    x := agyRect.l + margin
    y := agyRect.t + agyRect.h - h - margin

    leftW := Round(totalW * 0.68)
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
        gDzOleActiveSide := ""
        UpdateDropZoneHover("", true)
        gDzChatGui.Show("NA")
        gDzPreviewGui.Show("NA")
        SetOverlayExactTopmostRect(gDzChatGui.Hwnd, x, y, leftW, h, true)
        SetOverlayExactTopmostRect(gDzPreviewGui.Hwnd, rightX, y, rightW, h, true)
        try WinSetTransparent(DZ_ALPHA_IDLE, "ahk_id " gDzChatGui.Hwnd)
        try WinSetTransparent(DZ_ALPHA_IDLE, "ahk_id " gDzPreviewGui.Hwnd)
        gDropZoneVisible := true

        ; Stationary-cursor OLE handoff: trigger immediate hit-test re-evaluation
        if (IsCursorOverOverlayHwnd(gDzChatGui.Hwnd, mx, my) || IsCursorOverOverlayHwnd(gDzPreviewGui.Hwnd, mx, my)) {
            DllCall("User32\SetCursorPos", "Int", mx, "Int", my)
        }
    } else {
        if (chatMoved)
            SetOverlayExactTopmostRect(gDzChatGui.Hwnd, x, y, leftW, h, false)
        if (prevMoved)
            SetOverlayExactTopmostRect(gDzPreviewGui.Hwnd, rightX, y, rightW, h, false)
    }

    ; Honest hover reconciliation: OLE IDropTarget is the single source of truth
    if (gDzChatDropTarget && gDzPreviewDropTarget) {
        if (gDzOleActiveSide == "chat") {
            if (!IsCursorOverOverlayHwnd(gDzChatGui.Hwnd, mx, my)) {
                gDzOleActiveSide := ""
                UpdateDropZoneHover("")
            } else {
                UpdateDropZoneHover("chat")
            }
        } else if (gDzOleActiveSide == "preview") {
            if (!IsCursorOverOverlayHwnd(gDzPreviewGui.Hwnd, mx, my)) {
                gDzOleActiveSide := ""
                UpdateDropZoneHover("")
            } else {
                UpdateDropZoneHover("preview")
            }
        } else {
            UpdateDropZoneHover("")
        }
    } else {
        ; WM_DROPFILES fallback: strict top-Z-order hit-test with 0px padding
        if (IsCursorOverOverlayHwnd(gDzPreviewGui.Hwnd, mx, my))
            UpdateDropZoneHover("preview")
        else if (IsCursorOverOverlayHwnd(gDzChatGui.Hwnd, mx, my))
            UpdateDropZoneHover("chat")
        else
            UpdateDropZoneHover("")
    }
}

HideDropZone() {
    global gDzChatGui, gDzPreviewGui, gDropZoneVisible, gDropZoneHoverSide, gDzOleActiveSide, gDzLastUnoccludedTick
    gDzOleActiveSide := ""
    if (gDropZoneVisible) {
        if (gDzChatGui) {
            try gDzChatGui.Hide()
        }
        if (gDzPreviewGui) {
            try gDzPreviewGui.Hide()
        }
    }
    if (gDzChatGui || gDzPreviewGui)
        UpdateDropZoneHover("", true)
    else
        gDropZoneHoverSide := ""
    gDropZoneVisible := false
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

    EnsurePerMonitorDpi()

    if (!gDropZoneEnabled || GetKeyState("Esc", "P")) {
        StopDropZoneTracking()
        return
    }

    lbtnDown := (DllCall("User32\GetAsyncKeyState", "Int", 0x01, "Short") & 0x8000) != 0
    if (!lbtnDown) {
        ; Grace period (200ms) so OLE Drop() / WM_DROPFILES arrives cleanly before hiding
        if (!gDzLButtonUpTick) {
            gDzLButtonUpTick := A_TickCount
            return
        }
        if ((A_TickCount - gDzLButtonUpTick) >= 200) {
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

OnDropChatPaths(fileArray) {
    StopDropZoneTracking()

    if (!IsObject(fileArray) || fileArray.Length = 0)
        return

    joined := ""
    for fp in fileArray {
        s := NormalizeShellFilePath(fp)
        if (s != "")
            joined .= (joined = "" ? "" : "`n") s
    }
    if (joined != "") {
        SendIpcToBackofficeDaemon("INJECT_PATH|" joined)
    }
}

OnDropChatFiles(guiObj, guiCtrl, fileArray, x, y) {
    OnDropChatPaths(fileArray)
}

OnDropPreviewPaths(fileArray) {
    global DZ_PREVIEW_EXTS
    StopDropZoneTracking()

    if (!IsObject(fileArray) || fileArray.Length = 0)
        return

    if (fileArray.Length = 1) {
        fp := NormalizeShellFilePath(fileArray[1])
        SplitPath(fp, , , &ext)
        extDot := (ext != "") ? ("." StrLower(ext)) : ""
        if (DZ_PREVIEW_EXTS.Has(extDot) && !SafeDirExist(fp)) {
            SendIpcToBackofficeDaemon("OPEN|" fp)
            return
        }
    }

    ; Fallback to chat path injection for folders, multi-file, or non-preview extensions
    joined := ""
    for fp in fileArray {
        s := NormalizeShellFilePath(fp)
        if (s != "")
            joined .= (joined = "" ? "" : "`n") s
    }
    if (joined != "") {
        SendIpcToBackofficeDaemon("INJECT_PATH|" joined)
    }
}

OnDropPreviewFiles(guiObj, guiCtrl, fileArray, x, y) {
    OnDropPreviewPaths(fileArray)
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

InsertTopKByMtime(arr, item, maxK) {
    inserted := false
    loop arr.Length {
        if (item.mtime > arr[A_Index].mtime) {
            arr.InsertAt(A_Index, item)
            inserted := true
            break
        }
    }
    if (!inserted && arr.Length < maxK)
        arr.Push(item)
    if (arr.Length > maxK)
        arr.Pop()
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
            mt := A_LoopFileTimeModified
            if (items.Length >= maxItems && mt <= items[items.Length].mtime)
                continue
            key := StrLower(A_LoopFileFullPath)
            if (!seen.Has(key)) {
                seen[key] := true
                InsertTopKByMtime(items, { path: A_LoopFileFullPath, name: nm, mtime: mt }, maxItems)
            }
        }
    }

    ; Per Windows Recent: raccogli solo i top 30 .lnk per data (zero risoluzione target)
    ; poi risolvi evitando UNC/drive di rete potenzialmente offline o lenti.
    recentCandidates := []
    recentDir := EnvGet("APPDATA") "\Microsoft\Windows\Recent"
    if (DirExist(recentDir)) {
        Loop Files, recentDir "\*.lnk", "F" {
            mt := A_LoopFileTimeModified
            if (recentCandidates.Length >= 30 && mt <= recentCandidates[recentCandidates.Length].mtime)
                continue
            InsertTopKByMtime(recentCandidates, { path: A_LoopFileFullPath, mtime: mt }, 30)
        }
        for cand in recentCandidates {
            try {
                FileGetShortcut(cand.path, &targetPath)
                if (targetPath = "")
                    continue
                if (SubStr(targetPath, 1, 2) = "\\")
                    continue
                if (StrLen(targetPath) >= 3 && SubStr(targetPath, 2, 2) = ":\") {
                    driveType := DllCall("Kernel32\GetDriveTypeW", "Str", SubStr(targetPath, 1, 3), "UInt")
                    if (driveType = 4) ; DRIVE_REMOTE
                        continue
                }
                if (FileExist(targetPath) && !DirExist(targetPath)) {
                    key := StrLower(targetPath)
                    if (!seen.Has(key)) {
                        seen[key] := true
                        SplitPath(targetPath, &bn)
                        InsertTopKByMtime(items, { path: targetPath, name: bn, mtime: cand.mtime }, maxItems)
                    }
                }
            } catch {
            }
        }
    }

    return items
}

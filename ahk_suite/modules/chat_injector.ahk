#Requires AutoHotkey v2.0

; ==============================================================================
; chat_injector.ahk
; Injects local file/folder paths into Antigravity 2.0 chat composer via UIA
; without binary upload (bypasses 20 MB limit) + Smart Ctrl+V (CF_HDROP)
; + Universal Ctrl+Shift+C (Copy as path) in Explorer & Desktop.
; Designed to be #Include-d by backoffice_daemon.ahk after sidecar_opener.ahk.
; ==============================================================================

global gBypassSmartPaste := false
global gInCopyPath := false
global gComposerEditCond := 0
global gComposerButtonCond := 0
global UIA_AriaRolePropertyId := 30101
global UIA_ComboBoxControlTypeId := 50003

; ------------------------------------------------------------------------------
; Smart Ctrl+V inside Antigravity.exe (intercepts ONLY CF_HDROP file copies)
; ------------------------------------------------------------------------------
#HotIf WinActive("ahk_exe Antigravity.exe") && !gBypassSmartPaste
$^v:: {
    global gBypassSmartPaste
    if !DllCall("User32\IsClipboardFormatAvailable", "UInt", 15, "Int") { ; CF_HDROP
        Send("^v")
        return
    }
    paths := ReadClipboardFilePaths()
    if (paths.Length = 0) {
        Send("^v")
        return
    }
    formatted := FormatPathsForChat(paths)
    if (formatted = "") {
        Send("^v")
        return
    }
    savedClip := ClipboardAll()
    gBypassSmartPaste := true
    try {
        A_Clipboard := ""
        A_Clipboard := formatted
        if ClipWait(0.5) {
            Send("^v")
            Sleep 80
        }
        ShowAutoHideTip("Allegato percorso in chat (" paths.Length ")", 1300)
    } finally {
        A_Clipboard := savedClip
        gBypassSmartPaste := false
    }
}
#HotIf

; ------------------------------------------------------------------------------
; Universal Ctrl+Shift+C in File Explorer & Desktop (Copy as path for Win10/11)
; ------------------------------------------------------------------------------
IsExplorerOrDesktopActive() {
    hwnd := WinExist("A")
    if (!hwnd)
        return false
    cls := ""
    try cls := WinGetClass("ahk_id " hwnd)
    if (cls != "CabinetWClass" && cls != "ExploreWClass" && cls != "Progman" && cls != "WorkerW")
        return false
    exe := ""
    try exe := StrLower(WinGetProcessName("ahk_id " hwnd))
    return (exe == "explorer.exe")
}

#HotIf IsExplorerOrDesktopActive()
$^+c:: {
    global gInCopyPath
    if (gInCopyPath)
        return
    gInCopyPath := true
    savedClip := ClipboardAll()
    copied := false
    try {
        A_Clipboard := ""
        Send("{Blind}{LShift up}{RShift up}^c")
        if ClipWait(0.35, 1) && DllCall("User32\IsClipboardFormatAvailable", "UInt", 15, "Int") { ; CF_HDROP
            paths := ReadClipboardFilePaths()
            if (paths.Length > 0) {
                formatted := FormatPathsAsCopyPath(paths)
                if (formatted != "") {
                    A_Clipboard := ""
                    A_Clipboard := formatted
                    ClipWait(0.3)
                    copied := true
                    tip := (paths.Length = 1) ? "Percorso copiato" : ("Percorsi copiati (" paths.Length ")")
                    ShowAutoHideTip(tip, 1200)
                }
            }
        }
    } finally {
        if (!copied)
            A_Clipboard := savedClip
        gInCopyPath := false
    }
}
#HotIf

; ------------------------------------------------------------------------------
; Helpers
; ------------------------------------------------------------------------------
ShowAutoHideTip(text, durationMs := 1500) {
    ShowDiscreteTip(text)
    SetTimer(HideDiscreteTip, -Abs(durationMs))
}

FormatPathsForChat(pathsArray) {
    cleaned := []
    seen := Map()
    for raw in pathsArray {
        s := Trim(String(raw), " `"'`r`n`t")
        if (s = "")
            continue
        key := StrLower(s)
        if (seen.Has(key))
            continue
        seen[key] := true
        cleaned.Push(s)
    }
    if (cleaned.Length = 0)
        return ""
    if (cleaned.Length = 1)
        return '"' cleaned[1] '" '
    out := ""
    for p in cleaned {
        out .= '"' p '"' "`n"
    }
    return out
}

FormatPathsAsCopyPath(pathsArray) {
    cleaned := []
    seen := Map()
    for raw in pathsArray {
        s := Trim(String(raw), " `"'`r`n`t")
        if (s = "")
            continue
        key := StrLower(s)
        if (seen.Has(key))
            continue
        seen[key] := true
        cleaned.Push(s)
    }
    if (cleaned.Length = 0)
        return ""
    out := ""
    for idx, p in cleaned {
        out .= (idx = 1 ? "" : "`r`n") '"' p '"'
    }
    return out
}

ReadClipboardFilePaths() {
    paths := []
    if !DllCall("User32\IsClipboardFormatAvailable", "UInt", 15, "Int")
        return paths
    if !DllCall("User32\OpenClipboard", "Ptr", 0, "Int")
        return paths
    try {
        hDrop := DllCall("User32\GetClipboardData", "UInt", 15, "Ptr")
        if (hDrop) {
            count := DllCall("Shell32\DragQueryFileW", "Ptr", hDrop, "UInt", 0xFFFFFFFF, "Ptr", 0, "UInt", 0, "UInt")
            loop count {
                idx := A_Index - 1
                len := DllCall("Shell32\DragQueryFileW", "Ptr", hDrop, "UInt", idx, "Ptr", 0, "UInt", 0, "UInt")
                if (len > 0) {
                    buf := Buffer((len + 1) * 2, 0)
                    DllCall("Shell32\DragQueryFileW", "Ptr", hDrop, "UInt", idx, "Ptr", buf.Ptr, "UInt", len + 1, "UInt")
                    p := StrGet(buf.Ptr, "UTF-16")
                    if (p != "")
                        paths.Push(p)
                }
            }
        }
    } finally {
        DllCall("User32\CloseClipboard")
    }
    return paths
}

EnsureComposerEditCond() {
    global gComposerEditCond, gComposerButtonCond, gIsOnscreenCond
    global UIA_ControlTypePropertyId, UIA_EditControlTypeId, UIA_ComboBoxControlTypeId, UIA_ButtonControlTypeId, UIA_AriaRolePropertyId
    EnsureUiaInitialized()
    if (!gComposerEditCond) {
        ctEdit := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_EditControlTypeId)
        ctCombo := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ComboBoxControlTypeId)
        ariaTb := CreateStringPropertyCondition(UIA_AriaRolePropertyId, "textbox")
        ariaCb := CreateStringPropertyCondition(UIA_AriaRolePropertyId, "combobox")
        gComposerEditCond := CreateAndCondition(CreateOrCondition(CreateOrCondition(ctEdit, ctCombo), CreateOrCondition(ariaTb, ariaCb)), gIsOnscreenCond)
    }
    if (!gComposerButtonCond) {
        ctBtn := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        gComposerButtonCond := CreateAndCondition(ctBtn, gIsOnscreenCond)
    }
    return gComposerEditCond
}

ResolveComposerClickTarget(root, agyHwnd, allowGeoFallback := true) {
    global gComposerButtonCond, UIA_ComboBoxControlTypeId
    cond := EnsureComposerEditCond()

    winL := 0, winT := 0, winW := 0, winH := 0
    try WinGetPos(&winL, &winT, &winW, &winH, "ahk_id " agyHwnd)

    ; Tier 1: UIA ComboBox ("Message input") / Edit / AriaRole="textbox|combobox" in chat area
    if (root && cond) {
        matches := FindAll(root, cond)
        bestEl := 0
        bestScore := -999999
        bestBottom := -999999
        bestWidth := -1
        for el in matches {
            if (GetIsOffscreen(el))
                continue
            nm := GetElementName(el)
            nmLow := StrLower(Trim(nm))
            if (nmLow == "search for content to open" || nmLow == "foglio documento word"
                || InStr(nmLow, "documento attivo") || InStr(nmLow, "stile paragrafo")
                || InStr(nmLow, "famiglia carattere") || InStr(nmLow, "dimensione carattere")
                || nmLow == "open ide") {
                continue
            }
            rc := GetBoundingRectangle(el)
            if (!rc.ok || rc.width < 120 || rc.height < 16 || rc.height > 280)
                continue
            ; Exclude top toolbars / search bars
            if (rc.top < (winT + 220))
                continue
            bonus := 0
            if (nmLow == "message input" || InStr(nmLow, "message input")) {
                bonus := 10000
            } else if (InStr(nmLow, "ask") || InStr(nmLow, "chiedi") || InStr(nmLow, "message")
                || InStr(nmLow, "messaggio") || InStr(nmLow, "prompt") || InStr(nmLow, "chat")
                || InStr(nmLow, "follow")) {
                bonus := 5000
            }
            ct := GetElementControlType(el)
            ; Never pick an arbitrary ComboBox/<select> from a sidecar webview
            if (ct = UIA_ComboBoxControlTypeId && bonus = 0)
                continue
            ; Without composer keyword, exclude large contenteditable areas or upper-half controls
            if (bonus = 0 && (rc.height > 200 || rc.top < (winT + winH * 0.55)))
                continue
            bottom := rc.top + rc.height
            score := bottom + bonus
            if (score > bestScore || (score = bestScore && (bottom > bestBottom || (bottom = bestBottom && rc.width > bestWidth)))) {
                bestScore := score
                bestBottom := bottom
                bestWidth := rc.width
                bestEl := el
            }
        }
        if (bestEl) {
            rc := GetBoundingRectangle(bestEl)
            cx := Round(rc.left + Min(60, rc.width / 3.0))
            cy := Round(rc.top + rc.height / 2.0)
            return { ok: true, tier: "uia_composer", el: bestEl, cx: cx, cy: cy }
        }
    }

    ; Tier 2: UIA known chat composer toolbar buttons in bottom 150px (anchored to those buttons only)
    if (root && gComposerButtonCond && winW > 200 && winH > 200) {
        btns := FindAll(root, gComposerButtonCond)
        minLeft := 999999
        maxRight := -999999
        anchorTop := 999999
        foundCount := 0
        for b in btns {
            if (GetIsOffscreen(b))
                continue
            nmLow := StrLower(Trim(GetElementName(b)))
            isComposerBtn := (InStr(nmLow, "add context") || InStr(nmLow, "select model")
                || InStr(nmLow, "record voice memo") || InStr(nmLow, "start voice mode")
                || InStr(nmLow, "cancel (ctrl+d)") || nmLow == "send" || nmLow == "submit"
                || nmLow == "invia" || nmLow == "allega")
            if (!isComposerBtn)
                continue
            rc := GetBoundingRectangle(b)
            if (!rc.ok || rc.width <= 0 || rc.height <= 0)
                continue
            if (rc.top >= (winT + winH - 150) && rc.top <= (winT + winH - 12)) {
                foundCount++
                if (rc.left < minLeft)
                    minLeft := rc.left
                if (rc.left + rc.width > maxRight)
                    maxRight := rc.left + rc.width
                if (rc.top < anchorTop)
                    anchorTop := rc.top
            }
        }
        if (foundCount > 0 && maxRight > minLeft) {
            cx := Round(minLeft + Max(36, Min(120, (maxRight - minLeft) * 0.25)))
            cy := Max(winT + 120, Round(anchorTop - 28))
            return { ok: true, tier: "button_anchor", el: 0, cx: cx, cy: cy }
        }
    }

    ; Tier 3: Smart geometric fallback (disabled for HandleInjectTextInChat to avoid pasting in sidecar docs)
    if (allowGeoFallback && winW > 200 && winH > 200) {
        chatLeft := (winW > 750) ? (winL + 320) : (winL + 24)
        chatRight := winL + winW - 24
        cx := Round(chatLeft + (chatRight - chatLeft) * 0.5)
        cy := Round(winT + winH - 96)
        return { ok: true, tier: "geo_fallback", el: 0, cx: cx, cy: cy }
    }

    return { ok: false, tier: "none", el: 0, cx: 0, cy: 0 }
}

TrySetUiaFocus(el) {
    if (!el)
        return false
    try {
        hr := ComCall(20, el) ; IUIAutomationElement::SetFocus
        return (hr = 0)
    } catch {
        return false
    }
}

HandleInjectPathsInChat(rawPayload, targetHwnd := 0) {
    global gBypassSmartPaste
    tStart := QpcNow()

    paths := []
    for line in StrSplit(String(rawPayload), "`n", "`r") {
        s := Trim(line, " `"'`t")
        if (s != "")
            paths.Push(s)
    }
    if (paths.Length = 0) {
        LogMsg("WARN", "HandleInjectPathsInChat: empty path list.")
        return { ok: false, mode: "empty", count: 0 }
    }

    formatted := FormatPathsForChat(paths)
    EnsureUiaInitialized()

    hwnd := FocusAntigravityWindow(targetHwnd)
    if (!hwnd || !WinExist("ahk_id " hwnd)) {
        A_Clipboard := formatted
        ShowAutoHideTip("Percorso copiato — apri Antigravity e premi Ctrl+V", 2600)
        LogMsg("WARN", "HandleInjectPathsInChat: Antigravity window not found; copied to clipboard.")
        return { ok: true, mode: "clipboard_fallback", count: paths.Length }
    }
    WaitForForeground(hwnd, 120)

    root := GetElementFromHandle(hwnd)
    target := ResolveComposerClickTarget(root, hwnd, false)
    if (!target.ok) {
        A_Clipboard := formatted
        ShowAutoHideTip("Percorso copiato — apri una chat e premi Ctrl+V", 2600)
        LogMsg("WARN", "HandleInjectPathsInChat: unable to resolve target coordinates; copied to clipboard.")
        return { ok: true, mode: "clipboard_fallback", count: paths.Length }
    }

    savedClip := ClipboardAll()
    gBypassSmartPaste := true
    try {
        if (target.el) {
            TrySetUiaFocus(target.el)
        }
        FastClickPoint(target.cx, target.cy, hwnd)
        Sleep 60

        A_Clipboard := ""
        A_Clipboard := formatted
        if ClipWait(0.5) {
            Send("^v")
            Sleep 90
        }
        ShowAutoHideTip("Allegato in chat (" paths.Length " " (paths.Length = 1 ? "elemento" : "elementi") ")", 1500)
        elapsed := Round(QpcElapsedMs(tStart), 1)
        LogMsg("INFO", "HandleInjectPathsInChat OK | tier=" target.tier " | pt=" target.cx "," target.cy " | count=" paths.Length " | elapsedMs=" elapsed "ms")
        return { ok: true, mode: "injected", tier: target.tier, count: paths.Length, elapsedMs: elapsed }
    } finally {
        A_Clipboard := savedClip
        gBypassSmartPaste := false
    }
}

HandleInjectTextInChat(rawText, targetHwnd := 0) {
    global gBypassSmartPaste
    tStart := QpcNow()

    textToPaste := String(rawText)
    if (Trim(textToPaste, "`r`n`t ") = "") {
        LogMsg("WARN", "HandleInjectTextInChat: empty text.")
        return { ok: false, mode: "empty", length: 0 }
    }

    EnsureUiaInitialized()

    hwnd := FocusAntigravityWindow(targetHwnd)
    if (!hwnd || !WinExist("ahk_id " hwnd)) {
        A_Clipboard := textToPaste
        ShowAutoHideTip("Passaggio copiato — apri Antigravity e premi Ctrl+V", 2600)
        LogMsg("WARN", "HandleInjectTextInChat: Antigravity window not found; copied to clipboard.")
        return { ok: true, mode: "clipboard_fallback", length: StrLen(textToPaste) }
    }
    WaitForForeground(hwnd, 120)

    root := GetElementFromHandle(hwnd)
    target := ResolveComposerClickTarget(root, hwnd, false)
    if (!target.ok) {
        A_Clipboard := textToPaste
        ShowAutoHideTip("Passaggio copiato — apri una chat e premi Ctrl+V", 2600)
        LogMsg("WARN", "HandleInjectTextInChat: unable to resolve target coordinates; copied to clipboard.")
        return { ok: true, mode: "clipboard_fallback", length: StrLen(textToPaste) }
    }

    savedClip := ClipboardAll()
    gBypassSmartPaste := true
    try {
        if (target.el) {
            TrySetUiaFocus(target.el)
        }
        FastClickPoint(target.cx, target.cy, hwnd)
        Sleep 60

        A_Clipboard := ""
        A_Clipboard := textToPaste
        if ClipWait(0.5) {
            Send("^v")
            Sleep 90
        }
        ShowAutoHideTip("Passaggio pronto in chat", 1300)
        elapsed := Round(QpcElapsedMs(tStart), 1)
        LogMsg("INFO", "HandleInjectTextInChat OK | tier=" target.tier " | pt=" target.cx "," target.cy " | len=" StrLen(textToPaste) " | elapsedMs=" elapsed "ms")
        return { ok: true, mode: "injected", tier: target.tier, length: StrLen(textToPaste), elapsedMs: elapsed }
    } finally {
        A_Clipboard := savedClip
        gBypassSmartPaste := false
    }
}

GetExplorerSelectedPaths() {
    paths := []
    try {
        shell := ComObject("Shell.Application")
        wins := shell.Windows()
        bestPaths := []
        ; Iterate in reverse (usually most recently activated Explorer window)
        count := wins.Count
        loop count {
            idx := count - A_Index
            try {
                w := wins.Item(idx)
                if (!w || !w.Document)
                    continue
                sel := w.Document.SelectedItems()
                if (sel && sel.Count > 0) {
                    cur := []
                    for item in sel {
                        p := ""
                        try p := String(item.Path)
                        if (p != "")
                            cur.Push(p)
                    }
                    if (cur.Length > 0) {
                        bestPaths := cur
                        break
                    }
                }
            } catch {
                continue
            }
        }
        paths := bestPaths
    } catch as err {
        LogMsg("WARN", "GetExplorerSelectedPaths COM error: " err.Message)
    }
    return paths
}

HandleInjectExplorerSelection() {
    paths := GetExplorerSelectedPaths()
    if (paths.Length > 0) {
        joined := ""
        for p in paths {
            joined .= (joined = "" ? "" : "`n") p
        }
        return HandleInjectPathsInChat(joined)
    }

    ; Fallback: native Windows multi-file picker
    selected := FileSelect("M3", , "Seleziona file da allegare in chat Antigravity")
    if (IsObject(selected) && selected.Length > 0) {
        joined := ""
        for p in selected {
            joined .= (joined = "" ? "" : "`n") p
        }
        return HandleInjectPathsInChat(joined)
    }
    return { ok: false, mode: "cancelled", count: 0 }
}

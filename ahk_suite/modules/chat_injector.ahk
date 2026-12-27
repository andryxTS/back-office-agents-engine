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
global UIA_HasKeyboardFocusPropertyId := 30008
global UIA_AriaRolePropertyId := 30101
global UIA_ComboBoxControlTypeId := 50003
global UIA_ValuePatternId := 10002
global UIA_TextPatternId := 10014
global UIA_HyperlinkControlTypeId := 50005
global UIA_ListItemControlTypeId := 50007
global UIA_TabItemControlTypeId := 50019
global UIA_TreeItemControlTypeId := 50024
global UIA_WindowControlTypeId := 50032

; ------------------------------------------------------------------------------
; Smart Ctrl+V inside Antigravity.exe (intercepts ONLY CF_HDROP file copies)
; ------------------------------------------------------------------------------
#HotIf WinActive("ahk_exe Antigravity.exe") && !gBypassSmartPaste
$^v:: {
    global gBypassSmartPaste
    if !IsClipboardFileDataAvailable() {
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
    if (InStr(formatted, "`n") > 0) {
        try {
            EnsureUiaInitialized()
            nlCheck := NeedsLeadingNewlineBeforeCaret(GetFocusedUiaElement(), 0)
            if (nlCheck && nlCheck.needs)
                formatted := "`n" formatted
        } catch {
        }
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
    activeHwnd := WinExist("A")
    activeCls := ""
    try activeCls := WinGetClass("ahk_id " activeHwnd)
    savedClip := ClipboardAll()
    copied := false
    try {
        A_Clipboard := ""
        Send("{Blind}{LShift up}{RShift up}^c")
        paths := []
        if ClipWait(0.35, 1) && IsClipboardFileDataAvailable() {
            paths := ReadClipboardFilePaths()
        }
        if (paths.Length = 0 && (activeCls == "CabinetWClass" || activeCls == "ExploreWClass")) {
            paths := GetExplorerSelectedPaths(activeHwnd)
        }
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
        s := NormalizeShellFilePath(raw)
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
        s := NormalizeShellFilePath(raw)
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
    ; Primary: OLE IDataObject (Shell IDList Array -> full paths even >260 chars)
    try {
        EnsureOleInitialized()
        pDataObj := 0
        hr := DllCall("Ole32\OleGetClipboard", "Ptr*", &pDataObj, "Int")
        if (hr = 0 && pDataObj) {
            try {
                paths := ExtractPathsFromDataObject(pDataObj)
            } finally {
                ObjRelease(pDataObj)
            }
        }
    } catch {
    }
    if (paths.Length > 0)
        return paths

    ; Fallback: legacy CF_HDROP
    if !DllCall("User32\IsClipboardFormatAvailable", "UInt", 15, "Int")
        return paths
    if !DllCall("User32\OpenClipboard", "Ptr", 0, "Int")
        return paths
    try {
        hDrop := DllCall("User32\GetClipboardData", "UInt", 15, "Ptr")
        if (hDrop)
            paths := ReadHDropPaths(hDrop)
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

GetHasKeyboardFocus(el) {
    global UIA_HasKeyboardFocusPropertyId
    if (!el)
        return false
    v := Buffer(24, 0)
    try {
        if (ComCall(10, el, "Int", UIA_HasKeyboardFocusPropertyId, "Ptr", v.Ptr) = 0) {
            vt := NumGet(v, 0, "UShort")
            focused := (vt = 11) ? (NumGet(v, 8, "Short") != 0) : false
            DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
            return focused
        }
    } catch {
    }
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return false
}

GetFocusedUiaElement() {
    global gUia
    if (!gUia)
        return 0
    try {
        elPtr := 0
        hr := ComCall(8, gUia, "Ptr*", &elPtr) ; IUIAutomation::GetFocusedElement
        if (hr = 0 && elPtr)
            return ComValue(13, elPtr)
    } catch {
    }
    return 0
}

IsComposerKeywordName(nmLow) {
    return (InStr(nmLow, "message input") || InStr(nmLow, "ask") || InStr(nmLow, "chiedi")
        || InStr(nmLow, "message") || InStr(nmLow, "messaggio") || InStr(nmLow, "prompt")
        || InStr(nmLow, "chat") || InStr(nmLow, "follow") || InStr(nmLow, "conversation")
        || InStr(nmLow, "conversazione") || InStr(nmLow, "type a") || InStr(nmLow, "scrivi")
        || InStr(nmLow, "composer") || InStr(nmLow, "new chat") || InStr(nmLow, "nuova chat"))
}

IsForbiddenSidecarElement(el) {
    if (!el)
        return false
    nmLow := StrLower(Trim(GetElementName(el)))
    if (InStr(nmLow, "foglio documento") || InStr(nmLow, "documento attivo")
        || InStr(nmLow, "stile paragrafo") || InStr(nmLow, "famiglia carattere")
        || InStr(nmLow, "dimensione carattere") || InStr(nmLow, "editor word")
        || InStr(nmLow, "word a4") || InStr(nmLow, "excel grid")) {
        return true
    }
    rc := GetBoundingRectangle(el)
    if (rc.ok && rc.height > 320)
        return true
    return false
}

CheckElementLeadingNewlineViaTextPattern(el) {
    global UIA_TextPatternId
    if (!el)
        return { ok: false, needs: false, method: "tp_no_el" }
    try {
        patPtr := 0
        if (ComCall(16, el, "Int", UIA_TextPatternId, "Ptr*", &patPtr) != 0 || !patPtr)
            return { ok: false, needs: false, method: "tp_unsupported" }
        unk := ComValue(13, patPtr)
        tp := ComObjQuery(unk, "{32eba289-3583-42c9-9c59-3b6d9a1e9b6a}") ; IUIAutomationTextPattern
        if (!tp)
            return { ok: false, needs: false, method: "tp_qi_failed" }

        arrPtr := 0
        if (ComCall(5, tp, "Ptr*", &arrPtr) != 0 || !arrPtr) ; GetSelection
            return { ok: false, needs: false, method: "tp_no_sel" }
        arr := ComValue(13, arrPtr)
        len := 0
        if (ComCall(3, arr, "Int*", &len) != 0 || len <= 0) ; Length
            return { ok: false, needs: false, method: "tp_empty_sel" }

        selPtr := 0
        if (ComCall(4, arr, "Int", 0, "Ptr*", &selPtr) != 0 || !selPtr) ; GetElement(0)
            return { ok: false, needs: false, method: "tp_no_range" }
        selRange := ComValue(13, selPtr)

        ; Strategia A: controlla il testo prima del cursore nel paragrafo corrente (TextUnit_Paragraph = 4)
        try {
            clonePtr := 0
            if (ComCall(3, selRange, "Ptr*", &clonePtr) = 0 && clonePtr) { ; Clone
                paraRange := ComValue(13, clonePtr)
                ; MoveEndpointByRange(End=1, selRange, Start=0) -> collassa su start del caret
                if (ComCall(15, paraRange, "Int", 1, "Ptr", selRange.Ptr, "Int", 0) = 0
                    && ComCall(6, paraRange, "Int", 4) = 0 ; ExpandToEnclosingUnit(TextUnit_Paragraph)
                    && ComCall(15, paraRange, "Int", 1, "Ptr", selRange.Ptr, "Int", 0) = 0) {
                    bstrPara := 0
                    if (ComCall(12, paraRange, "Int", -1, "Ptr*", &bstrPara) = 0) { ; GetText(-1)
                        beforePara := bstrPara ? StrGet(bstrPara, "UTF-16") : ""
                        if (bstrPara)
                            DllCall("oleaut32\SysFreeString", "Ptr", bstrPara)
                        if (Trim(beforePara, " `t`r`n") = "")
                            return { ok: true, needs: false, method: "tp_para_bol" }
                        if (RegExMatch(beforePara, "[\r\n][ `t]*$"))
                            return { ok: true, needs: false, method: "tp_para_after_nl" }
                        return { ok: true, needs: true, method: "tp_para_inline" }
                    }
                }
            }
        } catch {
        }

        ; Strategia B: fallback controllando 1 carattere prima del cursore
        try {
            clonePtr2 := 0
            if (ComCall(3, selRange, "Ptr*", &clonePtr2) = 0 && clonePtr2) { ; Clone
                chRange := ComValue(13, clonePtr2)
                if (ComCall(15, chRange, "Int", 1, "Ptr", selRange.Ptr, "Int", 0) = 0) {
                    moved := 0
                    ; MoveEndpointByUnit(Start=0, TextUnit_Character=0, -1, &moved)
                    if (ComCall(14, chRange, "Int", 0, "Int", 0, "Int", -1, "Int*", &moved) = 0) {
                        if (moved = 0)
                            return { ok: true, needs: false, method: "tp_char_start" }
                        bstrCh := 0
                        if (ComCall(12, chRange, "Int", 4, "Ptr*", &bstrCh) = 0) { ; GetText(4)
                            prevCh := bstrCh ? StrGet(bstrCh, "UTF-16") : ""
                            if (bstrCh)
                                DllCall("oleaut32\SysFreeString", "Ptr", bstrCh)
                            if (prevCh = "" || RegExMatch(prevCh, "[\r\n]$"))
                                return { ok: true, needs: false, method: "tp_char_bol" }
                            return { ok: true, needs: true, method: "tp_char_inline" }
                        }
                    }
                }
            }
        } catch {
        }
    } catch {
    }
    return { ok: false, needs: false, method: "tp_failed" }
}

CheckElementLeadingNewlineViaValuePattern(el) {
    global UIA_ValuePatternId
    if (!el)
        return { ok: false, needs: false, method: "vp_no_el" }
    try {
        patPtr := 0
        if (ComCall(16, el, "Int", UIA_ValuePatternId, "Ptr*", &patPtr) != 0 || !patPtr)
            return { ok: false, needs: false, method: "vp_unsupported" }
        unk := ComValue(13, patPtr)
        vp := ComObjQuery(unk, "{a94cd8b1-0844-4cd6-9d2d-640537ab39e9}") ; IUIAutomationValuePattern
        if (!vp)
            return { ok: false, needs: false, method: "vp_qi_failed" }
        bstrVal := 0
        if (ComCall(4, vp, "Ptr*", &bstrVal) = 0) { ; get_CurrentValue
            val := bstrVal ? StrGet(bstrVal, "UTF-16") : ""
            if (bstrVal)
                DllCall("oleaut32\SysFreeString", "Ptr", bstrVal)
            if (Trim(val, " `t`r`n") = "")
                return { ok: true, needs: false, method: "vp_empty" }
            if (RegExMatch(val, "[\r\n][ `t]*$"))
                return { ok: true, needs: false, method: "vp_trailing_nl" }
            return { ok: true, needs: true, method: "vp_nonempty" }
        }
    } catch {
    }
    return { ok: false, needs: false, method: "vp_failed" }
}

NeedsLeadingNewlineBeforeCaret(focEl, targetEl := 0) {
    if (focEl) {
        r := CheckElementLeadingNewlineViaTextPattern(focEl)
        if (r.ok)
            return r
    }
    if (targetEl && (!focEl || targetEl != focEl)) {
        r := CheckElementLeadingNewlineViaTextPattern(targetEl)
        if (r.ok)
            return r
    }
    if (focEl) {
        r := CheckElementLeadingNewlineViaValuePattern(focEl)
        if (r.ok)
            return r
    }
    if (targetEl && (!focEl || targetEl != focEl)) {
        r := CheckElementLeadingNewlineViaValuePattern(targetEl)
        if (r.ok)
            return r
    }
    return { ok: false, needs: false, method: "unavailable" }
}

IsNonEditableFocusControlType(ct) {
    global UIA_ButtonControlTypeId, UIA_MenuItemControlTypeId, UIA_HyperlinkControlTypeId
    global UIA_ListItemControlTypeId, UIA_TabItemControlTypeId, UIA_TreeItemControlTypeId
    global UIA_WindowControlTypeId, UIA_PaneControlTypeId
    return (ct = UIA_ButtonControlTypeId || ct = UIA_MenuItemControlTypeId
        || ct = UIA_HyperlinkControlTypeId || ct = UIA_ListItemControlTypeId
        || ct = UIA_TabItemControlTypeId || ct = UIA_TreeItemControlTypeId
        || ct = UIA_WindowControlTypeId || ct = UIA_PaneControlTypeId)
}

IsComposerFocused(target, targetHwnd := 0) {
    if (targetHwnd > 0 && DllCall("User32\GetForegroundWindow", "Ptr") != targetHwnd)
        return false
    if (target.el && GetHasKeyboardFocus(target.el))
        return true
    foc := GetFocusedUiaElement()
    if (!foc)
        return false
    if (IsForbiddenSidecarElement(foc))
        return false
    if (IsNonEditableFocusControlType(GetElementControlType(foc)))
        return false
    focName := StrLower(Trim(GetElementName(foc)))
    if (IsComposerKeywordName(focName))
        return true
    focRc := GetBoundingRectangle(foc)
    if (target.el) {
        tRc := GetBoundingRectangle(target.el)
        if (focRc.ok && tRc.ok && focRc.height >= 12 && focRc.height <= 280) {
            if (focRc.left >= (tRc.left - 16) && focRc.top >= (tRc.top - 16)
                && (focRc.left + focRc.width) <= (tRc.left + tRc.width + 16)
                && (focRc.top + focRc.height) <= (tRc.top + tRc.height + 16)) {
                return true
            }
        }
    } else if (focRc.ok && focRc.height >= 16 && focRc.height <= 280
        && Abs((focRc.top + focRc.height / 2.0) - target.cy) <= 90) {
        return true
    }
    return false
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
            if (nmLow == "search for content to open" || nmLow == "cerca contenuti da aprire"
                || nmLow == "search tabs, files and more" || nmLow == "cerca schede, file e altro"
                || nmLow == "foglio documento word"
                || InStr(nmLow, "foglio documento") || InStr(nmLow, "editor word")
                || InStr(nmLow, "documento attivo") || InStr(nmLow, "stile paragrafo")
                || InStr(nmLow, "famiglia carattere") || InStr(nmLow, "dimensione carattere")
                || nmLow == "open ide" || nmLow == "apri ide") {
                continue
            }
            rc := GetBoundingRectangle(el)
            if (!rc.ok || rc.width < 120 || rc.height < 16 || rc.height > 280)
                continue
            ; Always exclude titlebar/header chrome
            if (rc.top < (winT + 90))
                continue
            bonus := 0
            if (nmLow == "message input" || InStr(nmLow, "message input")
                || nmLow == "input del messaggio" || InStr(nmLow, "input del messaggio")) {
                bonus := 10000
            } else if (InStr(nmLow, "ask") || InStr(nmLow, "chiedi") || InStr(nmLow, "message")
                || InStr(nmLow, "messaggio") || InStr(nmLow, "prompt") || InStr(nmLow, "chat")
                || InStr(nmLow, "follow") || InStr(nmLow, "conversation") || InStr(nmLow, "conversazione")
                || InStr(nmLow, "type a") || InStr(nmLow, "scrivi") || InStr(nmLow, "composer")
                || InStr(nmLow, "new chat") || InStr(nmLow, "nuova chat")) {
                bonus := 5000
            }
            ct := GetElementControlType(el)
            ; Without composer keyword, keep strict exclusions against sidecar webviews / upper toolbars
            if (bonus = 0) {
                if (ct = UIA_ComboBoxControlTypeId)
                    continue
                if (rc.top < (winT + 180) || rc.height > 200 || rc.top < (winT + winH * 0.55))
                    continue
            }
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
            cx := Round(rc.left + Max(16, rc.width - 16))
            cy := Round(rc.top + Max(10, rc.height - 10))
            return { ok: true, tier: "uia_composer", el: bestEl, cx: cx, cy: cy }
        }
    }

    ; Tier 2: UIA known chat composer toolbar buttons grouped into horizontal rows (supports centered New Chat)
    if (root && gComposerButtonCond && winW > 200 && winH > 200) {
        btns := FindAll(root, gComposerButtonCond)
        rows := []
        for b in btns {
            if (GetIsOffscreen(b))
                continue
            nmLow := StrLower(Trim(GetElementName(b)))
            isComposerBtn := (InStr(nmLow, "add context") || InStr(nmLow, "aggiungi contesto")
                || InStr(nmLow, "select model") || InStr(nmLow, "seleziona modello")
                || InStr(nmLow, "record voice memo") || InStr(nmLow, "registra memo vocale")
                || InStr(nmLow, "start voice mode") || InStr(nmLow, "avvia la modalità vocale")
                || InStr(nmLow, "modalità vocale")
                || InStr(nmLow, "cancel (ctrl+d)") || InStr(nmLow, "annulla (ctrl+d)")
                || InStr(nmLow, "send message") || InStr(nmLow, "invia messaggio")
                || InStr(nmLow, "agent permissions") || InStr(nmLow, "autorizzazioni")
                || nmLow == "send" || nmLow == "submit"
                || nmLow == "invia" || nmLow == "allega")
            if (!isComposerBtn)
                continue
            rc := GetBoundingRectangle(b)
            if (!rc.ok || rc.width <= 0 || rc.height <= 0)
                continue
            if (rc.top < (winT + 140) || rc.top > (winT + winH - 8))
                continue
            placed := false
            for row in rows {
                if (Abs(rc.top - row.top) <= 18) {
                    row.count += 1
                    row.minLeft := Min(row.minLeft, rc.left)
                    row.maxRight := Max(row.maxRight, rc.left + rc.width)
                    row.top := Min(row.top, rc.top)
                    placed := true
                    break
                }
            }
            if (!placed) {
                rows.Push({ count: 1, minLeft: rc.left, maxRight: rc.left + rc.width, top: rc.top })
            }
        }
        bestRow := 0
        for row in rows {
            if (!bestRow || row.count > bestRow.count || (row.count = bestRow.count && row.top > bestRow.top)) {
                bestRow := row
            }
        }
        if (bestRow && bestRow.maxRight > bestRow.minLeft) {
            cx := Round(bestRow.minLeft + Max(36, Min(140, (bestRow.maxRight - bestRow.minLeft) * 0.25)))
            cy := Max(winT + 100, Round(bestRow.top - 32))
            return { ok: true, tier: "button_anchor", el: 0, cx: cx, cy: cy }
        }
    }

    ; Tier 3: Smart geometric fallback (disabled for HandleInjectTextInChat/Paths to avoid pasting in sidecar docs)
    if (allowGeoFallback && winW > 200 && winH > 200) {
        chatLeft := (winW > 750) ? (winL + 320) : (winL + 24)
        chatRight := winL + winW - 24
        cx := Round(chatLeft + (chatRight - chatLeft) * 0.5)
        cy := Round(winT + winH - 96)
        return { ok: true, tier: "geo_fallback", el: 0, cx: cx, cy: cy }
    }

    return { ok: false, tier: "none", el: 0, cx: 0, cy: 0 }
}

ResolveComposerTargetWithWarmup(hwnd, allowGeoFallback := false, maxWaitMs := 1500) {
    t0 := QpcNow()
    attempts := 1
    root := GetElementFromHandle(hwnd)
    res := ResolveComposerClickTarget(root, hwnd, false)
    if (res.ok) {
        res.attempts := attempts
        res.warmupMs := 0.0
        res.root := root
        return res
    }

    LogMsg("INFO", "ResolveComposerTargetWithWarmup: composer not ready on attempt 1 (hwnd=" hwnd "); polling up to " maxWaitMs "ms.")
    deadline := A_TickCount + maxWaitMs
    while (A_TickCount < deadline) {
        Sleep 35
        attempts += 1
        root := GetElementFromHandle(hwnd)
        res := ResolveComposerClickTarget(root, hwnd, false)
        if (res.ok) {
            res.attempts := attempts
            res.warmupMs := Round(QpcElapsedMs(t0), 1)
            res.root := root
            return res
        }
    }

    if (allowGeoFallback) {
        res := ResolveComposerClickTarget(root, hwnd, true)
        res.attempts := attempts
        res.warmupMs := Round(QpcElapsedMs(t0), 1)
        res.root := root
        return res
    }

    return {
        ok: false,
        tier: "timeout",
        el: 0,
        cx: 0,
        cy: 0,
        attempts: attempts,
        warmupMs: Round(QpcElapsedMs(t0), 1),
        root: root
    }
}

FocusComposerAndPaste(hwnd, target, textToPaste, isMultiFile := false) {
    if (!WaitForForeground(hwnd, 200)) {
        FocusAntigravityWindow(hwnd)
        WaitForForeground(hwnd, 200)
        Sleep 30
    }

    focused := false
    focusMethod := ""

    ; Fase 1 — Zero-Click: se il composer è già focalizzato, preserva il caret esatto
    tZero := A_TickCount
    while ((A_TickCount - tZero) < 60) {
        if (IsComposerFocused(target, hwnd)) {
            focused := true
            focusMethod := "already_focused"
            break
        }
        Sleep 15
    }

    ; Fase 2 — Zero-Click: UIA SetFocus senza cliccare (preserva il caret interno in Chromium)
    if (!focused && target.el) {
        TrySetUiaFocus(target.el)
        tUia := A_TickCount
        nudged := false
        while ((A_TickCount - tUia) < 180) {
            if (IsComposerFocused(target, hwnd)) {
                focused := true
                focusMethod := "uia_setfocus"
                break
            }
            if (!nudged && (A_TickCount - tUia) >= 80) {
                nudged := true
                TrySetUiaFocus(target.el)
            }
            Sleep 15
        }
    }

    ; Fase 3 — Fallback click fondo-destra (solo se zero-click non è bastato)
    if (!focused) {
        endX := target.cx
        endY := target.cy
        if (target.el) {
            rcEnd := GetBoundingRectangle(target.el)
            if (rcEnd.ok && rcEnd.width > 16 && rcEnd.height > 10) {
                endX := Round(rcEnd.left + Max(16, rcEnd.width - 16))
                endY := Round(rcEnd.top + Max(10, rcEnd.height - 10))
            }
        }
        FastClickPoint(endX, endY, hwnd)
        if (target.el) {
            TrySetUiaFocus(target.el)
        }
        tFocus := A_TickCount
        while ((A_TickCount - tFocus) < 160) {
            if (IsComposerFocused(target, hwnd)) {
                focused := true
                focusMethod := "click_end_fallback"
                break
            }
            Sleep 15
        }
    }

    ; Fase 4 — Fallback click centro fresco dell'elemento
    if (!focused) {
        retryX := target.cx
        retryY := target.cy
        if (target.el) {
            rcFresh := GetBoundingRectangle(target.el)
            if (rcFresh.ok && rcFresh.width > 10 && rcFresh.height > 10) {
                retryX := Round(rcFresh.left + rcFresh.width / 2.0)
                retryY := Round(rcFresh.top + rcFresh.height / 2.0)
            }
        }
        FastClickPoint(retryX, retryY, hwnd)
        if (target.el) {
            TrySetUiaFocus(target.el)
        }
        tFocus2 := A_TickCount
        while ((A_TickCount - tFocus2) < 160) {
            if (IsComposerFocused(target, hwnd)) {
                focused := true
                focusMethod := "click_center_fallback"
                break
            }
            Sleep 15
        }
    }

    if (!focused) {
        foc := GetFocusedUiaElement()
        focName := foc ? GetElementName(foc) : ""
        focCt := foc ? GetElementControlType(foc) : 0
        focRcStr := ""
        if (foc) {
            focRc := GetBoundingRectangle(foc)
            if (focRc.ok)
                focRcStr := focRc.left "," focRc.top "," focRc.width "x" focRc.height
        }
        LogMsg("WARN", "FocusComposerAndPaste ABORTED (focus not confirmed; Ctrl+V skipped) | focusedName='" focName "' ct=" focCt " rect=" focRcStr)
        A_Clipboard := ""
        A_Clipboard := textToPaste
        ClipWait(0.5)
        return { pasted: false, reason: "focus_not_confirmed", focusMethod: "none", leadNl: false, leadNlMethod: "skipped" }
    }

    finalText := textToPaste
    leadNlAdded := false
    leadNlMethod := "none"
    if (isMultiFile && SubStr(finalText, 1, 1) != "`n" && SubStr(finalText, 1, 1) != "`r") {
        nlCheck := NeedsLeadingNewlineBeforeCaret(GetFocusedUiaElement(), target.el)
        leadNlMethod := nlCheck.method
        if (nlCheck.needs) {
            finalText := "`n" finalText
            leadNlAdded := true
        }
    }

    Sleep 25
    A_Clipboard := ""
    A_Clipboard := finalText
    if ClipWait(0.5) {
        Send("^v")
        Sleep 180
        return { pasted: true, reason: "focused", focusMethod: focusMethod, leadNl: leadNlAdded, leadNlMethod: leadNlMethod }
    }
    return { pasted: false, reason: "clipboard_wait_failed", focusMethod: focusMethod, leadNl: leadNlAdded, leadNlMethod: leadNlMethod }
}

TrySetUiaFocus(el) {
    if (!el)
        return false
    try {
        hr := ComCall(3, el) ; IUIAutomationElement::SetFocus (vtable slot 3; slot 20 is get_CurrentProcessId)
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
    WaitForForeground(hwnd, 180)

    target := ResolveComposerTargetWithWarmup(hwnd, false, 1500)
    if (!target.ok) {
        A_Clipboard := formatted
        ShowAutoHideTip("Percorso copiato — apri una chat e premi Ctrl+V", 2600)
        LogMsg("WARN", "HandleInjectPathsInChat: unable to resolve target coordinates after warmup | attempts=" target.attempts " | warmupMs=" target.warmupMs "ms; copied to clipboard.")
        if (target.HasProp("root") && target.root)
            DumpUiaTree(target.root, 35)
        return { ok: true, mode: "clipboard_fallback", count: paths.Length }
    }

    savedClip := ClipboardAll()
    pasteRes := 0
    isMultiFile := (InStr(formatted, "`n") > 0)
    gBypassSmartPaste := true
    try {
        pasteRes := FocusComposerAndPaste(hwnd, target, formatted, isMultiFile)
        elapsed := Round(QpcElapsedMs(tStart), 1)
        if (!pasteRes || !pasteRes.pasted) {
            ShowAutoHideTip("Percorso copiato — clicca la chat e premi Ctrl+V", 2600)
            LogMsg("WARN", "HandleInjectPathsInChat clipboard_fallback | reason=" (pasteRes ? pasteRes.reason : "unknown") " | tier=" target.tier " | pt=" target.cx "," target.cy " | count=" paths.Length " | elapsedMs=" elapsed "ms")
            return { ok: true, mode: "clipboard_fallback", reason: (pasteRes ? pasteRes.reason : "unknown"), tier: target.tier, count: paths.Length, elapsedMs: elapsed }
        }
        ShowAutoHideTip("Allegato in chat (" paths.Length " " (paths.Length = 1 ? "elemento" : "elementi") ")", 1500)
        LogMsg("INFO", "HandleInjectPathsInChat OK | tier=" target.tier " | focus=" pasteRes.focusMethod " | leadNl=" (pasteRes.leadNl ? 1 : 0) "(" pasteRes.leadNlMethod ") | pt=" target.cx "," target.cy " | attempts=" target.attempts " | warmupMs=" target.warmupMs "ms | count=" paths.Length " | elapsedMs=" elapsed "ms")
        return { ok: true, mode: "injected", tier: target.tier, count: paths.Length, elapsedMs: elapsed }
    } finally {
        if (pasteRes && pasteRes.pasted)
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
    WaitForForeground(hwnd, 180)

    target := ResolveComposerTargetWithWarmup(hwnd, false, 1500)
    if (!target.ok) {
        A_Clipboard := textToPaste
        ShowAutoHideTip("Passaggio copiato — apri una chat e premi Ctrl+V", 2600)
        LogMsg("WARN", "HandleInjectTextInChat: unable to resolve target coordinates after warmup | attempts=" target.attempts " | warmupMs=" target.warmupMs "ms; copied to clipboard.")
        if (target.HasProp("root") && target.root)
            DumpUiaTree(target.root, 35)
        return { ok: true, mode: "clipboard_fallback", length: StrLen(textToPaste) }
    }

    savedClip := ClipboardAll()
    pasteRes := 0
    gBypassSmartPaste := true
    try {
        pasteRes := FocusComposerAndPaste(hwnd, target, textToPaste, false)
        elapsed := Round(QpcElapsedMs(tStart), 1)
        if (!pasteRes || !pasteRes.pasted) {
            ShowAutoHideTip("Passaggio copiato — clicca la chat e premi Ctrl+V", 2600)
            LogMsg("WARN", "HandleInjectTextInChat clipboard_fallback | reason=" (pasteRes ? pasteRes.reason : "unknown") " | tier=" target.tier " | pt=" target.cx "," target.cy " | len=" StrLen(textToPaste) " | elapsedMs=" elapsed "ms")
            return { ok: true, mode: "clipboard_fallback", reason: (pasteRes ? pasteRes.reason : "unknown"), tier: target.tier, length: StrLen(textToPaste), elapsedMs: elapsed }
        }
        ShowAutoHideTip("Passaggio pronto in chat", 1300)
        LogMsg("INFO", "HandleInjectTextInChat OK | tier=" target.tier " | focus=" pasteRes.focusMethod " | pt=" target.cx "," target.cy " | attempts=" target.attempts " | warmupMs=" target.warmupMs "ms | len=" StrLen(textToPaste) " | elapsedMs=" elapsed "ms")
        return { ok: true, mode: "injected", tier: target.tier, length: StrLen(textToPaste), elapsedMs: elapsed }
    } finally {
        if (pasteRes && pasteRes.pasted)
            A_Clipboard := savedClip
        gBypassSmartPaste := false
    }
}

GetExplorerSelectedPaths(targetHwnd := 0) {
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
                if (targetHwnd && w.HWND != targetHwnd)
                    continue
                sel := w.Document.SelectedItems()
                if (sel && sel.Count > 0) {
                    cur := []
                    for item in sel {
                        p := ""
                        try p := NormalizeShellFilePath(item.Path)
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

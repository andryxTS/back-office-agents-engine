#Requires AutoHotkey v2.0

; ==============================================================================
; sidecar_opener.ahk
; Ultra-fast UIA + Win32 + WinHTTP module for Antigravity 2.0 Back-Office Suite (:3016).
; Designed to be #Include-d by both backoffice_daemon.ahk and open_sidecar_pane.ahk.
; ==============================================================================

global UIA_CLSID := "{ff48dba4-60ef-4201-aa87-54103eef594e}"
global UIA_IID   := "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"

; TreeScope
global TreeScope_Subtree := 7

; Property IDs
global UIA_BoundingRectanglePropertyId     := 30001
global UIA_ProcessIdPropertyId             := 30002
global UIA_ControlTypePropertyId           := 30003
global UIA_NamePropertyId                  := 30005
global UIA_IsOffscreenPropertyId           := 30022
global UIA_ExpandCollapseStatePropertyId   := 30070

; ControlType IDs
global UIA_ButtonControlTypeId   := 50000
global UIA_EditControlTypeId     := 50004
global UIA_MenuItemControlTypeId := 50011
global UIA_GroupControlTypeId    := 50026
global UIA_DocumentControlTypeId := 50030
global UIA_PaneControlTypeId     := 50033

; Shared state (pre-initialized by daemon or EnsureUiaInitialized)
global gUia := 0
global gTargetPid := 0
global gSnapshotCond := 0
global gSidecarVisibleCond := 0
global gIsOnscreenCond := 0
global gSidecarVisibleStrictCond := 0
global gExtBtnCond := 0
global gNewTabBtnCond := 0
global gClearSearchBtnCond := 0
global gMenuItemRootCond := 0
global gAuxOpenCond := 0
global gMenuItemCond := 0
global gCachedMenuPid := 0
global gMenuItemPidCond := 0
global gDumpTreeCond := 0

global LOG_MAX_BYTES := 262144 ; 256 KB
global LOG_RETAIN_LINES := 200

; ==============================================================================
; Public Entry Points
; ==============================================================================

ShowDiscreteTip(text := "Apertura in Back-Office Suite...") {
    try {
        CoordMode "ToolTip", "Screen"
        MonitorGetWorkArea(, &wl, &wt, &wr, &wb)
        x := Max(wl + 10, wr - 270)
        y := wt + 44
        ToolTip(text, x, y)
    } catch {
    }
}

HideDiscreteTip() {
    try {
        ToolTip()
    } catch {
    }
}

HandleOpenInSidecar(filePath, targetHwnd := 0) {
    tStart := QpcNow()
    cleanPath := Trim(filePath, ' `"')
    if (cleanPath = "") {
        LogMsg("WARN", "HandleOpenInSidecar: empty filePath.")
        return { ok: false, code: 1, status: "EMPTY_PATH", elapsedMs: 0 }
    }

    ShowDiscreteTip("Apertura in Back-Office Suite...")
    try {
        EnsureUiaInitialized()

        ; Fire async POST /api/navigate at t=0 concurrently with UIA checks/opening
        asyncNav := StartNavigateAsync(cleanPath)

        tUia0 := QpcNow()
        paneRes := EnsureSidecarPaneOpen(targetHwnd, true)
        uiaMs := Round(QpcElapsedMs(tUia0), 1)

        tHttp0 := QpcNow()
        navRes := FinishNavigateAsync(asyncNav, cleanPath)
        if (paneRes.HasProp("launched") && paneRes.launched && paneRes.ok) {
            navRes := NavigateSidecarHttp(cleanPath, 30000)
        }
        httpWaitMs := Round(QpcElapsedMs(tHttp0), 1)

        totalMs := Round(QpcElapsedMs(tStart), 1)
        hwndVal := paneRes.HasProp("hwnd") ? paneRes.hwnd : 0
        focusMs := paneRes.HasProp("focusMs") ? paneRes.focusMs : 0.0
        snapMs := paneRes.HasProp("snapMs") ? paneRes.snapMs : 0.0
        launchedVal := (paneRes.HasProp("launched") && paneRes.launched) ? 1 : 0
        LogMsg(
            (paneRes.ok && navRes.ok) ? "INFO" : "WARN",
            Format("HandleOpenInSidecar completed | paneStatus={1} paneOk={2} launched={3} hwnd={4} httpOk={5} httpStatus={6} focusMs={7} snapMs={8} uiaMs={9} httpWaitMs={10} elapsedMs={11}ms | path='{12}'",
                paneRes.status, paneRes.ok ? 1 : 0, launchedVal, hwndVal, navRes.ok ? 1 : 0, navRes.status, focusMs, snapMs, uiaMs, httpWaitMs, totalMs, cleanPath)
        )
        return { ok: (paneRes.ok && navRes.ok), pane: paneRes, nav: navRes, elapsedMs: totalMs }
    } finally {
        HideDiscreteTip()
    }
}

EnsureSidecarPaneOpen(targetHwnd := 0, allowLaunch := true) {
    global gTargetPid, gExtBtnCond
    tStart := QpcNow()
    EnsureUiaInitialized()

    tFocus0 := QpcNow()
    hwnd := FocusAntigravityWindow(targetHwnd)
    wasLaunched := false
    if ((!hwnd || !WinExist("ahk_id " hwnd)) && allowLaunch && targetHwnd = 0) {
        hwnd := LaunchOrWakeAntigravityAndWait(20000)
        wasLaunched := (hwnd != 0)
    }
    focusMs := Round(QpcElapsedMs(tFocus0), 1)
    if (!hwnd || !WinExist("ahk_id " hwnd)) {
        LogMsg("ERROR", "EnsureSidecarPaneOpen: Antigravity window not found (targetHwnd=" targetHwnd ", hwnd=0, allowLaunch=" (allowLaunch ? 1 : 0) ").")
        return { ok: false, code: 2, status: "NO_WINDOW", hwnd: 0, launched: false, focusMs: focusMs, snapMs: 0.0, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
    }

    try {
        gTargetPid := WinGetPID("ahk_id " hwnd)
    } catch {
        gTargetPid := 0
    }

    root := GetElementFromHandle(hwnd)
    if (!root) {
        LogMsg("ERROR", "EnsureSidecarPaneOpen: ElementFromHandle failed for hwnd=" hwnd)
        return { ok: false, code: 1, status: "NO_ROOT", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: 0.0, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
    }

    ; Fast-path: single strict FindFirst check before full 6-anchor snapshot
    if (IsSidecarVisibleStrictQuick(root)) {
        ms := Round(QpcElapsedMs(tStart), 1)
        LogMsg("INFO", "ALREADY_VISIBLE (fast FindFirst, hwnd=" hwnd ", elapsedMs=" ms "ms)")
        return { ok: true, code: 0, status: "ALREADY_VISIBLE", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: 0.0, elapsedMs: ms }
    }

    ; Warmup Chromium rapido: single-pass snapshot; poll up to 1500ms (15000ms after cold launch/wake)
    tSnap0 := QpcNow()
    snap := TakeUiSnapshot(root, hwnd)
    if (!snap.anyAnchor) {
        warmupMaxMs := wasLaunched ? 15000 : 1500
        LogMsg("INFO", "Chromium UIA snapshot empty at t=0 (hwnd=" hwnd ", launched=" (wasLaunched ? 1 : 0) "); polling up to " warmupMaxMs "ms.")
        tWarmStart := A_TickCount
        deadline := tWarmStart + warmupMaxMs
        while (!snap.anyAnchor && A_TickCount < deadline) {
            Sleep ((A_TickCount - tWarmStart) < 1500 ? 15 : 100)
            snap := TakeUiSnapshot(root, hwnd)
        }
        if (!snap.anyAnchor) {
            LogMsg("WARN", "Chromium UIA warmup timed out after " warmupMaxMs "ms (no anchor found, hwnd=" hwnd ").")
        } else if (wasLaunched) {
            ShowDiscreteTip("Apertura in Back-Office Suite...")
        }
    } else if (wasLaunched) {
        ShowDiscreteTip("Apertura in Back-Office Suite...")
    }
    if (wasLaunched && snap.anyAnchor && !snap.sidecarVisible) {
        ; After cold start / wake, Antigravity may mount the titlebar ('Toggle Side Panel')
        ; before restoring a previously-open Side Panel (or its Back-Office Document Suite tab).
        ; Poll briefly so we never prematurely toggle-close a restoring Side Panel.
        settleMaxMs := snap.auxOpen ? 500 : 1000
        tSettle0 := A_TickCount
        deadlineSettle := tSettle0 + settleMaxMs
        settleReason := "timeout"
        while (A_TickCount < deadlineSettle) {
            Sleep 40
            snap := TakeUiSnapshot(root, hwnd)
            if (snap.sidecarVisible) {
                settleReason := "sidecarVisible"
                break
            }
            if (snap.auxOpen) {
                if (snap.tabBtn) {
                    settleReason := "auxTabBtn"
                    break
                }
                if (settleMaxMs = 1000) {
                    settleMaxMs := 350
                    deadlineSettle := Min(deadlineSettle, A_TickCount + 350)
                }
                continue
            }
            if (snap.toggleBtn && GetExpandCollapseState(snap.toggleBtn) = 1) {
                settleReason := "toggleExpanded"
                break
            }
        }
        LogMsg("INFO", "Post-launch restore settle | reason=" settleReason " elapsedMs=" (A_TickCount - tSettle0) " sidecar=" (snap.sidecarVisible ? 1 : 0) " auxOpen=" (snap.auxOpen ? 1 : 0) " hasToggle=" (snap.toggleBtn ? 1 : 0) " (hwnd=" hwnd ").")
    }
    snapMs := Round(QpcElapsedMs(tSnap0), 1)

    maxAttempts := wasLaunched ? 3 : 2
    attempt := 0
    while (attempt < maxAttempts) {
        attempt += 1
        if (attempt > 1) {
            Sleep 250
            snap := TakeUiSnapshot(root, hwnd)
        }

        ; Step 1: Already active and visible
        if (snap.sidecarVisible) {
            ms := Round(QpcElapsedMs(tStart), 1)
            LogMsg("INFO", "ALREADY_VISIBLE (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
            return { ok: true, code: 0, status: "ALREADY_VISIBLE", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
        }

        ; Step 2: Aux Pane closed -> open it via Toggle Side Panel or Ctrl+Shift+B
        if (!snap.auxOpen && !snap.toggleBtn && wasLaunched) {
            tWaitToggle0 := A_TickCount
            deadlineToggle := tWaitToggle0 + 1500
            while (!snap.sidecarVisible && !snap.auxOpen && !snap.toggleBtn && A_TickCount < deadlineToggle) {
                Sleep 50
                snap := TakeUiSnapshot(root, hwnd)
            }
            if (snap.sidecarVisible || snap.auxOpen) {
                LogMsg("INFO", "Side Panel appeared while waiting for 'Toggle Side Panel' (elapsedMs=" (A_TickCount - tWaitToggle0) ", sidecar=" (snap.sidecarVisible ? 1 : 0) ", auxOpen=" (snap.auxOpen ? 1 : 0) ", attempt=" attempt "/" maxAttempts ", hwnd=" hwnd ").")
            }
        }
        auxJustOpened := false
        if (!snap.auxOpen) {
            auxJustOpened := true
            if (snap.toggleBtn) {
                ecs := GetExpandCollapseState(snap.toggleBtn)
                if (ecs = 1) {
                    LogMsg("INFO", "Aux Pane already expanded (ExpandCollapseState=1, attempt=" attempt "/" maxAttempts ", hwnd=" hwnd "); waiting for inner controls.")
                } else {
                    LogMsg("INFO", "Aux Pane closed; clicking 'Toggle Side Panel' (ExpandCollapseState=" ecs ", rect=" FormatElementRect(snap.toggleBtn) ", attempt=" attempt "/" maxAttempts ", hwnd=" hwnd ").")
                    if (DllCall("User32\GetForegroundWindow", "Ptr") != hwnd || DllCall("User32\IsIconic", "Ptr", hwnd, "Int")) {
                        FocusAntigravityWindow(hwnd)
                        WaitForForeground(hwnd, 80)
                    }
                    FastClickElement(snap.toggleBtn, hwnd, "Toggle Side Panel")
                }

                tAuxStart := A_TickCount
                auxWaitTimeoutMs := wasLaunched ? 3400 : 2800
                expandFallbackMs := wasLaunched ? 1100 : 550
                hotkeyFallbackMs := wasLaunched ? 2000 : 1200
                deadlineAux := tAuxStart + auxWaitTimeoutMs
                sentExpandFallback := (ecs = 1)
                sentFallback := (ecs = 1)
                while (A_TickCount < deadlineAux) {
                    Sleep 15
                    if (IsAuxPaneOpenFast(root)) {
                        snap := TakeUiSnapshot(root, hwnd)
                        if (snap.auxOpen)
                            break
                    }
                    curEcs := GetExpandCollapseState(snap.toggleBtn)
                    if (curEcs = 1) {
                        snap := TakeUiSnapshot(root, hwnd)
                        if (snap.auxOpen)
                            break
                    }
                    elapsedAux := A_TickCount - tAuxStart
                    if (!sentExpandFallback && curEcs != 1 && elapsedAux >= expandFallbackMs) {
                        sentExpandFallback := true
                        freshAux := TakeUiSnapshot(root, hwnd)
                        if (freshAux.sidecarVisible || freshAux.auxOpen) {
                            snap := freshAux
                            break
                        }
                        activeToggle := freshAux.toggleBtn ? freshAux.toggleBtn : snap.toggleBtn
                        if (GetExpandCollapseState(activeToggle) != 1 && TryExpandElement(activeToggle)) {
                            LogMsg("INFO", "Aux Pane still closed after " elapsedAux "ms (hwnd=" hwnd "); invoked UIA ExpandCollapsePattern.Expand() on 'Toggle Side Panel'.")
                        }
                    }
                    if (!sentFallback && elapsedAux >= hotkeyFallbackMs) {
                        freshAux := TakeUiSnapshot(root, hwnd)
                        if (freshAux.sidecarVisible || freshAux.auxOpen) {
                            snap := freshAux
                            break
                        }
                        activeToggle := freshAux.toggleBtn ? freshAux.toggleBtn : snap.toggleBtn
                        if (GetExpandCollapseState(activeToggle) != 1 && !IsAuxPaneOpenFast(root)) {
                            sentFallback := true
                            LogMsg("WARN", "Aux Pane still closed after " elapsedAux "ms (hwnd=" hwnd "); sending Ctrl+Shift+B fallback.")
                            if (DllCall("User32\GetForegroundWindow", "Ptr") != hwnd || DllCall("User32\IsIconic", "Ptr", hwnd, "Int")) {
                                FocusAntigravityWindow(hwnd)
                                WaitForForeground(hwnd, 80)
                            }
                            Send("^+b")
                            deadlineAux := Max(deadlineAux, A_TickCount + 1400)
                        } else {
                            sentFallback := true
                        }
                    }
                }
            } else {
                LogMsg("INFO", "'Toggle Side Panel' not found (Home view?, attempt=" attempt "/" maxAttempts ", hwnd=" hwnd "); sending Ctrl+Shift+B.")
                if (DllCall("User32\GetForegroundWindow", "Ptr") != hwnd || DllCall("User32\IsIconic", "Ptr", hwnd, "Int"))
                    FocusAntigravityWindow(hwnd)
                Send("^+b")
                deadlineAux := A_TickCount + 2800
                while (A_TickCount < deadlineAux) {
                    Sleep 15
                    if (IsAuxPaneOpenFast(root)) {
                        snap := TakeUiSnapshot(root, hwnd)
                        if (snap.auxOpen)
                            break
                    }
                }
            }

            if (!snap.auxOpen) {
                if (attempt < maxAttempts && wasLaunched) {
                    LogMsg("WARN", "Aux Pane open timed out on attempt " attempt "/" maxAttempts " (hwnd=" hwnd "); retrying.")
                    continue
                }
                LogMsg("ERROR", "Timed out waiting for Aux Pane to open (hwnd=" hwnd ").")
                DumpUiaTree(root, 200)
                return { ok: false, code: 3, status: "AUX_PANE_TIMEOUT", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
            }
        }

        ; Step 3: Aux Pane is open -> activate Back-Office Document Suite
        if (snap.sidecarVisible) {
            ms := Round(QpcElapsedMs(tStart), 1)
            LogMsg("INFO", "DONE_AFTER_OPEN (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
            return { ok: true, code: 0, status: "DONE_AFTER_OPEN", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
        }

        ; 3a: Tab button already in strip (exact match)
        if (snap.tabBtn) {
            LogMsg("INFO", "Found tab button 'Back-Office Document Suite' (rect=" FormatElementRect(snap.tabBtn) ", hwnd=" hwnd "); FastClickElement.")
            FastClickElement(snap.tabBtn, hwnd, "Tab Back-Office Document Suite")
            if (WaitUntilFast((*) => IsSidecarVisibleFast(root), 1500, 15)) {
                ms := Round(QpcElapsedMs(tStart), 1)
                LogMsg("INFO", "DONE_TAB_CLICK (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                return { ok: true, code: 0, status: "DONE_TAB_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
            }
            if (attempt < maxAttempts && wasLaunched) {
                LogMsg("WARN", "Clicked tab 'Back-Office Document Suite' timeout on attempt " attempt "/" maxAttempts " (hwnd=" hwnd "); retrying.")
                continue
            }
            LogMsg("ERROR", "Clicked tab 'Back-Office Document Suite' but pane did not become visible within 1500ms (hwnd=" hwnd ").")
            DumpUiaTree(root, 200)
            return { ok: false, code: 4, status: "TAB_CLICK_TIMEOUT", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
        }

        ; 3b: Ensure "Extensions" button is visible (clear search or activate "New tab" if needed)
        if (!snap.extBtn) {
            ntRes := ActivateNewTabForExtensions(root, snap, hwnd, auxJustOpened)
            if (!ntRes.ok) {
                if (attempt < maxAttempts && wasLaunched) {
                    LogMsg("WARN", "ActivateNewTabForExtensions failed (" ntRes.status ") on attempt " attempt "/" maxAttempts " (hwnd=" hwnd "); retrying.")
                    continue
                }
                DumpUiaTree(root, 200)
                return { ok: false, code: 4, status: ntRes.status, hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
            }
            snap.extBtn := ntRes.extEl
        }

        ; 3c: Click 'Plugins/Extensions' directly (stabilizing rect for BOTH when Aux Pane just opened)
        if ((auxJustOpened || wasLaunched) && snap.extBtn) {
            stabRes := WaitForStableAuxExtBtn(root, snap.extBtn, hwnd, 450, 35)
            if (stabRes.el)
                snap.extBtn := stabRes.el
        }
        extRcCheck := GetBoundingRectangle(snap.extBtn)
        if (!extRcCheck.ok || extRcCheck.width <= 0 || extRcCheck.height <= 0) {
            freshExt := FindAuxExtButton(root, hwnd)
            if (freshExt)
                snap.extBtn := freshExt
        }
        LogMsg("INFO", "Clicking '" GetElementName(snap.extBtn) "' button directly (rect=" FormatElementRect(snap.extBtn) ", attempt=" attempt "/" maxAttempts ", hwnd=" hwnd ").")
        FastClickElement(snap.extBtn, hwnd, "Plugins/Extensions")

        ; 3d: Poll MenuItem 'Back-Office Document Suite' every 25ms with rapid retries and early aux-closed restart
        menuItem := 0
        auxClosedDuringWait := false
        tMenuStart := A_TickCount
        if (wasLaunched) {
            maxMenuWaitMs := (attempt = 1) ? 2200 : ((attempt = 2) ? 3000 : 4500)
        } else {
            maxMenuWaitMs := (attempt = 1) ? 2800 : 2200
        }
        retriedExt1 := false
        retriedExt2 := false
        retriedExt3 := false
        while (true) {
            menuItem := FindMenuItemExactFast(root, "Back-Office Document Suite", hwnd)
            if (menuItem)
                break

            elapsedMenu := A_TickCount - tMenuStart
            if (elapsedMenu >= maxMenuWaitMs)
                break

            if (!retriedExt1 && elapsedMenu >= 320) {
                retriedExt1 := true
                freshSnap := TakeUiSnapshot(root, hwnd)
                if (freshSnap.sidecarVisible) {
                    ms := Round(QpcElapsedMs(tStart), 1)
                    LogMsg("INFO", "DONE_MENU_CLICK (sidecar already visible during poll, hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                    return { ok: true, code: 0, status: "DONE_MENU_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
                }
                if (freshSnap.tabBtn) {
                    FastClickElement(freshSnap.tabBtn, hwnd, "Tab Back-Office Document Suite (poll retry 1)")
                    if (WaitUntilFast((*) => IsSidecarVisibleFast(root), 1500, 15)) {
                        ms := Round(QpcElapsedMs(tStart), 1)
                        LogMsg("INFO", "DONE_TAB_CLICK (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                        return { ok: true, code: 0, status: "DONE_TAB_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
                    }
                }
                if (!freshSnap.auxOpen) {
                    LogMsg("WARN", "Aux Pane closed during MenuItem wait (elapsed=" elapsedMenu "ms, attempt=" attempt "/" maxAttempts ", hwnd=" hwnd "); restarting open sequence.")
                    auxClosedDuringWait := true
                    break
                }
                if (freshSnap.extBtn) {
                    snap.extBtn := freshSnap.extBtn
                    LogMsg("INFO", "MenuItem not found after " elapsedMenu "ms; rapid retry click 1 on 'Plugins/Extensions' (rect=" FormatElementRect(snap.extBtn) ", hwnd=" hwnd ").")
                    FastClickElement(snap.extBtn, hwnd, "Plugins/Extensions (rapid retry 1)")
                }
            } else if (!retriedExt2 && elapsedMenu >= 680) {
                retriedExt2 := true
                freshSnap := TakeUiSnapshot(root, hwnd)
                if (freshSnap.sidecarVisible) {
                    ms := Round(QpcElapsedMs(tStart), 1)
                    LogMsg("INFO", "DONE_MENU_CLICK (sidecar already visible during poll, hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                    return { ok: true, code: 0, status: "DONE_MENU_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
                }
                if (freshSnap.tabBtn) {
                    FastClickElement(freshSnap.tabBtn, hwnd, "Tab Back-Office Document Suite (poll retry 2)")
                    if (WaitUntilFast((*) => IsSidecarVisibleFast(root), 1500, 15)) {
                        ms := Round(QpcElapsedMs(tStart), 1)
                        LogMsg("INFO", "DONE_TAB_CLICK (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                        return { ok: true, code: 0, status: "DONE_TAB_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
                    }
                }
                if (!freshSnap.auxOpen) {
                    LogMsg("WARN", "Aux Pane closed during MenuItem wait (elapsed=" elapsedMenu "ms, attempt=" attempt "/" maxAttempts ", hwnd=" hwnd "); restarting open sequence.")
                    auxClosedDuringWait := true
                    break
                }
                if (freshSnap.extBtn) {
                    snap.extBtn := freshSnap.extBtn
                    LogMsg("INFO", "MenuItem not found after " elapsedMenu "ms; rapid retry click 2 on 'Plugins/Extensions' (rect=" FormatElementRect(snap.extBtn) ", hwnd=" hwnd ").")
                    FastClickElement(snap.extBtn, hwnd, "Plugins/Extensions (rapid retry 2)")
                }
            } else if (wasLaunched && !retriedExt3 && elapsedMenu >= 1350) {
                retriedExt3 := true
                freshSnap := TakeUiSnapshot(root, hwnd)
                if (freshSnap.sidecarVisible) {
                    ms := Round(QpcElapsedMs(tStart), 1)
                    LogMsg("INFO", "DONE_MENU_CLICK (sidecar already visible during poll, hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                    return { ok: true, code: 0, status: "DONE_MENU_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
                }
                if (freshSnap.tabBtn) {
                    FastClickElement(freshSnap.tabBtn, hwnd, "Tab Back-Office Document Suite (poll retry 3)")
                    if (WaitUntilFast((*) => IsSidecarVisibleFast(root), 1500, 15)) {
                        ms := Round(QpcElapsedMs(tStart), 1)
                        LogMsg("INFO", "DONE_TAB_CLICK (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
                        return { ok: true, code: 0, status: "DONE_TAB_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
                    }
                }
                if (!freshSnap.auxOpen) {
                    LogMsg("WARN", "Aux Pane closed during MenuItem wait (elapsed=" elapsedMenu "ms, attempt=" attempt "/" maxAttempts ", hwnd=" hwnd "); restarting open sequence.")
                    auxClosedDuringWait := true
                    break
                }
                if (freshSnap.extBtn) {
                    snap.extBtn := freshSnap.extBtn
                    LogMsg("INFO", "MenuItem not found after " elapsedMenu "ms; rapid retry click 3 on 'Plugins/Extensions' (rect=" FormatElementRect(snap.extBtn) ", hwnd=" hwnd ").")
                    FastClickElement(snap.extBtn, hwnd, "Plugins/Extensions (rapid retry 3)")
                }
            }

            Sleep 25
        }

        if (!menuItem) {
            if (attempt < maxAttempts) {
                if (!auxClosedDuringWait)
                    LogMsg("WARN", "MenuItem 'Back-Office Document Suite' not found on attempt " attempt "/" maxAttempts " (" maxMenuWaitMs "ms, hwnd=" hwnd "); retrying.")
                continue
            }
            LogMsg("ERROR", "Timed out waiting for MenuItem 'Back-Office Document Suite' (" maxMenuWaitMs "ms, hwnd=" hwnd ").")
            DumpUiaTree(root, 200)
            return { ok: false, code: 4, status: "MENU_ITEM_TIMEOUT", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
        }

        ; 3e: Click MenuItem directly
        LogMsg("INFO", "Clicking MenuItem 'Back-Office Document Suite' directly (rect=" FormatElementRect(menuItem) ", attempt=" attempt "/" maxAttempts ", hwnd=" hwnd ").")
        FastClickElement(menuItem, hwnd, "MenuItem Back-Office Document Suite")

        if (WaitUntilFast((*) => IsSidecarVisibleFast(root), 1500, 15)) {
            ms := Round(QpcElapsedMs(tStart), 1)
            LogMsg("INFO", "DONE_MENU_CLICK (hwnd=" hwnd ", attempt=" attempt "/" maxAttempts ", elapsedMs=" ms "ms)")
            return { ok: true, code: 0, status: "DONE_MENU_CLICK", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: ms }
        }

        if (attempt < maxAttempts && wasLaunched) {
            LogMsg("WARN", "Clicked MenuItem 'Back-Office Document Suite' timeout on attempt " attempt "/" maxAttempts " (hwnd=" hwnd "); retrying.")
            continue
        }
        LogMsg("ERROR", "Clicked MenuItem 'Back-Office Document Suite' but pane did not become visible within 1500ms (hwnd=" hwnd ").")
        DumpUiaTree(root, 200)
        return { ok: false, code: 5, status: "SIDECAR_SHOW_TIMEOUT", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
    }
    return { ok: false, code: 4, status: "MENU_ITEM_TIMEOUT", hwnd: hwnd, launched: wasLaunched, focusMs: focusMs, snapMs: snapMs, elapsedMs: Round(QpcElapsedMs(tStart), 1) }
}

; ==============================================================================
; WinHTTP Navigate Client (:3016/api/navigate)
; ==============================================================================

StartNavigateAsync(filePath, keepPendingMs := 60000) {
    body := '{"path":"' JsonEscape(filePath) '","persistPending":true,"alwaysKeepPendingMs":' Integer(keepPendingMs) '}'
    try {
        req := ComObject("WinHttp.WinHttpRequest.5.1")
        req.SetTimeouts(1000, 1000, 2000, 2000)
        req.Open("POST", "http://127.0.0.1:3016/api/navigate", true)
        req.SetRequestHeader("Content-Type", "application/json; charset=utf-8")
        req.Send(body)
        return { req: req, body: body, startErr: "" }
    } catch as err {
        return { req: 0, body: body, startErr: err.Message }
    }
}

FinishNavigateAsync(asyncState, filePath) {
    body := (IsObject(asyncState) && asyncState.HasProp("body"))
        ? asyncState.body
        : '{"path":"' JsonEscape(filePath) '","persistPending":true}'
    res := { ok: false, status: 0, body: "", error: "" }

    if (IsObject(asyncState) && asyncState.req) {
        try {
            req := asyncState.req
            if (req.WaitForResponse(2)) {
                status := req.Status
                respText := ""
                try {
                    respText := req.ResponseText
                } catch {
                }
                if (status >= 200 && status < 300) {
                    return { ok: true, status: status, body: respText, error: "" }
                }
                res := { ok: false, status: status, body: respText, error: "HTTP " status }
            } else {
                try req.Abort()
                res := { ok: false, status: 0, body: "", error: "WaitForResponse timeout" }
            }
        } catch as err {
            res := { ok: false, status: 0, body: "", error: err.Message }
        }
    } else {
        errMsg := (IsObject(asyncState) && asyncState.HasProp("startErr") && asyncState.startErr != "")
            ? asyncState.startErr
            : "Async request not started"
        res := { ok: false, status: 0, body: "", error: errMsg }
    }

    LogMsg("WARN", "Async POST /api/navigate failed (" res.error "); attempting hidden start of AntigravityWordServer.")
    StartSidecarTaskHidden()

    ; Poll /api/list-docs every 150ms up to 3000ms
    deadline := A_TickCount + 3000
    ready := false
    while (A_TickCount < deadline) {
        if (ProbeSidecarAlive()) {
            ready := true
            break
        }
        Sleep 150
    }

    if (!ready) {
        LogMsg("ERROR", "Sidecar :3016 did not respond on /api/list-docs within 3000ms.")
        return { ok: false, status: 0, body: "", error: "Sidecar offline after 3000ms" }
    }

    return TryPostNavigate(body)
}

NavigateSidecarHttp(filePath, keepPendingMs := 45000) {
    body := '{"path":"' JsonEscape(filePath) '","persistPending":true,"alwaysKeepPendingMs":' Integer(keepPendingMs) '}'
    res := TryPostNavigate(body)
    if (res.ok) {
        return res
    }

    LogMsg("WARN", "POST /api/navigate failed (" res.error "); attempting hidden start of AntigravityWordServer.")
    StartSidecarTaskHidden()

    ; Poll /api/list-docs every 150ms up to 3000ms
    deadline := A_TickCount + 3000
    ready := false
    while (A_TickCount < deadline) {
        if (ProbeSidecarAlive()) {
            ready := true
            break
        }
        Sleep 150
    }

    if (!ready) {
        LogMsg("ERROR", "Sidecar :3016 did not respond on /api/list-docs within 3000ms.")
        return { ok: false, status: 0, body: "", error: "Sidecar offline after 3000ms" }
    }

    return TryPostNavigate(body)
}

TryPostNavigate(jsonBody) {
    try {
        req := ComObject("WinHttp.WinHttpRequest.5.1")
        req.SetTimeouts(1000, 1000, 2000, 2000)
        req.Open("POST", "http://127.0.0.1:3016/api/navigate", false)
        req.SetRequestHeader("Content-Type", "application/json; charset=utf-8")
        req.Send(jsonBody)
        status := req.Status
        respText := ""
        try {
            respText := req.ResponseText
        } catch {
        }
        if (status >= 200 && status < 300) {
            return { ok: true, status: status, body: respText, error: "" }
        }
        return { ok: false, status: status, body: respText, error: "HTTP " status }
    } catch as err {
        return { ok: false, status: 0, body: "", error: err.Message }
    }
}

ProbeSidecarAlive() {
    try {
        req := ComObject("WinHttp.WinHttpRequest.5.1")
        req.SetTimeouts(300, 300, 500, 500)
        req.Open("GET", "http://127.0.0.1:3016/api/list-docs", false)
        req.Send()
        return (req.Status >= 200 && req.Status < 300)
    } catch {
        return false
    }
}

StartSidecarTaskHidden() {
    try {
        RunWait('schtasks.exe /run /tn "AntigravityWordServer"', , "Hide")
        return
    } catch {
    }
    ; Fallback relative to repo layout (zero-VBS)
    pywCandidate := A_ScriptDir "\..\docx_preview_sidecar\launch_hidden.pyw"
    if (FileExist(pywCandidate)) {
        try {
            Run('pythonw.exe "' pywCandidate '"', A_ScriptDir "\..\docx_preview_sidecar", "Hide")
            return
        } catch {
            try {
                Run('python.exe "' pywCandidate '"', A_ScriptDir "\..\docx_preview_sidecar", "Hide")
                return
            } catch {
            }
        }
    }
    cmdCandidate := A_ScriptDir "\..\docx_preview_sidecar\launch_server.cmd"
    if (FileExist(cmdCandidate)) {
        try {
            Run('cmd.exe /c "' cmdCandidate '"', A_ScriptDir "\..\docx_preview_sidecar", "Hide")
        } catch {
        }
    }
}

JsonEscape(str) {
    s := str
    s := StrReplace(s, "\", "\\")
    s := StrReplace(s, '"', '\"')
    s := StrReplace(s, "`r", "\r")
    s := StrReplace(s, "`n", "\n")
    s := StrReplace(s, "`t", "\t")
    s := StrReplace(s, "`b", "\b")
    s := StrReplace(s, "`f", "\f")
    return s
}

; ==============================================================================
; Win32 Focus & Window Resolution (mirrors send_to_sidecar.ps1)
; ==============================================================================

ResolveAntigravityExePath() {
    localAppData := EnvGet("LOCALAPPDATA")
    if (localAppData != "") {
        for rel in ["\Programs\antigravity\Antigravity.exe", "\Antigravity\Antigravity.exe"] {
            cand := localAppData rel
            if (FileExist(cand))
                return cand
        }
    }

    programFiles := EnvGet("ProgramFiles")
    if (programFiles != "") {
        cand := programFiles "\Antigravity\Antigravity.exe"
        if (FileExist(cand))
            return cand
    }

    pid := ProcessExist("Antigravity.exe")
    if (pid > 0) {
        try {
            p := ProcessGetPath(pid)
            if (p != "" && FileExist(p))
                return p
        } catch {
        }
    }

    pathEnv := EnvGet("PATH")
    if (pathEnv != "") {
        for dir in StrSplit(pathEnv, ";") {
            cleanDir := RTrim(Trim(dir, ' "'), "\/")
            if (cleanDir = "")
                continue
            cand := cleanDir "\Antigravity.exe"
            if (FileExist(cand))
                return cand
        }
    }

    return ""
}

LaunchOrWakeAntigravityAndWait(maxWaitMs := 20000) {
    exePath := ResolveAntigravityExePath()
    if (exePath = "") {
        LogMsg("ERROR", "LaunchOrWakeAntigravityAndWait: Antigravity.exe not found.")
        return 0
    }

    mode := (ProcessExist("Antigravity.exe") > 0) ? "wake_background" : "cold_start"
    LogMsg("INFO", "LaunchOrWakeAntigravityAndWait: mode=" mode " exe='" exePath "' maxWaitMs=" maxWaitMs)
    ShowDiscreteTip("Avvio Antigravity...")

    t0 := QpcNow()
    try {
        DllCall("User32\AllowSetForegroundWindow", "Int", -1) ; ASFW_ANY
        Run('"' exePath '"')
    } catch as err {
        LogMsg("ERROR", "LaunchOrWakeAntigravityAndWait: Run failed (" err.Message ").")
        return 0
    }

    deadline := A_TickCount + maxWaitMs
    while (A_TickCount < deadline) {
        Sleep 150
        hwnd := FindBestAntigravityWindow()
        if (hwnd && DllCall("User32\IsWindowVisible", "Ptr", hwnd, "Int")) {
            wx := 0, wy := 0, ww := 0, wh := 0
            try WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " hwnd)
            if (ww > 100 && wh > 100) {
                FocusAntigravityWindow(hwnd)
                LogMsg("INFO", "LaunchOrWakeAntigravityAndWait: window ready (mode=" mode ", hwnd=" hwnd ", elapsedMs=" Round(QpcElapsedMs(t0), 1) "ms).")
                return hwnd
            }
        }
    }

    LogMsg("WARN", "LaunchOrWakeAntigravityAndWait: timed out after " maxWaitMs "ms (mode=" mode ").")
    return 0
}

ResolveTargetHwnd(hwndArg := 0) {
    if (hwndArg > 0) {
        if (WinExist("ahk_id " hwndArg))
            return hwndArg
        return 0
    }

    ; Ultra-fast foreground check (< 0.5ms) avoids enumerating 17+ Antigravity processes
    fg := DllCall("User32\GetForegroundWindow", "Ptr")
    if (fg && DllCall("User32\IsWindowVisible", "Ptr", fg, "Int") && !DllCall("User32\IsIconic", "Ptr", fg, "Int")) {
        try {
            if (WinGetProcessName("ahk_id " fg) == "Antigravity.exe" && WinGetClass("ahk_id " fg) == "Chrome_WidgetWin_1")
                return fg
        } catch {
        }
    }

    bestHwnd := FindBestAntigravityWindow()
    if (bestHwnd)
        return bestHwnd
    return 0
}

FindBestAntigravityWindow() {
    bestHwnd := 0
    bestScore := -1
    bestArea := -1

    list := WinGetList("ahk_exe Antigravity.exe")
    for id in list {
        try {
            if (!DllCall("User32\IsWindowVisible", "Ptr", id, "Int"))
                continue

            isIconic := DllCall("User32\IsIconic", "Ptr", id, "Int") != 0
            WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " id)
            if ((ww <= 0 || wh <= 0) && !isIconic)
                continue

            cls := ""
            try cls := WinGetClass("ahk_id " id)
            titleLen := DllCall("User32\GetWindowTextLengthW", "Ptr", id, "Int")

            score := 0
            if (cls = "Chrome_WidgetWin_1")
                score += 1000
            if (titleLen > 0)
                score += 100
            if (!isIconic)
                score += 10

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

WaitForForeground(hwnd, maxWaitMs := 80) {
    if (!hwnd)
        return false
    if (DllCall("User32\GetForegroundWindow", "Ptr") = hwnd)
        return true
    deadline := A_TickCount + maxWaitMs
    while (A_TickCount < deadline) {
        Sleep 10
        if (DllCall("User32\GetForegroundWindow", "Ptr") = hwnd)
            return true
    }
    return (DllCall("User32\GetForegroundWindow", "Ptr") = hwnd)
}

FocusAntigravityWindow(targetHwnd := 0) {
    if (targetHwnd > 0) {
        fgQuick := DllCall("User32\GetForegroundWindow", "Ptr")
        if (fgQuick = targetHwnd && !DllCall("User32\IsIconic", "Ptr", targetHwnd, "Int"))
            return targetHwnd
    }

    hwnd := ResolveTargetHwnd(targetHwnd)
    if (!hwnd)
        return 0

    try {
        if (DllCall("User32\IsIconic", "Ptr", hwnd, "Int")) {
            DllCall("User32\ShowWindow", "Ptr", hwnd, "Int", 9) ; SW_RESTORE
        }

        fgHwnd := DllCall("User32\GetForegroundWindow", "Ptr")
        if (fgHwnd = hwnd)
            return hwnd

        DllCall("User32\AllowSetForegroundWindow", "Int", -1) ; ASFW_ANY

        currTid := DllCall("Kernel32\GetCurrentThreadId", "UInt")
        fgPid := 0
        fgTid := fgHwnd ? DllCall("User32\GetWindowThreadProcessId", "Ptr", fgHwnd, "UInt*", &fgPid, "UInt") : 0
        targetPid := 0
        targetTid := DllCall("User32\GetWindowThreadProcessId", "Ptr", hwnd, "UInt*", &targetPid, "UInt")

        attachedFg := false
        attachedTarget := false
        try {
            if (fgTid != 0 && fgTid != currTid)
                attachedFg := DllCall("User32\AttachThreadInput", "UInt", currTid, "UInt", fgTid, "Int", 1, "Int") != 0
            if (targetTid != 0 && targetTid != currTid && targetTid != fgTid)
                attachedTarget := DllCall("User32\AttachThreadInput", "UInt", currTid, "UInt", targetTid, "Int", 1, "Int") != 0

            ; Unlock LockSetForegroundWindow via VK_MENU extended down/up
            DllCall("User32\keybd_event", "UChar", 0x12, "UChar", 0, "UInt", 0x0001, "UPtr", 0)
            DllCall("User32\keybd_event", "UChar", 0x12, "UChar", 0, "UInt", 0x0003, "UPtr", 0)

            ; Toggle TOPMOST -> NOTOPMOST to force z-order above Explorer
            swpFlags := 0x0043 ; SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
            DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", -1, "Int", 0, "Int", 0, "Int", 0, "Int", 0, "UInt", swpFlags)
            DllCall("User32\SetWindowPos", "Ptr", hwnd, "Ptr", -2, "Int", 0, "Int", 0, "Int", 0, "Int", 0, "UInt", swpFlags)

            DllCall("User32\BringWindowToTop", "Ptr", hwnd)
            DllCall("User32\SetForegroundWindow", "Ptr", hwnd)
            DllCall("User32\SetFocus", "Ptr", hwnd)
        } finally {
            if (attachedTarget)
                DllCall("User32\AttachThreadInput", "UInt", currTid, "UInt", targetTid, "Int", 0)
            if (attachedFg)
                DllCall("User32\AttachThreadInput", "UInt", currTid, "UInt", fgTid, "Int", 0)
        }

        if (!WaitForForeground(hwnd, 40)) {
            try WinActivate("ahk_id " hwnd)
            if (!WaitForForeground(hwnd, 40)) {
                actualFg := DllCall("User32\GetForegroundWindow", "Ptr")
                LogMsg("WARN", "FocusAntigravityWindow: hwnd=" hwnd " not foreground after 80ms (actualFg=" actualFg ").")
            }
        }
    } catch as err {
        LogMsg("WARN", "FocusAntigravityWindow error (hwnd=" hwnd "): " err.Message)
    }
    return hwnd
}

; ==============================================================================
; Single-Pass UIA Snapshot & Cached Conditions
; ==============================================================================

EnsureUiaInitialized() {
    global gUia, UIA_CLSID, UIA_IID
    global gSnapshotCond, gSidecarVisibleCond, gMenuItemCond
    global gIsOnscreenCond, gSidecarVisibleStrictCond, gExtBtnCond, gNewTabBtnCond, gClearSearchBtnCond, gMenuItemRootCond, gAuxOpenCond, gDumpTreeCond
    global UIA_NamePropertyId, UIA_ControlTypePropertyId, UIA_IsOffscreenPropertyId
    global UIA_ButtonControlTypeId, UIA_EditControlTypeId, UIA_MenuItemControlTypeId
    global UIA_GroupControlTypeId, UIA_DocumentControlTypeId, UIA_PaneControlTypeId

    if (!gUia) {
        gUia := ComObject(UIA_CLSID, UIA_IID)
    }

    if (!gIsOnscreenCond) {
        gIsOnscreenCond := CreateBoolPropertyCondition(UIA_IsOffscreenPropertyId, false)
    }

    if (!gSnapshotCond) {
        gSidecarVisibleCond := CreateNameOrCondition([
            "Back-Office Document Suite",
            "Sidecar View",
            "Vista sidecar"
        ])
        otherAnchorsCond := CreateNameOrCondition([
            "Toggle Side Panel",
            "Attiva/disattiva riquadro laterale",
            "New Tab",
            "Nuova scheda",
            "Extensions",
            "Estensioni",
            "Plugins",
            "Plugin",
            "Search for content to open",
            "Cerca contenuti da aprire",
            "Search tabs, files and more",
            "Cerca schede, file e altro",
            "Clear search",
            "Cancella ricerca"
        ])
        gSnapshotCond := CreateOrCondition(gSidecarVisibleCond, otherAnchorsCond)
    }

    if (!gMenuItemCond) {
        ctMenu := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_MenuItemControlTypeId)
        ctBtnItem := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        nmSuite := CreateStringPropertyCondition(UIA_NamePropertyId, "Back-Office Document Suite")
        gMenuItemCond := CreateAndCondition(CreateOrCondition(ctMenu, ctBtnItem), nmSuite)
    }

    if (!gSidecarVisibleStrictCond) {
        ctDoc := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_DocumentControlTypeId)
        ctGrp := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_GroupControlTypeId)
        ctPane := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_PaneControlTypeId)
        ctVisibleTypes := CreateOrCondition(CreateOrCondition(ctDoc, ctGrp), ctPane)
        gSidecarVisibleStrictCond := CreateAndCondition(
            CreateAndCondition(gSidecarVisibleCond, ctVisibleTypes),
            gIsOnscreenCond
        )
    }

    if (!gExtBtnCond) {
        ctBtn := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        nmExtAll := CreateNameOrCondition(["Extensions", "Estensioni", "Plugins", "Plugin"])
        gExtBtnCond := CreateAndCondition(CreateAndCondition(ctBtn, nmExtAll), gIsOnscreenCond)
    }

    if (!gNewTabBtnCond) {
        ctBtn := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        nmNewTab := CreateNameOrCondition(["New Tab", "Nuova scheda"])
        gNewTabBtnCond := CreateAndCondition(CreateAndCondition(ctBtn, nmNewTab), gIsOnscreenCond)
    }

    if (!gClearSearchBtnCond) {
        ctBtn := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        nmClear := CreateNameOrCondition(["Clear search", "Cancella ricerca"])
        gClearSearchBtnCond := CreateAndCondition(CreateAndCondition(ctBtn, nmClear), gIsOnscreenCond)
    }

    if (!gMenuItemRootCond) {
        gMenuItemRootCond := CreateAndCondition(gMenuItemCond, gIsOnscreenCond)
    }

    if (!gAuxOpenCond) {
        ctBtn := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        ctEdit := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_EditControlTypeId)
        ; Do NOT include "Plugins"/"Plugin" here because IsAuxPaneOpenFast runs FindFirst
        ; without IsRightSideAuxRect and would false-positive on the left sidebar.
        btnNames := CreateNameOrCondition([
            "New Tab",
            "Nuova scheda",
            "Extensions",
            "Estensioni",
            "Back-Office Document Suite",
            "Clear search",
            "Cancella ricerca"
        ])
        searchNames := CreateNameOrCondition([
            "Search for content to open",
            "Cerca contenuti da aprire",
            "Search tabs, files and more",
            "Cerca schede, file e altro"
        ])
        btnCond := CreateAndCondition(ctBtn, btnNames)
        editCond := CreateAndCondition(ctEdit, searchNames)
        auxControls := CreateAndCondition(CreateOrCondition(btnCond, editCond), gIsOnscreenCond)
        gAuxOpenCond := CreateOrCondition(gSidecarVisibleStrictCond, auxControls)
    }

    if (!gDumpTreeCond) {
        ctBtn  := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_ButtonControlTypeId)
        ctEdit := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_EditControlTypeId)
        ctMenu := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_MenuItemControlTypeId)
        ctGrp  := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_GroupControlTypeId)
        ctDoc  := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_DocumentControlTypeId)
        ctPane := CreateIntPropertyCondition(UIA_ControlTypePropertyId, UIA_PaneControlTypeId)
        ctTypes := CreateOrCondition(
            CreateOrCondition(CreateOrCondition(ctBtn, ctEdit), ctMenu),
            CreateOrCondition(CreateOrCondition(ctGrp, ctDoc), ctPane)
        )
        gDumpTreeCond := CreateAndCondition(ctTypes, gIsOnscreenCond)
    }
}

GetMenuItemPidCond(pid) {
    global gCachedMenuPid, gMenuItemPidCond, gMenuItemRootCond, UIA_ProcessIdPropertyId
    if (pid <= 0 || !gMenuItemRootCond)
        return 0
    if (gCachedMenuPid != pid || !gMenuItemPidCond) {
        condPid := CreateIntPropertyCondition(UIA_ProcessIdPropertyId, pid)
        gMenuItemPidCond := CreateAndCondition(gMenuItemRootCond, condPid)
        gCachedMenuPid := pid
    }
    return gMenuItemPidCond
}

FormatElementRect(el) {
    rc := GetBoundingRectangle(el)
    return rc.ok ? Format("{:.0f},{:.0f},{:.0f}x{:.0f}", rc.left, rc.top, rc.width, rc.height) : "none"
}

IsBackOfficeSuiteName(nm) {
    return (StrLower(Trim(nm)) == "back-office document suite")
}

IsSidecarViewName(nm) {
    n := StrLower(Trim(nm))
    return (n == "back-office document suite" || n == "sidecar view" || n == "vista sidecar")
}

IsToggleSidePanelName(nm) {
    n := StrLower(Trim(nm))
    return (n == "toggle side panel" || n == "attiva/disattiva riquadro laterale")
}

IsNewTabName(nm) {
    n := StrLower(Trim(nm))
    return (n == "new tab" || n == "nuova scheda")
}

IsExtensionsName(nm) {
    n := StrLower(Trim(nm))
    return (n == "extensions" || n == "estensioni")
}

IsPluginsName(nm) {
    n := StrLower(Trim(nm))
    return (n == "plugins" || n == "plugin")
}

IsClearSearchName(nm) {
    n := StrLower(Trim(nm))
    return (n == "clear search" || n == "cancella ricerca")
}

IsSidePanelSearchName(nm) {
    n := StrLower(Trim(nm))
    return (n == "search for content to open" || n == "cerca contenuti da aprire"
        || n == "search tabs, files and more" || n == "cerca schede, file e altro")
}

IsRightSideAuxRect(rc, hwnd := 0) {
    if (!rc.ok)
        return false
    if (hwnd = 0)
        return true
    wx := 0, wy := 0, ww := 0, wh := 0
    try {
        WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " hwnd)
    } catch {
        return true
    }
    if (ww > 750)
        return (rc.left >= wx + 315)
    return true
}

FindAuxExtButton(root, hwnd := 0) {
    global gExtBtnCond
    if (!root || !gExtBtnCond)
        return 0
    bestEl := 0
    bestLeft := -1000000.0
    matches := FindAll(root, gExtBtnCond)
    for item in matches {
        if (GetIsOffscreen(item))
            continue
        nm := GetElementName(item)
        rc := GetBoundingRectangle(item)
        if (!rc.ok || rc.width <= 0 || rc.height <= 0)
            continue
        if (IsExtensionsName(nm) || (IsPluginsName(nm) && rc.width >= 140 && IsRightSideAuxRect(rc, hwnd))) {
            if (!bestEl || rc.left > bestLeft) {
                bestEl := item
                bestLeft := rc.left
            }
        }
    }
    return bestEl
}

TakeUiSnapshot(root, hwnd := 0) {
    global gSnapshotCond
    global UIA_ButtonControlTypeId, UIA_EditControlTypeId, UIA_MenuItemControlTypeId
    global UIA_GroupControlTypeId, UIA_DocumentControlTypeId, UIA_PaneControlTypeId

    snap := {
        anyAnchor: false,
        sidecarVisible: false,
        tabBtn: 0,
        toggleBtn: 0,
        newTabBtn: 0,
        extBtn: 0,
        clearSearchBtn: 0,
        searchEdit: 0,
        menuItem: 0,
        auxOpen: false
    }
    bestExtLeft := -1000000.0

    matches := FindAll(root, gSnapshotCond)

    for el in matches {
        if (GetIsOffscreen(el))
            continue

        nm := GetElementName(el)
        ct := GetElementControlType(el)
        rc := GetBoundingRectangle(el)
        if (!rc.ok || rc.width <= 0 || rc.height <= 0)
            continue

        if ((ct = UIA_DocumentControlTypeId || ct = UIA_GroupControlTypeId || ct = UIA_PaneControlTypeId)
            && IsSidecarViewName(nm)
            && rc.width > 20 && rc.height > 20) {
            snap.sidecarVisible := true
        } else if (ct = UIA_ButtonControlTypeId) {
            if (IsBackOfficeSuiteName(nm) && !snap.tabBtn)
                snap.tabBtn := el
            else if (IsToggleSidePanelName(nm) && !snap.toggleBtn)
                snap.toggleBtn := el
            else if (IsNewTabName(nm) && !snap.newTabBtn)
                snap.newTabBtn := el
            else if (IsExtensionsName(nm) || (IsPluginsName(nm) && rc.width >= 140 && IsRightSideAuxRect(rc, hwnd))) {
                if (!snap.extBtn || rc.left > bestExtLeft) {
                    snap.extBtn := el
                    bestExtLeft := rc.left
                }
            }
            else if (IsClearSearchName(nm) && !snap.clearSearchBtn)
                snap.clearSearchBtn := el
        } else if (ct = UIA_EditControlTypeId) {
            if (IsSidePanelSearchName(nm) && !snap.searchEdit)
                snap.searchEdit := el
        } else if (ct = UIA_MenuItemControlTypeId) {
            if (IsBackOfficeSuiteName(nm) && !snap.menuItem)
                snap.menuItem := el
        }
    }

    snap.auxOpen := (snap.newTabBtn != 0 || snap.extBtn != 0 || snap.clearSearchBtn != 0 || snap.tabBtn != 0 || snap.searchEdit != 0 || snap.sidecarVisible)
    snap.anyAnchor := (snap.sidecarVisible || snap.auxOpen || snap.toggleBtn != 0)
    return snap
}

IsSidecarVisibleStrictQuick(root) {
    global gSidecarVisibleStrictCond
    el := FindFirst(root, gSidecarVisibleStrictCond)
    if (!el)
        return false
    if (GetIsOffscreen(el))
        return false
    rc := GetBoundingRectangle(el)
    return (rc.ok && rc.width > 20 && rc.height > 20)
}

IsAuxPaneOpenFast(root) {
    global gAuxOpenCond
    global UIA_DocumentControlTypeId, UIA_GroupControlTypeId, UIA_PaneControlTypeId

    el := FindFirst(root, gAuxOpenCond)
    if (!el)
        return false

    if (!GetIsOffscreen(el)) {
        rc := GetBoundingRectangle(el)
        if (rc.ok) {
            ct := GetElementControlType(el)
            if (ct = UIA_DocumentControlTypeId || ct = UIA_GroupControlTypeId || ct = UIA_PaneControlTypeId) {
                if (rc.width > 20 && rc.height > 20)
                    return true
            } else if (rc.width > 0 && rc.height > 0) {
                return true
            }
        }
    }
    return TakeUiSnapshot(root).auxOpen
}

FindVisibleButtonStrict(root, cond) {
    el := FindFirst(root, cond)
    if (!el)
        return 0
    if (!GetIsOffscreen(el)) {
        rc := GetBoundingRectangle(el)
        if (rc.ok && rc.width > 0 && rc.height > 0)
            return el
    }
    matches := FindAll(root, cond)
    for item in matches {
        if (GetIsOffscreen(item))
            continue
        rc2 := GetBoundingRectangle(item)
        if (rc2.ok && rc2.width > 0 && rc2.height > 0)
            return item
    }
    return 0
}

IsSidecarVisibleFast(root) {
    global gSidecarVisibleStrictCond
    global UIA_DocumentControlTypeId, UIA_GroupControlTypeId, UIA_PaneControlTypeId

    el := FindFirst(root, gSidecarVisibleStrictCond)
    if (!el)
        return false

    if (!GetIsOffscreen(el)) {
        rc := GetBoundingRectangle(el)
        if (rc.ok && rc.width > 20 && rc.height > 20)
            return true
    }

    matches := FindAll(root, gSidecarVisibleStrictCond)
    for item in matches {
        ct := GetElementControlType(item)
        if (ct != UIA_DocumentControlTypeId && ct != UIA_GroupControlTypeId && ct != UIA_PaneControlTypeId)
            continue
        nm := GetElementName(item)
        if (!IsSidecarViewName(nm))
            continue
        if (GetIsOffscreen(item))
            continue
        rc2 := GetBoundingRectangle(item)
        if (rc2.ok && rc2.width > 20 && rc2.height > 20)
            return true
    }
    return false
}

IsValidMenuItemElement(el, exactName) {
    if (!el)
        return false
    if (GetElementName(el) != exactName)
        return false
    if (GetIsOffscreen(el))
        return false
    rc := GetBoundingRectangle(el)
    return (rc.ok && rc.width > 0 && rc.height > 0)
}

FindMenuItemExactFast(root, exactName, mainHwnd := 0) {
    global gMenuItemRootCond, gMenuItemCond, gTargetPid, UIA_ProcessIdPropertyId

    cond := (exactName == "Back-Office Document Suite" && gMenuItemRootCond) ? gMenuItemRootCond : gMenuItemCond

    ; 1) Top-level popup windows belonging to gTargetPid (< 5ms)
    if (gTargetPid > 0) {
        try {
            popups := WinGetList("ahk_pid " gTargetPid)
            for popHwnd in popups {
                if (popHwnd = mainHwnd)
                    continue
                if (!DllCall("User32\IsWindowVisible", "Ptr", popHwnd, "Int"))
                    continue
                popEl := GetElementFromHandle(popHwnd)
                if (!popEl)
                    continue
                el := FindFirst(popEl, cond)
                if (IsValidMenuItemElement(el, exactName))
                    return el
            }
        } catch {
        }
    }

    ; 2) FindFirst on Antigravity main window root
    elRoot := FindFirst(root, cond)
    if (IsValidMenuItemElement(elRoot, exactName))
        return elRoot

    ; 3) PID-filtered desktop fallback via FindFirst
    if (gTargetPid > 0) {
        desktop := GetRootDesktopElement()
        pidCond := (exactName == "Back-Office Document Suite")
            ? GetMenuItemPidCond(gTargetPid)
            : CreateAndCondition(cond, CreateIntPropertyCondition(UIA_ProcessIdPropertyId, gTargetPid))
        if (desktop && pidCond) {
            elDesk := FindFirst(desktop, pidCond)
            if (IsValidMenuItemElement(elDesk, exactName))
                return elDesk
        }
    }
    return 0
}

FastClickElement(el, targetHwnd, label := "") {
    rc := GetBoundingRectangle(el)
    if (!rc.ok || rc.width <= 0 || rc.height <= 0) {
        LogMsg("ERROR", "FastClickElement invalid BoundingRectangle for '" label "'.")
        return false
    }

    cx := Round(rc.left + rc.width / 2.0)
    cy := Round(rc.top + rc.height / 2.0)
    return FastClickPoint(cx, cy, targetHwnd)
}

FastClickPoint(cx, cy, targetHwnd) {
    if (A_MouseDelay != -1)
        SetMouseDelay(-1)
    CoordMode "Mouse", "Screen"
    pt := Buffer(8, 0)
    hasOrigCursor := DllCall("User32\GetCursorPos", "Ptr", pt.Ptr, "Int") != 0
    origX := hasOrigCursor ? NumGet(pt, 0, "Int") : 0
    origY := hasOrigCursor ? NumGet(pt, 4, "Int") : 0

    activeHwnd := DllCall("User32\GetForegroundWindow", "Ptr")
    if (activeHwnd != targetHwnd) {
        activeClass := ""
        try activeClass := activeHwnd ? WinGetClass("ahk_id " activeHwnd) : ""
        if (activeClass != "#32768") {
            FocusAntigravityWindow(targetHwnd)
            WaitForForeground(targetHwnd, 80)
            Sleep 15
        }
    }

    MouseMove cx, cy, 0
    Click "Left"
    if (hasOrigCursor) {
        Sleep 10
        MouseMove origX, origY, 0
    }
    return true
}

TryInvokeElement(el) {
    if (!el)
        return false
    try {
        patPtr := 0
        if (ComCall(16, el, "Int", 10000, "Ptr*", &patPtr) = 0 && patPtr) {
            unk := ComValue(13, patPtr)
            invPat := ComObjQuery(unk, "{fb377fbe-8ea6-46d5-9c73-6499642d3059}")
            if (invPat) {
                hr := ComCall(3, invPat) ; Invoke()
                return (hr = 0)
            }
        }
    } catch {
    }
    return false
}

TryExpandElement(el) {
    if (!el)
        return false
    try {
        patPtr := 0
        if (ComCall(16, el, "Int", 10005, "Ptr*", &patPtr) = 0 && patPtr) {
            unk := ComValue(13, patPtr)
            expPat := ComObjQuery(unk, "{619be086-1f4e-4ee4-bafa-210128738730}")
            if (expPat) {
                hr := ComCall(3, expPat) ; Expand()
                return (hr = 0)
            }
        }
    } catch {
    }
    return false
}

RectsEqualPx(r1, r2) {
    if (!r1.ok || !r2.ok)
        return false
    return (Round(r1.left) = Round(r2.left)
        && Round(r1.top) = Round(r2.top)
        && Round(r1.width) = Round(r2.width)
        && Round(r1.height) = Round(r2.height))
}

WaitForStableElementRect(root, cond, fallbackEl, maxWaitMs := 550, intervalMs := 35, label := "New tab", hwnd := 0) {
    t0 := QpcNow()
    el := cond ? FindVisibleButtonStrict(root, cond) : 0
    if (!el)
        el := fallbackEl
    prevRc := GetBoundingRectangle(el)
    deadline := A_TickCount + maxWaitMs
    reads := 1
    stable := false

    while (A_TickCount < deadline) {
        Sleep intervalMs
        curEl := cond ? FindVisibleButtonStrict(root, cond) : 0
        if (curEl)
            el := curEl
        curRc := GetBoundingRectangle(el)
        reads += 1
        if (prevRc.ok && curRc.ok && curRc.width > 0 && curRc.height > 0 && RectsEqualPx(prevRc, curRc)) {
            prevRc := curRc
            stable := true
            break
        }
        prevRc := curRc
    }

    rectStr := prevRc.ok ? Format("{:.0f},{:.0f},{:.0f}x{:.0f}", prevRc.left, prevRc.top, prevRc.width, prevRc.height) : "none"
    elapsed := Round(QpcElapsedMs(t0), 1)
    LogMsg(stable ? "INFO" : "WARN", "Stabilized '" label "' rect | stable=" (stable ? 1 : 0) " reads=" reads " elapsedMs=" elapsed " rect=" rectStr " (hwnd=" hwnd ").")
    return { el: el, rect: prevRc, stable: stable, reads: reads }
}

WaitForStableAuxExtBtn(root, fallbackEl, hwnd, maxWaitMs := 450, intervalMs := 25) {
    t0 := QpcNow()
    el := FindAuxExtButton(root, hwnd)
    if (!el)
        el := fallbackEl
    prevRc := GetBoundingRectangle(el)
    deadline := A_TickCount + maxWaitMs
    reads := 1
    stable := false

    while (A_TickCount < deadline) {
        Sleep intervalMs
        curEl := FindAuxExtButton(root, hwnd)
        if (curEl)
            el := curEl
        curRc := GetBoundingRectangle(el)
        reads += 1
        if (prevRc.ok && curRc.ok && curRc.width > 0 && curRc.height > 0 && RectsEqualPx(prevRc, curRc)) {
            prevRc := curRc
            stable := true
            break
        }
        prevRc := curRc
    }

    rectStr := prevRc.ok ? Format("{:.0f},{:.0f},{:.0f}x{:.0f}", prevRc.left, prevRc.top, prevRc.width, prevRc.height) : "none"
    elapsed := Round(QpcElapsedMs(t0), 1)
    LogMsg(stable ? "INFO" : "WARN", "Stabilized 'Plugins/Extensions' rect | stable=" (stable ? 1 : 0) " reads=" reads " elapsedMs=" elapsed " rect=" rectStr " (hwnd=" hwnd ").")
    return { el: el, rect: prevRc, stable: stable, reads: reads }
}

PollNewTabReveal(root, timeoutMs, hwnd := 0) {
    global gClearSearchBtnCond
    t0 := QpcNow()
    deadline := A_TickCount + timeoutMs
    while (true) {
        extEl := FindAuxExtButton(root, hwnd)
        if (extEl)
            return { kind: "EXT", el: extEl, elapsedMs: Round(QpcElapsedMs(t0), 1) }
        clrEl := FindVisibleButtonStrict(root, gClearSearchBtnCond)
        if (clrEl)
            return { kind: "CLEAR", el: clrEl, elapsedMs: Round(QpcElapsedMs(t0), 1) }
        if (A_TickCount >= deadline)
            return { kind: "NONE", el: 0, elapsedMs: Round(QpcElapsedMs(t0), 1) }
        Sleep 15
    }
}

ClearSearchAndWaitForExtensions(root, clearEl, hwnd, auxJustOpened := false) {
    global gClearSearchBtnCond
    targetEl := clearEl
    if (auxJustOpened) {
        stab := WaitForStableElementRect(root, gClearSearchBtnCond, targetEl, 550, 35, "Clear search", hwnd)
        if (stab.el)
            targetEl := stab.el
    } else {
        freshClear := FindVisibleButtonStrict(root, gClearSearchBtnCond)
        if (freshClear)
            targetEl := freshClear
    }
    LogMsg("INFO", "Clicking 'Clear search' button to reveal 'Extensions' (hwnd=" hwnd ").")
    FastClickElement(targetEl, hwnd, "Clear search")
    deadlineClear := A_TickCount + 500
    while (A_TickCount < deadlineClear) {
        Sleep 15
        extEl := FindAuxExtButton(root, hwnd)
        if (extEl) {
            LogMsg("INFO", "'Extensions' appeared after clicking 'Clear search' (hwnd=" hwnd ").")
            return extEl
        }
    }
    LogMsg("WARN", "'Extensions' still not visible 500ms after clicking 'Clear search' (hwnd=" hwnd ").")
    return 0
}

FocusSidePanelAndSendCtrlT(root, newTabEl, hwnd) {
    global gNewTabBtnCond
    wx := 0, wy := 0, ww := 0, wh := 0
    hasWinRect := false
    try {
        WinGetPos(&wx, &wy, &ww, &wh, "ahk_id " hwnd)
        hasWinRect := (ww > 0 && wh > 0)
    } catch {
    }

    freshEl := FindVisibleButtonStrict(root, gNewTabBtnCond)
    if (freshEl)
        newTabEl := freshEl
    rc := GetBoundingRectangle(newTabEl)

    if (rc.ok && rc.width > 0 && rc.height > 0) {
        focusY := Round(rc.top + rc.height / 2.0)
        ; Prefer empty tab-strip gap right of 'New tab' so focus lands on Side Panel shell, not a WebContentsView
        if (!hasWinRect || (rc.left + rc.width + 24) <= (wx + ww - 16)) {
            focusX := Round(rc.left + rc.width + 20)
        } else {
            focusX := Round(Max(wx + 10, rc.left - 60))
        }
    } else if (hasWinRect) {
        focusX := Round(wx + ww - 120)
        focusY := Round(wy + 40)
    } else {
        LogMsg("WARN", "New tab Tentativo 3 (Ctrl+T): unable to compute Side Panel click coords; sending ^t after window focus (hwnd=" hwnd ").")
        FocusAntigravityWindow(hwnd)
        WaitForForeground(hwnd, 80)
        Send("^t")
        return
    }

    LogMsg("INFO", Format("New tab Tentativo 3 (Ctrl+T): focusing right Side Panel at ({1},{2}) before Send('^t') (hwnd={3}).", focusX, focusY, hwnd))
    FastClickPoint(focusX, focusY, hwnd)
    Sleep 30
    Send("^t")
}

ActivateNewTabForExtensions(root, snap, hwnd, auxJustOpened := false) {
    global gNewTabBtnCond

    if (snap.clearSearchBtn) {
        extEl := ClearSearchAndWaitForExtensions(root, snap.clearSearchBtn, hwnd, auxJustOpened)
        if (extEl)
            return { ok: true, extEl: extEl, status: "OK_CLEAR_SEARCH" }
    }

    newTabEl := snap.newTabBtn ? snap.newTabBtn : FindVisibleButtonStrict(root, gNewTabBtnCond)
    if (!newTabEl) {
        LogMsg("ERROR", "'Extensions' not visible and 'New tab' button not found (hwnd=" hwnd ").")
        return { ok: false, extEl: 0, status: "NO_NEW_TAB_BTN" }
    }

    if (auxJustOpened) {
        stab := WaitForStableElementRect(root, gNewTabBtnCond, newTabEl, 550, 35, "New tab", hwnd)
        if (stab.el)
            newTabEl := stab.el
        extEl := FindAuxExtButton(root, hwnd)
        if (extEl) {
            LogMsg("INFO", "'Extensions' already visible after 'New tab' rect stabilization (hwnd=" hwnd ").")
            return { ok: true, extEl: extEl, status: "OK_AFTER_STABILIZE" }
        }
    }

    ; Tentativo 1: UIA InvokePattern (independent of animating screen coordinates)
    invoked := TryInvokeElement(newTabEl)
    LogMsg("INFO", "New tab Tentativo 1 (InvokePattern): invoked=" (invoked ? 1 : 0) " (hwnd=" hwnd ").")
    poll1 := PollNewTabReveal(root, 350, hwnd)
    if (poll1.kind = "EXT") {
        LogMsg("INFO", "New tab Tentativo 1 succeeded: 'Extensions' visible in " poll1.elapsedMs "ms (hwnd=" hwnd ").")
        return { ok: true, extEl: poll1.el, status: "OK_INVOKE" }
    }
    if (poll1.kind = "CLEAR") {
        LogMsg("INFO", "New tab Tentativo 1 revealed 'Clear search' in " poll1.elapsedMs "ms; clearing search (hwnd=" hwnd ").")
        extEl := ClearSearchAndWaitForExtensions(root, poll1.el, hwnd, false)
        if (extEl)
            return { ok: true, extEl: extEl, status: "OK_INVOKE_CLEAR" }
    }
    LogMsg("WARN", "New tab Tentativo 1 (InvokePattern) did not reveal 'Extensions' within 350ms (hwnd=" hwnd ").")

    ; Tentativo 2: Re-read fresh coordinates + FastClickElement
    freshNewTab := FindVisibleButtonStrict(root, gNewTabBtnCond)
    if (freshNewTab)
        newTabEl := freshNewTab
    rcFresh := GetBoundingRectangle(newTabEl)
    rectStr := rcFresh.ok ? Format("{:.0f},{:.0f},{:.0f}x{:.0f}", rcFresh.left, rcFresh.top, rcFresh.width, rcFresh.height) : "none"
    LogMsg("INFO", "New tab Tentativo 2 (FastClickElement fresh coords): rect=" rectStr " (hwnd=" hwnd ").")
    if (FastClickElement(newTabEl, hwnd, "New tab")) {
        poll2 := PollNewTabReveal(root, 450, hwnd)
        if (poll2.kind = "EXT") {
            LogMsg("INFO", "New tab Tentativo 2 succeeded: 'Extensions' visible in " poll2.elapsedMs "ms (hwnd=" hwnd ").")
            return { ok: true, extEl: poll2.el, status: "OK_FASTCLICK" }
        }
        if (poll2.kind = "CLEAR") {
            LogMsg("INFO", "New tab Tentativo 2 revealed 'Clear search' in " poll2.elapsedMs "ms; clearing search (hwnd=" hwnd ").")
            extEl := ClearSearchAndWaitForExtensions(root, poll2.el, hwnd, false)
            if (extEl)
                return { ok: true, extEl: extEl, status: "OK_FASTCLICK_CLEAR" }
        }
        LogMsg("WARN", "New tab Tentativo 2 (FastClickElement) did not reveal 'Extensions' within 450ms (hwnd=" hwnd ").")
    } else {
        LogMsg("WARN", "New tab Tentativo 2 (FastClickElement) skipped due to invalid rect (hwnd=" hwnd ").")
    }

    ; Tentativo 3: Focus right Side Panel area + Send('^t')
    FocusSidePanelAndSendCtrlT(root, newTabEl, hwnd)
    poll3 := PollNewTabReveal(root, 900, hwnd)
    if (poll3.kind = "EXT") {
        LogMsg("INFO", "New tab Tentativo 3 (Ctrl+T) succeeded: 'Extensions' visible in " poll3.elapsedMs "ms (hwnd=" hwnd ").")
        return { ok: true, extEl: poll3.el, status: "OK_CTRL_T" }
    }
    if (poll3.kind = "CLEAR") {
        LogMsg("INFO", "New tab Tentativo 3 (Ctrl+T) revealed 'Clear search' in " poll3.elapsedMs "ms; clearing search (hwnd=" hwnd ").")
        extEl := ClearSearchAndWaitForExtensions(root, poll3.el, hwnd, false)
        if (extEl)
            return { ok: true, extEl: extEl, status: "OK_CTRL_T_CLEAR" }
    }

    LogMsg("ERROR", "Timed out waiting for 'Extensions' button after 'New tab' (all 3 attempts failed, hwnd=" hwnd ").")
    return { ok: false, extEl: 0, status: "EXTENSIONS_BTN_TIMEOUT" }
}

WaitUntilFast(predFn, timeoutMs, intervalMs := 15) {
    deadline := A_TickCount + timeoutMs
    while (true) {
        if (predFn())
            return true
        if (A_TickCount >= deadline)
            return false
        Sleep intervalMs
    }
}

; ==============================================================================
; Low-Level UIA Helpers (ComCall x64)
; ==============================================================================

GetElementFromHandle(hwnd) {
    global gUia
    try {
        elPtr := 0
        hr := ComCall(6, gUia, "Ptr", hwnd, "Ptr*", &elPtr)
        if (hr = 0 && elPtr)
            return ComValue(13, elPtr)
    } catch {
    }
    return 0
}

GetRootDesktopElement() {
    global gUia
    try {
        elPtr := 0
        hr := ComCall(5, gUia, "Ptr*", &elPtr)
        if (hr = 0 && elPtr)
            return ComValue(13, elPtr)
    } catch {
    }
    return 0
}

CreateTrueCondition() {
    global gUia
    condPtr := 0
    ComCall(21, gUia, "Ptr*", &condPtr)
    return condPtr ? ComValue(13, condPtr) : 0
}

CreateIntPropertyCondition(propId, intVal) {
    global gUia
    v := Buffer(24, 0)
    NumPut("UShort", 3, v, 0) ; VT_I4
    NumPut("Int", intVal, v, 8)
    condPtr := 0
    hr := ComCall(23, gUia, "Int", propId, "Ptr", v.Ptr, "Ptr*", &condPtr)
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return (hr = 0 && condPtr) ? ComValue(13, condPtr) : 0
}

CreateBoolPropertyCondition(propId, boolVal) {
    global gUia
    v := Buffer(24, 0)
    NumPut("UShort", 11, v, 0) ; VT_BOOL
    NumPut("Short", boolVal ? -1 : 0, v, 8)
    condPtr := 0
    hr := ComCall(23, gUia, "Int", propId, "Ptr", v.Ptr, "Ptr*", &condPtr)
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return (hr = 0 && condPtr) ? ComValue(13, condPtr) : 0
}

CreateStringPropertyCondition(propId, strVal, ignoreCase := true) {
    global gUia
    bstr := DllCall("oleaut32\SysAllocString", "WStr", strVal, "Ptr")
    v := Buffer(24, 0)
    NumPut("UShort", 8, v, 0) ; VT_BSTR
    NumPut("Ptr", bstr, v, 8)
    condPtr := 0
    ; IUIAutomation::CreatePropertyConditionEx is vtable slot 24 (PropertyConditionFlags_IgnoreCase = 1)
    hr := ComCall(24, gUia, "Int", propId, "Ptr", v.Ptr, "Int", ignoreCase ? 1 : 0, "Ptr*", &condPtr)
    if (hr != 0 || !condPtr) {
        condPtr := 0
        hr := ComCall(23, gUia, "Int", propId, "Ptr", v.Ptr, "Ptr*", &condPtr)
    }
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return (hr = 0 && condPtr) ? ComValue(13, condPtr) : 0
}

CreateAndCondition(cond1, cond2) {
    global gUia
    if (!cond1 || !cond2)
        return 0
    condPtr := 0
    hr := ComCall(25, gUia, "Ptr", cond1.Ptr, "Ptr", cond2.Ptr, "Ptr*", &condPtr)
    return (hr = 0 && condPtr) ? ComValue(13, condPtr) : 0
}

CreateOrCondition(cond1, cond2) {
    global gUia
    if (!cond1 || !cond2)
        return 0
    condPtr := 0
    ; IUIAutomation::CreateOrCondition is vtable slot 28
    hr := ComCall(28, gUia, "Ptr", cond1.Ptr, "Ptr", cond2.Ptr, "Ptr*", &condPtr)
    return (hr = 0 && condPtr) ? ComValue(13, condPtr) : 0
}

CreateOrConditionList(conds) {
    acc := 0
    for c in conds {
        if (!c)
            continue
        acc := acc ? CreateOrCondition(acc, c) : c
    }
    return acc
}

CreateNameOrCondition(names) {
    global UIA_NamePropertyId
    conds := []
    for nm in names {
        c := CreateStringPropertyCondition(UIA_NamePropertyId, nm)
        if (c)
            conds.Push(c)
    }
    return CreateOrConditionList(conds)
}

FindFirst(scopeEl, cond) {
    global TreeScope_Subtree
    if (!scopeEl || !cond)
        return 0
    try {
        elPtr := 0
        ; IUIAutomationElement::FindFirst is vtable slot 5
        hr := ComCall(5, scopeEl, "Int", TreeScope_Subtree, "Ptr", cond.Ptr, "Ptr*", &elPtr)
        if (hr = 0 && elPtr)
            return ComValue(13, elPtr)
    } catch {
    }
    return 0
}

FindAll(scopeEl, cond) {
    global TreeScope_Subtree
    res := []
    if (!scopeEl || !cond)
        return res
    try {
        arrPtr := 0
        hr := ComCall(6, scopeEl, "Int", TreeScope_Subtree, "Ptr", cond.Ptr, "Ptr*", &arrPtr)
        if (hr != 0 || !arrPtr)
            return res
        arr := ComValue(13, arrPtr)
        len := 0
        ComCall(3, arr, "Int*", &len)
        Loop len {
            elPtr := 0
            if (ComCall(4, arr, "Int", A_Index - 1, "Ptr*", &elPtr) = 0 && elPtr) {
                res.Push(ComValue(13, elPtr))
            }
        }
    } catch {
    }
    return res
}

GetElementName(el) {
    if (!el)
        return ""
    try {
        bstr := 0
        if (ComCall(23, el, "Ptr*", &bstr) = 0 && bstr) {
            name := StrGet(bstr, "UTF-16")
            DllCall("oleaut32\SysFreeString", "Ptr", bstr)
            return name
        }
    } catch {
    }
    return ""
}

GetElementControlType(el) {
    if (!el)
        return 0
    try {
        ct := 0
        if (ComCall(21, el, "Int*", &ct) = 0)
            return ct
    } catch {
    }
    return 0
}

GetIsOffscreen(el) {
    global UIA_IsOffscreenPropertyId
    if (!el)
        return false
    v := Buffer(24, 0)
    try {
        if (ComCall(10, el, "Int", UIA_IsOffscreenPropertyId, "Ptr", v.Ptr) = 0) {
            vt := NumGet(v, 0, "UShort")
            off := (vt = 11) ? (NumGet(v, 8, "Short") != 0) : false
            DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
            return off
        }
    } catch {
    }
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return false
}

GetExpandCollapseState(el) {
    global UIA_ExpandCollapseStatePropertyId
    if (!el)
        return -1
    v := Buffer(24, 0)
    try {
        if (ComCall(10, el, "Int", UIA_ExpandCollapseStatePropertyId, "Ptr", v.Ptr) = 0) {
            vt := NumGet(v, 0, "UShort")
            state := (vt = 3) ? NumGet(v, 8, "Int") : -1
            DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
            return state
        }
    } catch {
    }
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return -1
}

GetBoundingRectangle(el) {
    global UIA_BoundingRectanglePropertyId
    rect := { ok: false, left: 0.0, top: 0.0, width: 0.0, height: 0.0 }
    if (!el)
        return rect
    v := Buffer(24, 0)
    try {
        if (ComCall(10, el, "Int", UIA_BoundingRectanglePropertyId, "Ptr", v.Ptr) = 0) {
            vt := NumGet(v, 0, "UShort")
            psa := NumGet(v, 8, "Ptr")
            if (vt = 0x2005 && psa) {
                lb := 0, ub := -1
                DllCall("oleaut32\SafeArrayGetLBound", "Ptr", psa, "UInt", 1, "Int*", &lb, "Int")
                DllCall("oleaut32\SafeArrayGetUBound", "Ptr", psa, "UInt", 1, "Int*", &ub, "Int")
                if ((ub - lb + 1) >= 4) {
                    pData := 0
                    if (DllCall("oleaut32\SafeArrayAccessData", "Ptr", psa, "Ptr*", &pData, "Int") = 0 && pData) {
                        rect.left   := NumGet(pData, 0, "Double")
                        rect.top    := NumGet(pData, 8, "Double")
                        rect.width  := NumGet(pData, 16, "Double")
                        rect.height := NumGet(pData, 24, "Double")
                        rect.ok     := true
                        DllCall("oleaut32\SafeArrayUnaccessData", "Ptr", psa, "Int")
                    }
                }
            }
        }
    } catch {
    }
    DllCall("oleaut32\VariantClear", "Ptr", v.Ptr)
    return rect
}

; ==============================================================================
; Timing & Logging
; ==============================================================================

QpcNow() {
    cnt := 0
    DllCall("Kernel32\QueryPerformanceCounter", "Int64*", &cnt)
    return cnt
}

QpcElapsedMs(qpcStart) {
    static freq := 0
    if (!freq)
        DllCall("Kernel32\QueryPerformanceFrequency", "Int64*", &freq)
    cnt := 0
    DllCall("Kernel32\QueryPerformanceCounter", "Int64*", &cnt)
    return freq ? ((cnt - qpcStart) * 1000.0 / freq) : 0.0
}

DumpUiaTree(root, maxNodes := 200) {
    global gDumpTreeCond
    EnsureUiaInitialized()
    LogMsg("INFO", "--- UIA TREE DUMP (filtered ControlType + !Offscreen, max " maxNodes " lines) ---")
    if (!gDumpTreeCond) {
        LogMsg("WARN", "DumpUiaTree: gDumpTreeCond not initialized.")
        return
    }
    tDump := QpcNow()
    nodes := FindAll(root, gDumpTreeCond)
    dumpFindMs := Round(QpcElapsedMs(tDump), 1)
    LogMsg("INFO", "Filtered UIA nodes=" nodes.Length " (findMs=" dumpFindMs "ms)")
    logged := 0
    for idx, el in nodes {
        if (GetIsOffscreen(el))
            continue
        ct := GetElementControlType(el)
        nm := Trim(StrReplace(StrReplace(GetElementName(el), "`r", " "), "`n", " "))
        if (nm = "")
            continue
        rc := GetBoundingRectangle(el)
        rectStr := rc.ok ? Format("{:.0f},{:.0f},{:.0f}x{:.0f}", rc.left, rc.top, rc.width, rc.height) : "none"
        LogMsg("INFO", Format("  [#{1}] CT={2} Name='{3}' Rect={4}", idx, ct, nm, rectStr))
        logged += 1
        if (logged >= maxNodes)
            break
    }
}

LogMsg(level, msg) {
    global LOG_FILE, LOG_MAX_BYTES, LOG_RETAIN_LINES
    prevCrit := Critical("On")
    try {
        logTarget := (IsSet(LOG_FILE) && LOG_FILE != "") ? LOG_FILE : (A_ScriptDir "\ahk_daemon.log")

        st := Buffer(16, 0)
        DllCall("Kernel32\GetLocalTime", "Ptr", st.Ptr)
        ts := Format("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:03}"
            , NumGet(st, 0, "UShort")
            , NumGet(st, 2, "UShort")
            , NumGet(st, 6, "UShort")
            , NumGet(st, 8, "UShort")
            , NumGet(st, 10, "UShort")
            , NumGet(st, 12, "UShort")
            , NumGet(st, 14, "UShort"))
        pid := DllCall("Kernel32\GetCurrentProcessId", "UInt")
        line := "[" ts "] [" level "] [pid=" pid "] " msg "`r`n"

        try {
            RotateLogIfNeeded(logTarget)
            f := FileOpen(logTarget, "a", "UTF-8-RAW")
            if (f) {
                f.Write(line)
                f.Close()
            }
        } catch {
        }
    } finally {
        Critical(prevCrit)
    }
}

RotateLogIfNeeded(logTarget) {
    global LOG_MAX_BYTES, LOG_RETAIN_LINES
    if (!FileExist(logTarget))
        return
    sz := FileGetSize(logTarget)
    if (sz <= LOG_MAX_BYTES)
        return
    content := FileRead(logTarget, "UTF-8")
    lines := StrSplit(RTrim(content, "`r`n"), "`n", "`r")
    startIdx := Max(1, lines.Length - LOG_RETAIN_LINES + 1)
    kept := "[LOG ROTATED: previous size " sz " bytes]`r`n"
    idx := startIdx
    while (idx <= lines.Length) {
        kept .= lines[idx] "`r`n"
        idx += 1
    }
    f := FileOpen(logTarget, "w", "UTF-8-RAW")
    if (f) {
        f.Write(kept)
        f.Close()
    }
}

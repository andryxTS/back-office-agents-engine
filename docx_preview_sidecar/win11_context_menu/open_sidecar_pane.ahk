#Requires AutoHotkey v2.0
#SingleInstance Off
Persistent false

; ==============================================================================
; open_sidecar_pane.ahk
; CLI wrapper sharing the ultra-fast UIA module in ahk_suite\modules\sidecar_opener.ahk.
; Opens / focuses the "Back-Office Document Suite" pane inside Antigravity 2.0.
; Preserves CLI compatibility: -hwnd <int> (and logs to ahk_uia.log).
; ==============================================================================

global LOG_FILE := A_ScriptDir "\ahk_uia.log"

#Include "%A_ScriptDir%\..\..\ahk_suite\modules\sidecar_opener.ahk"

Main()

Main() {
    try {
        DllCall("User32\SetProcessDpiAwarenessContext", "ptr", -4, "ptr")
    } catch {
    }

    CoordMode "Mouse", "Screen"

    hwndArg := ParseHwndArg()
    hwnd := ResolveTargetHwnd(hwndArg)
    if (!hwnd || !WinExist("ahk_id " hwnd)) {
        LogMsg("ERROR", "Target window not found (hwndArg=" hwndArg "). Exiting with code 2.")
        ExitApp 2
    }

    pid := 0
    cls := ""
    try pid := WinGetPID("ahk_id " hwnd)
    try cls := WinGetClass("ahk_id " hwnd)
    LogMsg("INFO", "Target hwnd=" hwnd " pid=" pid " class=" cls)

    try {
        EnsureUiaInitialized()
    } catch as err {
        LogMsg("ERROR", "Failed to create IUIAutomation COM object: " err.Message)
        ExitApp 1
    }

    res := EnsureSidecarPaneOpen(hwnd)
    ExitApp res.code
}

ParseHwndArg() {
    i := 1
    while (i <= A_Args.Length) {
        arg := Trim(A_Args[i])
        if (arg = "-hwnd" || arg = "--hwnd") {
            if (i < A_Args.Length) {
                val := Trim(A_Args[i + 1])
                if (IsInteger(val))
                    return Integer(val)
            }
            return 0
        } else if (RegExMatch(arg, "i)^--?hwnd=(\d+)$", &m)) {
            return Integer(m[1])
        }
        i += 1
    }
    return 0
}

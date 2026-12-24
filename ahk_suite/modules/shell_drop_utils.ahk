#Requires AutoHotkey v2.0

; ==============================================================================
; shell_drop_utils.ahk
; Shared OLE / COM helpers for long-path (>260 char / \\?\) Drag & Drop,
; Smart Ctrl+V, and Ctrl+Shift+C across antigravity_dock.ahk and
; backoffice_daemon.ahk.
;
; Why: For paths > MAX_PATH (260) without 8.3 short names, Explorer's CF_HDROP
; fails with ERROR_INSUFFICIENT_BUFFER (0x8007007A), breaking WM_DROPFILES and
; GetClipboardData(CF_HDROP). Shell IDList Array + SHCreateShellItemArrayFromDataObject
; returns full clean paths (e.g. D:\Download\...).
; ==============================================================================

global gOleInitialized := false
global gCfShellIdList := 0
global gIidIUnknownBuf := 0
global gIidIDropTargetBuf := 0
global gIidIShellItemArrayBuf := 0

EnsureOleInitialized() {
    global gOleInitialized
    if (gOleInitialized)
        return true
    hr := DllCall("Ole32\OleInitialize", "Ptr", 0, "Int")
    ; S_OK (0) or S_FALSE (1) both mean OLE is initialized on this thread
    if (hr = 0 || hr = 1) {
        gOleInitialized := true
        return true
    }
    return false
}

ShutdownOleIfNeeded() {
    global gOleInitialized
    if (gOleInitialized) {
        try DllCall("Ole32\OleUninitialize")
        gOleInitialized := false
    }
}

GetCachedGuidBuf(byRefCache, guidStr) {
    if (byRefCache)
        return byRefCache
    buf := Buffer(16, 0)
    hr := DllCall("Ole32\CLSIDFromString", "Str", guidStr, "Ptr", buf.Ptr, "Int")
    if (hr != 0)
        return 0
    return buf
}

GetIidIUnknown() {
    global gIidIUnknownBuf
    if (!gIidIUnknownBuf)
        gIidIUnknownBuf := GetCachedGuidBuf(gIidIUnknownBuf, "{00000000-0000-0000-C000-000000000046}")
    return gIidIUnknownBuf
}

GetIidIDropTarget() {
    global gIidIDropTargetBuf
    if (!gIidIDropTargetBuf)
        gIidIDropTargetBuf := GetCachedGuidBuf(gIidIDropTargetBuf, "{00000122-0000-0000-C000-000000000046}")
    return gIidIDropTargetBuf
}

GetIidIShellItemArray() {
    global gIidIShellItemArrayBuf
    if (!gIidIShellItemArrayBuf)
        gIidIShellItemArrayBuf := GetCachedGuidBuf(gIidIShellItemArrayBuf, "{b63ea76d-1f85-456f-a19c-48159efa858b}")
    return gIidIShellItemArrayBuf
}

GuidsEqual(pGuid1, pGuid2) {
    if (!pGuid1 || !pGuid2)
        return false
    return (NumGet(pGuid1, 0, "Int64") = NumGet(pGuid2, 0, "Int64"))
        && (NumGet(pGuid1, 8, "Int64") = NumGet(pGuid2, 8, "Int64"))
}

; ------------------------------------------------------------------------------
; Path helpers
; ------------------------------------------------------------------------------
NormalizeShellFilePath(rawPath) {
    s := Trim(String(rawPath), " `"'`r`n`t")
    if (s = "")
        return ""
    if (SubStr(s, 1, 8) == "\\?\UNC\")
        return "\\" SubStr(s, 9)
    if (SubStr(s, 1, 4) == "\\?\") {
        rest := SubStr(s, 5)
        if (RegExMatch(rest, "^[A-Za-z]:\\"))
            return rest
    }
    return s
}

ToExtendedWin32Path(path) {
    s := String(path)
    if (s = "" || SubStr(s, 1, 4) == "\\?\" || StrLen(s) < 248)
        return s
    if (SubStr(s, 1, 2) == "\\")
        return "\\?\UNC\" SubStr(s, 3)
    return "\\?\" s
}

SafeDirExist(path) {
    s := NormalizeShellFilePath(path)
    if (s = "")
        return ""
    res := DirExist(s)
    if (res != "")
        return res
    if (StrLen(s) >= 248)
        return DirExist(ToExtendedWin32Path(s))
    return ""
}

; ------------------------------------------------------------------------------
; Clipboard / IDataObject helpers
; ------------------------------------------------------------------------------
GetCfShellIdList() {
    global gCfShellIdList
    if (!gCfShellIdList)
        gCfShellIdList := DllCall("User32\RegisterClipboardFormatW", "Str", "Shell IDList Array", "UInt")
    return gCfShellIdList
}

IsClipboardFileDataAvailable() {
    if (DllCall("User32\IsClipboardFormatAvailable", "UInt", 15, "Int")) ; CF_HDROP
        return true
    cfShell := GetCfShellIdList()
    if (cfShell && DllCall("User32\IsClipboardFormatAvailable", "UInt", cfShell, "Int"))
        return true
    return false
}

MakeFormatEtc(cfFormat) {
    ; FORMATETC:
    ;   x64 (32 bytes): cfFormat(0, UShort), ptd(8, Ptr), dwAspect(16, UInt), lindex(20, Int), tymed(24, UInt)
    ;   x86 (20 bytes): cfFormat(0, UShort), ptd(4, Ptr), dwAspect(8, UInt),  lindex(12, Int), tymed(16, UInt)
    sz := (A_PtrSize = 8) ? 32 : 20
    fe := Buffer(sz, 0)
    NumPut("UShort", cfFormat, fe, 0)
    NumPut("Ptr", 0, fe, A_PtrSize)
    NumPut("UInt", 1, fe, A_PtrSize * 2)      ; DVASPECT_CONTENT
    NumPut("Int", -1, fe, A_PtrSize * 2 + 4)  ; lindex = -1
    NumPut("UInt", 1, fe, A_PtrSize * 2 + 8)  ; TYMED_HGLOBAL
    return fe
}

ReadHDropPaths(hDrop) {
    paths := []
    if (!hDrop)
        return paths
    count := DllCall("Shell32\DragQueryFileW", "Ptr", hDrop, "UInt", 0xFFFFFFFF, "Ptr", 0, "UInt", 0, "UInt")
    loop count {
        idx := A_Index - 1
        len := DllCall("Shell32\DragQueryFileW", "Ptr", hDrop, "UInt", idx, "Ptr", 0, "UInt", 0, "UInt")
        if (len > 0) {
            buf := Buffer((len + 1) * 2, 0)
            DllCall("Shell32\DragQueryFileW", "Ptr", hDrop, "UInt", idx, "Ptr", buf.Ptr, "UInt", len + 1, "UInt")
            p := NormalizeShellFilePath(StrGet(buf.Ptr, "UTF-16"))
            if (p != "")
                paths.Push(p)
        }
    }
    return paths
}

DataObjectHasFileData(pDataObj) {
    if (!pDataObj)
        return false
    try {
        cfShell := GetCfShellIdList()
        if (cfShell) {
            feShell := MakeFormatEtc(cfShell)
            if (ComCall(5, pDataObj, "Ptr", feShell.Ptr, "Int") = 0) ; IDataObject::QueryGetData
                return true
        }
        feDrop := MakeFormatEtc(15) ; CF_HDROP
        if (ComCall(5, pDataObj, "Ptr", feDrop.Ptr, "Int") = 0)
            return true
    } catch {
    }
    return false
}

ExtractPathsFromDataObject(pDataObj) {
    paths := []
    if (!pDataObj)
        return paths

    ; Primary: Shell IDList Array via SHCreateShellItemArrayFromDataObject (handles >260 chars)
    try {
        iidArr := GetIidIShellItemArray()
        if (iidArr) {
            pArr := 0
            hr := DllCall("Shell32\SHCreateShellItemArrayFromDataObject", "Ptr", pDataObj, "Ptr", iidArr.Ptr, "Ptr*", &pArr, "Int")
            if (hr = 0 && pArr) {
                try {
                    count := 0
                    if (ComCall(7, pArr, "UInt*", &count, "Int") = 0) { ; IShellItemArray::GetCount
                        loop count {
                            idx := A_Index - 1
                            pItem := 0
                            if (ComCall(8, pArr, "UInt", idx, "Ptr*", &pItem, "Int") = 0 && pItem) { ; IShellItemArray::GetItemAt
                                try {
                                    pStr := 0
                                    if (ComCall(5, pItem, "UInt", 0x80058000, "Ptr*", &pStr, "Int") = 0 && pStr) { ; SIGDN_FILESYSPATH
                                        raw := StrGet(pStr, "UTF-16")
                                        DllCall("Ole32\CoTaskMemFree", "Ptr", pStr)
                                        norm := NormalizeShellFilePath(raw)
                                        if (norm != "")
                                            paths.Push(norm)
                                    }
                                } finally {
                                    ObjRelease(pItem)
                                }
                            }
                        }
                    }
                } finally {
                    ObjRelease(pArr)
                }
            }
        }
    } catch {
    }

    if (paths.Length > 0)
        return paths

    ; Fallback: legacy CF_HDROP for third-party apps that do not provide Shell IDList Array
    try {
        fe := MakeFormatEtc(15)
        med := Buffer(A_PtrSize * 3, 0) ; STGMEDIUM: x64=24, x86=12
        hr := ComCall(3, pDataObj, "Ptr", fe.Ptr, "Ptr", med.Ptr, "Int") ; IDataObject::GetData
        if (hr = 0) {
            try {
                if (NumGet(med, 0, "UInt") = 1) { ; TYMED_HGLOBAL
                    hGlobal := NumGet(med, A_PtrSize, "Ptr")
                    if (hGlobal)
                        paths := ReadHDropPaths(hGlobal)
                }
            } finally {
                DllCall("Ole32\ReleaseStgMedium", "Ptr", med.Ptr)
            }
        }
    } catch {
    }

    return paths
}

; ------------------------------------------------------------------------------
; COM IDropTarget implementation
; ------------------------------------------------------------------------------
class OleDropTarget {
    __New(hwnd, onDropFn, onHoverFn := 0, onLeaveFn := 0) {
        EnsureOleInitialized()
        this._hwnd := hwnd
        this._onDropFn := onDropFn
        this._onHoverFn := onHoverFn
        this._onLeaveFn := onLeaveFn
        this._refCount := 1
        this._canDrop := false
        this._registered := false
        this._cbs := []

        cbQI := CallbackCreate(ObjBindMethod(this, "_QueryInterface"), "", 3)
        cbAddRef := CallbackCreate(ObjBindMethod(this, "_AddRef"), "", 1)
        cbRelease := CallbackCreate(ObjBindMethod(this, "_Release"), "", 1)

        if (A_PtrSize = 8) {
            ; x64 ABI: POINTL (8 bytes) is passed in a single register slot
            cbDragEnter := CallbackCreate(ObjBindMethod(this, "_DragEnter64"), "", 5)
            cbDragOver := CallbackCreate(ObjBindMethod(this, "_DragOver64"), "", 4)
            cbDragLeave := CallbackCreate(ObjBindMethod(this, "_DragLeave"), "", 1)
            cbDrop := CallbackCreate(ObjBindMethod(this, "_Drop64"), "", 5)
        } else {
            ; x86 ABI: POINTL (8 bytes) is passed as two 32-bit stack slots
            cbDragEnter := CallbackCreate(ObjBindMethod(this, "_DragEnter32"), "", 6)
            cbDragOver := CallbackCreate(ObjBindMethod(this, "_DragOver32"), "", 5)
            cbDragLeave := CallbackCreate(ObjBindMethod(this, "_DragLeave"), "", 1)
            cbDrop := CallbackCreate(ObjBindMethod(this, "_Drop32"), "", 6)
        }

        this._cbs := [cbQI, cbAddRef, cbRelease, cbDragEnter, cbDragOver, cbDragLeave, cbDrop]

        this._vtable := Buffer(7 * A_PtrSize, 0)
        for idx, cb in this._cbs {
            NumPut("Ptr", cb, this._vtable, (idx - 1) * A_PtrSize)
        }

        this._obj := Buffer(A_PtrSize, 0)
        NumPut("Ptr", this._vtable.Ptr, this._obj, 0)
    }

    Ptr => this._obj.Ptr

    Register() {
        if (!this._hwnd || !this._obj)
            return -2147024809 ; E_INVALIDARG
        EnsureOleInitialized()
        hr := DllCall("Ole32\RegisterDragDrop", "Ptr", this._hwnd, "Ptr", this._obj.Ptr, "Int")
        this._registered := (hr = 0)
        return hr
    }

    Dispose() {
        if (this._registered && this._hwnd) {
            try DllCall("Ole32\RevokeDragDrop", "Ptr", this._hwnd, "Int")
            this._registered := false
        }
        if (IsObject(this._cbs)) {
            for cb in this._cbs {
                if (cb)
                    try CallbackFree(cb)
            }
            this._cbs := []
        }
    }

    _PickSafeEffect(allowedEffect, hasData) {
        if (!hasData)
            return 0 ; DROPEFFECT_NONE
        if (allowedEffect & 1)
            return 1 ; DROPEFFECT_COPY
        if (allowedEffect & 4)
            return 4 ; DROPEFFECT_LINK
        return 0
    }

    _QueryInterface(thisPtr, riid, ppvObject) {
        try {
            if (!ppvObject)
                return 0x80004003 ; E_POINTER
            iidUnk := GetIidIUnknown()
            iidDT := GetIidIDropTarget()
            if (GuidsEqual(riid, iidUnk) || GuidsEqual(riid, iidDT)) {
                NumPut("Ptr", thisPtr, ppvObject, 0)
                this._refCount += 1
                return 0 ; S_OK
            }
            NumPut("Ptr", 0, ppvObject, 0)
            return 0x80004002 ; E_NOINTERFACE
        } catch {
            return 0x80004005 ; E_FAIL
        }
    }

    _AddRef(thisPtr) {
        this._refCount += 1
        return this._refCount
    }

    _Release(thisPtr) {
        if (this._refCount > 0)
            this._refCount -= 1
        return this._refCount
    }

    _HandleDragEnter(pDataObj, pdwEffect) {
        this._canDrop := DataObjectHasFileData(pDataObj)
        allowed := pdwEffect ? NumGet(pdwEffect, 0, "UInt") : 0
        eff := this._PickSafeEffect(allowed, this._canDrop)
        if (pdwEffect)
            NumPut("UInt", eff, pdwEffect, 0)
        if (this._canDrop && this._onHoverFn)
            this._onHoverFn.Call()
        return 0
    }

    _HandleDragOver(pdwEffect) {
        allowed := pdwEffect ? NumGet(pdwEffect, 0, "UInt") : 0
        eff := this._PickSafeEffect(allowed, this._canDrop)
        if (pdwEffect)
            NumPut("UInt", eff, pdwEffect, 0)
        if (this._canDrop && this._onHoverFn)
            this._onHoverFn.Call()
        return 0
    }

    _HandleDrop(pDataObj, pdwEffect) {
        paths := ExtractPathsFromDataObject(pDataObj)
        allowed := pdwEffect ? NumGet(pdwEffect, 0, "UInt") : 0
        eff := (paths.Length > 0) ? ((allowed & 1) ? 1 : ((allowed & 4) ? 4 : 1)) : 0
        if (pdwEffect)
            NumPut("UInt", eff, pdwEffect, 0)
        this._canDrop := false
        if (this._onDropFn && paths.Length > 0) {
            cb := this._onDropFn
            dropped := paths
            SetTimer(() => cb.Call(dropped), -1)
        } else if (paths.Length = 0 && this._onLeaveFn) {
            this._onLeaveFn.Call()
        }
        return 0
    }

    _DragEnter64(thisPtr, pDataObj, grfKeyState, pt64, pdwEffect) {
        try {
            return this._HandleDragEnter(pDataObj, pdwEffect)
        } catch {
            return 0
        }
    }

    _DragEnter32(thisPtr, pDataObj, grfKeyState, ptX, ptY, pdwEffect) {
        try {
            return this._HandleDragEnter(pDataObj, pdwEffect)
        } catch {
            return 0
        }
    }

    _DragOver64(thisPtr, grfKeyState, pt64, pdwEffect) {
        try {
            return this._HandleDragOver(pdwEffect)
        } catch {
            return 0
        }
    }

    _DragOver32(thisPtr, grfKeyState, ptX, ptY, pdwEffect) {
        try {
            return this._HandleDragOver(pdwEffect)
        } catch {
            return 0
        }
    }

    _DragLeave(thisPtr) {
        try {
            this._canDrop := false
            if (this._onLeaveFn)
                this._onLeaveFn.Call()
            return 0
        } catch {
            return 0
        }
    }

    _Drop64(thisPtr, pDataObj, grfKeyState, pt64, pdwEffect) {
        try {
            return this._HandleDrop(pDataObj, pdwEffect)
        } catch {
            return 0
        }
    }

    _Drop32(thisPtr, pDataObj, grfKeyState, ptX, ptY, pdwEffect) {
        try {
            return this._HandleDrop(pDataObj, pdwEffect)
        } catch {
            return 0
        }
    }
}

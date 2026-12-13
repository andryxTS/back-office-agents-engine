' send_to_chat.vbs
' Silent zero-flash launcher to inject dropped files/folders (or active Explorer
' selection when clicked with 0 args, e.g. pinned on Taskbar) into Antigravity chat.
Option Explicit

Dim fso, shell, scriptDir, repoRoot, pyScript, cmd, i, arg
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
repoRoot = fso.GetParentFolderName(scriptDir)
pyScript = fso.BuildPath(repoRoot, "tools\inject_chat_path.py")

If Not fso.FileExists(pyScript) Then
    WScript.Quit 1
End If

cmd = "pythonw.exe """ & pyScript & """ --autostart"
If WScript.Arguments.Count = 0 Then
    cmd = cmd & " --explorer-selection"
Else
    For i = 0 To WScript.Arguments.Count - 1
        arg = WScript.Arguments(i)
        cmd = cmd & " """ & Replace(arg, """", "\""") & """"
    Next
End If

On Error Resume Next
shell.Run cmd, 0, False
If Err.Number <> 0 Then
    Err.Clear
    cmd = Replace(cmd, "pythonw.exe", "python.exe", 1, 1)
    shell.Run cmd, 0, False
End If
On Error GoTo 0

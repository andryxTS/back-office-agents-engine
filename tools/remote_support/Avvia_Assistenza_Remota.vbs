Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
guiScript = fso.BuildPath(scriptDir, "gui_server.mjs")

On Error Resume Next
cmd = "node """ & guiScript & """"
shell.Run cmd, 0, False
If Err.Number <> 0 Then
    MsgBox "Impossibile avviare Assistenza Remota." & vbCrLf & "Verifica che Node.js sia installato." & vbCrLf & vbCrLf & "Dettaglio: " & Err.Description, vbCritical, "Assistenza Remota Back-Office"
End If

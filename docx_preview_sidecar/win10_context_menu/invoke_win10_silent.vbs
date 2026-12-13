Option Explicit

If WScript.Arguments.Count = 0 Then
    WScript.Quit 0
End If

Dim fso, WshShell, targetFile, sidecarDir, psScript, sysRoot, psCandidate, psExe, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

targetFile = WScript.Arguments(0)
If Trim(targetFile) = "" Then
    WScript.Quit 0
End If

sidecarDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
psScript = fso.BuildPath(sidecarDir, "send_to_sidecar.ps1")
If Not fso.FileExists(psScript) Then
    WScript.Quit 1
End If

psExe = "powershell.exe"
sysRoot = WshShell.ExpandEnvironmentStrings("%SystemRoot%")
If InStr(sysRoot, "%") = 0 And Trim(sysRoot) <> "" Then
    psCandidate = fso.BuildPath(Trim(sysRoot), "System32\WindowsPowerShell\v1.0\powershell.exe")
    If fso.FileExists(psCandidate) Then
        psExe = psCandidate
    End If
End If

cmd = """" & psExe & """ -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & psScript & """ -FilePath """ & targetFile & """"
WshShell.Run cmd, 0, False

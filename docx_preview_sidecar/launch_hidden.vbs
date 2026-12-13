Option Explicit

Dim fso, WshShell, sidecarDir, serverScript, nodeExe

Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

sidecarDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = sidecarDir
serverScript = fso.BuildPath(sidecarDir, "server.mjs")

nodeExe = ResolveNodeExe(fso, WshShell)

WshShell.Run """" & nodeExe & """ """ & serverScript & """", 0, False

Function ExpandEnvSafe(shell, expr)
    Dim val
    val = shell.ExpandEnvironmentStrings(expr)
    If InStr(val, "%") > 0 Then
        ExpandEnvSafe = ""
    Else
        ExpandEnvSafe = Trim(val)
    End If
End Function

Function PadVersionKey(name)
    Dim cleaned, parts, i, numStr, key
    cleaned = name
    If LCase(Left(cleaned, 1)) = "v" Then
        cleaned = Mid(cleaned, 2)
    End If
    parts = Split(cleaned, ".")
    key = ""
    For i = 0 To UBound(parts)
        numStr = parts(i)
        If IsNumeric(numStr) Then
            key = key & Right("00000" & CStr(CLng(numStr)), 5) & "."
        Else
            key = key & numStr & "."
        End If
    Next
    PadVersionKey = key
End Function

Function ResolveNodeExe(fsoObj, shell)
    Dim baseDir, candidate, fnmRoot, folderObj, subFolder, bestPath, bestKey, curKey
    Dim pathEnv, pathDirs, pDir, cleanDir

    baseDir = ExpandEnvSafe(shell, "%ProgramFiles%")
    If baseDir <> "" Then
        candidate = fsoObj.BuildPath(baseDir, "nodejs\node.exe")
        If fsoObj.FileExists(candidate) Then
            ResolveNodeExe = candidate
            Exit Function
        End If
    End If

    baseDir = ExpandEnvSafe(shell, "%LOCALAPPDATA%")
    If baseDir <> "" Then
        candidate = fsoObj.BuildPath(baseDir, "Programs\nodejs\node.exe")
        If fsoObj.FileExists(candidate) Then
            ResolveNodeExe = candidate
            Exit Function
        End If
    End If

    baseDir = ExpandEnvSafe(shell, "%NVM_SYMLINK%")
    If baseDir <> "" Then
        candidate = fsoObj.BuildPath(baseDir, "node.exe")
        If fsoObj.FileExists(candidate) Then
            ResolveNodeExe = candidate
            Exit Function
        End If
    End If

    baseDir = ExpandEnvSafe(shell, "%APPDATA%")
    If baseDir <> "" Then
        fnmRoot = fsoObj.BuildPath(baseDir, "fnm\node-versions")
        If fsoObj.FolderExists(fnmRoot) Then
            Set folderObj = fsoObj.GetFolder(fnmRoot)
            bestPath = ""
            bestKey = ""
            For Each subFolder In folderObj.SubFolders
                candidate = fsoObj.BuildPath(fsoObj.BuildPath(subFolder.Path, "installation"), "node.exe")
                If fsoObj.FileExists(candidate) Then
                    curKey = PadVersionKey(subFolder.Name)
                    If bestPath = "" Or curKey > bestKey Then
                        bestKey = curKey
                        bestPath = candidate
                    End If
                End If
            Next
            If bestPath <> "" Then
                ResolveNodeExe = bestPath
                Exit Function
            End If
        End If
    End If

    pathEnv = ExpandEnvSafe(shell, "%PATH%")
    If pathEnv <> "" Then
        pathDirs = Split(pathEnv, ";")
        For Each pDir In pathDirs
            cleanDir = Trim(Replace(pDir, """", ""))
            If cleanDir <> "" Then
                If fsoObj.FolderExists(cleanDir) Then
                    candidate = fsoObj.BuildPath(cleanDir, "node.exe")
                    If fsoObj.FileExists(candidate) Then
                        ResolveNodeExe = candidate
                        Exit Function
                    End If
                End If
            End If
        Next
    End If

    ResolveNodeExe = "node.exe"
End Function

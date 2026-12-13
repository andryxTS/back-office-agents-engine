Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
watcherDir = fso.GetParentFolderName(WScript.ScriptFullName)
engineRoot = fso.GetParentFolderName(fso.GetParentFolderName(watcherDir))
scriptPath = fso.BuildPath(watcherDir, "backoffice_watcher.py")
cmd = "pythonw.exe """ & scriptPath & """ run --tray"
shell.CurrentDirectory = engineRoot
shell.Run cmd, 0, False

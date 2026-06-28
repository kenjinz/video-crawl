' Video Auto-Downloader — silent launcher.
' Runs app.py with the bundled venv's pythonw.exe (no console window),
' with the working directory pinned to this script's folder.
Option Explicit

Dim fso, shell, here, pyw, app
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
pyw  = fso.BuildPath(here, "venv\Scripts\pythonw.exe")
app  = fso.BuildPath(here, "app.py")

If Not fso.FileExists(pyw) Then
    MsgBox "Cannot find venv\Scripts\pythonw.exe." & vbCrLf & _
           "Make sure the virtual environment is set up in this folder:" & vbCrLf & here, _
           vbCritical, "Video Auto-Downloader"
    WScript.Quit 1
End If

If Not fso.FileExists(app) Then
    MsgBox "Cannot find app.py in:" & vbCrLf & here, vbCritical, "Video Auto-Downloader"
    WScript.Quit 1
End If

shell.CurrentDirectory = here
' 0 = hidden window (pythonw has no console anyway); False = don't wait.
shell.Run """" & pyw & """ """ & app & """", 0, False

' BOT DESK · un solo clic.
' Arranca el panel (puerto 8766) sin ventana de consola y lo abre en el navegador.
' Es idempotente: si ya esta escuchando, no duplica procesos.
Option Explicit

Dim fso, sh, root, py, i, ok
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

root = fso.GetParentFolderName(WScript.ScriptFullName) & "\DESK"

If Not fso.FileExists(root & "\serve.py") Then
  MsgBox "No encuentro " & root & "\serve.py", vbCritical, "BOT DESK"
  WScript.Quit 1
End If

' Python sin consola: primero pythonw en PATH, luego el que trae Hermes, luego python.
py = ""
On Error Resume Next
py = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & _
     "\hermes\tools\python-3.14.9+20261021-win32-x64\pythonw.exe"
If Not fso.FileExists(py) Then
  py = FindInPath("pythonw.exe")
End If
If py = "" Then py = FindInPath("python.exe")
On Error GoTo 0

If py = "" Then
  MsgBox "No encuentro pythonw.exe ni python.exe en el PATH.", vbCritical, "BOT DESK"
  WScript.Quit 1
End If

If Not DeskReady() Then
  sh.CurrentDirectory = root
  sh.Run """" & py & """ """ & root & "\serve.py"" --port 8766", 0, False
End If

ok = False
For i = 1 To 60
  If DeskReady() Then
    ok = True
    Exit For
  End If
  WScript.Sleep 500
Next

If ok Then
  sh.Run "http://127.0.0.1:8766/"
Else
  MsgBox "El BOT DESK no respondio en 30 segundos." & vbCrLf & vbCrLf & _
         "Arrancalo a mano para ver el error:" & vbCrLf & _
         "  cd " & root & vbCrLf & _
         "  python serve.py --port 8766", vbExclamation, "BOT DESK"
End If

Function DeskReady()
  Dim h
  DeskReady = False
  On Error Resume Next
  Set h = CreateObject("MSXML2.XMLHTTP")
  h.Open "GET", "http://127.0.0.1:8766/api/overview", False
  h.Send
  If Err.Number = 0 Then
    If h.Status = 200 Then DeskReady = True
  End If
  On Error GoTo 0
End Function

Function FindInPath(exe)
  Dim p, parts, k
  FindInPath = ""
  On Error Resume Next
  p = sh.ExpandEnvironmentStrings("%PATH%")
  parts = Split(p, ";")
  For Each k In parts
    If k <> "" Then
      If fso.FileExists(k & "\" & exe) Then
        FindInPath = k & "\" & exe
        Exit Function
      End If
    End If
  Next
  On Error GoTo 0
End Function

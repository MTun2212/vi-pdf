Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

appDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = appDir & "\.venv\Scripts\pythonw.exe"
script = appDir & "\run.py"

If Not fso.FileExists(pythonw) Then
    MsgBox "Khong tim thay moi truong Python tai: " & pythonw & vbCrLf & "Hay chay Chay_PDF_Studio.bat de kiem tra.", vbCritical, "PDF Studio"
    WScript.Quit 1
End If

cmd = """" & pythonw & """ """ & script & """"
If WScript.Arguments.Count > 0 Then
    cmd = cmd & " """ & WScript.Arguments(0) & """"
End If

WshShell.CurrentDirectory = appDir
WshShell.Run cmd, 0, False

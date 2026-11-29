Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\bokos\Desktop\VScode\VSProjects\jarvis"
WshShell.Run """C:\Users\bokos\Desktop\VScode\VSProjects\jarvis\venv\Scripts\pythonw.exe"" main.py", 0, False
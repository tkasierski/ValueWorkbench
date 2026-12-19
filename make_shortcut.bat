@echo off
rem Creates (or refreshes) the ValueWorkbench shortcut on the Desktop with the app icon.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'ValueWorkbench.lnk'));" ^
  "$s.TargetPath='%~dp0run.bat'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7;" ^
  "$s.IconLocation='%~dp0src\valueworkbench\ui\assets\icon.ico,0'; $s.Description='ValueWorkbench'; $s.Save()"
rem Make Explorer pick up the new icon instead of a cached one.
ie4uinit.exe -show >nul 2>&1

@echo off
cd /d "%~dp0"
.venv\Scripts\pip install -e ".[build]" || goto :error
.venv\Scripts\pyinstaller --noconfirm --windowed --name ValueWorkbench --paths src src\valueworkbench\__main__.py || goto :error
echo Built dist\ValueWorkbench\ValueWorkbench.exe
pause
exit /b 0
:error
echo Build failed.
pause

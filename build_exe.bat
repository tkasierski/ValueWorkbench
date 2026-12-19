@echo off
cd /d "%~dp0"
.venv\Scripts\pip install -e ".[build]" || goto :error
.venv\Scripts\pyinstaller --noconfirm --windowed --name ValueWorkbench --icon src\valueworkbench\ui\assets\icon.ico --add-data "src\valueworkbench\ui\assets;valueworkbench\ui\assets" --add-data "src\valueworkbench\data;valueworkbench\data" --paths src src\valueworkbench\__main__.py || goto :error
echo Built dist\ValueWorkbench\ValueWorkbench.exe
pause
exit /b 0
:error
echo Build failed.
pause

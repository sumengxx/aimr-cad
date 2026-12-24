@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [机设 AI 桌面工作台] 正在启动原生桌面窗口（关闭窗口自动释放后台服务）...
if exist "python-embed\pythonw.exe" (
  start "" "python-embed\pythonw.exe" -B -X utf8 "tools\desktop_shell.pyw"
  exit /b 0
)
if exist "python-embed\python.exe" (
  "python-embed\python.exe" -B -X utf8 "tools\desktop_shell.py"
  exit /b %errorlevel%
)
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" -B -X utf8 "tools\desktop_shell.pyw"
  exit /b 0
)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -X utf8 "tools\desktop_shell.py"
  exit /b %errorlevel%
)
where pyw >nul 2>&1
if %errorlevel%==0 (
  start "" pyw -3.13 -B -X utf8 "tools\desktop_shell.pyw"
  exit /b 0
)
py -3.13 -B -X utf8 "tools\desktop_shell.py"
pause

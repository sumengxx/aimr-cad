@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo [机设 AI 工作台] 正在检查本地服务，就绪后自动打开浏览器。按 Ctrl+C 退出本次启动的服务。
if exist "python-embed\python.exe" (
  "python-embed\python.exe" -B -X utf8 tools\desktop_shell.py --mode browser
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B -X utf8 tools\desktop_shell.py --mode browser
) else (
  py -3.13 -B -X utf8 tools\desktop_shell.py --mode browser
)
if errorlevel 1 (
  echo [提示] 请检查上方错误。首次使用便携包时，请运行 install_workbench.bat。
  pause
  exit /b 1
)
exit /b 0

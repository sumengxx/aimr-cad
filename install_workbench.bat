@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================
echo   机设 AI 工作台 (AI Modeling Robot) —— 一键安装程序
echo ========================================================
set "PY_CMD="
py -3.13 --version >nul 2>&1 && set "PY_CMD=py -3.13"
if not defined PY_CMD py -3.12 --version >nul 2>&1 && set "PY_CMD=py -3.12"
if not defined PY_CMD py -3.11 --version >nul 2>&1 && set "PY_CMD=py -3.11"
if not defined PY_CMD python --version >nul 2>&1 && set "PY_CMD=python"
if not defined PY_CMD (
  echo [错误] 未检测到 Python 3.11–3.13，请先安装 Python 并勾选 Add to PATH。
  pause
  exit /b 1
)
echo 使用 Python: %PY_CMD%
%PY_CMD% -B -X utf8 tools\install_workbench.py %*
if errorlevel 1 (
  echo.
  echo [提示] 安装过程存在待处理项，请查看上方自检说明。
  pause
  exit /b 1
)
echo.
echo 安装完成！请双击桌面「机设 AI 工作台」图标，或直接运行「启动工作台.bat」。
pause

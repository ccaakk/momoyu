@echo off
rem WorkTimer 一键打包脚本：生成 dist\WorkTimer.exe
cd /d %~dp0
py -3.11 -c "import PIL, pygments" 2>nul
if errorlevel 1 (
  echo [错误] 缺少 Pillow 或 Pygments，请先运行: py -3.11 -m pip install -r requirements.txt
  pause
  exit /b 1
)
py -3.11 -m PyInstaller --clean WorkTimer.spec
echo.
echo 完成！可执行文件: %~dp0dist\WorkTimer.exe
pause

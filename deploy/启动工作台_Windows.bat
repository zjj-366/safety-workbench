@echo off
rem ===== 安全生产法规标准工作台：Windows 双击启动（最小化窗口运行） =====
rem 前提：已安装 Python 3.10+ 并勾选 "Add to PATH"
chcp 65001 >nul
title 安全生产法规标准工作台
cd /d "%~dp0.."

rem 首次运行自动装依赖
python -c "import fastapi, uvicorn" 2>nul || (
  echo [首次运行] 正在安装依赖…
  python -m pip install -r requirements.txt
)

echo [工作台] 启动中：http://127.0.0.1:8000  （关闭本窗口即停止服务）
python run.py
pause

@echo off
rem ===== 取消工作台的 Windows 开机自启 =====
chcp 65001 >nul
schtasks /Delete /TN "SafetyWorkbench" /F
echo 已取消开机自启。
pause

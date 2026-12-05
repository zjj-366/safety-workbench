@echo off
rem ===== 注册 Windows 开机自启（登录时自动后台运行工作台） =====
chcp 65001 >nul
schtasks /Create /F /SC ONLOGON /TN "SafetyWorkbench" ^
  /TR "wscript.exe \"%~dp0启动工作台_后台.vbs\""
if %errorlevel%==0 (
  echo 已注册开机自启 ✓  下次登录 Windows 时工作台将自动在后台运行。
  echo 取消自启：以管理员运行同目录的「移除开机自启_Windows.bat」，或执行
  echo   schtasks /Delete /TN "SafetyWorkbench" /F
) else (
  echo 注册失败（可能需要管理员权限），请右键本文件选择"以管理员身份运行"。
)
pause

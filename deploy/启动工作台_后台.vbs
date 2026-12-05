' 后台静默启动工作台（不弹黑窗口），供开机自启计划任务调用
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
batPath = fso.GetParentFolderName(WScript.ScriptFullName) & "\启动工作台_Windows.bat"
sh.Run "cmd /c """ & batPath & """", 0, False

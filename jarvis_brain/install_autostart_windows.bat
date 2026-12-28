@echo off
chcp 65001 >nul
echo =========================================================
echo   設定 Windows 開機自動啟動 J.A.R.V.I.S. 全語音待命
echo =========================================================

set "SCRIPT_DIR=%~dp0"
set "TARGET=%SCRIPT_DIR%run_jarvis.bat"
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\JARVIS_Voice_Brain.lnk"

powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT%'); $s.TargetPath = '%TARGET%'; $s.WorkingDirectory = '%SCRIPT_DIR%'; $s.WindowStyle = 7; $s.Save()"

if exist "%SHORTCUT%" (
    echo [完成] 已建立開機自動啟動捷徑：%SHORTCUT%
    echo 下次開啟電腦後，J.A.R.V.I.S. 會自動以最小化視窗啟動並在背景等待喚醒詞「Hey Jarvis」。
) else (
    echo [失敗] 無法建立開機啟動捷徑，請確認權限。
)
pause

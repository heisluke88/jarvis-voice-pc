@echo off
chcp 65001 >nul
echo ============================================================
echo   「阿奇」滿血全電腦控制測試版 (全部 37 項工具全開)
echo   無角色扮演 / 啟動即開口控整台 Windows 10/11
echo ============================================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] 建立 Python 虛擬環境...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

echo [2/3] 安裝全電腦控制核心套件（初次需約 30 秒）...
pip install -q -r requirements-core.txt

if not exist ".env" (
    copy .env.example .env >nul
)

:: 檢查 .env 是否仍為預設 placeholder
findstr /C:"your_gemini_api_key_here" .env >nul 2>&1
if %errorlevel%==0 (
    echo.
    echo [設定] 尚未填入 GEMINI_API_KEY（Ultra 訂戶可至 Google AI Studio 領每月免費抵用金）
    set /p USER_KEY="請直接貼上你的 GEMINI_API_KEY 後按 Enter: "
    if not "%USER_KEY%"=="" (
        powershell -NoProfile -Command "(Get-Content .env) -replace 'your_gemini_api_key_here', '%USER_KEY%' | Set-Content .env -Encoding UTF8"
        echo [完成] 已自動寫入 .env，下次啟動不用再貼！
    )
)

echo.
echo [3/3] 啟動「阿奇」滿血全電腦語音控制（免喚醒詞直接開講）...
echo ------------------------------------------------------------
echo 可直接測的重度全電腦控制指令：
echo  - 「阿奇，打開 Chrome 幫我查今天台北天氣，查完整理寫進記事本」
echo  - 「阿奇，把記事本貼齊螢幕左邊、Chrome 貼齊右邊」
echo  - 「阿奇，顯示格線」-^>「點 C4」或「從 A2 拖到 D5」
echo  - 「阿奇，把音量調到 40，順便放下一首歌」
echo  - 「阿奇，幫我看一下桌面資料夾有什麼檔案」
echo  - 「阿奇，全部停下來」（純語音緊急煞車）
echo ------------------------------------------------------------
python -m jarvis.main --mode voice --persona neutral --name 阿奇 --voice Aoede --no-wake-word
pause

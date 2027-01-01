@echo off
chcp 65001 >nul
echo ============================================================
echo   「阿奇 1.6（賈維斯）」全電腦語音控制系統
echo   固定賈維斯個性 / 聲音 Charon / 喊「賈維斯」喚醒（60 秒待命）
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
    echo [設定] 尚未填入 GEMINI_API_KEY
    set /p USER_KEY="請直接貼上您的 GEMINI_API_KEY 後按 Enter: "
    if not "%USER_KEY%"=="" (
        powershell -NoProfile -Command "(Get-Content .env) -replace 'your_gemini_api_key_here', '%USER_KEY%' | Set-Content .env -Encoding UTF8"
        echo [完成] 已自動寫入 .env，下次啟動不用再貼！
    )
)

echo.
echo [3/3] 啟動「賈維斯（阿奇 1.6）」全電腦語音控制...
echo ------------------------------------------------------------
echo  - 預設先喊「賈維斯」喚醒，60 秒內可直接接著講；閒置 60 秒自動回待命
echo  - 講話到一半可隨時插話；說「繼續」接著講；說「停」「全部停下來」中止動作
echo  - 紅線動作會先說明，聽到麥克風親口說「確認」才執行（30 秒單次有效）
echo ------------------------------------------------------------
python -m jarvis.main --mode voice
pause

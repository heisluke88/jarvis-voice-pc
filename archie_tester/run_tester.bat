@echo off
chcp 65001 >nul
echo ================================================
echo   「阿奇」純語音控電腦測試器 (Windows 10/11)
echo ================================================

if not exist ".venv\Scripts\python.exe" (
    echo [安裝] 建立虛擬環境並安裝 6 個輕量套件...
    python -m venv .venv
    call .venv\Scripts\activate.bat
    pip install -q google-genai sounddevice mss pyautogui pyperclip Pillow
) else (
    call .venv\Scripts\activate.bat
)

echo.
echo 請選擇測試模式：
echo   [1] 免 API Key 本機實測（測試截圖、透明 A1-F6 格線、記事本中文輸入）
echo   [2] 即時語音控電腦實測（需輸入 GEMINI_API_KEY）
echo.
set /p MODE="請輸入 1 或 2: "

if "%MODE%"=="1" (
    python voice_pc_tester.py --test-local
    pause
    exit /b 0
)

if "%GEMINI_API_KEY%"=="" (
    set /p GEMINI_API_KEY="請貼上你的 GEMINI_API_KEY: "
)
python voice_pc_tester.py --live
pause

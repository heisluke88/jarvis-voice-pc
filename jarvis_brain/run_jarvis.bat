@echo off
chcp 65001 >nul
echo ===================================================
echo   J.A.R.V.I.S. 全語音電腦控制大腦 (Windows 10/11)
echo ===================================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] 建立 Python 虛擬環境...
    python -m venv .venv
)

call .venv\Scripts\activate.bat

if not exist ".env" (
    copy .env.example .env >nul
    echo [提示] 已自動建立 .env，請先填入你的 GEMINI_API_KEY 後再重新執行！
    notepad .env
    exit /b 0
)

echo [2/3] 檢查相依套件...
pip install -q -r requirements.txt

echo [3/3] 啟動 J.A.R.V.I.S. 語音大腦...
python -m jarvis.main --mode voice
pause

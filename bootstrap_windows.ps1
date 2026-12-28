# Windows 10/11 一鍵自動下載並啟動「阿奇」滿血全電腦控制系統（全部 37 項工具全開）
$ErrorActionPreference = "Stop"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  正在自動下載「阿奇滿血全電腦控制系統 + 完整賈維斯大腦」..." -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 檢查 Python 是否已安裝
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    Write-Host "[提示] 尚未偵測到 Python，請先到 Microsoft Store 安裝 Python 3.12 後再重新執行這行指令。" -ForegroundColor Yellow
    exit 1
}
python --version

$destRoot = Join-Path ([Environment]::GetFolderPath("Desktop")) "jarvis-voice-pc"
$zipPath = Join-Path $env:TEMP "jarvis-voice-pc.zip"
$extractTemp = Join-Path $env:TEMP "jarvis-voice-pc-extract"
$zipUrl = "https://github.com/heisluke88/jarvis-voice-pc/archive/refs/heads/main.zip"

Write-Host "[1/3] 從 GitHub 下載最新版本..."
Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath

if (Test-Path $extractTemp) { Remove-Item $extractTemp -Recurse -Force }
Expand-Archive -Path $zipPath -DestinationPath $extractTemp -Force

$innerDir = Join-Path $extractTemp "jarvis-voice-pc-main"
if (-not (Test-Path $destRoot)) {
    New-Item -ItemType Directory -Path $destRoot | Out-Null
}

# 保留既有的 .env、.venv 與 data/，只更新程式碼檔案
Copy-Item -Path (Join-Path $innerDir "*") -Destination $destRoot -Recurse -Force
Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
Remove-Item $extractTemp -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "[2/3] 檔案已更新至桌面：$destRoot" -ForegroundColor Green
Write-Host "[3/3] 啟動「阿奇」滿血全電腦控制系統（全部 37 項工具）..." -ForegroundColor Green

Set-Location (Join-Path $destRoot "jarvis_brain")
& cmd /c "run_archie_full.bat"

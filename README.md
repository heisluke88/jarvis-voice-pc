# Windows 10/11 全免手觸語音電腦控制系統

本倉庫包含兩個版本，讓你先快速測試手感，滿意後再切換到完整賈維斯大腦：

- **`archie_tester/`（阿奇極簡測試版）**：單檔、無角色扮演、免喚醒詞、只需要 6 個輕量套件，支援免 API Key 硬體測試與 Gemini Live 即時純語音實測。
- **`jarvis_brain/`（完整 J.A.R.V.I.S. 大腦）**：本地離線喚醒詞（`Hey Jarvis`）、長期記憶與習慣學習、透明免焦點 HUD + `A1–F6` 螢幕格線、純語音安全口令雙重確認、Gemini Computer Use 全螢幕多步 GUI 操作、行事曆／Gmail／智慧家電與開機自啟動。

## Windows 一行指令自動下載並啟動「阿奇」測試

打開 Windows **PowerShell**，貼上這一行按 Enter（免裝 Git，會自動下載到桌面 `jarvis-voice-pc` 並啟動測試選單）：

```powershell
irm https://raw.githubusercontent.com/heisluke88/jarvis-voice-pc/main/bootstrap_windows.ps1 | iex
```

啟動選單後：
- 按 **`1`**：免 API Key，直接實測螢幕截圖、透明 `A1–F6` 格線與自動開記事本打繁體中文。
- 按 **`2`**：貼上你的 `GEMINI_API_KEY`，直接開口說「阿奇，打開記事本」「阿奇，顯示格線」「阿奇，點 C4」「阿奇，往下滑」。

## 切換成完整賈維斯版

檔案已在桌面的 `jarvis-voice-pc\jarvis_brain\`：
1. 雙擊 `run_jarvis.bat`（首次會自動打開 `.env` 讓你貼 `GEMINI_API_KEY` 與設定專屬語音口令）。
2. 想開機自動啟動全語音待命，執行一次 `install_autostart_windows.bat` 即可。

詳細說明與 Google AI Ultra 每月免費 API 抵用金領取步驟請見 [`jarvis_brain/README.md`](jarvis_brain/README.md)。

# Windows 10/11 全免手觸全電腦語音控制系統

以 **Gemini Live API**（`gemini-live-1`）+ **Gemini Computer Use API**（`gemini-helium` + `ENVIRONMENT_DESKTOP`）打造，完整 37 項工具涵蓋整台 Windows 電腦操作，支援兩種人格切換：
- **「阿奇」滿血全控測試模式**（`jarvis_brain/run_archie_full.bat`）：無角色扮演、免喚醒詞直接開講，**全部 37 項全電腦控制工具全開**。
- **「J.A.R.V.I.S.」賈維斯管家模式**（`jarvis_brain/run_jarvis.bat`）：同一套 37 項滿血大腦，加上賈維斯人格、本地離線喚醒詞（`Hey Jarvis`）與開機自啟動。

## Windows 一行指令自動下載並啟動「阿奇」滿血全電腦控制

打開 Windows **PowerShell**，貼上這一行按 Enter（自動下載到桌面 `jarvis-voice-pc`、安裝核心套件、引導貼上 `GEMINI_API_KEY` 並直接啟動）：

```powershell
irm https://raw.githubusercontent.com/heisluke88/jarvis-voice-pc/main/bootstrap_windows.ps1 | iex
```

## 你可以直接測的全電腦控制能力（全部 37 項工具）

1. **全螢幕多步視覺 GUI 自主接管（Gemini Computer Use）**：「阿奇，幫我打開 Chrome 查今天台北天氣，查完整理重點打進記事本」
2. **單步視覺點擊 & 透明 A1–F6 格線放大拖曳**：「點右上角設定齒輪」、「顯示格線」→「點 C4」／「放大 C4」／「從 A2 拖到 D5」
3. **完整語音鍵盤與滑鼠**：「輸入明天三點開會然後送出」、「全選複製」、「貼上」、「復原」、「切視窗」、「往下滑一頁」
4. **Windows 系統與視窗管理**：「把記事本貼齊左邊、Chrome 貼齊右邊」、「把音量調到 40」、「播下一首歌」、「列出桌面檔案」、「自動整理下載資料夾」
5. **受控 PowerShell 終端機**：「幫我跑一下 `ipconfig` 看本機 IP」
6. **長期記憶、行事曆、Gmail、Home Assistant 智慧家電**：「記住我的工作資料夾在 D 槽 Projects」、「明天下午三點加一個開會行程」
7. **純語音安全口令授權 & 語音緊急煞車**：刪除檔案／寄信／提權等高風險動作改以口頭唸出專屬安全口令放行（預設 `賈維斯授權`，可在 `.env` 修改）；隨時說「全部停下來」立即緊急中止。

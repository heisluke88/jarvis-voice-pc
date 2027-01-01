# 交代單 4：只做 Charon（給反重力）
取代交代單 2、3。老闆已選定 Gemini 2.5 的 Charon，這次只做 9 段，費用不到 NT$5。

1. 在 `voice-audition` 分支先 `git pull`，進到 `voice_audition`。
2. 用阿奇平常那個 Python 執行 `python charon.py`（需要阿奇已經裝的 google-genai；沒有的話在這個資料夾另建 venv 再裝，不要動阿奇的環境）。斷掉可以再跑，最多再跑 2 次。
3. 寫「結果4.md」：第一行「做好了」或「沒做成」，再貼程式印出的內容。
4. 只把「Charon.zip」和「結果4.md」推回 `voice-audition` 分支。有幾段沒成功也照樣推。

另外：阿奇 1.6 的聲音請先設 Charon，不要再另外挑；口吻用「冷靜、沉穩、低沉有磁性且俐落的 AI 管家」。頭盔音效 Claude 會處理。

規矩一樣：不播聲音、不開視窗、不印金鑰、不推其他檔、不動 main、不複製任何真人的聲音。

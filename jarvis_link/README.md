# 賈維斯 ↔ 阿奇 1.6 接線（5 賈維斯總整合）
這裡沒有客戶資料、沒有金鑰。語音檔是電腦合成的。

| 檔 | 做什麼 |
|---|---|
| `voice_link.js` | 接線本體，賈維斯裡用的就是這一支 |
| `test_link.cjs` | 接線單元測試，不連網：`node jarvis_link/test_link.cjs` |
| `run22.cjs` | 接入單第七節的 22 句。不出聲、電腦動作全部模擬 |
| `bridge_sim.py` | 22 句專用：1.6 不改，只把開著的視窗換成假的 |
| `語音/` | 22 句的合成語音 |
| `建議修正_1.6.patch` | 給 2 號：兩個要修的地方，已在雲端試過 |

## 跑 22 句
1. 先不花錢走一遍接線：`node jarvis_link/test_link.cjs`
2. `node jarvis_link/run22.cjs --live 0.6`，上限寫死最多 0.6 美元，會超過就不送。花費記在 `jarvis_link/結果/帳本.jsonl`，重跑會接著累計，**不要刪**。
3. 只補沒過的：`node jarvis_link/run22.cjs --live 0.6 --only t3,c2`
4. 把 `結果/帳本.jsonl`、`結果/結果.jsonl` 用 `git add -f` 推上來，不推聲音檔。

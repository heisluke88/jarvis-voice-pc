# -*- coding: utf-8 -*-
"""前 6 名改講中文。只產生檔案，不播放。用法：python voice_zh.py（做過的會跳過）"""
import json, sys, time, urllib.error, zipfile
from pathlib import Path
import voice_audition as va

IDS = ["en-gb-podcaster-5", "en-gb-storyteller-4", "en-gb-advisor-3", "en-gb-tutor-8", "en-gb-concierge-10", "en-gb-tutor-2"]
TEXT = "歡迎回來，先生。所有系統都已經上線，您要的報表我準備好了，目前沒有緊急的事。需要我繼續，還是您想先休息一下？"
STYLE = "speaks natural Taiwan Mandarin with clear pronunciation; calm, composed, polite butler, dry understated wit, unhurried"
OUT = Path(__file__).resolve().parent / "中文試音"
MAX_CALLS = 12

def main():
    key = va.get_key(); OUT.mkdir(exist_ok=True); calls = 0; fails = []
    for n, vid in enumerate(IDS, 1):
        f = OUT / f"{n}_{vid}.wav"
        if f.exists() and f.stat().st_size > 48000: continue
        body = {"model": va.MODEL, "input": [{"type": "user_input", "content": [{"type": "text", "text": TEXT,
                "annotations": [{"type": "speech_metadata", "style": STYLE}]}]}],
                "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": vid}]}}
        for t in range(3):
            if calls >= MAX_CALLS: fails.append("到呼叫次數上限"); break
            calls += 1
            try:
                b = va.audio_of(va.call(key, "/interactions", body)); tmp = f.with_suffix(".part"); tmp.write_bytes(b); tmp.replace(f); break
            except urllib.error.HTTPError as e:
                msg = f"{vid}: {e.code} {e.read()[:200].decode('utf-8', 'replace')}"
                if (e.code == 429 or e.code >= 500) and t < 2: time.sleep(float(va.os.getenv("VOICE_WAIT", "30"))); continue
                fails.append(msg); break
            except Exception as e: fails.append(f"{vid}: {type(e).__name__} {e}"); break
    done = sorted(OUT.glob("*.wav"))
    with zipfile.ZipFile(OUT.parent / "中文試音.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in done: z.write(p, p.name)
    print(f"{'做好了' if len(done) == len(IDS) else '沒做成'}：{len(done)}/{len(IDS)} 個中文聲音，失敗 {len(fails)} 個")
    for x in fails: print(" -", x)
    return 0 if len(done) == len(IDS) else 1

if __name__ == "__main__": sys.exit(main())

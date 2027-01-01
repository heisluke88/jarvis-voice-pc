# -*- coding: utf-8 -*-
"""老闆已選定：Gemini 2.5 的 Charon。這支產生標準音，再產生停用後能接手的幾種 Charon，拿來比誰最像。
只產生檔案，不播放。用法：python charon.py（做過的會跳過，可重跑）"""
import asyncio, base64, json, os, re, struct, sys, time, urllib.error, zipfile
from pathlib import Path
import voice_audition as va

TEXT = "Sir，語音核心已恢復至第一版黃金參數設定。所有系統運作正常，隨時可以開始自由對話。"
PRE = "請以冷靜、沉穩、低沉有磁性且俐落的AI管家口吻平穩說出："     # 老闆那一頁用的口吻，一字不改
STYLE = "冷靜、沉穩、低沉有磁性且俐落的AI管家口吻，平穩"
SYS = ("你是賈維斯，一位AI管家。說話冷靜、沉穩、低沉有磁性而且俐落，語調平穩，使用繁體中文（台灣用語）。"
       "使用者給你一段文字時，請一字不差唸出來，不要加任何字。")
LIVE = "gemini-live-1"
JOBS = [("標準_1", "old", "gemini-2.5-flash-preview-tts"), ("標準_2", "old", "gemini-2.5-flash-preview-tts"), ("標準_3", "old", "gemini-2.5-flash-preview-tts"),
        ("新版朗讀_1", "new", "gemini-3.8-flash-tts"), ("新版朗讀_2", "new", "gemini-3.8-flash-tts"), ("新版快速", "new", "gemini-3.8-flash-lite-tts"),
        ("即時_1", "live", LIVE), ("即時_2", "live", LIVE), ("即時_3", "live", LIVE)]
OUT = Path(__file__).resolve().parent / "Charon"; MAX_CALLS = 25; calls = 0

def wav(pcm, sr=24000):
    return b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16) + b"data" + struct.pack("<I", len(pcm)) + pcm

def rest(key, path, body):
    for t in range(3):
        try: return va.call(key, path, body)
        except urllib.error.HTTPError as e:
            msg = f"{e.code} {e.read()[:250].decode('utf-8', 'replace')}"
            if (e.code == 429 or e.code >= 500) and t < 2: time.sleep(float(os.getenv("VOICE_WAIT", "30"))); continue
            raise RuntimeError(msg)

def old(key, model):
    d = rest(key, f"/models/{model}:generateContent", {"contents": [{"parts": [{"text": PRE + TEXT}]}], "generationConfig":
        {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}}}})
    for c in d.get("candidates", []):
        for p in (c.get("content") or {}).get("parts", []):
            x = p.get("inlineData") or {}
            if x.get("data"):
                b = base64.b64decode(x["data"]); m = re.search(r"rate=(\d+)", x.get("mimeType", ""))
                return b if b[:4] == b"RIFF" else wav(b, int(m.group(1)) if m else 24000)
    raise RuntimeError("回覆裡沒有聲音")

def new(key, model):
    return va.audio_of(rest(key, "/interactions", {"model": model, "input": [{"type": "user_input", "content": [{"type": "text", "text": TEXT,
        "annotations": [{"type": "speech_metadata", "style": STYLE}]}]}], "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": "Charon"}]}}))

def live(key, model):
    from google import genai      # 阿奇本來就裝了這個套件
    async def run():
        c = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        cfg = {"response_modalities": ["AUDIO"], "system_instruction": SYS,
               "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": "Charon"}}}, "output_audio_transcription": {}}
        buf, said, first = b"", "", None
        async with c.aio.live.connect(model=model, config=cfg) as s:
            t = time.time(); await s.send_realtime_input(text=TEXT)
            async for m in s.receive():
                sc = getattr(m, "server_content", None)
                if not sc: continue
                tx = getattr(sc, "output_transcription", None)
                if tx and getattr(tx, "text", None): said += tx.text
                for p in getattr(getattr(sc, "model_turn", None), "parts", None) or []:
                    d = getattr(getattr(p, "inline_data", None), "data", None)
                    if d: first = first or round(time.time() - t, 2); buf += d
                if getattr(sc, "turn_complete", False): break
        if not buf: raise RuntimeError("沒有收到聲音")
        return wav(buf), {"said": said, "first_audio_sec": first}
    return asyncio.run(asyncio.wait_for(run(), 60))

def main():
    global calls
    key = va.get_key(); OUT.mkdir(exist_ok=True); mf = OUT / "清單.json"
    info = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}; fails = []
    for name, kind, model in JOBS:
        f = OUT / f"{name}.wav"
        if f.exists() and f.stat().st_size > 48000: continue
        if calls >= MAX_CALLS: fails.append("到呼叫次數上限"); break
        calls += 1; t = time.time(); extra = {}
        try:
            b = {"old": old, "new": new, "live": live}[kind](key, model)
            if isinstance(b, tuple): b, extra = b
            tmp = f.with_suffix(".part"); tmp.write_bytes(b); tmp.replace(f)
            info[name] = {"model": model, "total_sec": round(time.time() - t, 2), **extra}
        except Exception as e: fails.append(f"{name}: {type(e).__name__} {str(e).replace(key, '***')[:250]}")
    done = sorted(OUT.glob("*.wav")); info["fails"] = fails
    mf.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    with zipfile.ZipFile(OUT.parent / "Charon.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in done + [mf]: z.write(p, p.name)
    print(f"{'做好了' if len(done) == len(JOBS) else '沒做成'}：{len(done)}/{len(JOBS)} 段，失敗 {len(fails)} 個")
    for x in fails: print(" -", x)
    return 0 if len(done) == len(JOBS) else 1

if __name__ == "__main__": sys.exit(main())

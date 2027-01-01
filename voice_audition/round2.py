# -*- coding: utf-8 -*-
"""第二輪：用文字設計 6 個全新聲音（不模仿任何真人），各講中文和英文；再加上一輪前 6 名的中文。
只產生檔案，不播放。用法：python round2.py（做過的會跳過，可重跑）"""
import json, sys, time, urllib.error, zipfile
from pathlib import Path
import voice_audition as va
import voice_zh

D = [ # 每個只寫固定特質，一到兩句
 ("A", "en-GB", "A refined British AI butler in his early forties with crisp Received Pronunciation: calm, dry, impeccably courteous. Clear mid-range baritone, lightly resonant, never booming."),
 ("B", "en-GB", "A composed British personal assistant around forty with a standard southern English accent. Smooth, articulate, understated wit, bright clear midrange and very little bass."),
 ("C", "en-GB", "A cool, precise ship's computer voice, male, polished Received Pronunciation. Even, unhurried, quietly confident, with a subtle hint of irony."),
 ("D", "cmn-CN", "A composed male AI butler around forty who speaks clear standard Mandarin with a light Taiwan accent. Calm, courteous, dry wit, clear mid-range voice, unhurried."),
 ("E", "cmn-CN", "A refined, quietly confident male assistant in his forties speaking crisp natural Mandarin. Smooth and articulate, bright midrange, very little bass, never cheerful or salesy."),
 ("F", "cmn-CN", "A cool, precise male spaceship computer speaking standard Mandarin. Even, polite, slightly ironic, clean and lightly resonant."),
]
ZH, EN, OUT, MAX_CALLS = voice_zh.TEXT, va.TEXT, Path(__file__).resolve().parent / "第二輪", 50
calls = 0; fails = []

def go(key, path, body):
    global calls
    for t in range(3):
        if calls >= MAX_CALLS: raise RuntimeError("到呼叫次數上限")
        calls += 1
        try: return va.call(key, path, body)
        except urllib.error.HTTPError as e:
            msg = f"{e.code} {e.read()[:250].decode('utf-8', 'replace')}"
            if (e.code == 429 or e.code >= 500) and t < 2: time.sleep(float(va.os.getenv("VOICE_WAIT", "30"))); continue
            raise RuntimeError(msg)

def say(key, voice, text, style):
    b = {"model": va.MODEL, "input": [{"type": "user_input", "content": [{"type": "text", "text": text,
         "annotations": [{"type": "speech_metadata", "style": style}]}]}],
         "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": voice}]}}
    return va.audio_of(go(key, "/interactions", b))

def save(f, b): t = f.with_suffix(".part"); t.write_bytes(b); t.replace(f)

def main():
    key = va.get_key(); OUT.mkdir(exist_ok=True); idf = OUT / "設計聲音.json"
    ids = json.loads(idf.read_text(encoding="utf-8")) if idf.exists() else {}
    jobs = []
    for n, lang, desc in D:
        try:
            if n not in ids:
                r = go(key, "/voices", {"store": True, "voice": {"model": va.MODEL, "type": "prompted", "display_name": f"Butler {n}",
                       "gender": "male", "language_code": lang, "prompted": {"input": desc}}})
                r = r.get("voice") or r; ids[n] = r["id"]
                idf.write_text(json.dumps(ids, ensure_ascii=False, indent=1), encoding="utf-8")
            jobs += [(f"{n}_中文", ids[n], ZH, voice_zh.STYLE), (f"{n}_英文", ids[n], EN, va.STYLE)]
        except Exception as e: fails.append(f"設計 {n}: {e}")
    jobs += [(f"{i}_中文", v, ZH, voice_zh.STYLE) for i, v in enumerate(voice_zh.IDS, 1)]
    for name, v, text, style in jobs:
        f = OUT / f"{name}.wav"
        if f.exists() and f.stat().st_size > 48000: continue
        try: save(f, say(key, v, text, style))
        except Exception as e: fails.append(f"{name}: {e}")
    lag = []
    for n in list(ids)[:1]:      # 量一句短回話要等多久
        for _ in range(3):
            try: t = time.time(); say(key, ids[n], "好的，先生，已經打開了。", voice_zh.STYLE); lag.append(round(time.time() - t, 2))
            except Exception as e: fails.append(f"量速度: {e}"); break
    done = sorted(OUT.glob("*.wav"))
    (OUT / "清單2.json").write_text(json.dumps({"designs": D, "ids": ids, "lag": lag, "fails": fails}, ensure_ascii=False, indent=1), encoding="utf-8")
    with zipfile.ZipFile(OUT.parent / "第二輪.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in done + [OUT / "清單2.json"]: z.write(p, p.name)
    print(f"{'做好了' if len(done) == 18 else '沒做成'}：{len(done)}/18 段，短句等待秒數 {lag}，失敗 {len(fails)} 個")
    for x in fails: print(" -", x)
    return 0 if len(done) == 18 else 1

if __name__ == "__main__": sys.exit(main())

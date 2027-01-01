# -*- coding: utf-8 -*-
"""老闆選定新版 Charon（gemini-3.8-flash-lite-tts）。這支量兩件事：
1. 邊產生邊收，第一聲要等幾秒；2. 用口吻設定讓語速跟舊版一樣。只產生檔案，不播放。用法：python speed.py"""
import base64, json, sys, time, urllib.error, urllib.request, zipfile
from pathlib import Path
import charon, voice_audition as va

LITE = "gemini-3.8-flash-lite-tts"
STD = "gemini-3.8-flash-tts"
S1 = charon.STYLE + "，語速明快，句子之間停頓短，不拖"
S2 = charon.STYLE + "，正常說話速度，俐落不拖長音"
S3 = charon.STYLE
# 名稱、型號、口吻、文字、次數
PLAN = [("短句_L", LITE, S1, "好的，先生，已經打開了。", 2), ("短句_S", STD, S1, "好的，先生，已經打開了。", 2),
        ("中句_L", LITE, S1, "先生，今天有三件事要處理，第一件是下午兩點的會議。", 1), ("中句_S", STD, S1, "先生，今天有三件事要處理，第一件是下午兩點的會議。", 1),
        ("標準_L_明快", LITE, S1, charon.TEXT, 2), ("標準_L_俐落", LITE, S2, charon.TEXT, 2),
        ("標準_S_明快", STD, S1, charon.TEXT, 2), ("標準_S_俐落", STD, S2, charon.TEXT, 2), ("標準_S_原口吻", STD, S3, charon.TEXT, 2)]
TOTAL = sum(x[4] for x in PLAN)
OUT = Path(__file__).resolve().parent / "速度"

def audio_bits(o):
    """串流事件裡只收聲音的 base64，不管它包在哪一層"""
    if isinstance(o, dict):
        d = o.get("data")
        if isinstance(d, str) and len(d) > 40 and ("audio" in str(o.get("type", "")) or "audio" in str(o.get("mime_type", ""))): yield d
        else:
            for v in o.values(): yield from audio_bits(v)
    elif isinstance(o, list):
        for v in o: yield from audio_bits(v)

def stream(key, model, style, text):
    body = {"model": model, "stream": True, "input": [{"type": "user_input", "content": [{"type": "text", "text": text,
            "annotations": [{"type": "speech_metadata", "style": style}]}]}], "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": "Charon"}]}}
    req = urllib.request.Request(va.API + "/interactions?alt=sse", json.dumps(body).encode(), {"x-goog-api-key": key, "Content-Type": "application/json"})
    t = time.time(); first = None; buf = b""; kinds = {}
    with urllib.request.urlopen(req, timeout=60) as r:
        for line in r:
            line = line.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line.endswith("[DONE]"): continue
            try: o = json.loads(line[5:])
            except ValueError: continue
            k = str(o.get("event_type") or o.get("type")); kinds[k] = kinds.get(k, 0) + 1
            if "complete" in k and buf: continue          # 最後的總結事件可能重複附上整段聲音
            for d in audio_bits(o):
                if first is None: first = round(time.time() - t, 2)
                buf += base64.b64decode(d)
    if not buf: raise RuntimeError(f"串流裡沒有聲音，事件：{kinds}")
    return (buf if buf[:4] == b"RIFF" else charon.wav(buf)), {"first": first, "total": round(time.time() - t, 2), "events": kinds}

def main():
    key = va.get_key(); OUT.mkdir(exist_ok=True); info = {}; fails = []
    for name, model, style, text, times in PLAN:
        for i in range(1, times + 1):
            n = f"{name}_{i}"
            try: b, info[n] = stream(key, model, style, text); (OUT / f"{n}.wav").write_bytes(b)
            except urllib.error.HTTPError as e: fails.append(f"{n}: {e.code} {e.read()[:250].decode('utf-8', 'replace')}")
            except Exception as e: fails.append(f"{n}: {type(e).__name__} {str(e).replace(key, '***')[:250]}")
    (OUT / "清單.json").write_text(json.dumps({"lines": info, "fails": fails}, ensure_ascii=False, indent=1), encoding="utf-8")
    with zipfile.ZipFile(OUT.parent / "速度.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(OUT.glob("*")): z.write(p, p.name)
    print(f"{'做好了' if len(info) == TOTAL else '沒做成'}：{len(info)}/{TOTAL} 段，失敗 {len(fails)} 個")
    for k, v in info.items(): print(f" {k}：第一聲 {v['first']} 秒，全部 {v['total']} 秒")
    for x in fails: print(" -", x)
    return 0 if len(info) == TOTAL else 1

if __name__ == "__main__": sys.exit(main())

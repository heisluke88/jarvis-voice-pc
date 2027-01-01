# -*- coding: utf-8 -*-
"""老闆已選定 D3：新版 Charon（gemini-3.8-flash-lite-tts），口吻固定。這支只量邊產生邊收的等待時間。
只產生檔案，不播放。用法：python speed.py"""
import base64, json, sys, time, urllib.error, urllib.request, zipfile
from pathlib import Path
import charon, voice_audition as va

LITE = "gemini-3.8-flash-lite-tts"
S = charon.STYLE      # 老闆聽過選定的口吻，不可以改
PLAN = [("短句", LITE, S, "好的，先生，已經打開了。", 3), ("中句", LITE, S, "先生，今天有三件事要處理，第一件是下午兩點的會議。", 2),
        ("長句", LITE, S, "早安，先生。昨晚沒有緊急的事。今天上午要先確認材料，下午兩點有一場會議，結束後我會提醒您回電話。", 2), ("標準", LITE, S, charon.TEXT, 2)]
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

def text_only(key):
    """試阿奇能不能只給文字、不出聲音（可以的話，聲音只算 D3 一份錢）"""
    import asyncio
    from google import genai
    async def run():
        c = genai.Client(api_key=key, http_options={"api_version": "v1beta"}); txt = ""; snd = 0; first = None; use = None
        async with c.aio.live.connect(model=charon.LIVE, config={"response_modalities": ["TEXT"], "system_instruction": "你是賈維斯，用繁體中文簡短回答。"}) as s:
            t = time.time(); await s.send_realtime_input(text="賈維斯，跟我說早安。")
            async for m in s.receive():
                u = getattr(m, "usage_metadata", None)
                if u: use = str(u)[:600]
                sc = getattr(m, "server_content", None)
                if not sc: continue
                for p in getattr(getattr(sc, "model_turn", None), "parts", None) or []:
                    if getattr(p, "text", None): first = first or round(time.time() - t, 2); txt += p.text
                    d = getattr(getattr(p, "inline_data", None), "data", None)
                    if d: snd += len(d)
                if getattr(sc, "turn_complete", False): break
        return {"ok": bool(txt) and not snd, "text": txt, "audio_bytes": snd, "first": first, "usage": use}
    try: return asyncio.run(asyncio.wait_for(run(), 45))
    except Exception as e: return {"ok": False, "error": f"{type(e).__name__} {str(e).replace(key, '***')[:300]}"}

def main():
    key = va.get_key(); OUT.mkdir(exist_ok=True); info = {}; fails = []
    for name, model, style, text, times in PLAN:
        for i in range(1, times + 1):
            n = f"{name}_{i}"
            try: b, info[n] = stream(key, model, style, text); (OUT / f"{n}.wav").write_bytes(b)
            except urllib.error.HTTPError as e: fails.append(f"{n}: {e.code} {e.read()[:250].decode('utf-8', 'replace')}")
            except Exception as e: fails.append(f"{n}: {type(e).__name__} {str(e).replace(key, '***')[:250]}")
    tx = text_only(key)
    (OUT / "清單.json").write_text(json.dumps({"lines": info, "text_only": tx, "fails": fails}, ensure_ascii=False, indent=1), encoding="utf-8")
    with zipfile.ZipFile(OUT.parent / "速度.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(OUT.glob("*")): z.write(p, p.name)
    print(f"{'做好了' if len(info) == TOTAL else '沒做成'}：{len(info)}/{TOTAL} 段，失敗 {len(fails)} 個")
    print(f" 阿奇只出文字：{'可以' if tx['ok'] else '不行'} {tx.get('error', '')}")
    for k, v in info.items(): print(f" {k}：第一聲 {v['first']} 秒，全部 {v['total']} 秒")
    for x in fails: print(" -", x)
    return 0 if len(info) == TOTAL else 1

if __name__ == "__main__": sys.exit(main())

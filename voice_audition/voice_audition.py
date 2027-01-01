# -*- coding: utf-8 -*-
"""賈維斯聲音試音：抓 Google 英國腔男聲，每個唸 3 句英文，存成 wav。
只產生檔案，不播放聲音、不開視窗、不改阿奇的任何檔。只用 Python 內建功能，不用安裝。
用法：python voice_audition.py            （做過的會自動跳過，可重跑）"""
import base64, json, os, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

API = os.getenv("VOICE_API", "https://generativelanguage.googleapis.com/v1beta")
MODEL = "gemini-3.8-flash-tts"
MAX_VOICES = 60          # 最多 60 個
MAX_SECONDS = 1200       # 全部音檔加起來最多 20 分鐘，超過就停（費用上限，約 NT$18）
MAX_CALLS = 75           # 產生聲音最多呼叫次數（含重試）
TEXT = ("Good evening, sir. All systems are online. "
        "I have prepared the reports you asked for, and there is nothing urgent. "
        "Shall I continue, or would you prefer to rest?")
STYLE = "calm, composed, polite, dry understated wit, unhurried"
OUT = Path(__file__).resolve().parent / "試音結果"

def get_key():
    k = os.getenv("GEMINI_API_KEY", "").strip()
    env = Path.home() / ".archie_voice_pc" / ".env"     # 阿奇原本就放在這裡
    if not k and env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("GEMINI_API_KEY="):
                k = line.split("=", 1)[1].strip().strip('"\'')
    if not k:
        sys.exit("沒做成：找不到 Google 金鑰（環境變數或阿奇的 .env）")
    return k

class Stop(Exception): pass

def call(key, path, body=None, query=None):
    url = API + path + ("?" + urllib.parse.urlencode(query, doseq=True) if query else "")
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None,
                                 {"x-goog-api-key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)

def list_voices(key):
    got, token = [], None
    while True:
        q = {"type": "prebuilt", "language_code": "en-GB", "gender": "male",
             "pitch": ["low", "medium"], "page_size": 1000}
        if token: q["page_token"] = token
        d = call(key, "/voices", query=q)
        got += d.get("voices", [])
        token = d.get("next_page_token") or d.get("nextPageToken")
        if not token: return got

def field(v, k):
    x = v.get(k) or (v.get("usage") or {}).get(k) if isinstance(v.get("usage"), dict) else v.get(k)
    return ", ".join(map(str, x)) if isinstance(x, list) else str(x or "")

def rank(v):
    """中音優先，再看說明文字像不像管家、助理；只決定先試誰，不決定誰贏。"""
    t = json.dumps(v, ensure_ascii=False).lower()
    good = ("butler", "calm", "composed", "refined", "polite", "formal", "assistant", "advisor", "received pronunciation",
            "rp", "london", "articulate", "smooth", "professional", "sophisticated", "measured", "precise")
    bad = ("child", "elderly", "cartoon", "excited", "villain", "gravel", "glasgow", "scottish", "monster")
    return (-(field(v, "pitch").lower() == "medium") * 2 - sum(w in t for w in good) + 2 * sum(w in t for w in bad), v["id"])

def audio_of(d):
    hit = None
    for s in d.get("steps", []):
        for c in s.get("content") or []:
            if c.get("type") == "audio" and c.get("data"): hit = c["data"]
    hit = hit or (d.get("output_audio") or {}).get("data")
    if not hit: raise ValueError("回覆裡沒有聲音")
    b = base64.b64decode(hit)
    if b[:4] != b"RIFF": raise ValueError("回來的不是 wav")
    return b

def main():
    key = get_key(); OUT.mkdir(exist_ok=True); fails = []; calls = 0
    try: voices = list_voices(key)
    except urllib.error.HTTPError as e:
        sys.exit(f"沒做成：抓聲音名單失敗，代碼 {e.code}：{e.read()[:300].decode('utf-8', 'replace')}")
    seen = {v["id"]: v for v in voices if v.get("id")}
    pick = sorted(seen.values(), key=rank)[:MAX_VOICES]
    (OUT / "全部名單.json").write_text(json.dumps(voices, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"符合條件 {len(seen)} 個，試 {len(pick)} 個")
    secs = lambda: sum(max(0, f.stat().st_size - 44) for f in OUT.glob("*.wav")) / 48000
    try:
        for i, v in enumerate(pick, 1):
            vid = v["id"]; safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in vid); f = OUT / f"{safe}.wav"
            if f.exists() and f.stat().st_size > 48000: continue
            body = {"model": MODEL, "input": [{"type": "user_input", "content": [{"type": "text", "text": TEXT,
                    "annotations": [{"type": "speech_metadata", "style": STYLE}]}]}],
                    "response_format": {"type": "audio"}, "generation_config": {"speech_config": [{"voice": vid}]}}
            for t in range(3):
                if secs() > MAX_SECONDS: raise Stop("到費用上限")
                if calls >= MAX_CALLS: raise Stop("到呼叫次數上限")
                calls += 1
                try:
                    b = audio_of(call(key, "/interactions", body)); tmp = f.with_suffix(".part"); tmp.write_bytes(b); tmp.replace(f)
                    print(f"{i}/{len(pick)} {vid} 好"); break
                except urllib.error.HTTPError as e:
                    msg = f"{e.code} {e.read()[:200].decode('utf-8', 'replace')}"
                    if e.code in (401, 403): raise Stop("金鑰或權限不行：" + msg)
                    if e.code == 429 or e.code >= 500:
                        if t < 2: time.sleep(float(os.getenv("VOICE_WAIT", "30"))); continue
                    fails.append(f"{vid}: {msg}"); break
                except Exception as e:
                    fails.append(f"{vid}: {type(e).__name__} {e}"); break
            if len(fails) >= 8 and len(fails) > len(list(OUT.glob('*.wav'))): raise Stop("錯太多，先停")
    except Stop as e: fails.append(str(e))
    done = sorted(OUT.glob("*.wav"))
    (OUT / "清單.json").write_text(json.dumps({"model": MODEL, "text": TEXT, "style": STYLE, "voices": pick, "fails": fails,
        "count": len(done), "seconds": round(secs(), 1)}, ensure_ascii=False, indent=1), encoding="utf-8")
    z = OUT.parent / "試音結果.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zz:
        for p in done + [OUT / "清單.json"]: zz.write(p, p.name)
    est = secs() * 25 * 18 / 1e6
    print(f"{'做好了' if len(done) >= min(40, len(pick)) and done else '沒做成'}：{len(done)} 個聲音，共 {secs():.0f} 秒，估計 {est:.2f} 美元，失敗 {len(fails)} 個")
    for x in fails[:10]: print(" -", x)
    return 0 if done else 1

if __name__ == "__main__": sys.exit(main())

import sys,asyncio,tempfile,time
from types import SimpleNamespace as N
from pathlib import Path
sys.path.insert(0,''+__import__('os').environ.get('ARCHIE','.')+'')
from jarvis.config import JarvisConfig
from jarvis.brain.memory import MemoryStore
from jarvis.brain.guardrails import GuardrailEngine
from jarvis.brain.router import TaskRouter
from jarvis.brain.billing import UsageLedger
from jarvis.voice.audio_io import NullAudioIO
from jarvis.voice.live_session import JarvisLiveSession
def mk(t,client,limit=35.0):
    c=JarvisConfig(); c.data_dir=t; c.gemini_api_key='x'; c.monthly_budget_usd=limit
    g=GuardrailEngine(t/'g.db'); ev=[]
    s=JarvisLiveSession(c,MemoryStore(t/'m.db'),TaskRouter(g),NullAudioIO(),genai_client=client,on_event=lambda a,b:ev.append((a,b)),use_console_stdout=False,billing=UsageLedger(t/'u.db',monthly_limit_usd=limit))
    return s,g,ev
class Sess:
    def __init__(s,msgs=(),hang=False): s.msgs=list(msgs); s.hang=hang; s.sent=[]
    async def __aenter__(s): return s
    async def __aexit__(s,*a): return False
    async def send_realtime_input(s,**k): s.sent.append(k)
    async def receive(s):
        while s.msgs:
            await asyncio.sleep(0.01); yield s.msgs.pop(0)
        if s.hang: await asyncio.sleep(99)
class Cl:
    def __init__(s,f): s.n=0; s.f=f; s.aio=N(live=s)
    def connect(s,**k): s.n+=1; return s.f()
async def main():
    # 1 連上就被關：會不會狂連
    cl=Cl(lambda:Sess()); s,g,ev=mk(Path(tempfile.mkdtemp()),cl)
    stop=asyncio.Event(); task=asyncio.create_task(s.run(stop_event=stop)); await asyncio.sleep(3); 
    print('1 連上就被關，3 秒內重連次數',cl.n,'有通知備用',any(a=='fallback_required' for a,_ in ev),'已停',task.done()); stop.set(); task.cancel(); await asyncio.gather(task,return_exceptions=True)
    # 2 到上限會不會停
    um=N(prompt_tokens_details=[],response_tokens_details=[],prompt_token_count=0,response_token_count=200000)
    def sc(**k): 
        d=dict(interrupted=False,input_transcription=None,output_transcription=None,model_turn=None,turn_complete=False); d.update(k); return N(**d)
    turn=lambda:N(usage_metadata=um,session_resumption_update=None,go_away=None,server_content=sc(turn_complete=True),tool_call=None)
    left=[turn() for _ in range(20)]
    class S2(Sess): pass
    ss=S2(left,hang=True); cl=Cl(lambda:ss); s,g,ev=mk(Path(tempfile.mkdtemp()),cl,limit=1.0)
    stop=asyncio.Event(); task=asyncio.create_task(s.run(stop_event=stop)); await asyncio.sleep(1.5)
    print('2 上限 1 元，實際記到',round(s.billing.get_monthly_spent_usd(),2),'連線已停',task.done(),'發出備用通知',sum(a=='fallback_required' for a,_ in ev)); stop.set(); task.cancel(); await asyncio.gather(task,return_exceptions=True)
    # 3 問句還在播就開始收確認？
    s,g,ev=mk(Path(tempfile.mkdtemp()),None)
    d=await g.authorize('delete_files',{'paths':['a']}); s._awaiting_prompt_approval_id=d.pending_approval_id
    pcm=b'\x10\x10'*24000*6
    q=N(usage_metadata=None,session_resumption_update=None,go_away=None,tool_call=None,server_content=sc(model_turn=N(parts=[N(inline_data=N(data=pcm))]),turn_complete=True))
    await s.handle_server_message(None,q); p=list(g._pending.values())[0]
    print('3 送出 6 秒長的問句，才剛收到還沒播，就已開放確認:',p.prompt_spoken)
    # 4 遮罩
    from jarvis.brain.privacy import redact_for_google as R
    for x in ['客戶王大明電話0912345678','小王說尾款還差三十萬','工地在中山北路二段','這間做 1250000','林先生那間在信義路五段7號']: print('4',x,'=>',R(x))
asyncio.run(main())

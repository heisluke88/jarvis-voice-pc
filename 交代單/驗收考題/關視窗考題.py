import sys,asyncio,tempfile
sys.path.insert(0,''+__import__('os').environ.get('ARCHIE','.')+'')
from pathlib import Path
from jarvis.brain.guardrails import GuardrailEngine
from jarvis.brain.router import TaskRouter
from jarvis.control.windows_sys import WindowsSystemController
import jarvis.control.windows_sys as W
wins=[{'title':'案場A.xlsx - Excel','process_name':'EXCEL.EXE','saved':False},{'title':'雷電模擬器','process_name':'dnplayer.exe'}]
async def main():
    for name,tool,a in [('正常叫全部關掉','close_all_windows',{}),('AI 自己帶 confirmed_unsaved','close_all_windows',{'confirmed_unsaved':True}),('關掉 案場A（只講檔名）','close_window',{'window_title':'案場A'}),('關掉 Excel','close_window',{'window_title':'案場A.xlsx - Excel'}),('帶 saved','close_window',{'window_title':'案場A.xlsx - Excel','saved':True})]:
        g=GuardrailEngine(Path(tempfile.mkdtemp())/'a.db'); w=WindowsSystemController(dry_run=True,guardrails=g); w._enumerate_window_dicts=lambda:list(wins)
        sent=[]; w._send_wm_close=lambda t:(sent.append(t['title']),{'ok':True,'closed':t['title']})[1]
        r=TaskRouter(g); r.register_tool('close_window',w.close_window); r.register_tool('close_all_windows',w.close_all_windows)
        res=await r.execute(tool,a); print(name,'| 沒確認就送出關閉:',sent,'|',res['status'])
asyncio.run(main())

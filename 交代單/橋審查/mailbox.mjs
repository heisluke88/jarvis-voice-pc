// 背景小程式：兩邊各一條線。接單、做、比對、叫另一邊。沒有視窗、不出聲。
import fs from 'node:fs';import path from 'node:path';import os from 'node:os';import net from 'node:net';import {fileURLToPath} from 'node:url';import {spawn,spawnSync} from 'node:child_process';
import * as C from './core.mjs';import * as F from './files.mjs';
const {T,WIN,has,now,put,read,json}=C,HERE=path.dirname(fileURLToPath(import.meta.url)),ROOT=path.resolve(process.argv[2]),SAFE=process.argv[3]?path.resolve(process.argv[3]):HERE;fs.mkdirSync(ROOT,{recursive:true});
const conf=json(SAFE,'橋設定.json',{}),LOOP=T?100:5000,IDLE=T?1200:30*60000,HARD=T?8000:8*3600000,SETTLE=T?50:2000,WINDOW=T?2500:2*3600000;
const EXE={反重力:T?{exe:process.execPath,pre:[process.env.MB_AGY]}:{exe:path.join(process.env.LOCALAPPDATA||'','agy','bin','agy.exe'),pre:[]},Claude:T?(process.env.MB_CLAUDE?{exe:process.execPath,pre:[process.env.MB_CLAUDE]}:null):conf.claude||null};
const log=s=>{try{fs.appendFileSync(path.join(ROOT,'紀錄.txt'),now()+' '+s+'\n')}catch{}},tell=(j,what)=>{fs.appendFileSync(path.join(ROOT,'通知.jsonl'),JSON.stringify({at:now(),t:Date.now(),id:j.id,to:j.side,what})+'\n');log(j.id+' '+what)};
let quit=false;const stop=()=>has(ROOT,'停.txt'),beat=()=>{try{put(ROOT,'開著.txt',now()+' '+C.VER+'\n')}catch{}};
const RULE='目前資料夾是影本，交代單講的工作資料夾就是這裡，照平常做：可以改檔、刪檔、跑測試，做完由橋比對後才換上去。只有花錢、傳給別人、改權限或排程、雷電這四種做不到；真的需要時就停下來，在結果.md 單獨寫一行「需要老闆同意：種類｜要做什麼、影響什麼」，種類照這四個名字寫。不開視窗、不出聲。用臺灣繁體中文。沒做到、沒測到的照實寫。做完把結果寫進目前資料夾的 結果.md。';
// 沒同意：指令只能在隔離區跑（沒網路、寫不出影本）。有同意：這一張、這一次才放開
function lock(j,ok){const s=ok?{enableTerminalSandbox:false,toolPermission:'always-proceed'}:{enableTerminalSandbox:true,toolPermission:'proceed-in-sandbox',allowNonWorkspaceAccess:false,permissions:{deny:['unsandboxed(*)','read_url(*)','execute_url(*)','mcp(*)']}};const f=path.join(SAFE,'鎖',j.id+'.json');C.save(path.dirname(f),path.basename(f),s);return f}
// 老闆平常的設定如果有「一律允許」，會蓋過隔離，所以先擋下來講清楚
function leak(){const s=json(T?SAFE:path.join(os.homedir(),'.gemini','antigravity-cli'),'settings.json',{});return (s.permissions?.allow||[]).length||s.allowNonWorkspaceAccess||s.toolPermission==='always-proceed'}
const PASS=/^(path|pathext|systemroot|systemdrive|windir|comspec|temp|tmp|home|homedrive|homepath|userprofile|username|appdata|localappdata|programdata|programfiles.*|commonprogram.*|lang|lc_.*|os|processor_.*|number_of_processors|https?_proxy|no_proxy|node_extra_ca_certs)$/i;
function run(j,dir,prompt,ok){return new Promise(done=>{const E=EXE[j.side],t0=Date.now();let out='',err='',why='',last=Date.now(),sig='';
  const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>PASS.test(k)||(T&&k.startsWith('MB_'))));if(ok?.includes('花錢'))for(const k of conf.payKeys||[])if(process.env[k])env[k]=process.env[k];
  const a=j.side==='反重力'?['--new-project','--no-server',...(ok?[]:['--sandbox']),'--mode','accept-edits','--settings',lock(j,ok),'--disable-slash-commands','--print-timeout','8h0m0s','--output-format','text','--print',prompt]:['-p',prompt,'--permission-mode','acceptEdits','--strict-mcp-config',...(ok?['--allowedTools','Bash','PowerShell','WebFetch']:['--restricted'])];
  const c=spawn(E.exe,[...E.pre,...a],{cwd:dir,env:T?{...env,JOB:j.name,OPEN:ok?'1':''}:env,windowsHide:true,detached:!WIN,stdio:['ignore','pipe','pipe']});
  const kill=x=>{if(why)return;why=x;if(WIN)spawnSync('taskkill',['/PID',String(c.pid),'/T','/F'],{windowsHide:true});else try{process.kill(-c.pid,'SIGKILL')}catch{}};
  const tm=setInterval(()=>{if(stop())return kill('看到停.txt');const s=F.pulse(dir);if(s!==sig){sig=s;last=Date.now()}if(Date.now()-last>IDLE)kill('停住沒動靜');else if(Date.now()-t0>HARD)kill('做太久')},T?100:20000);
  c.stdout.on('data',d=>{last=Date.now();if(out.length<2e6)out+=d});c.stderr.on('data',d=>{last=Date.now();if(err.length<2e5)err+=d});let once=0;
  const end=(code,e)=>{if(once++)return;clearInterval(tm);done({code,why:why||e||'',out,err,sec:Math.round((Date.now()-t0)/1000)})};c.on('error',e=>end(-1,'叫不起來 '+e.code));c.on('close',x=>end(x))})}
const verdict=r=>{const v=(r.trim().split('\n')[0]||'').replace(/^[#*\s>]+/,'').replace(/[\s*。.！!，,：:；;～~]+$/,'');return v==='驗收通過'?'驗收通過':/^退回([：:，,。\s]|$)/.test(v)?'退回':/^停止([：:，,。\s]|$)/.test(v)?'停止':''};
function next(j){const s=json(j.dir,'設定.json',{}),max=conf.maxPerHour||60;
  if(j.side==='反重力'&&s.review!==false)return C.create(ROOT,{to:'Claude',title:'驗收'+j.id,from:'橋',workdir:s.workdir,parent:j.id,round:s.round||1,text:`# 驗收第 ${j.id} 號\n原本的單在 原交代單.md，它的結果在 原結果.md。自己檢查，不要只看它說的；不能跑的測試寫「沒跑」。\n結果.md 第一行只能是：驗收通過、退回、停止。退回就在下面寫清楚要改什麼。`},max);
  if(j.side==='Claude'&&s.parent){const r=read(j.dir,'結果.md'),v=verdict(r),p=C.find(ROOT,s.parent);
    if(v==='退回'&&(s.round||1)<2){const q=json(p.dir,'設定.json',{});return C.create(ROOT,{to:'反重力',title:'修正'+p.id,from:'橋',workdir:q.workdir,parent:p.id,round:2,text:read(p.dir,'交代單.md')+'\n\n# 第 1 次驗收退回，要改的\n'+r.trim()},max)}
    tell(p,v==='驗收通過'?v:v==='退回'?'停止：審滿 2 次還沒過':v==='停止'?'停止：驗收說停':'驗收結果第一行看不懂，要人看')}}
function finish(j,ok,msg){put(j.dir,ok?'做完了.txt':'沒做成.txt',now()+' '+msg+'\n');tell(j,ok?'做完':'沒做成：'+msg);C.burn(SAFE,j);if(ok)try{next(j)}catch(e){tell(j,'下一張單沒開成：'+e.message)}}
function hold(j,h){C.save(SAFE,'扣住/'+j.id+'.json',h);put(j.dir,'等同意.txt',h.kinds.join('、')+'\n'+h.say);tell(j,'碰到紅線，等老闆同意：'+h.kinds.join('、')+'｜'+h.say.replace(/\n/g,'；').slice(0,300))}
const away=(d,f)=>{if(has(d,f))fs.renameSync(path.join(d,f),path.join(d,f.replace('.txt','_'+Date.now()+'.txt')))};
function deliver(j,a,L,sec){if(!a){for(const x of L)if(x.op!=='刪'){const t=path.join(j.dir,'成品',x.f);fs.mkdirSync(path.dirname(t),{recursive:true});fs.copyFileSync(path.join(F.desk(SAFE,j),x.src),t)}}else F.apply(SAFE,j,a,L);finish(j,true,`用了 ${sec} 秒`)}
async function one(side){for(const j of C.jobs(ROOT).filter(x=>x.side===side).sort((a,b)=>a.id-b.id)){const d=j.dir,st=C.state(d);if(st==='做完了'||st==='沒做成'||!has(d,'交代單.md'))continue;
  if(st==='正在做'){const w=json(d,'接走.json',null);if(!w)continue;if(has(d,'交回.txt'))finish(j,true,'由視窗做完');else if(Date.now()-w.t>WINDOW)finish(j,false,'視窗接走後一直沒交回');continue}
  const ok=C.ticket(SAFE,j),h=C.held(SAFE,j);
  if(st==='等老闆同意'){if(!ok||!h)continue;C.burn(SAFE,j);if(h.L){away(d,'等同意.txt');try{deliver(j,F.area(SAFE,ROOT,json(d,'設定.json',{}).workdir),h.L,0)}catch(e){finish(j,false,e.message)}return}away(d,'等同意.txt');away(d,'開工了.txt')}
  if(Date.now()-fs.statSync(path.join(d,'交代單.md')).mtimeMs<SETTLE)continue;
  if(!EXE[side]||!fs.existsSync(EXE[side].exe)){if(!has(d,'等視窗.txt')){put(d,'等視窗.txt',now());tell(j,'等視窗來接')}continue}
  let a;try{if(C.secret(read(d,'交代單.md')))throw Error('內容像有金鑰或密碼');if(side==='反重力'&&!ok&&leak())throw Error('反重力的平常設定有「一律允許」，隔離會失效');a=F.area(SAFE,ROOT,json(d,'設定.json',{}).workdir)}catch(e){finish(j,false,'沒有送出：'+e.message);continue}
  try{put(d,'開工了.txt',now()+'\n','wx')}catch{continue}log(j.id+' 開工 '+side);
  try{const before=F.open(SAFE,ROOT,j,a),k=F.desk(SAFE,j),s=json(d,'設定.json',{}),r=await run(j,k,'先讀目前資料夾的 交代單.md，照著做。'+(ok?`老闆只同意這張單做：${ok.join('、')}（${h?.say||''}）。只做這件，其他不准。`:'')+RULE,ok);
    put(d,'回覆.txt',r.out);if(r.err)put(d,'錯誤.txt',r.err);const res=read(k,'結果.md');if(res)put(d,'結果.md',res);
    const ask=res.match(/^[\s#*>-]*需要老闆同意[：:]\s*(.+)$/m),why=r.why||(r.code?(/quota|usage limit|rate limit|額度/i.test(r.err+r.out)?'額度用完':'結束碼 '+r.code):!res?'沒有寫出結果':'');
    if(why){finish(j,false,why+(ok?'':'（原檔沒動）'));return}
    if(ask){const ks=C.RED.filter(x=>ask[1].includes(x));if(ok)finish(j,false,'同意後還是做不到：'+ask[1]);else hold(j,{kinds:ks.length?ks:['改權限或排程'],say:ask[1].slice(0,500)});return}
    if(s.parent&&side==='Claude'){finish(j,true,`用了 ${r.sec} 秒`);return}
    const L=F.diff(SAFE,j,a,before),red=[...new Set(L.flatMap(x=>x.k))];
    // 一張單是一整包：有一個碰紅線，全部先不動原檔
    if(red.length)hold(j,{kinds:red,L,say:L.map(x=>(x.note||x.op)+(x.wiped?'（內容被清掉大半）':'')+' '+x.f+(x.k.length?' ←'+x.k.join('、'):'')).join('\n')});else deliver(j,a,L,r.sec)}catch(e){finish(j,false,e.message)}return}}
const srv=net.createServer(c=>{c.on('error',()=>{});c.on('data',d=>{try{if(String(d).trim()===C.quitWord(SAFE)){quit=true;c.end('ok')}else c.end('no')}catch{c.end('no')}})});
export const pipe=r=>WIN?'\\\\.\\pipe\\cy-mailbox-'+C.hash(fs.realpathSync.native(r).toLowerCase()):path.join(r,'.sock');
srv.on('error',()=>process.exit(3));
srv.listen(pipe(ROOT),async()=>{for(const s of C.SIDES)fs.mkdirSync(path.join(ROOT,s),{recursive:true});
  for(const j of C.jobs(ROOT))if(!has(j.dir,'做完了.txt')&&!has(j.dir,'沒做成.txt')){const b=F.rollback(SAFE,j.id);if(b)finish(j,false,b.length?'換檔到一半中斷，這幾個要人看：'+b.join('、'):'換檔到一半中斷，已全部放回原樣');else if(C.state(j.dir)==='正在做'&&!has(j.dir,'接走.json'))finish(j,false,'上次做到一半中斷，沒有自動重做，原檔沒動')}
  log('信箱打開 '+C.VER);const lane=async s=>{while(!stop()&&!quit){try{await one(s)}catch(e){log(s+' 出錯 '+(e.code||e.message))}await new Promise(r=>setTimeout(r,LOOP))}};beat();const hb=setInterval(beat,T?100:5000);
  await Promise.all(C.SIDES.map(lane));clearInterval(hb);log('信箱關閉');srv.close();process.exit(0)});

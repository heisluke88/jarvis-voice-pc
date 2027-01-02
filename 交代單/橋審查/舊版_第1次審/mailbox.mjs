// 背景小程式：兩邊各一條線，接單、做、檢查、叫另一邊。沒有視窗、不出聲。
import fs from 'node:fs';import path from 'node:path';import net from 'node:net';import crypto from 'node:crypto';import {fileURLToPath} from 'node:url';import {spawn,spawnSync} from 'node:child_process';
import * as C from './core.mjs';
const HERE=path.dirname(fileURLToPath(import.meta.url)),ROOT=path.resolve(process.argv[2]),SAFE=process.argv[3]?path.resolve(process.argv[3]):HERE,T=process.env.MB_TEST==='1',WIN=process.platform==='win32';
const conf=C.json(SAFE,'橋設定.json',{}),LOOP=T?100:5000,IDLE=T?1200:30*60000,HARD=T?8000:8*3600000,SETTLE=T?50:2000,{has,now}=C;
const EXE={反重力:T?process.env.MB_AGY:path.join(process.env.LOCALAPPDATA||'','agy','bin','agy.exe'),Claude:T?process.env.MB_CLAUDE:conf.claude||''};
const log=s=>{try{fs.appendFileSync(path.join(ROOT,'紀錄.txt'),now()+' '+s+'\n')}catch{}};
const put=(d,f,s,flag='w')=>fs.writeFileSync(path.join(d,f),s,{flag});
const tell=(j,what)=>{fs.appendFileSync(path.join(ROOT,'通知.jsonl'),JSON.stringify({at:now(),t:Date.now(),id:j.id,to:j.side,what})+'\n');log(j.id+' '+what)};
const stop=()=>has(ROOT,'停.txt'),SKIP=new Set(['node_modules','.git','__pycache__','.venv']);
const RULE='目前資料夾是影本，只准在這裡面做；交代單提到的工作資料夾就是這裡，不要去碰別的地方。不准花錢、寄送、改權限或排程、碰雷電；遇到就停下來，在結果寫「需要老闆同意：哪一件」。不開視窗、不出聲。用臺灣繁體中文。做完把結果寫進目前資料夾的 結果.md。';
function tree(r){const m=new Map();const w=(d,p)=>{for(const e of fs.readdirSync(d,{withFileTypes:true})){if(SKIP.has(e.name)||e.isSymbolicLink())continue;const f=path.join(d,e.name),q=p?p+'/'+e.name:e.name;if(e.isDirectory())w(f,q);else if(e.isFile()){const s=fs.statSync(f);m.set(q,s.size+':'+s.mtimeMs)}}};if(fs.existsSync(r))w(r,'');return m}
const inside=(a,b)=>{const r=path.relative(path.resolve(b),path.resolve(a));return r===''||(!r.startsWith('..')&&!path.isAbsolute(r))};
const workOf=j=>{const w=C.json(j.dir,'設定.json',{}).workdir;if(!w)return '';let real;try{real=fs.realpathSync(w)}catch{throw Error('找不到工作資料夾')}if(!(conf.folders||[]).some(f=>fs.existsSync(f)&&inside(real,fs.realpathSync(f))))throw Error('工作資料夾不在准用清單');
  for(const x of [ROOT,SAFE]){const y=fs.realpathSync(x);if(inside(real,y)||inside(y,real))throw Error('不能拿橋自己的資料夾來做')}
  let n=0,b=0;const w2=d=>{for(const e of fs.readdirSync(d,{withFileTypes:true})){if(SKIP.has(e.name)||e.isSymbolicLink())continue;const f=path.join(d,e.name);if(e.isDirectory())w2(f);else{n++;b+=fs.statSync(f).size}if(n>3000||b>5e8)throw Error('工作資料夾太大，請指定小一點的')}};w2(real);return real};
const DESK=j=>path.join(SAFE,'影本',j.id),OWN=new Set(['交代單.md','結果.md','原交代單.md','原結果.md']);
function desk(j,w){const d=DESK(j);fs.rmSync(d,{recursive:true,force:true});fs.mkdirSync(d,{recursive:true});if(w)fs.cpSync(w,d,{recursive:true,preserveTimestamps:true,dereference:false,filter:s=>!SKIP.has(path.basename(s))&&!fs.lstatSync(s).isSymbolicLink()});
  for(const f of OWN)fs.rmSync(path.join(d,f),{force:true});fs.copyFileSync(path.join(j.dir,'交代單.md'),path.join(d,'交代單.md'));const s=C.json(j.dir,'設定.json',{}),p=s.parent&&C.jobs(ROOT).find(x=>x.id===s.parent);if(p)for(const f of ['交代單.md','結果.md'])if(has(p.dir,f))fs.copyFileSync(path.join(p.dir,f),path.join(d,'原'+f));return d}
const sum=f=>{try{return crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex')}catch{return ''}};
// 看實際動作：少了什麼、改了什麼。動到公版、帳、正式版或少了檔，就算紅線
function diff(j,w,before){const d=DESK(j),a=tree(d),L=[];for(const f of new Set([...before.keys(),...a.keys()])){if(OWN.has(f))continue;const op=!a.has(f)?'刪':!before.has(f)?'新增':sum(path.join(d,f))!==before.get(f)?'改':'';if(!op)continue;
    const full=path.join(w,f).normalize('NFKC'),k=/正式版/.test(full)?'換正式版':op==='新增'&&!/正式版/.test(full)?'':op==='刪'?'刪檔':/公版|收付款|收款|付款|帳本|帳務|年度收益/.test(full)?'改公版或帳':'';L.push({f,op,k,was:before.get(f)||'',to:op==='刪'?'':sum(path.join(d,f))})}return L}
// 真正動原檔的只有這裡。先留舊的；原檔在這段時間被人改過就不蓋
function apply(j,w,L){for(const x of L)if(sum(path.join(w,x.f))!==x.was||(x.op!=='刪'&&sum(path.join(DESK(j),x.f))!==x.to))throw Error('原檔或影本中途被改過，沒有蓋：'+x.f);
  for(const x of L){const t=path.join(w,x.f);if(x.was){const o=path.join(SAFE,'舊檔',j.id,x.f);fs.mkdirSync(path.dirname(o),{recursive:true});if(!fs.existsSync(o))fs.copyFileSync(t,o)}if(x.op==='刪')fs.unlinkSync(t);else{fs.mkdirSync(path.dirname(t),{recursive:true});fs.copyFileSync(path.join(DESK(j),x.f),t+'.橋暫存');fs.renameSync(t+'.橋暫存',t)}}}
function hold(j,need,L=[]){fs.mkdirSync(path.join(SAFE,'扣住'),{recursive:true});put(SAFE,'扣住/'+j.id+'.json',JSON.stringify(L));put(SAFE,'扣住/'+j.id+'.need.json',JSON.stringify(need));put(j.dir,'等同意.txt',need.join('、')+(L.length?'\n'+L.map(x=>x.op+' '+x.f).join('\n'):''));tell(j,'碰到紅線，等老闆同意：'+need.join('、'))}
const beat=()=>{try{put(ROOT,'開著.txt',now()+'\n')}catch{}};
function run(j,w,prompt,paid){return new Promise(done=>{const exe=EXE[j.side],t0=Date.now();let out='',err='',why='',last=Date.now(),sig='';
  const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>paid||!/KEY|TOKEN|SECRET|PASSW|CREDENTIAL/i.test(k)));
  const a=j.side==='反重力'?['--new-project','--no-server','--sandbox','--mode','accept-edits','--print-timeout','8h0m0s','--output-format','text','--print',prompt]:['-p',prompt,'--permission-mode','acceptEdits','--tools','Read,Edit,Write,Glob,Grep','--strict-mcp-config'];
  const c=T?spawn(process.execPath,[exe,...a],{cwd:w,env:{...env,JOB:j.name},detached:true,stdio:['ignore','pipe','pipe']}):spawn(exe,a,{cwd:w,env,windowsHide:true,stdio:['ignore','pipe','pipe']});
  const kill=x=>{if(why)return;why=x;if(WIN)spawnSync('taskkill',['/PID',String(c.pid),'/T','/F'],{windowsHide:true});else try{process.kill(-c.pid,'SIGKILL')}catch{}};
  const tm=setInterval(()=>{if(stop())return kill('看到停.txt');let s='';try{s=C.hash(JSON.stringify([...tree(w)]))}catch{}if(s!==sig){sig=s;last=Date.now()}
    if(Date.now()-last>IDLE)kill('停住沒動靜');else if(Date.now()-t0>HARD)kill('做太久')},T?100:20000);
  c.stdout.on('data',d=>{last=Date.now();if(out.length<2e6)out+=d});c.stderr.on('data',d=>{last=Date.now();if(err.length<2e5)err+=d});let once=0;
  const end=(code,e)=>{if(once++)return;clearInterval(tm);done({code,why:why||e||'',out,err,sec:Math.round((Date.now()-t0)/1000)})};c.on('error',e=>end(-1,'叫不起來 '+e.code));c.on('close',x=>end(x))})}
function next(j,good){const s=C.json(j.dir,'設定.json',{}),r=C.read(j.dir,'結果.md');
  if(j.side==='反重力'&&good&&s.review!==false)return C.create(ROOT,{to:'Claude',title:'驗收'+j.id,from:'橋',workdir:s.workdir,parent:j.id,round:s.round||1,text:`# 驗收第 ${j.id} 號\n交代單：${path.join(j.dir,'交代單.md')}\n結果：${path.join(j.dir,'結果.md')}\n自己重跑檢查，不要只看它說的。結果.md 第一行只能是：驗收通過、退回、停止 其中一個；退回就在下面寫清楚要改什麼。`});
  if(j.side==='Claude'&&s.parent&&good){const v=r.trim().split('\n')[0].replace(/[#*\s]/g,''),p=C.jobs(ROOT).find(x=>x.id===s.parent);
    if(v==='退回'&&(s.round||1)<2){const q=C.json(p.dir,'設定.json',{});return C.create(ROOT,{to:'反重力',title:'修正'+p.id,from:'橋',workdir:q.workdir,parent:p.id,round:2,text:C.read(p.dir,'交代單.md')+'\n\n# 第 1 次驗收退回，要改的\n'+r.trim().split('\n').slice(1).join('\n')})}
    tell(p,v==='驗收通過'?'驗收通過':'停止：'+(v==='退回'?'審滿 2 次還沒過':'驗收說停'))}}
function finish(j,ok,msg){put(j.dir,ok?'做完了.txt':'沒做成.txt',now()+' '+msg+'\n');tell(j,(ok?'做完':'沒做成：')+(ok?'':msg));C.burn(SAFE,j);if(ok)next(j,ok)}
async function one(side){for(const j of C.jobs(ROOT).filter(x=>x.side===side).sort((a,b)=>a.id-b.id)){const d=j.dir;
  if(['做完了.txt','沒做成.txt'].some(f=>has(d,f))||(has(d,'開工了.txt')&&!has(d,'扣住原檔.txt'))||!has(d,'交代單.md')||Date.now()-fs.statSync(path.join(d,'交代單.md')).mtimeMs<SETTLE)continue;
  if(!EXE[side]||!fs.existsSync(EXE[side])){if(!has(d,'等視窗.txt')){put(d,'等視窗.txt',now());tell(j,'這一邊叫不醒，等視窗來接')}continue}
  const text=C.read(d,'交代單.md');let w;try{if(C.secret(text))throw Error('內容像有金鑰或密碼');w=workOf(j)}catch(e){finish(j,false,'沒有送出：'+e.message);continue}
  const s=C.json(d,'設定.json',{}),need=side==='Claude'&&s.from==='橋'&&s.parent?[]:C.kinds(text),ok=C.ticket(SAFE,j),H=C.json(SAFE,'扣住/'+j.id+'.json',null);
  if(has(d,'扣住原檔.txt')){if(!need2(j).every(k=>ok.includes(k)))continue;C.burn(SAFE,j);try{apply(j,w,H.filter(x=>x.k));finish(j,true,'同意後由橋換好')}catch(e){finish(j,false,e.message)}return}
  if(need.some(k=>!ok.includes(k))){if(!has(d,'等同意.txt'))hold(j,need);continue}
  try{put(d,'開工了.txt',now()+'\n','wx')}catch{continue}C.burn(SAFE,j);
  log(j.id+' 開工 '+side);const k=desk(j,w),before=new Map([...tree(k).keys()].map(f=>[f,sum(path.join(k,f))]));
  const r=await run(j,k,'先讀目前資料夾的 交代單.md，照著做。'+(s.parent?'原本的單和結果在 原交代單.md、原結果.md。':'')+(ok.length?`老闆只同意這張單的：${ok.join('、')}。其他紅線照樣不准。`:'')+RULE,ok.includes('花錢'));
  put(d,'回覆.txt',r.out);if(r.err)put(d,'錯誤.txt',r.err);const res=C.read(k,'結果.md');if(res)put(d,'結果.md',res);
  const quota=/quota|usage limit|rate limit|額度/i.test(r.err+(r.code?r.out:''));
  const why=r.why||(quota&&r.code?'額度用完':r.code?'結束碼 '+r.code:!res?'沒有寫出結果':/需要老闆同意/.test(res)?'做到一半碰到紅線，要老闆同意':'');
  if(why)return finish(j,false,why+'（原檔沒動）');
  if(s.parent&&side==='Claude')return finish(j,true,`用了 ${r.sec} 秒`);
  const L=diff(j,w||d,before),red=L.filter(x=>x.k);if(!w){for(const x of L)if(x.op!=='刪'){const t=path.join(d,'成品',x.f);fs.mkdirSync(path.dirname(t),{recursive:true});fs.copyFileSync(path.join(k,x.f),t)}return finish(j,true,`用了 ${r.sec} 秒`)}
  try{apply(j,w,L.filter(x=>!x.k))}catch(e){return finish(j,false,e.message)}
  if(red.length){put(d,'扣住原檔.txt',now());hold(j,[...new Set(red.map(x=>x.k))],red);return}
  finish(j,true,`用了 ${r.sec} 秒`);return}}
const need2=j=>C.json(SAFE,'扣住/'+j.id+'.need.json',['沒有']);
const srv=net.createServer(),PIPE=WIN?'\\\\.\\pipe\\cy-mailbox-0127':path.join(ROOT,'.sock');
srv.on('error',()=>process.exit(3));
srv.listen(PIPE,async()=>{for(const s of C.SIDES)fs.mkdirSync(path.join(ROOT,s),{recursive:true});
  for(const j of C.jobs(ROOT))if(C.state(j.dir)==='正在做')finish(j,false,'上次做到一半中斷，沒有自動重做，原檔沒動');
  log('信箱打開');const lane=async s=>{while(!stop()){beat();try{await one(s)}catch(e){log(s+' 出錯 '+(e.code||e.message))}await new Promise(r=>setTimeout(r,LOOP))}};
  await Promise.all(C.SIDES.map(lane));log('信箱關閉');srv.close();process.exit(0)});

// 背景小程式：兩邊各一條線。接單、做、比對、叫另一邊。沒有視窗、不出聲。
import fs from 'node:fs';import path from 'node:path';import os from 'node:os';import net from 'node:net';import {fileURLToPath} from 'node:url';import {spawn,spawnSync} from 'node:child_process';
import * as C from './core.mjs';import * as F from './files.mjs';
const {T,WIN,has,now,put,read,json}=C,HERE=path.dirname(fileURLToPath(import.meta.url)),ROOT=path.resolve(process.argv[2]),SAFE=process.argv[3]?path.resolve(process.argv[3]):HERE;fs.mkdirSync(ROOT,{recursive:true});
const conf=json(SAFE,'橋設定.json',{}),LOOP=T?100:5000,IDLE=T?1200:30*60000,HARD=T?8000:8*3600000,SETTLE=T?50:2000,WINDOW=T?2500:2*3600000;
const EXE={反重力:T?{exe:process.execPath,pre:[process.env.MB_AGY]}:{exe:path.join(process.env.LOCALAPPDATA||'','agy','bin','agy.exe'),pre:[]},Claude:T?(process.env.MB_CLAUDE?{exe:process.execPath,pre:[process.env.MB_CLAUDE]}:null):conf.claude||null};
const log=s=>{try{fs.appendFileSync(path.join(ROOT,'紀錄.txt'),now()+' '+s+'\n')}catch{}},tell=(j,what)=>{fs.appendFileSync(path.join(ROOT,'通知.jsonl'),JSON.stringify({at:now(),t:Date.now(),id:j.id,to:j.side,what})+'\n');log(j.id+' '+what)};
let quit=false;const stop=()=>has(ROOT,'停.txt'),beat=()=>{try{put(ROOT,'開著.txt',now()+' '+C.VER+'\n')}catch{}};
const RULE='目前資料夾是影本，交代單講的工作資料夾就是這裡，照平常做：可以改檔、刪檔、跑測試，做完由橋比對後才換上去。只有花錢、傳給別人、改權限或排程、雷電這四種做不到；真的需要時就停下來，在結果.md 單獨寫一行：「需要老闆同意：花錢或傳給別人｜要做什麼、多少錢、給誰｜網址：要連的網域」，或「需要老闆同意：改權限或排程或雷電｜要做什麼、影響什麼｜指令：確切的一行指令」（這種由橋在老闆同意後執行，你不用自己跑）。不准自己寫 .agents、.claude 這類自動執行設定。不開視窗、不出聲。用臺灣繁體中文。沒做到、沒測到的照實寫。做完把結果寫進目前資料夾的 結果.md。';
// 不管有沒有同意，AI 的指令永遠只在隔離區跑。同意花錢／傳送，只多開那幾個網域
function lock(j,ok,hosts){const s=ok?{enableTerminalSandbox:true,toolPermission:'proceed-in-sandbox',allowNonWorkspaceAccess:false,permissions:{allow:hosts.map(h=>`read_url(${h})`),deny:['unsandboxed(*)','execute_url(*)','mcp(*)']}}:{enableTerminalSandbox:true,toolPermission:'proceed-in-sandbox',allowNonWorkspaceAccess:false,permissions:{deny:['unsandboxed(*)','read_url(*)','execute_url(*)','mcp(*)']}};const f=path.join(SAFE,'鎖',j.id+'.json');C.save(path.dirname(f),path.basename(f),s);return f}
// 老闆平常的設定如果有「一律允許」，會蓋過隔離，所以先擋下來講清楚
function leak(){const s=json(T?SAFE:path.join(os.homedir(),'.gemini','antigravity-cli'),'settings.json',{});if((s.permissions?.allow||[]).length||s.allowNonWorkspaceAccess||s.toolPermission==='always-proceed')return '反重力的平常設定有「一律允許」，隔離會失效';const g=json(T?SAFE:path.join(os.homedir(),'.gemini','config'),'hooks.json',null);return g&&Object.keys(g).length?'反重力有全域自動執行設定（hooks.json），會跑在隔離區外':''}
const PASS=/^(path|pathext|systemroot|systemdrive|windir|comspec|temp|tmp|home|homedrive|homepath|userprofile|username|appdata|localappdata|programdata|programfiles.*|commonprogram.*|lang|lc_.*|os|processor_.*|number_of_processors|https?_proxy|no_proxy|node_extra_ca_certs)$/i;
function run(j,dir,prompt,ok,hosts=[]){return new Promise(done=>{const E=EXE[j.side],t0=Date.now();let out='',err='',why='',last=Date.now(),sig='';
  const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>PASS.test(k)||(T&&k.startsWith('MB_'))));if(ok?.includes('花錢'))for(const k of conf.payKeys||[])if(process.env[k])env[k]=process.env[k];
  const a=j.side==='反重力'?['--new-project','--no-server','--sandbox','--mode','accept-edits','--settings',lock(j,ok,hosts),'--disable-slash-commands','--print-timeout','8h0m0s','--output-format','text','--print',prompt]:['-p',prompt,'--permission-mode','acceptEdits','--strict-mcp-config','--restricted',...(ok&&hosts.length?['--tools','Read,Edit,Write,Glob,Grep,WebFetch','--allowedTools',...hosts.map(h=>`WebFetch(domain:${h})`)]:[])];
  const c=spawn(E.exe,[...E.pre,...a],{cwd:dir,env:T?{...env,JOB:j.name,OPEN:ok?'1':''}:env,windowsHide:true,detached:!WIN,stdio:['ignore','pipe','pipe']});
  const kill=x=>{if(why)return;why=x;if(WIN)spawnSync('taskkill',['/PID',String(c.pid),'/T','/F'],{windowsHide:true});else try{process.kill(-c.pid,'SIGKILL')}catch{}};
  const gd=setInterval(()=>{try{if(fs.readdirSync(dir).some(n=>F.AUTO.has(n.toLowerCase())))kill('想放自動執行設定，當場停掉')}catch{}},T?40:400);
  const tm=setInterval(()=>{if(stop())return kill('看到停.txt');const s=F.pulse(dir);if(s!==sig){sig=s;last=Date.now()}if(Date.now()-last>IDLE)kill('停住沒動靜');else if(Date.now()-t0>HARD)kill('做太久')},T?100:20000);
  c.stdout.on('data',d=>{last=Date.now();if(out.length<2e6)out+=d});c.stderr.on('data',d=>{last=Date.now();if(err.length<2e5)err+=d});let once=0;
  const end=(code,e)=>{if(once++)return;clearInterval(tm);clearInterval(gd);done({code,why:why||e||'',out,err,sec:Math.round((Date.now()-t0)/1000)})};c.on('error',e=>end(-1,'叫不起來 '+e.code));c.on('close',x=>end(x))})}
const verdict=r=>{const v=(r.trim().split('\n')[0]||'').replace(/^[#*\s>]+/,'').replace(/[\s*。.！!，,：:；;～~]+$/,'');return v==='驗收通過'?'驗收通過':/^退回([：:，,。\s]|$)/.test(v)?'退回':/^停止([：:，,。\s]|$)/.test(v)?'停止':''};
function next(j){const s=json(j.dir,'設定.json',{}),max=conf.maxPerHour||60;
  if(j.side==='反重力'&&s.review!==false)return C.create(ROOT,{to:'Claude',title:'驗收'+j.id,from:'橋',workdir:s.workdir,parent:j.id,round:s.round||1,text:`# 驗收第 ${j.id} 號\n原本的單在 原交代單.md，它的結果在 原結果.md。自己檢查，不要只看它說的；不能跑的測試寫「沒跑」。\n結果.md 第一行只能是：驗收通過、退回、停止。退回就在下面寫清楚要改什麼。`},max);
  if(j.side==='Claude'&&s.parent){const r=read(j.dir,'結果.md'),v=verdict(r),p=C.find(ROOT,s.parent);
    if(v==='退回'&&(s.round||1)<2){const q=json(p.dir,'設定.json',{});return C.create(ROOT,{to:'反重力',title:'修正'+p.id,from:'橋',workdir:q.workdir,parent:p.id,round:2,text:read(p.dir,'交代單.md')+'\n\n# 第 1 次驗收退回，要改的\n'+r.trim()},max)}
    tell(p,v==='驗收通過'?v:v==='退回'?'停止：審滿 2 次還沒過':v==='停止'?'停止：驗收說停':'驗收結果第一行看不懂，要人看')}}
function finish(j,ok,msg){put(j.dir,ok?'做完了.txt':'沒做成.txt',now()+' '+msg+'\n');tell(j,ok?'做完':'沒做成：'+msg);C.burn(SAFE,j);if(ok)try{next(j)}catch(e){tell(j,'下一張單沒開成：'+e.message)}}
const HOST=/(?:^|[\s、,，:：\/])((?:[a-z0-9-]+\.)+[a-z]{2,})(?=$|[\s、,，\/:])/gi,hostsOf=s=>[...new Set([...String(s).matchAll(HOST)].map(m=>m[1].toLowerCase()))].slice(0,5);
// 電腦上跳一張視窗給老闆按。由系統畫、橋自己收，AI 在隔離區碰不到；沒聲音，預設停在「不同意」
const PS=`param($f)
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$t=[IO.File]::ReadAllText($f,[Text.Encoding]::UTF8)
$w=New-Object Windows.Forms.Form;$w.Text='橙藝的橋：要你同意';$w.Size='760,520';$w.StartPosition='CenterScreen';$w.TopMost=$true;$w.Font='Microsoft JhengHei UI,13'
$x=New-Object Windows.Forms.TextBox;$x.Multiline=$true;$x.ReadOnly=$true;$x.ScrollBars='Vertical';$x.SetBounds(16,16,712,390);$x.Text=$t;$x.TabStop=$false
$n=New-Object Windows.Forms.Button;$n.Text='不同意';$n.SetBounds(440,420,130,46);$n.DialogResult='No'
$y=New-Object Windows.Forms.Button;$y.Text='同意這一次';$y.SetBounds(590,420,140,46);$y.DialogResult='Yes'
$w.Controls.AddRange(@($n,$y,$x));$w.ActiveControl=$n
Add-Type -Namespace B -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int n);'
$w.Add_Shown({[void][B.U]::ShowWindow($w.Handle,5);$w.TopMost=$true;$w.BringToFront()})
$r=$w.ShowDialog();if($r -eq 'Yes'){exit 11}elseif($r -eq 'No'){exit 12}else{exit 13}`;
let asking=null;const later=new Map();
function askBoss(){if(asking||(!T&&(!WIN||conf.dialog===false))||(T&&!process.env.MB_ASK))return;const j=C.jobs(ROOT).filter(x=>C.state(x.dir)==='等老闆同意'&&(later.get(x.id)||0)<Date.now()).sort((a,b)=>a.id-b.id)[0],h=j&&C.held(SAFE,j);if(!h)return;
  const f=path.join(SAFE,'問.txt'),m=JSON.stringify(h);fs.writeFileSync(f,`第 ${j.id} 號　${j.name.replace(/^\d+_/,'')}（${j.side}）\r\n要你同意：${h.kinds.join('、')}\r\n\r\n${h.say.replace(/\r?\n/g,'\r\n')}${h.cmd?'\r\n\r\n同意後會執行這一行：\r\n'+h.cmd:''}${h.hosts?.length?'\r\n\r\n只開放連到：'+h.hosts.join('、'):''}\r\n\r\n只有這一張、只用一次。關掉視窗＝晚點再問。`);
  let c;if(T)c=spawn(process.execPath,[process.env.MB_ASK,f],{env:process.env,windowsHide:true,stdio:'ignore'});else{put(SAFE,'問.ps1','\ufeff'+PS);c=spawn('powershell',['-NoProfile','-STA','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',path.join(SAFE,'問.ps1'),f],{windowsHide:true,stdio:'ignore'})}
  asking=c;c.on('error',()=>{asking=null;later.set(j.id,Date.now()+36e5)});c.on('close',x=>{asking=null;if(quit||C.state(j.dir)!=='等老闆同意')return;if(JSON.stringify(C.held(SAFE,j))!==m)return;if(x===11)C.approve(SAFE,j,C.YES);else if(x===12){away(j.dir,'等同意.txt');finish(j,false,'老闆不同意，原檔沒動')}else later.set(j.id,Date.now()+(T?400:36e5))})}
// 權限、排程、雷電：不交給 AI 做，橋只執行老闆看過的那一行
function runCmd(j,h){return new Promise(r=>{const o=!WIN?spawn('sh',['-c',h.cmd],{cwd:F.desk(SAFE,j),stdio:['ignore','pipe','pipe']}):spawn('powershell',['-NoProfile','-NonInteractive','-Command','[Console]::OutputEncoding=[Text.Encoding]::UTF8;$OutputEncoding=[Text.Encoding]::UTF8;'+h.cmd],{cwd:F.desk(SAFE,j),windowsHide:true,stdio:['ignore','pipe','pipe']});let s='';const k=setTimeout(()=>o.kill(),T?30000:600000);for(const x of [o.stdout,o.stderr])x.on('data',d=>{if(s.length<2e5)s+=d});o.on('error',e=>{clearTimeout(k);r([-1,e.message])});o.on('close',c=>{clearTimeout(k);r([c,s])})})}
function hold(j,h){C.save(SAFE,'扣住/'+j.id+'.json',h);put(j.dir,'等同意.txt',h.kinds.join('、')+'\n'+h.say);tell(j,'碰到紅線，等老闆同意：'+h.kinds.join('、')+'｜'+h.say.replace(/\n/g,'；').slice(0,300))}
const away=(d,f)=>{if(has(d,f))fs.renameSync(path.join(d,f),path.join(d,f.replace('.txt','_'+Date.now()+'.txt')))};
function deliver(j,a,L,sec){if(!a){for(const x of L)if(x.op!=='刪'){const t=path.join(j.dir,'成品',x.f);fs.mkdirSync(path.dirname(t),{recursive:true});fs.copyFileSync(path.join(F.desk(SAFE,j),x.src),t)}}else F.apply(SAFE,j,a,L);finish(j,true,`用了 ${sec} 秒`)}
async function one(side){for(const j of C.jobs(ROOT).filter(x=>x.side===side).sort((a,b)=>a.id-b.id)){const d=j.dir,st=C.state(d);if(st==='做完了'||st==='沒做成'||!has(d,'交代單.md'))continue;
  if(st==='正在做'){const w=json(d,'接走.json',null);if(!w)continue;if(has(d,'交回.txt'))finish(j,true,'由視窗做完');else if(Date.now()-w.t>WINDOW)finish(j,false,'視窗接走後一直沒交回');continue}
  const ok=C.ticket(SAFE,j),h=C.held(SAFE,j);
  if(st==='等老闆同意'){if(!ok||!h)continue;C.burn(SAFE,j);if(h.L){away(d,'等同意.txt');try{deliver(j,F.area(SAFE,ROOT,json(d,'設定.json',{}).workdir),h.L,0)}catch(e){finish(j,false,e.message)}return}if(h.cmd){away(d,'等同意.txt');const [c,s]=await runCmd(j,h);put(d,'指令結果.txt',h.cmd+'\n結束碼 '+c+'\n'+s);fs.appendFileSync(path.join(d,'結果.md'),'\n\n老闆同意後由橋執行：'+h.cmd+'\n結束碼 '+c+'\n'+s.slice(0,4000)+'\n');finish(j,c===0,c===0?'同意後由橋執行好了':'指令沒成功，結束碼 '+c);return}away(d,'等同意.txt');away(d,'開工了.txt')}
  if(Date.now()-fs.statSync(path.join(d,'交代單.md')).mtimeMs<SETTLE)continue;
  if(!EXE[side]||!fs.existsSync(EXE[side].exe)){if(!has(d,'等視窗.txt')){put(d,'等視窗.txt',now());tell(j,'等視窗來接')}continue}
  let a;try{if(C.secret(read(d,'交代單.md')))throw Error('內容像有金鑰或密碼');const lk=side==='反重力'&&leak();if(lk)throw Error(lk);a=F.area(SAFE,ROOT,json(d,'設定.json',{}).workdir)}catch(e){finish(j,false,'沒有送出：'+e.message);continue}
  try{put(d,'開工了.txt',now()+'\n','wx')}catch{continue}log(j.id+' 開工 '+side);
  try{const before=F.open(SAFE,ROOT,j,a),k=F.desk(SAFE,j),s=json(d,'設定.json',{}),r=await run(j,k,'先讀目前資料夾的 交代單.md，照著做。'+(ok?`老闆只同意這張單做：${ok.join('、')}（${h?.say||''}）。只做這件，其他不准。`:'')+RULE,ok,ok&&h?.hosts||[]);
    put(d,'回覆.txt',r.out);if(r.err)put(d,'錯誤.txt',r.err);const res=read(k,'結果.md');if(res)put(d,'結果.md',res);
    const ask=res.match(/^[\s#*>-]*需要老闆同意[：:]\s*(.+)$/m),why=r.why||(r.code?(/quota|usage limit|rate limit|額度/i.test(r.err+r.out)?'額度用完':'結束碼 '+r.code):!res?'沒有寫出結果':'');
    if(why){finish(j,false,why+(ok?'':'（原檔沒動）'));return}
    if(ask){const ks=C.RED.filter(x=>ask[1].includes(x));if(ok)finish(j,false,'同意後還是做不到：'+ask[1]);else{const say=ask[1].slice(0,800),cmd=(say.match(/指令[：:]\s*(.+)$/)||[])[1]?.replace(/^`+|`+$/g,'').trim()||'',hosts=hostsOf((say.match(/網址[：:]\s*(.+)$/)||[])[1]||''),K=ks.length?ks:['改權限或排程'],hard=K.some(k=>k==='改權限或排程'||k==='雷電');
      if(hard&&!cmd)finish(j,false,'要同意但沒寫確切指令，沒有去問老闆：'+say);else if(!hard&&!hosts.length)finish(j,false,'要同意但沒寫要連到哪個網域，沒有去問老闆：'+say);else if(hard&&K.length>1)finish(j,false,'一張單只能要一種：'+K.join('、'));else hold(j,hard?{kinds:K,say,cmd}:{kinds:K,say,hosts})}return}
    if(s.parent&&side==='Claude'){finish(j,true,`用了 ${r.sec} 秒`);return}
    const L=F.diff(SAFE,j,a,before),red=[...new Set(L.flatMap(x=>x.k))];
    // 一張單是一整包：有一個碰紅線，全部先不動原檔
    if(red.length)hold(j,{kinds:red,L,say:L.map(x=>(x.note||x.op)+(x.wiped?'（內容被清掉大半）':'')+' '+x.f+(x.k.length?' ←'+x.k.join('、'):'')).join('\n')});else deliver(j,a,L,r.sec)}catch(e){finish(j,false,e.message)}return}}
const srv=net.createServer(c=>{c.on('error',()=>{});c.on('data',d=>{try{if(String(d).trim()===C.quitWord(SAFE)){quit=true;c.end('ok')}else c.end('no')}catch{c.end('no')}})});
export const pipe=r=>WIN?'\\\\.\\pipe\\cy-mailbox-'+C.hash(fs.realpathSync.native(r).toLowerCase()):path.join(r,'.sock');
srv.on('error',()=>process.exit(3));
srv.listen(pipe(ROOT),async()=>{for(const s of C.SIDES)fs.mkdirSync(path.join(ROOT,s),{recursive:true});
  for(const j of C.jobs(ROOT))if(!has(j.dir,'做完了.txt')&&!has(j.dir,'沒做成.txt')){const b=F.rollback(SAFE,j.id);if(b)finish(j,false,b.length?'換檔到一半中斷，這幾個要人看：'+b.join('、'):'換檔到一半中斷，已全部放回原樣');else if(C.state(j.dir)==='正在做'&&fs.existsSync(path.join(SAFE,'舊檔',j.id,'交易_完成.json')))finish(j,true,'已經換好，只是結案前中斷');else if(C.state(j.dir)==='正在做'&&!has(j.dir,'接走.json'))finish(j,false,'上次做到一半中斷，沒有自動重做，原檔沒動')}
  log('信箱打開 '+C.VER);const lane=async s=>{while(!stop()&&!quit){try{await one(s)}catch(e){log(s+' 出錯 '+(e.code||e.message))}await new Promise(r=>setTimeout(r,LOOP))}};beat();const hb=setInterval(()=>{beat();try{askBoss()}catch(e){log('問老闆的視窗出錯 '+e.message)}},T?100:5000);
  await Promise.all(C.SIDES.map(lane));clearInterval(hb);if(asking)asking.kill();log('信箱關閉');srv.close();process.exit(0)});

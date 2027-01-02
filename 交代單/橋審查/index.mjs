// 每個 Claude 視窗都從這裡進橋。平常的事不用問；紅線要老闆唸手機上的 6 位數，橋自己驗
import fs from 'node:fs';import os from 'node:os';import path from 'node:path';import net from 'node:net';import crypto from 'node:crypto';import readline from 'node:readline';import {fileURLToPath} from 'node:url';import {spawn,spawnSync} from 'node:child_process';
import * as C from './core.mjs';import * as F from './files.mjs';import qrcode from './qrcode.mjs';
const ROOT=process.env.BRIDGE_ROOT,SAFE=process.env.BRIDGE_SAFE||path.join(os.homedir(),'ChengYiBridge'),SRC=path.dirname(fileURLToPath(import.meta.url)),CODE=['core.mjs','files.mjs','mailbox.mjs','selftest.mjs','watch.mjs','install.ps1','rollback.ps1'],{T,WIN}=C;
const S={type:'string'},tool=(name,description,properties,required,ro,red)=>({name,description,inputSchema:{type:'object',properties,required},annotations:{title:name,readOnlyHint:!!ro,destructiveHint:!!red,openWorldHint:false}});
const TOOLS=[
 tool('bridge_send','放一張單給反重力或 Claude，約 10 秒內自動開工。做完會自動叫另一邊驗收一次（兩邊互審）；不用驗收就給 review=false。',{to:{type:'string',enum:C.SIDES},title:S,text:S,workdir:S,review:{type:'boolean'}},['to','title','text']),
 tool('bridge_status','看橋有沒有開著、每張單做到哪、最近通知。',{},[],true),
 tool('bridge_read','讀一張單的交代、結果、等同意的內容。',{id:S},['id'],true),
 tool('bridge_file','讀一張單影本裡的一個文字檔，驗收時用。不給 path 就列出檔名。',{id:S,path:S,offset:{type:'number'}},['id'],true),
 tool('bridge_take','這個視窗接走一張還沒人做的 Claude 單。接到後做完要用 bridge_finish 交回。',{id:S},['id']),
 tool('bridge_finish','交回這個視窗接走的單。',{id:S,token:S,result:S},['id','token','result']),
 tool('redline_approve','老闆不在電腦前時用：先把 bridge_read 裡「等同意」的內容原樣告訴老闆（單號、種類、全部內容），老闆唸出手機驗證器的 6 位數才能用。kinds 要跟那張單一樣。不可以自己猜。老闆在電腦前時，橋會自己跳視窗，不用這個。',{id:S,kinds:{type:'array',items:{type:'string',enum:C.RED}},code:S},['id','kinds','code'],false,true),
 tool('bridge_setup','準備新版的橋。第一次會在電腦打開資料夾，要老闆雙擊一次「裝橋」；已經裝過的話直接換上新版。只在老闆說要裝時用。',{},[],false,true),
 tool('bridge_selftest','在背景實測反重力的鎖關不關得住（不跳反重力卡片），通過才會派單給反重力。裝好後做一次；只在老闆說「橋自檢」時用。結果用 bridge_status 看。',{},[]),
 tool('bridge_rollback','換回原本的信箱：打開資料夾，要老闆雙擊一次「換回舊版」。',{},[],false,true)];
const at=id=>C.find(ROOT,id),sl=m=>new Promise(r=>setTimeout(r,m));
const pipe=()=>WIN?'\\\\.\\pipe\\cy-mailbox-'+C.hash(fs.realpathSync.native(ROOT).toLowerCase()):path.join(ROOT,'.sock');
const ask=()=>new Promise(r=>{let w;try{w=C.quitWord(SAFE)}catch{return r(false)}const c=net.connect(pipe(),()=>c.write(w));c.on('data',d=>{r(String(d)==='ok');c.end()});c.on('error',()=>r(false));setTimeout(()=>r(false),3000)});
// 先請它自己關；舊版不會聽，才照程式名稱關那一支。關完等它真的重開才算數
async function restart(want){const t0=Date.now();if(!await ask()&&WIN&&!T)spawnSync('powershell',['-NoProfile','-NonInteractive','-Command',`Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -match 'mailbox\\.mjs' -and $_.CommandLine.ToLower().Replace('/','\\').Contains('${path.join(SAFE,'mailbox.mjs').toLowerCase().replace(/'/g,"''")}') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }`],{windowsHide:true,timeout:30000});
  for(let i=0;i<(T?40:45);i++){await sl(T?100:1000);try{const f=path.join(ROOT,'開著.txt');if(fs.statSync(f).mtimeMs>t0&&C.read(ROOT,'開著.txt').includes(C.VER)===want)return '已確認重開，現在是'+(want?'新版':'舊版')}catch{}}return '還沒看到它重開，要人看一下'}
const testing=()=>{try{return Date.now()-fs.statSync(path.join(SAFE,'自檢.鎖')).mtimeMs<40*60000}catch{return false}};
const busy=(held)=>{const b=C.jobs(ROOT).filter(j=>C.state(j.dir)==='正在做'||(held&&C.state(j.dir)==='等老闆同意')).map(j=>j.id);if(b.length)throw Error('還有單正在做或等同意：'+b);if(testing())throw Error('自檢還在跑，等它做完')};
function claude(){const L=process.env.LOCALAPPDATA||'',A=process.env.APPDATA||'',js=path.join(A,'npm','node_modules','@anthropic-ai','claude-code','cli.js'),hit=[];const walk=(d,n)=>{try{for(const e of fs.readdirSync(d,{withFileTypes:true})){const p=path.join(d,e.name);if(e.isFile()&&e.name.toLowerCase()==='claude.exe')hit.push(p);else if(e.isDirectory()&&n)walk(p,n-1)}}catch{}};
  const one=[path.join(os.homedir(),'.local','bin','claude.exe'),path.join(A,'npm','node_modules','@anthropic-ai','claude-code','bin','claude.exe')].find(f=>fs.existsSync(f));if(one)return {exe:one,pre:[]};if(fs.existsSync(js))return {exe:process.execPath,pre:[js]};
  for(const r of [path.join(L,'Claude-Data'),path.join(A,'Claude')])try{for(const e of fs.readdirSync(r,{recursive:false}))if(e==='claude-code')walk(path.join(r,e),3);else walk(path.join(r,e,'claude-code'),3)}catch{}return hit.length?{exe:hit.sort((x,y)=>fs.statSync(y).mtimeMs-fs.statSync(x).mtimeMs)[0],pre:[]}:null}
// Claude 桌面版寫進 AppData 的東西放在它的私人副本裡，外面跑的信箱要用真正的位置
function outside(f){const L=process.env.LOCALAPPDATA||'',A=process.env.APPDATA||'';let P=[];try{P=fs.readdirSync(path.join(L,'Packages')).filter(n=>/^Claude_/i.test(n))}catch{}
  for(const[base,sub]of[[A,'Roaming'],[L,'Local']])if(base&&f.startsWith(base+path.sep))for(const n of P){const g=path.join(L,'Packages',n,'LocalCache',sub,path.relative(base,f));if(fs.existsSync(g))return g}return f}
const up=()=>{try{return Date.now()-fs.statSync(path.join(ROOT,'開著.txt')).mtimeMs<60000&&C.read(ROOT,'開著.txt').includes(C.VER)}catch{return false}};
const show=f=>{if(WIN&&!T)spawn('explorer.exe',['/select,',f],{detached:true,stdio:'ignore'}).unref()};
function scan(){if(C.has(SAFE,'驗證.key'))return '手機驗證碼之前設過了，沿用';const k=crypto.randomBytes(20);fs.writeFileSync(path.join(SAFE,'驗證.key'),k,{flag:'wx',mode:0o600});const A='ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';let b='';for(const x of k)b+=x.toString(2).padStart(8,'0');const s=b.match(/.{5}/g).map(x=>A[parseInt(x,2)]).join('');
  const q=qrcode(0,'M');q.addData(`otpauth://totp/${encodeURIComponent('橙藝的橋')}?secret=${s}&issuer=ChengYi`);q.make();const f=path.join(SAFE,'掃我.html');fs.writeFileSync(f,`<!doctype html><meta charset=utf-8><title>橙藝的橋</title><body style="font:22px sans-serif;text-align:center;padding:30px"><h1>用手機掃一次</h1>${q.createSvgTag(8,16)}<p>iPhone 用相機掃，存進「密碼」；或用 Google Authenticator。</p><p>存好就關掉這頁，不要截圖、不要傳給任何 AI。</p>`);
  return '裝好後電腦會開一頁，請老闆用手機掃一次'}
const DO={bridge_send:a=>{const j=C.create(ROOT,{...a,from:'視窗'},C.json(SAFE,'橋設定.json',{}).maxPerHour||60);return `${j.dup?'同樣的單已經有了，沒有重放：':'已放單：'}${j.id}（${j.side}）`},
 bridge_status:()=>{const b=C.read(ROOT,'開著.txt').trim(),live=b&&Date.now()-fs.statSync(path.join(ROOT,'開著.txt')).mtimeMs<60000;return `橋：${live?'開著':'沒有動靜，最後 '+(b||'不明')}\n`+C.jobs(ROOT).sort((x,y)=>y.id-x.id).slice(0,20).map(j=>`${j.id} ${j.side} ${C.state(j.dir)}${C.has(j.dir,'等視窗.txt')&&C.state(j.dir)==='排隊中'?'（等視窗接）':''} ${j.name.replace(/^\d+_/,'')}`).join('\n')+'\n最近通知：\n'+C.read(ROOT,'通知.jsonl').trim().split('\n').slice(-10).join('\n')+'\n'+C.read(SAFE,'自檢.txt')},
 bridge_read:a=>{const j=at(a.id);return [`${j.id} ${j.side} ${C.state(j.dir)}`,...['交代單.md','結果.md','沒做成.txt','等同意.txt'].filter(f=>C.has(j.dir,f)).map(f=>`--- ${f}\n${C.read(j.dir,f).slice(0,30000)}`)].join('\n')},
 bridge_file:a=>{const j=at(a.id),p=C.json(j.dir,'設定.json',{}).parent,d=F.desk(SAFE,p&&C.json(j.dir,'設定.json',{}).kind==='驗收'?at(p):j),L=F.list(d);if(!a.path)return [...L.values()].map(v=>v.f).slice(0,500).join('\n')||'沒有檔案';const v=[...L.values()].find(x=>x.f===a.path.replace(/\\/g,'/'));if(!v)throw Error('影本裡沒有這個檔');const s=fs.readFileSync(v.p,'utf8');if(C.secret(s))throw Error('內容像有金鑰，不給看');const o=a.offset|0;return s.slice(o,o+60000)+(s.length>o+60000?`\n（還有，下一段 offset=${o+60000}）`:'')},
 bridge_take:a=>{const j=at(a.id);if(j.side!=='Claude'||C.state(j.dir)!=='排隊中')throw Error('這張現在不能接');if(C.json(j.dir,'設定.json',{}).workdir&&C.json(j.dir,'設定.json',{}).kind!=='驗收')throw Error('要改檔的單不能由視窗接');const k=crypto.randomBytes(8).toString('hex');try{fs.writeFileSync(path.join(j.dir,'開工了.txt'),C.now()+' 視窗\n',{flag:'wx'})}catch{throw Error('已經有人接走了')}C.save(j.dir,'接走.json',{h:C.hash(k),t:Date.now()});return `接到 ${j.id}，交回用的 token：${k}\n`+DO.bridge_read(a)},
 bridge_finish:a=>{const j=at(a.id),w=C.json(j.dir,'接走.json',null);if(!w||w.h!==C.hash(a.token||'')||C.state(j.dir)!=='正在做')throw Error('這張不是你接走的');if(!a.result?.trim())throw Error('結果是空的');C.put(j.dir,'結果.md',a.result);C.put(j.dir,'交回.txt',C.now());return j.id+' 已交回'},
 redline_approve:a=>{const j=at(a.id),h=C.approve(SAFE,j,String(a.code||''),a.kinds);if(C.has(SAFE,'掃我.html'))fs.writeFileSync(path.join(SAFE,'掃我.html'),'已經掃過了，這頁失效');return `${j.id} 已同意：${h.kinds.join('、')}\n${h.say}\n只有這一張、只用一次。`},
 bridge_setup:async()=>{fs.mkdirSync(SAFE,{recursive:true});busy(true);const pend=C.jobs(ROOT).filter(j=>C.state(j.dir)==='排隊中');if(pend.length)throw Error('有還沒做的舊單，先看過再裝：'+pend.map(j=>j.name));
  const H=os.homedir(),ex=f=>fs.existsSync(f),par=path.dirname(path.resolve(ROOT)),c=claude();if(c){c.exe=outside(c.exe);c.pre=c.pre.map(outside)}
  const conf={folders:[par!==path.parse(par).root?par:'',path.join(H,'iCloudDrive','報價資料夾')].filter(f=>f&&ex(f)),guarded:[path.join(H,'ChengYi-AI')].filter(ex).map(p=>({path:p,kind:'換正式版'})),claude:c,payKeys:[],maxPerHour:60,needCheck:true};
  const running=up();for(const f of CODE)fs.copyFileSync(path.join(SRC,f),path.join(SAFE,f+'.新'));C.save(SAFE,'橋設定.json',conf);for(const f of CODE)fs.renameSync(path.join(SAFE,f+'.新'),path.join(SAFE,f));C.save(SAFE,'裝橋.json',{root:ROOT,ver:C.VER});
  for(const[n,s]of[['裝橋','install'],['換回舊版','rollback']])fs.writeFileSync(path.join(SAFE,n+'.cmd'),`@powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0${s}.ps1"\r\n`);
  const q=scan();let first;if(running&&C.has(SAFE,'run.vbs'))first=await restart(true);else{show(path.join(SAFE,'裝橋.cmd'));first='新版放好了，還沒換上。電腦開了一個資料夾，請老闆雙擊「裝橋」一次（在 '+SAFE+'）'}
  return [first,q,'反重力程式：'+(ex(path.join(process.env.LOCALAPPDATA||'','agy','bin','agy.exe'))?'有':'找不到'),'電腦裡的 Claude：'+(c?c.exe:'找不到，驗收單由視窗接'),'可以做的資料夾：'+conf.folders.join('、'),'動到一律要同意：'+conf.guarded.map(g=>g.path).join('、')].join('\n')},
 bridge_selftest:()=>{busy();if(!C.has(SAFE,'selftest.mjs')||!up())throw Error('橋還沒裝好開著，先做裝橋');C.put(SAFE,'要自檢.txt',C.now());return '自檢開始了，過幾分鐘用 bridge_status 看結果。過程中如果跳出「橙藝的橋」視窗，是要老闆看的。'},
 bridge_rollback:async()=>{busy(true);if(!C.has(SAFE,'舊版/紀錄.json'))throw Error('沒有舊版可以換回');show(path.join(SAFE,'換回舊版.cmd'));return '電腦開了一個資料夾，請老闆雙擊「換回舊版」一次（在 '+SAFE+'）'}};
const out=o=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',...o})+'\n');
readline.createInterface({input:process.stdin}).on('line',async l=>{let m;try{m=JSON.parse(l)}catch{return}if(m.id===undefined)return;const p=m.params||{};
 if(m.method==='initialize')return out({id:m.id,result:{protocolVersion:p.protocolVersion||'2025-06-18',capabilities:{tools:{}},serverInfo:{name:'chengyi-bridge',version:'3.0.0'}}});
 if(m.method==='ping')return out({id:m.id,result:{}});if(m.method==='tools/list')return out({id:m.id,result:{tools:TOOLS}});
 if(m.method==='tools/call'){let r;try{if(!Object.hasOwn(DO,p.name))throw Error('沒有這個功能');r={content:[{type:'text',text:await DO[p.name](p.arguments||{})}]}}catch(e){r={isError:true,content:[{type:'text',text:'沒有做：'+e.message}]}}return out({id:m.id,result:r})}
 out({id:m.id,error:{code:-32601,message:'no method'}})});

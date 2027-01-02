// 每個 Claude 視窗都從這裡進橋。查、放單不用問；紅線只有一個工具，系統每次跳卡片給老闆按。
import fs from 'node:fs';import path from 'node:path';import os from 'node:os';import {fileURLToPath} from 'node:url';import {spawnSync} from 'node:child_process';import readline from 'node:readline';import * as C from './core.mjs';
const ROOT=process.env.BRIDGE_ROOT,SAFE=process.env.BRIDGE_SAFE||path.join(process.env.LOCALAPPDATA||'','ChengYiMailbox');
const S={type:'string'},tool=(name,description,properties,required,ro,red)=>({name,description,inputSchema:{type:'object',properties,required},annotations:{title:name,readOnlyHint:ro,destructiveHint:!!red,openWorldHint:false}});
const TOOLS=[
 tool('bridge_send','放一張單給反重力或 Claude，約 10 秒內自動開工。review=true 時反重力做完會自動叫 Claude 驗收。',{to:{type:'string',enum:C.SIDES},title:S,text:S,workdir:S,review:{type:'boolean'}},['to','title','text'],false),
 tool('bridge_status','看橋有沒有開著、每張單做到哪、最近通知。',{},[],true),
 tool('bridge_read','讀一張單的交代、結果和失敗原因。',{id:S},['id'],true),
 tool('redline_approve','紅線：老闆同意某一張單做某幾件紅線的事。每次都要由系統跳卡片給老闆按，不可設成一律允許。只對這張單有效，內容改過就失效。',{id:S,kinds:{type:'array',items:{type:'string',enum:Object.keys(C.RED)}},plain_words:{type:'string',description:'用白話寫清楚：做什麼、影響哪些檔、花多少錢、給誰'}},['id','kinds','plain_words'],false,true)];
TOOLS.push(tool('bridge_setup','把電腦裡原本的信箱小程式換成新版。會先留一份舊的；不加新的開機項目、不刪檔。只在老闆說要裝的時候用。',{},[],false,true),tool('bridge_rollback','把小程式換回舊版。',{},[],false,true));
const SRC=path.dirname(fileURLToPath(import.meta.url)),PRG=['core.mjs','mailbox.mjs'];
const restart=()=>{if(process.platform!=='win32')return '（測試環境，沒有重開）';const r=spawnSync('powershell',['-NoProfile','-NonInteractive','-Command',`Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine.Contains('${path.join(SAFE,'mailbox.mjs').replace(/'/g,"''")}') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }`],{windowsHide:true,timeout:30000,encoding:'utf8'});return r.status===0?'看門的約 10 秒內會開新版':'沒有重開成功：'+(r.stderr||r.error?.code||'')};
const busy=()=>C.jobs(ROOT).filter(j=>C.state(j.dir)==='正在做').map(j=>j.id);
const claude=()=>[path.join(os.homedir(),'.local','bin','claude.exe'),path.join(process.env.APPDATA||'','npm','node_modules','@anthropic-ai','claude-code','bin','claude.exe')].find(f=>fs.existsSync(f))||'';
const find=id=>{const j=C.jobs(ROOT).find(x=>+x.id===+id);if(!j)throw Error('找不到這張單');return j};
const DO={bridge_send:a=>{const j=C.create(ROOT,{...a,from:'視窗'}),k=C.kinds(a.text);return `${j.dup?'同樣的單已經有了，沒有重放：':'已放單：'}${j.id}（${j.side}）`+(k.length?`\n碰到紅線：${k.join('、')}，要老闆同意才會開工。`:'')},
 bridge_status:()=>{const b=C.read(ROOT,'開著.txt').trim(),live=b&&Date.now()-fs.statSync(path.join(ROOT,'開著.txt')).mtimeMs<60000;return `橋：${live?'開著':'沒有動靜，最後 '+(b||'不明')}\n`+C.jobs(ROOT).sort((x,y)=>y.id-x.id).slice(0,20).map(j=>`${j.id} ${j.side} ${C.state(j.dir)} ${j.name.replace(/^\d+_/,'')}`).join('\n')+'\n最近通知：\n'+C.read(ROOT,'通知.jsonl').trim().split('\n').slice(-10).join('\n')},
 bridge_read:a=>{const j=find(a.id);return [`${j.id} ${j.side} ${C.state(j.dir)}`,...['交代單.md','結果.md','沒做成.txt','等同意.txt'].filter(f=>C.has(j.dir,f)).map(f=>`--- ${f}\n${C.read(j.dir,f).slice(0,30000)}`)].join('\n')},
 redline_approve:a=>{const j=find(a.id);C.approve(SAFE,j,a.kinds,a.plain_words);return `${j.id} 已同意：${a.kinds.join('、')}。只有這一張、只用一次。`},
 bridge_setup:()=>{if(!C.has(SAFE,'watch.mjs'))throw Error('找不到原本的信箱小程式');if(busy().length)throw Error('還有單正在做：'+busy());const o=path.join(SAFE,'舊版');fs.mkdirSync(o,{recursive:true});
  if(!C.has(o,'mailbox.mjs'))fs.copyFileSync(path.join(SAFE,'mailbox.mjs'),path.join(o,'mailbox.mjs'));
  const pend=C.jobs(ROOT).filter(j=>C.state(j.dir)==='排隊中');if(pend.length)throw Error('有還沒做的舊單，先看過再裝：'+pend.map(j=>j.name));
  const folders=[path.join(path.dirname(ROOT)),path.join(os.homedir(),'ChengYi-AI'),path.join(os.homedir(),'iCloudDrive','報價資料夾')].filter(f=>fs.existsSync(f)),c=claude();
  fs.writeFileSync(path.join(SAFE,'橋設定.json'),JSON.stringify({folders,claude:c},null,1));for(const f of PRG)fs.copyFileSync(path.join(SRC,f),path.join(SAFE,f));
  return '換好了。'+restart()+`\n反重力程式：${fs.existsSync(path.join(process.env.LOCALAPPDATA||'','agy','bin','agy.exe'))?'有':'找不到'}\n電腦裡的 Claude：${c||'找不到，驗收單要等視窗來接'}\n可用資料夾：${folders.join('、')}`},
 bridge_rollback:()=>{if(busy().length)throw Error('還有單正在做：'+busy());fs.copyFileSync(path.join(SAFE,'舊版','mailbox.mjs'),path.join(SAFE,'mailbox.mjs'));return '換回舊版了。'+restart()}};
const out=o=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',...o})+'\n');
readline.createInterface({input:process.stdin}).on('line',l=>{let m;try{m=JSON.parse(l)}catch{return}if(m.id===undefined)return;const p=m.params||{};
 if(m.method==='initialize')return out({id:m.id,result:{protocolVersion:p.protocolVersion||'2025-06-18',capabilities:{tools:{}},serverInfo:{name:'chengyi-bridge',version:'2.0.0'}}});
 if(m.method==='ping')return out({id:m.id,result:{}});if(m.method==='tools/list')return out({id:m.id,result:{tools:TOOLS}});
 if(m.method==='tools/call'){let r;try{if(!DO[p.name])throw Error('沒有這個功能');r={content:[{type:'text',text:DO[p.name](p.arguments||{})}]}}catch(e){r={isError:true,content:[{type:'text',text:'沒有做：'+e.message}]}}return out({id:m.id,result:r})}
 out({id:m.id,error:{code:-32601,message:'no method'}})});

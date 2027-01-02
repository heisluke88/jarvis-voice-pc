// 只在 Windows 跑：真的用 install.ps1 把一支假的舊信箱換掉，再換回來
import fs from 'node:fs';import os from 'node:os';import path from 'node:path';import {spawn,spawnSync} from 'node:child_process';import {fileURLToPath} from 'node:url';
import * as C from './core.mjs';
if(process.platform!=='win32'){console.log('略過（不是 Windows）');process.exit(0)}
const H=path.dirname(fileURLToPath(import.meta.url)),B=fs.mkdtempSync(path.join(os.tmpdir(),'裝橋 考'));
const OLD=path.join(B,'ChengYiMailbox'),SAFE=path.join(B,'ChengYiBridge'),ROOT=path.join(B,'信箱'),UP=path.join(B,'啟動');for(const d of[OLD,SAFE,ROOT,UP])fs.mkdirSync(d);
let bad=0;const ck=(n,ok,x='')=>{if(!ok)bad++;console.log((ok?'過 ':'敗 ')+n+(ok?'':' '+x))},z=m=>new Promise(r=>setTimeout(r,m));
const ps=(cmd,e={})=>spawnSync('powershell',['-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',...cmd],{env:{...process.env,BRIDGE_STARTUP:UP,BRIDGE_NOPAUSE:'1',...e},encoding:'utf8',timeout:120000});
const find=s=>ps(['-Command',`[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process -Filter "Name='node.exe'" | ForEach-Object { "$($_.ProcessId)|$($_.CommandLine)" }`]).stdout.split(/\r?\n/).filter(l=>l.includes(s)).map(l=>+l.split('|')[0]);
for(const f of['core.mjs','files.mjs','mailbox.mjs','selftest.mjs','watch.mjs','install.ps1','rollback.ps1'])fs.copyFileSync(path.join(H,f),path.join(SAFE,f));
C.save(SAFE,'橋設定.json',{folders:[B],guarded:[],dialog:false});C.save(SAFE,'裝橋.json',{root:ROOT,ver:C.VER});
const oldjs=path.join(OLD,'mailbox.mjs');fs.writeFileSync(oldjs,'setInterval(()=>{},1000)');
const link=path.join(UP,'信箱.lnk');ps(['-Command',`$t=Join-Path $env:TEMP 'cy-test.lnk';$l=(New-Object -ComObject WScript.Shell).CreateShortcut($t);$l.TargetPath='${process.execPath}';$l.Arguments='"${oldjs}"';$l.Save();Move-Item -Force $t '${link}'`]);
spawn(process.execPath,[oldjs,ROOT],{detached:true,stdio:'ignore'}).unref();await z(1500);
ck('假的舊信箱開著',find('ChengYiMailbox').length===1);ck('舊捷徑在',fs.existsSync(link));
let r=ps(['-File',path.join(SAFE,'install.ps1')]);
ck('裝橋成功',r.status===0&&r.stdout.includes('裝好了')||C.read(SAFE,'裝橋結果.txt').includes('裝好了'),r.stdout+r.stderr+C.read(SAFE,'裝橋結果.txt'));
ck('舊的停了',find('ChengYiMailbox').length===0);ck('舊捷徑收起來',!fs.existsSync(link)&&fs.existsSync(path.join(SAFE,'舊版','開機','信箱.lnk')));
ck('新捷徑、啟動檔在',fs.existsSync(path.join(UP,'橙藝的橋.vbs'))&&fs.existsSync(path.join(SAFE,'run.vbs')));ck('舊程式沒被改',fs.readFileSync(oldjs,'utf8')==='setInterval(()=>{},1000)');
const mine=()=>find('mailbox.mjs').filter(p=>find('ChengYiBridge').includes(p));let m=mine();ck('新信箱一支',m.length===1,m);
for(const p of m)process.kill(p);let back=[];for(let i=0;i<30&&!back.length;i++){await z(1000);back=mine().filter(p=>!m.includes(p))}ck('被關掉會自己開回來',back.length===1,back);
r=ps(['-File',path.join(SAFE,'install.ps1')]);ck('再按一次也沒事',r.status===0,r.stdout+r.stderr);ck('還是只有一支',mine().length===1,mine());
r=ps(['-File',path.join(SAFE,'rollback.ps1')]);await z(2000);ck('換回成功',r.status===0,r.stdout+r.stderr);ck('舊捷徑回來、新捷徑拿掉',fs.existsSync(link)&&!fs.existsSync(path.join(UP,'橙藝的橋.vbs')));ck('舊信箱重新開著',find('ChengYiMailbox').length===1);ck('新的都停了',find('ChengYiBridge').length===0,find('ChengYiBridge'));
for(const p of[...find('ChengYiMailbox'),...find('ChengYiBridge')])try{process.kill(p)}catch{}
console.log(bad?`敗 ${bad}`:'全過');process.exit(bad?1:0);

// 橋的共用規則：視窗（MCP）和背景小程式都用同一份，不會兩邊講不一樣
import fs from 'node:fs';import path from 'node:path';import crypto from 'node:crypto';
export const SIDES=['反重力','Claude'];
// 檔案類紅線不看字，做完比對影本和原檔才算數（見 mailbox.mjs 的 diff）。看字的只是多一道，寧可多問
export const FILE_RED=['刪檔','改公版或帳','換正式版'];
export const RED={刪檔:null,改公版或帳:null,換正式版:null,
 花錢:/花錢|花钱|付款|付費|付费|刷卡|購買|购买|買|买|訂閱|订阅|升級.{0,4}方案|儲值|加值|點數|真連|真连|實際.{0,4}語音|实际.{0,4}语音|真的.{0,8}(語音|API)|API.{0,8}(跑|測|测)|(連|连)\s?Google|billing|purchase|subscri/i,
 傳給別人:/寄(出|給|给|信|到)|(傳|传|發|发|送|推|上傳|上传|貼|分享|轉|LINE|mail|email).{0,10}(給|给|到|上|雲端|云端|公開|公开|客戶|客户|業主|设计师|設計師|群組)|回覆.{0,8}(先生|小姐|客|業主|老闆)|公開發|(send|post|forward|publish)\b|git\s+push/i,
 改權限或排程:/權限|权限|可以寫入|唯讀|排程|排程|每(天|日|週|周|小時).{0,10}(自動|跑|執行)|開機(啟動|自動)|登錄檔|防火牆|防毒|defender|系統管理員|schtasks|icacls|regedit|reg\s+add|execution-?policy/i,
 雷電:/雷電|雷电|模擬器|模拟器|天堂\s?M|星星.{0,3}(變|变)|ld\s?player|dnplayer|ldconsole|leidian/i};
export const now=()=>new Date().toLocaleString('sv-SE');
export const has=(d,f)=>fs.existsSync(path.join(d,f));
export const read=(d,f)=>{try{return fs.readFileSync(path.join(d,f),'utf8')}catch{return ''}};
export const json=(d,f,z)=>{try{return JSON.parse(fs.readFileSync(path.join(d,f),'utf8'))}catch{return z}};
export const hash=s=>crypto.createHash('sha256').update(s).digest('hex').slice(0,24);
// 整段都是禁止句才略過；「不要停然後把…」這種有轉折的照樣算
export function kinds(t){const r=new Set();for(const s of t.normalize('NFKC').split(/[\n。；;！!？?，,、]|然後|然后|接著|接着|再把|但是/)){
  const no=/^\s*(請|也|都|絕對)?\s*(不准|不要|不可以?|不能|禁止|不得|別|不碰|不用)/.test(s);for(const k in RED)if(!no&&RED[k]?.test(s))r.add(k)}return [...r]}
// 只擋金鑰密碼；客戶資料和金額照過（老闆 2027-01-02 定）
const SECRET=[/AIza[\w-]{30,}/,/\bsk-[\w-]{20,}/,/\bgh[pousr]_\w{30,}/,/\bgithub_pat_\w{30,}/,/-----BEGIN [A-Z ]*PRIVATE KEY/,/\bAKIA[0-9A-Z]{16}\b/,/(password|passwd|密碼|api[_ -]?key|金鑰)\s*[:=：]\s*\S{6,}/i];
export const secret=t=>SECRET.some(r=>r.test(t.normalize('NFKC')));
export const jobs=root=>SIDES.flatMap(s=>{const b=path.join(root,s);try{return fs.readdirSync(b).filter(n=>/^\d{2,6}_/.test(n)).map(n=>({side:s,id:n.split('_')[0],name:n,dir:path.join(b,n)}))}catch{return []}});
export const state=d=>has(d,'做完了.txt')?'做完了':has(d,'沒做成.txt')?'沒做成':has(d,'扣住原檔.txt')?'等老闆同意':has(d,'開工了.txt')?'正在做':has(d,'等同意.txt')?'等老闆同意':'排隊中';
export function locked(root,fn){const l=path.join(root,'.編號鎖');for(let i=0;;i++){try{fs.mkdirSync(l);break}catch(e){if(e.code!=='EEXIST'&&e.code!=='EPERM')throw e;
  try{if(Date.now()-fs.statSync(l).mtimeMs>15000)fs.rmdirSync(l)}catch{}if(i>400)throw Error('忙線中，請再試一次');Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,25)}}
  try{return fn()}finally{try{fs.rmdirSync(l)}catch{}}}
export function create(root,{to,title,text,from='',workdir='',review=true,parent='',round=1}){
  if(!SIDES.includes(to))throw Error('只能交給反重力或 Claude');if(!text?.trim())throw Error('交代內容是空的');if(secret(text+title))throw Error('內容像有金鑰或密碼，沒有送出');
  return locked(root,()=>{const all=jobs(root),h=hash([to,workdir,parent,text.trim()].join('\0'));
    const same=all.find(j=>json(j.dir,'設定.json',{}).hash===h&&!['沒做成'].includes(state(j.dir)));if(same)return {...same,dup:true};
    const id=String(Math.max(100,...all.map(j=>+j.id))+1).padStart(4,'0'),name=id+'_'+(title||'工作').normalize('NFKC').replace(/[^\p{L}\p{N}_-]/gu,'').slice(0,30),dir=path.join(root,to,name);
    fs.mkdirSync(dir,{recursive:true});fs.writeFileSync(path.join(dir,'設定.json'),JSON.stringify({hash:h,from,workdir,review,parent,round,at:now()}));
    fs.writeFileSync(path.join(dir,'交代單.tmp'),text);fs.renameSync(path.join(dir,'交代單.tmp'),path.join(dir,'交代單.md'));return {side:to,id,name,dir}})}
// 同意存在橋自己的資料夾，綁單號＋內容；內容改一個字就失效，用過就作廢
const tk=(safe,id)=>path.join(safe,'同意',id+'.json');
export const stamp=(safe,j)=>hash([read(j.dir,'交代單.md'),json(j.dir,'設定.json',{}).workdir||'',read(safe,'扣住/'+j.id+'.json')].join('\0'));
export function approve(safe,j,ks,note){const bad=ks.filter(k=>!(k in RED));if(!ks.length||bad.length)throw Error('紅線種類不對：'+bad);if(state(j.dir)!=='等老闆同意')throw Error('這張單現在不是在等同意');
  const need=json(safe,'扣住/'+j.id+'.need.json',[]);if(!ks.every(k=>need.includes(k))||!need.every(k=>ks.includes(k)))throw Error('同意的項目和這張單要的不一樣');
  fs.mkdirSync(path.join(safe,'同意'),{recursive:true});fs.writeFileSync(tk(safe,j.id),JSON.stringify({id:j.id,kinds:ks,note,h:stamp(safe,j),at:Date.now()}))}
export function ticket(safe,j){const f=tk(safe,j.id);try{const t=JSON.parse(fs.readFileSync(f,'utf8'));return t.h===stamp(safe,j)&&Date.now()-t.at<864e5?t.kinds:[]}catch{return []}}
export const burn=(safe,j)=>{try{fs.renameSync(tk(safe,j.id),tk(safe,j.id+'_用過_'+Date.now()))}catch{}};

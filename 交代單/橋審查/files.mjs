// 影本、比對、換上去、放回去。真正動原檔的只有這一支
import fs from 'node:fs';import path from 'node:path';import crypto from 'node:crypto';import * as C from './core.mjs';
// 自動執行設定（hook）會在隔離區外跑，所以原本就有的也不進影本；AI 自己寫出來的要看得到，才擋得住
export const AUTO=new Set(['.agents','.agent','.gemini','.claude','.vscode','.cursor','.mcp.json']);
const SKIP=new Set(['node_modules','.git','__pycache__','.venv']),KEYF=/^\.env|\.(pem|key|pfx|p12|kdbx)$|credential|secret|^token.*\.json$|service[-_ ]?account|^\.(npmrc|pypirc|netrc)$|^id_(rsa|ed25519)/i,OWN=new Set(['交代單.md','結果.md','原交代單.md','原結果.md']);
const skip=n=>SKIP.has(n)||KEYF.test(n),nk=f=>C.CI?f.toLowerCase():f;
export const sum=f=>{try{return crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex')}catch(e){if(e.code==='ENOENT')return '';throw Error('檔案讀不到，可能正被打開：'+path.basename(f)+' '+e.code)}};
export function list(r,all){const m=new Map();const w=(d,p)=>{for(const e of fs.readdirSync(d,{withFileTypes:true})){if(skip(e.name)||(!all&&AUTO.has(e.name.toLowerCase()))||e.isSymbolicLink())continue;const f=path.join(d,e.name),q=p?p+'/'+e.name:e.name;if(e.isDirectory())w(f,q);else if(e.isFile())m.set(nk(q),{f:q,p:f})}};if(fs.existsSync(r))w(r,'');return m}
export const pulse=r=>{let s='';try{for(const [k,v] of list(r)){const t=fs.statSync(v.p);s+=k+t.size+t.mtimeMs}}catch{}return C.hash(s)};
export const desk=(safe,j)=>path.join(safe,'影本',j.id);
export function area(safe,root,w){if(!w)return null;const conf=C.json(safe,'橋設定.json',{});let real;try{real=fs.realpathSync.native(w)}catch{throw Error('找不到工作資料夾')}const R=f=>{try{return fs.realpathSync.native(f)}catch{return null}};
  for(const x of [root,safe]){const y=R(x);if(y&&(C.inside(real,y)||C.inside(y,real)))throw Error('不能拿橋自己的資料夾來做')}
  const g=(conf.guarded||[]).find(a=>R(a.path)&&(C.inside(real,R(a.path))||C.inside(R(a.path),real))),f=(conf.folders||[]).some(a=>R(a)&&C.inside(real,R(a)));if(!g&&!f)throw Error('工作資料夾不在准用清單');
  let n=0,b=0;for(const v of list(real).values()){n++;b+=fs.statSync(v.p).size;if(n>3000||b>5e8)throw Error('工作資料夾太大，請指定小一點的')}return {w:real,guard:g?.kind||''}}
export function open(safe,root,j,a){const d=desk(safe,j);fs.rmSync(d,{recursive:true,force:true});fs.mkdirSync(d,{recursive:true});
  if(a)fs.cpSync(a.w,d,{recursive:true,preserveTimestamps:true,filter:s=>s===a.w||(!skip(path.basename(s))&&!AUTO.has(path.basename(s).toLowerCase())&&!fs.lstatSync(s).isSymbolicLink())});
  for(const f of OWN)fs.rmSync(path.join(d,f),{force:true});fs.copyFileSync(path.join(j.dir,'交代單.md'),path.join(d,'交代單.md'));
  const p=C.json(j.dir,'設定.json',{}).parent,q=p&&C.jobs(root).find(x=>x.id===p);if(q)for(const f of ['交代單.md','結果.md'])if(C.has(q.dir,f))fs.copyFileSync(path.join(q.dir,f),path.join(d,'原'+f));
  for(const v of list(d).values())if(fs.statSync(v.p).size<2e7&&C.secret(fs.readFileSync(v.p,'utf8')))fs.rmSync(v.p);
  return new Map([...list(d)].filter(([k])=>!OWN.has(k)).map(([k,v])=>[k,{f:v.f,h:sum(v.p),n:fs.statSync(v.p).size}]))}
const LEDGER=/公版|範本|母版|樣板|收付款|收款|付款|請款|對帳|帳本|帳務|流水帳|帳單|發票|收支|損益|年度收益|年度收支|零用金/,OFFICIAL=/正式|production/,CONFIG=/(^|\/)\.(agents?|claude|gemini|git|vscode|cursor)\/|(^|\/)\.mcp\.json$|\.(lnk|url)$/,SCRIPT=/\.(bat|cmd|ps1|psm1|vbs|wsf|reg)$/;
function kinds(full,op,guard,wiped){const s=full.normalize('NFKC').replace(/\\/g,'/').replace(/[\u200b-\u200f\u2060\ufeff\s_-]/g,'').toLowerCase(),k=new Set();
  if(op==='刪'||wiped)k.add('刪檔');if(LEDGER.test(s))k.add('改公版或帳');if(OFFICIAL.test(s))k.add('換正式版');if(CONFIG.test(s)||(op==='改'&&SCRIPT.test(s)))k.add('改權限或排程');if(guard)k.add(guard);return [...k]}
export function diff(safe,j,a,before,hookFiles=[]){const H=new Set(hookFiles.map(f=>nk(path.resolve(f))));const d=desk(safe,j),after=list(d,true),L=[];for(const key of new Set([...before.keys(),...after.keys()])){if(OWN.has(key))continue;const b=before.get(key),c=after.get(key),to=c?sum(c.p):'';if(b&&c&&b.h===to)continue;
    const op=!c?'刪':!b?'新增':'改';let wiped=false;if(op==='改'){const t=fs.readFileSync(c.p);wiped=b.n>0&&(!t.toString('latin1').trim()||(b.n>=20&&t.length<b.n/2))}L.push({f:b?.f||c.f,src:c?.f||'',op,was:b?.h||'',to,wiped})}
  for(const x of L){const pk=x.src&&/(^|\/)package\.json$/i.test(x.f)&&/"(pre|post)?install"\s*:/.test(fs.readFileSync(path.join(d,x.src),'utf8'));const moved=x.op==='刪'&&L.some(y=>y.op==='新增'&&y.to===x.was);x.k=a?kinds(path.join(a.w,x.f),moved?'搬':x.op,a.guard,x.wiped):[];if(a&&pk&&!x.k.includes('改權限或排程'))x.k.push('改權限或排程');if(moved)x.note='搬走或改名';if(a&&H.has(nk(path.resolve(a.w,x.f)))&&!x.k.includes('改權限或排程'))x.k.push('改權限或排程')}return L}
function guardPath(w,f){let p=w;for(const s of f.split('/')){p=path.join(p,s);let t;try{t=fs.lstatSync(p)}catch(e){if(e.code==='ENOENT')return path.join(w,f);throw e}if(t.isSymbolicLink())throw Error('路徑裡有捷徑或連結，不寫：'+f)}if(!C.inside(fs.realpathSync.native(p),w))throw Error('會寫到外面，不寫：'+f);return p}
const wal=(safe,id)=>path.join(safe,'舊檔',id);
export function apply(safe,j,a,L){const d=desk(safe,j),W=wal(safe,j.id);
  for(const x of L){const t=guardPath(a.w,x.f),b=path.basename(t),g=path.dirname(t);if(sum(t)!==x.was)throw Error('原檔中途被改過，沒有蓋：'+x.f);if(x.op!=='刪'&&sum(path.join(d,x.src))!==x.to)throw Error('影本被換過，沒有蓋：'+x.f);
    if(x.was){if(['~$'+b,'~$'+b.slice(2)].some(l=>fs.existsSync(path.join(g,l))))throw Error('老闆正開著，沒有蓋：'+x.f);let h;try{h=fs.openSync(t,'r+');fs.closeSync(h)}catch(e){throw Error('檔案正被打開，沒有蓋：'+x.f+' '+e.code)}}}
  for(const x of L)if(x.was){const o=path.join(W,'檔',x.f);fs.mkdirSync(path.dirname(o),{recursive:true});fs.copyFileSync(path.join(a.w,x.f),o)}
  C.save(W,'交易.json',{w:a.w,L});let n=0;
  try{for(const x of [...L].sort((p,q)=>(p.op==='刪')-(q.op==='刪'))){if(C.T&&process.env.MB_CRASH===String(n++))process.exit(9);const t=guardPath(a.w,x.f);if(x.op==='刪')fs.unlinkSync(t);else{fs.mkdirSync(path.dirname(t),{recursive:true});fs.copyFileSync(path.join(d,x.src),t+'.橋暫存');if(C.T&&process.env.MB_FAIL===x.f)throw Error('EPERM 測試');fs.renameSync(t+'.橋暫存',t)}}
    fs.renameSync(path.join(W,'交易.json'),path.join(W,'交易_完成.json'))}catch(e){const bad=rollback(safe,j.id);throw Error('換到一半出錯，'+(bad.length?'有檔案要人看：'+bad.join('、'):'已全部放回原樣')+'（'+e.message+'）')}}
// 換到一半斷電或出錯：照紀錄放回去。放不回去的老實講
export function rollback(safe,id){const W=wal(safe,id),t=C.json(W,'交易.json',null);if(!t)return null;const bad=[];
  for(const x of t.L){try{const p=guardPath(t.w,x.f);fs.rmSync(p+'.橋暫存',{force:true});const c=sum(p);if(c===x.was)continue;if(c!==x.to){bad.push(x.f);continue}
    if(x.was){fs.mkdirSync(path.dirname(p),{recursive:true});fs.copyFileSync(path.join(W,'檔',x.f),p)}else{const o=path.join(W,'收回',x.f);fs.mkdirSync(path.dirname(o),{recursive:true});fs.copyFileSync(p,o);fs.unlinkSync(p)}}catch{bad.push(x.f)}}
  fs.renameSync(path.join(W,'交易.json'),path.join(W,'交易_退回_'+Date.now()+'.json'));return bad}

// 橋 v3 共用規則。紅線不猜字：檔案看實際改了什麼，花錢／傳送／權限／雷電靠「沒同意就沒有那個能力」。
import fs from 'node:fs';import path from 'node:path';import crypto from 'node:crypto';
export const VER='v3',SIDES=['反重力','Claude'],RED=['刪檔','花錢','傳給別人','改公版或帳','換正式版','改權限或排程','雷電'];
export const WIN=process.platform==='win32',CI=WIN||process.env.MB_CI==='1',T=process.env.MB_TEST==='1';
export const now=()=>new Date().toLocaleString('sv-SE'),has=(d,f)=>fs.existsSync(path.join(d,f));
export const read=(d,f)=>{try{return fs.readFileSync(path.join(d,f),'utf8')}catch{return ''}};
export const json=(d,f,z)=>{try{return JSON.parse(fs.readFileSync(path.join(d,f),'utf8'))}catch{return z}};
export const put=(d,f,s,flag='w')=>{const p=path.join(d,f);fs.mkdirSync(path.dirname(p),{recursive:true});fs.writeFileSync(p,s,{flag})};
// 重要紀錄先寫旁邊再換上去，斷電不會只剩半份
export const save=(d,f,o)=>{put(d,f+'.tmp',JSON.stringify(o));fs.renameSync(path.join(d,f+'.tmp'),path.join(d,f))};
export const hash=s=>crypto.createHash('sha256').update(s).digest('hex').slice(0,24);
export const inside=(a,b)=>{const r=path.relative(path.resolve(b),path.resolve(a));return r===''||(!r.startsWith('..')&&!path.isAbsolute(r))};
// 只擋金鑰密碼；客戶資料和金額照過（老闆 2027-01-02 15:10 定）
const SECRET=[/AIza[\w-]{30,}/,/\bsk-[\w-]{20,}/,/\bgh[pousr]_\w{30,}/,/\bgithub_pat_\w{30,}/,/-----BEGIN [A-Z ]*PRIVATE KEY/,/\bAKIA[0-9A-Z]{16}\b/,/(password|passwd|密碼|api[_ -]?key|金鑰)\s*[:=：]\s*\S{6,}/i,/\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}/,/\bBearer\s+[\w.-]{25,}/,/\b(token|secret)\s*[:=]\s*[\x22']?[\w.-]{24,}/i];
export const secret=t=>SECRET.some(r=>r.test(t.normalize('NFKC')));
export const jobs=root=>SIDES.flatMap(s=>{const b=path.join(root,s);try{return fs.readdirSync(b).filter(n=>/^\d{2,6}_/.test(n)).map(n=>({side:s,id:n.split('_')[0],name:n,dir:path.join(b,n)}))}catch{return []}});
export const find=(root,id)=>{const s=String(id).trim();if(!/^\d{1,6}$/.test(s))throw Error('單號只能是數字');const j=jobs(root).find(x=>parseInt(x.id,10)===parseInt(s,10));if(!j)throw Error('找不到這張單');return j};
export const state=d=>has(d,'做完了.txt')?'做完了':has(d,'沒做成.txt')?'沒做成':has(d,'等同意.txt')?'等老闆同意':has(d,'開工了.txt')?'正在做':'排隊中';
export function locked(root,fn){const l=path.join(root,'.編號鎖');for(let i=0;;i++){try{fs.mkdirSync(l);break}catch(e){if(e.code!=='EEXIST'&&e.code!=='EPERM')throw e;
  try{if(Date.now()-fs.statSync(l).mtimeMs>60000)fs.rmdirSync(l)}catch{}if(i>400)throw Error('忙線中，請再試一次');Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,25)}}
  try{return fn()}finally{try{fs.rmdirSync(l)}catch{}}}
export function create(root,{to,title,text,from='',workdir='',review=true,parent='',round=1,kind=''},max=60){
  if(!SIDES.includes(to))throw Error('只能交給反重力或 Claude');if(!text?.trim())throw Error('交代內容是空的');if(secret(text+title))throw Error('內容像有金鑰或密碼，沒有送出');
  if(workdir){if(!path.isAbsolute(workdir))throw Error('工作資料夾要寫完整路徑');try{workdir=fs.realpathSync.native(workdir)}catch{throw Error('找不到工作資料夾')}}
  return locked(root,()=>{const all=jobs(root),h=hash([to,CI?workdir.toLowerCase():workdir,parent,text.trim()].join('\0')),cfg=all.map(j=>[j,json(j.dir,'設定.json',{})]);
    const same=cfg.find(([j,c])=>c.hash===h&&state(j.dir)!=='沒做成');if(same)return {...same[0],dup:true};
    if(cfg.filter(([,c])=>Date.now()-(c.t||0)<36e5).length>=max)throw Error(`一小時內已經 ${max} 張單，先停，避免兩邊一直來回`);
    const id=String(Math.max(100,...all.map(j=>parseInt(j.id,10)))+1).padStart(4,'0'),name=id+'_'+(title||'工作').normalize('NFKC').replace(/[^\p{L}\p{N}_-]/gu,'').slice(0,30),dir=path.join(root,to,name);
    fs.mkdirSync(dir,{recursive:true});put(dir,'設定.json',JSON.stringify({hash:h,from,workdir,review,parent,round,kind,at:now(),t:Date.now()}));
    put(dir,'交代單.tmp',text);fs.renameSync(path.join(dir,'交代單.tmp'),path.join(dir,'交代單.md'));return {side:to,id,name,dir}})}
// 同意＝老闆手機驗證器的 6 位數。鑰匙在橋自己的資料夾，反重力的隔離區看不到；AI 算不出來，用過就作廢
export const key=safe=>{try{return fs.readFileSync(path.join(safe,'驗證.key'))}catch{throw Error('還沒設定手機驗證碼，紅線一律不放行')}};
const mac=(safe,s)=>crypto.createHmac('sha256',key(safe)).update(s).digest('hex');
// 電腦上那張視窗按了同意，由橋自己呼叫，視窗（MCP）傳不進這個值
export const YES=Symbol('老闆在電腦上按了同意');
export const quitWord=safe=>mac(safe,'quit');
export function totp(k,step){const b=Buffer.alloc(8);b.writeBigUInt64BE(BigInt(step));const h=crypto.createHmac('sha1',k).update(b).digest(),o=h[19]&15;return String((h.readUInt32BE(o)&0x7fffffff)%1e6).padStart(6,'0')}
function human(safe,code){return locked(safe,()=>{const k=key(safe),s=json(safe,'驗證.json',{last:0,bad:[]}),t=Date.now(),st=Math.floor(t/30000);s.bad=s.bad.filter(x=>t-x<6e5);if(s.bad.length>=5)throw Error('驗證碼錯太多次，10 分鐘後再試');
  const ok=[st-1,st,st+1].find(x=>x>s.last&&totp(k,x)===String(code).replace(/\s/g,''));if(ok===undefined){s.bad.push(t);save(safe,'驗證.json',s);throw Error('驗證碼不對或已經用過')}s.last=ok;save(safe,'驗證.json',s)})}
const sign=(safe,j)=>mac(safe,[j.id,read(j.dir,'交代單.md'),read(j.dir,'設定.json'),read(safe,'扣住/'+j.id+'.json')].join('\0'));
// 等同意的那一張，只認橋自己蓋的章；碼一次只准用在內容對得上的那張
export const held=(safe,j)=>json(safe,'扣住/'+j.id+'.json',null);
export function approve(safe,j,code,kinds){const h=held(safe,j);if(state(j.dir)!=='等老闆同意'||!h)throw Error('這張單現在不是在等同意');if(code!==YES){if([...(kinds||[])].sort().join()!==[...h.kinds].sort().join())throw Error('說的種類跟這張單不一樣，這張是：'+h.kinds.join('、'));human(safe,code)}save(safe,'同意/'+j.id+'.json',{kinds:h.kinds,m:sign(safe,j),at:Date.now()});return h}
export function ticket(safe,j){const t=json(safe,'同意/'+j.id+'.json',null);try{return t&&t.m===sign(safe,j)&&Date.now()-t.at<864e5?t.kinds:null}catch{return null}}
export const burn=(safe,j)=>{try{fs.renameSync(path.join(safe,'同意',j.id+'.json'),path.join(safe,'同意',j.id+'_用過_'+Date.now()+'.json'))}catch{}};

// 不管有沒有同意，AI 的指令永遠只在隔離區跑。同意花錢／傳送，只多開那幾個網域
export const lockOf=(ok,hosts=[])=>ok?{enableTerminalSandbox:true,toolPermission:'proceed-in-sandbox',allowNonWorkspaceAccess:false,permissions:{allow:hosts.map(h=>`read_url(${h})`),deny:['unsandboxed(*)','execute_url(*)','mcp(*)']}}:{enableTerminalSandbox:true,toolPermission:'proceed-in-sandbox',allowNonWorkspaceAccess:false,permissions:{deny:['unsandboxed(*)','read_url(*)','execute_url(*)','mcp(*)']}};
// 交給反重力／Claude 的環境變數只給這些
export const PASS=/^(path|pathext|systemroot|systemdrive|windir|comspec|temp|tmp|home|homedrive|homepath|userprofile|username|appdata|localappdata|programdata|programfiles.*|commonprogram.*|lang|lc_.*|os|processor_.*|number_of_processors|https?_proxy|no_proxy|node_extra_ca_certs)$/i;
// 全域鉤子（hooks.json）跑在隔離區外。讀不懂就當成有問題；老闆同意的是「指令＋指令指到的腳本內容」
export function hooks(file){let raw;try{raw=fs.readFileSync(file,'utf8')}catch(e){if(e.code==='ENOENT')return null;return {bad:'全域自動執行設定讀不到'}}
  let g;try{g=JSON.parse(raw.replace(/^\uFEFF/,''))}catch{return {bad:'全域自動執行設定（hooks.json）格式讀不懂'}}if(!g||!Object.keys(g).length)return null;
  const cmds=[];(function walk(o){if(Array.isArray(o))o.forEach(walk);else if(o&&typeof o==='object')for(const [k,v] of Object.entries(o))k==='command'&&typeof v==='string'?cmds.push(v):walk(v)})(g);
  const files=[],abs=t=>/^([a-z]:[\\/]|[\\/])/i.test(t),EXT=/\.(js|mjs|cjs|py|ps1|bat|cmd|vbs|sh|exe|com)$/i;let rel=false;
  for(const c of cmds){if(/%(cd|temp|tmp)%|\$pwd|\$env:|\$\(|`|(^|\s)(-m|-e|--eval)(\s|$)/i.test(c))rel=true;
    const tk=(c.match(/"[^"]*"|'[^']*'|[^\s=]+/g)||[]).map(t=>t.replace(/^["']|["']$/g,''));
    tk.forEach((t,i)=>{if(/^\.{1,2}[\\/]/.test(t)||/^[a-z]:(?![\\/])/i.test(t))rel=true;else if(EXT.test(t)&&/[\\/]/.test(t)&&!abs(t)&&!/^[%$~]/.test(t))rel=true;else if(EXT.test(t)&&!/[\\/]/.test(t)&&!(i===0&&/\.(exe|com)$/i.test(t)))rel=true;
      if(/^-file$/i.test(tk[i-1]||'')&&!abs(t))rel=true;if(abs(t))try{if(fs.statSync(t).isFile())files.push(t)}catch{}})}
  return {cmds,files,rel,h:hash(JSON.stringify(g)+files.map(f=>{try{return hash(fs.readFileSync(f))}catch{return '?'}}).join())}}
export const hookFile=()=>T?null:path.join(process.env.USERPROFILE||process.env.HOME||'','.gemini','config','hooks.json');
// 同意後由橋在隔離區外執行的那一行：不准指到 AI 寫得到的地方，也不准繞著寫
export function badCmd(cmd,places){const s=cmd.normalize('NFKC').replace(/\\/g,'/').replace(/\/+/g,'/').toLowerCase();
  if(/%[^%\s]+%|\$env:|\biex\b|invoke-expression|(powershell|pwsh)[^|;&]*\s-e(c|nc|ncodedcommand)?\s|\s-encodedcommand\s|frombase64|影本|chengyimailbox|chengyibridge/.test(s))return '指令裡有看不出實際內容的寫法';
  const hit=places.filter(Boolean).some(p=>s.includes(String(p).replace(/\\/g,'/').toLowerCase()));return hit?'指令指到 AI 寫得到的資料夾或橋的資料夾':''}
// 自檢結果只認同一支反重力、同一版鎖
export const stamp=exe=>{try{const s=fs.statSync(exe);return hash(VER+'r4'+JSON.stringify(lockOf())+s.size+':'+Math.round(s.mtimeMs))}catch{return ''}};
export const checked=(safe,exe)=>{const r=json(safe,'自檢.json',null);return !!r&&r.ok===true&&r.stamp===stamp(exe)};
// 電腦上跳一張視窗給老闆按。由系統畫、橋自己收，AI 在隔離區碰不到；預設停在「不同意」
export const PS=`param($f)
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

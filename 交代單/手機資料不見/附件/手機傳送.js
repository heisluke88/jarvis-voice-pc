/* 另一個對話寫的手機傳送程式（已經用真的手機送出兩筆假資料到 Google 雲端，成功）。資料夾編號已換掉。
   makeSender({call,inbox,done,load,save})；load/save＝手機自己存的那份 → 這次的問題就出在這裡：手機存不住 */
(function(root){'use strict';
const makeSender=({call,inbox,done,load,save})=>{let busy=false;const q=s=>String(s).replace(/\\/g,'\\\\').replace(/'/g,"\\'");
 const find=async(name,where)=>{const r=await call('search_files',{query:`parentId = '${where}' and title = '${q(name)}' and trashed = false`,excludeContentSnippets:true,pageSize:5});return(r&&r.files||[])[0]||null};
 const has=async n=>(await find(n,inbox))||(await find(n,done));
 const put=async(name,o)=>{if(await has(name))return;const r=await call('create_file',{title:name,parentId:inbox,disableConversionToGoogleType:true,...o});if(!r||!r.id)throw Error('雲端沒有收下')};
 const queue=(recs)=>{const B=load()||[],in_=new Set(B.flatMap(b=>b.ids)),L=recs.filter(r=>!in_.has(r.id));if(!L.length)return B;B.push({name:'b-'+L[0].id+'-'+L.length+'.json',ids:L.map(r=>r.id),items:L,st:'等傳'});save(B);return B};
 const sync=async(photos=async()=>[])=>{if(busy)return null;busy=true;const out={sent:0,got:[],why:''};
  try{const B=load()||[];for(const b of B){if(b.st!=='等傳')continue;const items=[];for(const r of b.items){if(r.kind!=='site'){items.push(r);continue}const P=await photos(r),names=[];for(let i=0;i<P.length;i++){const e=P[i].type==='image/png'?'.png':P[i].type==='image/webp'?'.webp':'.jpg',n=r.id+'_'+(i+1)+e;await put(n,{base64Content:P[i].base64,contentMimeType:P[i].type});names.push({file:n})}items.push({...r,photos:names})}
    await put(b.name,{textContent:JSON.stringify({v:1,items}),contentMimeType:'application/json'});b.st='放上雲端';delete b.items;save(B);out.sent++}
   for(const b of B){if(b.st!=='放上雲端')continue;const f=await find(b.name,done);if(!f)continue;let d=null;try{d=JSON.parse(f.description)}catch(e){}if(!Array.isArray(d))continue;b.st='傳到了';out.got.push(...d)}
   const keep=B.filter(b=>b.st!=='傳到了');if(keep.length!==B.length)save(keep)}catch(e){out.why=e&&e.message||String(e)}finally{busy=false}return out};
 return{queue,sync,waiting:()=>(load()||[]).length}};
if(typeof module!=='undefined')module.exports=makeSender;root.makeSender=makeSender})(typeof window!=='undefined'?window:globalThis);

// 從手機頁面節錄「怎麼存」的部分，只給審查看，不能單獨執行。畫面、名單、金額都拿掉了。

/* 讀寫 localStorage 的兩個小工具（錯誤被吞掉，不會有人知道） */
 const LSg=(k,d)=>{try{const v=localStorage.getItem(k);return v?JSON.parse(v):d}catch(e){return d}},LSs=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}};

/* 照片庫 IndexedDB：存、讀、刪；清單存檔 */
 const TH=new Map(),FLY=new Map(),flying=id=>FLY.has(id)&&J().now()-FLY.get(id)<.9;let db=null;
 const dbp=new Promise(res=>{try{const r=indexedDB.open('jv-site',1);r.onupgradeneeded=()=>r.result.createObjectStore('ph');r.onsuccess=()=>{db=r.result;res()};r.onerror=()=>res()}catch(e){res()}});
 const put=(id,v)=>dbp.then(()=>new Promise(res=>{if(!db)return res(false);try{const t=db.transaction('ph','readwrite');t.objectStore('ph').put(v,id);t.oncomplete=()=>res(true);t.onerror=()=>res(false);t.onabort=()=>res(false)}catch(e){res(false)}})),
       get=id=>dbp.then(()=>new Promise(res=>{if(!db)return res(null);const q=db.transaction('ph').objectStore('ph').get(id);q.onsuccess=()=>res(q.result||null);q.onerror=()=>res(null)})),
       del=id=>dbp.then(()=>new Promise(res=>{if(!db)return res();const t=db.transaction('ph','readwrite');t.objectStore('ph').delete(id);t.objectStore('ph').delete(id+'t');t.oncomplete=res;t.onerror=res}));
 const saveD=()=>LSs('jv-site-draft',G),saveR=()=>LSs('jv-site-v1',RECS),saveP=()=>LSs('jv-places-v1',PLACES);
 /* 讀照片自己帶的拍攝時間和地點 */

/* 大圖在背景慢慢存 */
 async function makeBig(){if(bigRun)return;bigRun=true;while(PEND.size){const [id,f]=PEND.entries().next().value;let ok=false;for(let k=0;k<2&&!ok&&PEND.has(id);k++){const o=await openImg(f,1280,k>0);if(o){try{const c=shrink(o.img,1280),u=c.toDataURL('image/jpeg',.72);c.width=c.height=0;if(PEND.has(id))ok=await put(id,u)}catch(x){}o.free()}}
   if(PEND.has(id)){PEND.delete(id);if(!ok)BAD.add(id)}else del(id);if(ok&&VW&&vKey===id)loadV();await new Promise(r=>setTimeout(r,30))}bigRun=false}

/* 打開頁面時檢查：照片讀不到就把它從清單刪掉（已知錯誤） */
 async function checkDraft(){const miss=[];for(const q of G)for(const p of q.photos)if(!PEND.has(p.id)&&!await get(p.id))miss.push(p.id);if(!miss.length||!db)return;for(const q of G)q.photos=q.photos.filter(p=>!miss.includes(p.id));G=G.filter(q=>q.photos.length);cur=0;saveD();dirty=true;J().say(`有 ${miss.length} 張上次沒存完　請再新增一次`)}

/* 往上甩、倒數完：變成一筆「等傳」，只存在手機 */
 function commit(){const now=Date.now(),q=sendQ;if(q&&G.includes(q)){RECS.push({id:'s'+now.toString(36)+Math.random().toString(36).slice(2,6),kind:'site',date:q.date,ci:q.ci,name:q.name,from:q.photos[0].t,to:q.photos[q.photos.length-1].t,text:q.text.trim(),extra:!!q.extra,photos:q.photos.map(p=>({id:p.id,t:p.t})),at:now,st:'queued'})}saveR();G=G.filter(z=>z!==q);if(cur>=G.length)cur=Math.max(0,G.length-1);saveD();sendAt=0;sendQ=null;doneAt=J().now();dirty=true;editing=-1;if(G.length){swDir=1;swAt=J().now();J().say(`這組送出了　還有 ${G.length} 組`)}J().sent()}

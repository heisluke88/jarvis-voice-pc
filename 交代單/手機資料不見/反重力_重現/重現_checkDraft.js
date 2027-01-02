// 反重力重現腳本：從附件「現在怎麼存_節錄.js」原封不動取出 checkDraft()，放進假環境跑。執行：node 重現_checkDraft.js
'use strict';
const fs = require('fs'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', '附件', '現在怎麼存_節錄.js'), 'utf8');
const fnText = src.split('\n').find(l => l.includes('async function checkDraft'));
const build = (env) => new Function('env', `let {G,PEND,get,db,cur,dirty,saveD,J}=env;${fnText};return {run:async()=>{await checkDraft();return {G,cur}}}`)(env);
const draft = () => [{ photos: [{ id: 'p1' }, { id: 'p2' }] }, { photos: [{ id: 'p3' }] }];
const mk = (over) => { const said = [], saved = []; const env = { G: draft(), PEND: new Map(), db: {}, cur: 1, dirty: false, get: async () => null, saveD: () => saved.push(1), J: () => ({ say: m => said.push(m) }), ...over }; return { env, said, saved }; };
(async () => {
  // A：照片庫打得開但是空的（被系統清掉）→ 清單整批刪掉
  { const { env, said, saved } = mk({}); const r = await build(env).run();
    console.log(`A 照片庫開得起來但空的：清單剩 ${r.G.length} 組；存檔 ${saved.length} 次；提示「${said[0]}」`); }
  // B：照片庫根本打不開（db 是 null）→ 不刪清單，但照片也一張都讀不到
  { const { env, said } = mk({ db: null }); const r = await build(env).run();
    console.log(`B 照片庫打不開（db=null）：清單剩 ${r.G.length} 組、照片 ${r.G.flatMap(q => q.photos).length} 個參照，沒有提示（said=${said.length}）→ 畫面會是「照片 0 張、清單還在」`); }
  // C：讀取時連線已斷（db.transaction 丟 InvalidStateError）→ checkDraft 直接丟例外，沒人接
  { const { env } = mk({ get: () => Promise.reject(Object.assign(Error('The database connection is closing.'), { name: 'InvalidStateError' })) });
    try { await build(env).run(); console.log('C 沒有丟例外'); } catch (e) { console.log(`C 讀取時連線斷了：checkDraft 丟出 ${e.name}，清單不動、也沒有任何提示`); } }
  // D：只有一張讀取失敗（例如暫時性錯誤）→ 那張被永久刪掉
  { const { env, said } = mk({ get: async (id) => id === 'p2' ? null : 'data:...' }); const r = await build(env).run();
    console.log(`D 只有 p2 讀不到：清單剩 ${JSON.stringify(r.G.map(q => q.photos.map(p => p.id)))}；提示「${said[0]}」`); }
})();

// 反重力重現腳本：只用假資料、假雲端，不連網路。執行：node 重現_手機傳送.js
// 不改 Claude 的程式，直接 require 附件的 手機傳送.js。
'use strict';
const path = require('path');
const makeSender = require(path.join(__dirname, '..', '附件', '手機傳送.js'));

// ---- 假的 Google 雲端硬碟 ----
function fakeDrive(opt = {}) {
  const files = [];               // {id,title,parentId,born,description,content}
  let tick = 0, seq = 0;
  const lag = opt.lag || 0;       // 搜尋索引延遲：新檔要過幾次呼叫才搜得到
  const delay = opt.delay || 0;   // 每次呼叫花的毫秒
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const call = async (tool, a) => {
    tick++; if (delay) await sleep(delay);
    if (tool === 'search_files') {
      const p = /parentId = '([^']+)'/.exec(a.query)[1];
      const t = /title = '((?:\\.|[^'\\])*)'/.exec(a.query)[1].replace(/\\(.)/g, '$1');
      return { files: files.filter(f => f.parentId === p && f.title === t && tick - f.born >= lag) };
    }
    if (tool === 'create_file') {
      if (opt.maxBytes && (a.base64Content || a.textContent || '').length > opt.maxBytes) throw Error('輸入超過上限');
      const f = { id: 'f' + (++seq), title: a.title, parentId: a.parentId, born: tick, content: a.textContent || a.base64Content };
      files.push(f);
      if (opt.loseReplyOnce && !opt._lost) { opt._lost = true; throw Error('網路斷了（其實雲端已收下）'); }
      return { id: f.id };
    }
    throw Error('unknown tool ' + tool);
  };
  // 模擬電腦：把 inbox 的批次檔搬到 done，description 寫收到的 id 陣列
  const pcMove = (descFn) => {
    for (const f of files) if (f.parentId === 'INBOX' && /^b-.*\.json$/.test(f.title)) {
      f.parentId = 'DONE';
      const items = JSON.parse(f.content).items;
      f.description = descFn ? descFn(items) : JSON.stringify(items.map(i => i.id));
    }
  };
  return { call, files, pcMove };
}
function memStore() { let v = null; return { load: () => (v ? JSON.parse(v) : null), save: x => { v = JSON.stringify(x); }, raw: () => v }; }
const rec = (id, kind = 'money') => ({ id, kind, date: '2027-01-01', text: '假資料' + id });
const site = (id, n) => ({ id, kind: 'site', date: '2027-01-01', text: '假工地', photos: Array.from({ length: n }, (_, i) => ({ id: id + 'p' + i })) });
const photo = (tag) => ({ type: 'image/jpeg', base64: Buffer.from('假照片' + tag).toString('base64') });
let fail = 0;
const show = (name, ok, detail) => { console.log((ok ? '［有漏洞］' : '［沒重現］') + name + '\n    ' + detail); if (!ok) fail++; };

(async () => {
  // 1. 照片庫讀不到（IDB 被清）時，工地紀錄照樣送出、照片變 0 張，而且手機端資料被刪掉
  {
    const d = fakeDrive(), s = memStore();
    const S = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    S.queue([site('s1', 3)]);
    const r = await S.sync(async () => []);          // IDB 已空：photos() 回傳空陣列
    const sent = JSON.parse(d.files.find(f => f.title.startsWith('b-')).content).items[0];
    const left = s.load()[0];
    show('1 照片讀不到照樣送出', r.sent === 1 && sent.photos.length === 0 && !left.items,
      `sync 回 sent=${r.sent}、why='${r.why}'；雲端收到的工地紀錄 photos=${JSON.stringify(sent.photos)}；手機批次 st=${left.st}、items=${left.items === undefined ? '已刪除' : '還在'}`);
  }
  // 2. 「傳到了」之後同一批紀錄再 queue 一次 → 又變新的一批
  {
    const d = fakeDrive(), s = memStore();
    const S = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    const RECS = [rec('a'), rec('b')];
    S.queue(RECS); await S.sync(); d.pcMove(); const r1 = await S.sync();
    RECS.push(rec('c'));                              // 再記一筆，呼叫端若把整個 RECS 丟進 queue
    const B = S.queue(RECS);
    await S.sync(); d.pcMove(); const r2 = await S.sync();
    const all = d.files.filter(f => f.title.startsWith('b-')).flatMap(f => JSON.parse(f.content).items.map(i => i.id));
    show('2 送到後再 queue 會重送', all.filter(x => x === 'a').length > 1,
      `第 1 次 got=${JSON.stringify(r1.got)}；第 2 批名稱=${B[0] && B[0].name}，內容 ids=${JSON.stringify(B[0] && B[0].ids)}；電腦總共收到 ${JSON.stringify(all)}`);
  }
  // 3. 雲端其實收下但回覆斷掉 + 搜尋索引延遲 → 重試時重複建檔
  {
    const d = fakeDrive({ lag: 5, loseReplyOnce: true }), s = memStore();
    const S = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    S.queue([rec('x')]);
    const r1 = await S.sync(); const r2 = await S.sync();
    const n = d.files.filter(f => f.title.startsWith('b-')).length;
    show('3 回覆斷掉後重試重複建檔', n > 1, `第 1 次 why='${r1.why}'；第 2 次 sent=${r2.sent}；雲端同名批次檔 ${n} 個`);
  }
  // 4. 第一批卡住（照片太大），後面所有批次都送不出去
  {
    const d = fakeDrive({ maxBytes: 50 }), s = memStore();
    const S = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    S.queue([site('big', 1)]); S.queue([rec('m1')]); S.queue([rec('m2')]);
    const big = { type: 'image/jpeg', base64: 'A'.repeat(100) };
    const rs = []; for (let i = 0; i < 3; i++) rs.push(await S.sync(async () => [big]));
    const waiting = s.load().map(b => b.st);
    show('4 一批卡住全部卡住', waiting.every(x => x === '等傳') && rs.every(r => r.sent === 0),
      `重試 3 次 sent=${rs.map(r => r.sent)}、why='${rs[2].why}'；三批狀態=${JSON.stringify(waiting)}（後兩批只是文字，也沒送）`);
  }
  // 5. 同一份儲存被兩個頁面同時 sync（busy 只在各自記憶體）→ 重複建檔
  {
    const d = fakeDrive({ delay: 20 }), s = memStore();
    const A = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    const B = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    A.queue([rec('y')]);
    await Promise.all([A.sync(), B.sync()]);
    const n = d.files.filter(f => f.title.startsWith('b-')).length;
    show('5 兩個頁面同時送重複建檔', n > 1, `雲端同名批次檔 ${n} 個`);
  }
  // 6. 送到一半失敗、重試時少一張照片 → 檔名錯位，電腦拿到錯的照片
  {
    const d = fakeDrive(), s = memStore();
    let first = true;
    const call = async (t, a) => { if (t === 'create_file' && a.title === 'w_2.jpg' && first) { first = false; throw Error('斷網'); } return d.call(t, a); };
    const S = makeSender({ call, inbox: 'INBOX', done: 'DONE', ...s });
    S.queue([site('w', 3)]);
    await S.sync(async () => [photo('甲'), photo('乙'), photo('丙')]);   // 甲傳了，乙失敗
    await S.sync(async () => [photo('乙'), photo('丙')]);                 // 重試時 甲 在 IDB 讀不到了
    const got = d.files.filter(f => /^w_/.test(f.title)).map(f => f.title + '=' + Buffer.from(f.content, 'base64').toString());
    const sent = JSON.parse(d.files.find(f => f.title.startsWith('b-')).content).items[0].photos.map(p => p.file);
    show('6 重試時照片錯位', !got.some(x => x.includes('乙')), `雲端照片=${JSON.stringify(got)}；紀錄指向=${JSON.stringify(sent)}（重試時 乙 排第 1，檔名 w_1 已存在就被跳過；乙 從沒上雲端，手機端 items 已刪）`);
  }
  // 7. 電腦寫的 description 不是陣列 → 永遠停在「放上雲端」，手機以為還沒到
  {
    const d = fakeDrive(), s = memStore();
    const S = makeSender({ call: d.call, inbox: 'INBOX', done: 'DONE', ...s });
    S.queue([rec('z')]); await S.sync(); d.pcMove(items => JSON.stringify({ ids: items.map(i => i.id) }));
    const r = await S.sync();
    show('7 回條格式不對永遠卡住', S.waiting() === 1 && r.got.length === 0 && r.why === '', `got=${JSON.stringify(r.got)}、why='${r.why}'、waiting=${S.waiting()}（沒有任何錯誤訊息）`);
  }
  console.log(fail ? `\n${fail} 項沒重現` : '\n全部重現');
})();

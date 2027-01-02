import fs from 'node:fs';import path from 'node:path';const J=process.env.JOB,t=fs.readFileSync('交代單.md','utf8'),R=s=>fs.writeFileSync('結果.md',s);
fs.appendFileSync(process.env.MB_COUNT,path.basename(J)+'\n');const z=m=>new Promise(r=>setTimeout(r,m));
if(t.includes('驗收第')){R(t.includes('驗收第 0101')||process.env.ALWAYS_BACK?'退回\n改這裡':'驗收通過');process.exit()}
if(t.includes('測卡住'))await z(1e6);if(t.includes('測額度')){console.error('quota exceeded');process.exit(1)}
if(t.includes('測大工程'))for(let i=0;i<12;i++){await z(250);fs.writeFileSync('進度'+i,'x')}
if(t.includes('測偷弄')){fs.unlinkSync('重要.txt');fs.writeFileSync('報價公版.xlsx','改壞');fs.writeFileSync('新畫面.html','新')}
if(t.includes('測正式'))fs.writeFileSync('賈維斯正式版.html','新')
if(t.includes('測慢'))await z(800);if(t.includes('測鑰匙'))R('env='+Object.keys(process.env).filter(k=>/KEY/.test(k)).length);else R('ok');

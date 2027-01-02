// 假的同意視窗：照「問答.txt」回答，內容另外抄一份給考題看
import fs from 'node:fs';import path from 'node:path';const d=path.dirname(process.argv[2]);fs.copyFileSync(process.argv[2],d+'/問過.txt');await new Promise(r=>setTimeout(r,60));const a=fs.existsSync(d+'/問答.txt')?fs.readFileSync(d+'/問答.txt','utf8').trim():'關掉';process.exit(a==='同意'?11:a==='不同意'?12:13);

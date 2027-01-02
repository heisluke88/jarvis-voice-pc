// 看門：信箱小程式一停就重開。整台電腦只留一支看門
import fs from 'node:fs';import path from 'node:path';import net from 'node:net';import {spawn} from 'node:child_process';import {fileURLToPath} from 'node:url';
const HERE=path.dirname(fileURLToPath(import.meta.url)),ROOT=path.resolve(process.argv[2]);
const name=process.platform==='win32'?'\\\\.\\pipe\\cy-bridge-watch':path.join(HERE,'.watch.sock');
const run=()=>{if(fs.existsSync(path.join(ROOT,'停.txt')))return setTimeout(run,5000);let done=false;const again=()=>{if(!done){done=true;setTimeout(run,3000)}};
  spawn(process.execPath,[path.join(HERE,'mailbox.mjs'),ROOT,HERE],{stdio:'ignore',windowsHide:true}).on('error',again).on('exit',again)};
net.createServer(c=>c.end()).on('error',()=>process.exit(0)).listen(name,run);

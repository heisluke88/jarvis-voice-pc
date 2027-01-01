const {chromium}=require('playwright');const fs=require('fs');(async()=>{const b=await chromium.launch();const p=await b.newPage();
for(const f of fs.readdirSync('w').filter(x=>x.endsWith('.wav'))){const r=await p.evaluate(async q=>{
 const u=Uint8Array.from(atob(q),c=>c.charCodeAt(0));const a=await new OfflineAudioContext(1,1,24000).decodeAudioData(u.buffer);
 const R=1.06*Math.pow(2,-65/1200),C=new OfflineAudioContext(2,Math.ceil((a.length/24000/R+.3)*48000),48000);
 const src=C.createBufferSource();src.buffer=a;src.playbackRate.value=1.06;src.detune.value=-65;
 const hp=C.createBiquadFilter(),pk=C.createBiquadFilter(),dl=C.createDelay(.1),dr=C.createDelay(.1),fl=C.createGain(),fr=C.createGain(),mg=C.createChannelMerger(2),wet=C.createGain(),cp=C.createDynamicsCompressor(),mk=C.createGain();
 hp.type='highpass';hp.frequency.value=165;hp.Q.value=.707;pk.type='peaking';pk.frequency.value=3100;pk.Q.value=1.2;pk.gain.value=4.5;dl.delayTime.value=.017;dr.delayTime.value=.029;fl.gain.value=fr.gain.value=.15;wet.gain.value=.22;
 cp.threshold.value=-16;cp.knee.value=12;cp.ratio.value=3.5;cp.attack.value=.003;cp.release.value=.15;mk.gain.value=1.15;
 src.connect(hp);hp.connect(pk);pk.connect(cp);pk.connect(dl);pk.connect(dr);dl.connect(fl);fl.connect(dl);dr.connect(fr);fr.connect(dr);dl.connect(mg,0,0);dr.connect(mg,0,1);mg.connect(wet);wet.connect(cp);cp.connect(mk);mk.connect(C.destination);src.start();
 const o=await C.startRendering(),L=o.getChannelData(0),D=o.getChannelData(1),z=new Int16Array(L.length*2);for(let i=0;i<L.length;i++){z[i*2]=Math.max(-1,Math.min(1,L[i]))*32767;z[i*2+1]=Math.max(-1,Math.min(1,D[i]))*32767}
 let s='';const y=new Uint8Array(z.buffer);for(let i=0;i<y.length;i+=32768)s+=String.fromCharCode.apply(null,y.subarray(i,i+32768));return btoa(s)},fs.readFileSync('w/'+f).toString('base64'));
 fs.writeFileSync('fx/'+f.replace('.wav','.pcm'),Buffer.from(r,'base64'))}await b.close()})()

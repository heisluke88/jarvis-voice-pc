/* 賈維斯 ↔ 阿奇 1.6 的接線。一行一個 JSON，沒有別的相依，瀏覽器和 Node 都能用。
   只管訊息怎麼收、怎麼送；麥克風、喇叭、畫面由用的人給。 */
class VoiceLink{
 /* o.write(一行字)；o.own(老闆整句話)→是不是賈維斯自己的功能；o.limit 每月上限；o.external()→賈維斯其他地方這個月花的；o.muted()→現在要不要安靜
    o.on：ready connected lost audio(b64,turn) stop(why) user(字,整句) bot(字) turnEnd() own(整句) ask({id,tool,reason}) action(j) usage(總額,這次) fallback(代碼,訊息) voice(j) dup(j) log(字) */
 constructor(o){Object.assign(this,{on:{},limit:39,external:()=>0,muted:()=>false,own:()=>false,context:''},o);this.seq=0;this.buf='';this.min=0;this.ready=this.conn=this.live=false;this.turn=false;this.turnAt=0;this.ask=null;this.mine=false;this.wait=[];this.m=null;this.fell=false;this.run=new Set()}
 ev(k,...a){const f=this.on[k];if(f)return f(...a)}
 send(type,x){this.write(JSON.stringify({v:1,type,seq:++this.seq,ts:Date.now()/1000,...x})+'\n')}
 feed(d){this.buf+=d;let i;while((i=this.buf.indexOf('\n'))>=0){const l=this.buf.slice(0,i).trim();this.buf=this.buf.slice(i+1);if(!l)continue;let j;try{j=JSON.parse(l)}catch(e){this.ev('log','看不懂的一行');continue}this.take(j)}}
 money(){this.send('sync_monthly_spend',{external_usd:this.external(),monthly_limit_usd:this.limit})}
 quiet(){const m=!!this.muted();if(this.ready&&m!==this.m){this.m=m;this.send('set_mute',{muted:m})}}
 wake(){this.live=true;this.fell=false;this.mine=false;if(this.ready)this.go()}
 go(){this.quiet();this.money();this.send('start_listening',{connect:true});for(const x of this.wait.splice(0))this.send('mic_audio',x);if(this.conn)this.ev('connected')}
 rest(){if(!this.live)return;this.live=false;this.wait=[];if(this.ready)this.send('stop_listening')}
 /* 麥克風原始聲音，不先消回音 */
 mic(b64,ts){if(!this.live)return;const x={pcm_b64:b64,sample_rate:16000,channels:1,ts};if(this.ready)this.send('mic_audio',x);else{this.wait.push(x);if(this.wait.length>200)this.wait.shift()}}
 /* 加完音效、真的播出去的聲音 */
 speaker(b64,ts,rate){if(this.live&&this.ready)this.send('speaker_audio',{pcm_b64:b64,sample_rate:rate||24000,channels:1,ts})}
 text(t){this.mine=false;this.drop=false;this.turn=true;this.turnAt=Date.now();this.send('send_text',{text:t})}
 hush(){this.send('shut_up')}
 /* 問句真的播完（靜音時是字顯示完）才叫這個，之後 30 秒內說「確認」才算 */
 asked(a){if(this.ask!==a||!a)return false;this.ask=null;this.send('prompt_playback_done',{approval_id:a.id});return true}
 end(){this.turn=false;this.mine=false;this.ev('turnEnd');const a=this.ask;if(a&&!a.said){a.said=true;this.ev('askSpoken',a)}}
 take(j){const t=j.type;
  switch(t){
  case'ready':this.ready=true;this.m=null;this.money();this.quiet();if(this.context)this.send('send_context',{context:this.context});this.ev('ready',j);if(this.live)this.go();return;
  case'connection_state':if(/^(?:connected|reconnected)$/.test(j.state)){this.conn=true;this.ev('connected',j)}else{this.turn=false;if(j.state==='disconnected')this.conn=false;this.ev('lost',j)}return;
  case'user_transcript':this.turn=true;this.turnAt=Date.now();
   /* 整句出來先比對：是賈維斯自己的功能，叫它閉嘴，由賈維斯做 */
   if(j.final&&!this.mine&&this.own(String(j.text||''))){this.mine=true;this.hush();this.ev('own',String(j.text))}
   this.ev('user',String(j.text||''),!!j.final);return;
  case'assistant_transcript':if(!j.final){this.turn=true;this.turnAt=Date.now()}if(!this.mine)this.ev('bot',String(j.text||''),!!j.final);return;
  case'audio_chunk':this.turn=true;this.turnAt=Date.now();if(+j.turn_id<this.min||this.drop||this.mine||this.muted())return;this.ev('audio',j.pcm_b64,+j.turn_id);return;
  /* 被打斷：舊的全部丟掉。它自己先聽出插話時，Google 還會把舊的那句送完，那些也不放 */
  case'interrupted':this.min=Math.max(this.min,+j.turn_id||0);this.drop=j.reason==='user_barge_in'&&this.turn;this.ev('stop',j.reason);if(j.reason==='server_interrupted')this.end();return;
  case'speech_ended':this.drop=false;this.end();return;
  case'thinking':if(j.active)this.turn=true,this.turnAt=Date.now();else{clearTimeout(this.tt);this.tt=setTimeout(()=>{if(this.turn&&Date.now()-this.turnAt>600){this.drop=false;this.end()}},700)}return;
  case'awaiting_confirmation':this.ask={id:j.approval_id,tool:j.tool,reason:j.reason,said:false};this.ev('ask',this.ask);return;
  case'action':{const k=j.task_id||j.tool;if(j.phase==='starting'){if(/^run_/.test(j.tool||''))this.run.add(k);if(this.mine&&j.tool!=='emergency_stop_all')this.ev('dup',j)}else if(j.phase!=='awaiting_confirmation'){this.run.delete(k);this.run.delete(j.tool)}this.ev('action',j);return}
  case'usage_report':this.ev('usage',Math.max(0,(+j.monthly_spent_usd||0)-this.external()),+j.turn_usd||0,j);return;
  case'fallback_required':this.conn=false;this.turn=false;if(this.fell)return;this.fell=true;this.ev('fallback',String(j.reason_code||''),String(j.message||''));return;
  case'voice_config_updated':this.ev('voice',j);return;
  case'error':this.ev('log','1.6 回報錯誤 '+String(j.message||'').slice(0,80));return}
  if(t==='pong'||t==='budget_warning')this.ev(t,j)}
}
if(typeof module!=='undefined'&&module.exports)module.exports={VoiceLink};

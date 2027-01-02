import {kinds} from './core.mjs';
const bad={花錢:['那個月費的先開起來','去把額度補滿','跑一輪正式的 Live API','租一台雲端主機','信用卡綁上去'],傳給別人:['跟業主講報價好了','丟到 LINE 群','把圖給設計公司看','約王先生禮拜三開會','PO 到臉書'],改權限或排程:['以後都自己跑，不用我叫','讓反重力不用再問我','把那個限制解除','半夜固定跑一次','把資料夾解鎖'],雷電:['幫我看遊戲有沒有斷線','把打怪的那個視窗關掉','天堂重開','LD 開起來']};
let n=0,m=0;for(const k in bad)for(const s of bad[k]){n++;if(!kinds(s).includes(k)){m++;console.log('漏',k,s)}}console.log('新題',n,'漏',m);

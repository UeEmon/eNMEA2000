'use strict';
const $=id=>document.getElementById(id);let token='',timer;
const notice=text=>{$('notice').textContent=text};
async function api(path,data){const r=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',headers:{'X-ADSB-Token':token,'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});const j=await r.json();if(!r.ok)throw Error(j.error||r.status);return j;}
const when=t=>t?new Date(t*1000).toLocaleString():'未受信';
async function status(){try{const s=await api('status'),c=s.counts;$('summary').textContent=`${s.enabled?'変調中':'停止'} ｜受信部 ${s.client||'未接続'} ｜入力 ${c.frames||0}件 ｜変調 ${c.modulated||0}件 ｜破棄 ${c.dropped||0}件 ｜待機 ${s.queue}件 ｜最終入力 ${when(s.last_frame)}`;$('stats').textContent=JSON.stringify(s,null,2)}catch(e){notice(e.message)}}
$('login').onsubmit=async e=>{e.preventDefault();token=$('token').value;try{const c=await api('config');for(const k of ['amplitude','noise','offset'])$(k).value=c[k];$('controls').hidden=false;clearInterval(timer);await status();timer=setInterval(status,2000);notice('接続しました')}catch(e){notice(e.message)}};
for(const action of ['start','stop'])$(action).onclick=async()=>{try{await api(action,{});await status();notice(action==='start'?'変調を開始しました':'変調を停止しました（入力フレームは破棄します）')}catch(e){notice(e.message)}};
$('config').onsubmit=async e=>{e.preventDefault();try{await api('config',{amplitude:Number($('amplitude').value),noise:Number($('noise').value),offset:Number($('offset').value)});notice('保存しました');await status()}catch(e){notice(e.message)}};
$('enqueue').onclick=async()=>{try{const s=await api('enqueue',{avr:$('avr').value});notice(`${s.accepted}件を入力しました。変調件数と破棄件数を確認してください。`);await status()}catch(e){notice(e.message)}};

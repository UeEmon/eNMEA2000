'use strict';
const $=id=>document.getElementById(id);
let token='',timer;
const notice=text=>{$('notice').textContent=text};
async function api(path,data){const r=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',headers:{'X-ADSB-Token':token,'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});const j=await r.json();if(!r.ok)throw Error(j.error||r.status);return j;}
function destination(d={enabled:true,protocol:'udp',host:'',port:10110}){
 const row=document.createElement('div');row.className='destination';
 for(const [key,label,type] of [['enabled','有効','checkbox'],['protocol','方式','select'],['host','宛先IP / ホスト','text'],['port','ポート','number']]){
  const l=document.createElement('label');l.textContent=label;const i=document.createElement(type==='select'?'select':'input');i.dataset.key=key;
  if(type==='select'){for(const v of ['tcp','udp'])i.add(new Option(v.toUpperCase(),v))}else i.type=type;
  if(type==='checkbox')i.checked=d[key];else i.value=d[key];if(key==='port'){i.min=1;i.max=65535}if(key!=='enabled')i.required=true;l.append(i);row.append(l);
 }
 const b=document.createElement('button');b.type='button';b.textContent='削除';b.onclick=()=>row.remove();row.append(b);$('destinations').append(row);
}
async function load(){const c=await api('config');$('fixed').replaceChildren(...c.fixed.map(f=>{const p=document.createElement('p');p.className='fixed';p.textContent=`固定 ${f.protocol.toUpperCase()} ${f.host}:${f.port}（本体）`;return p}));$('destinations').replaceChildren();c.outputs.forEach(destination)}
const when=t=>t?new Date(t*1000).toLocaleString():'未受信';
const cell=(v,num)=>{const td=document.createElement('td');td.textContent=v??'';if(num)td.className='num';return td};
async function status(){try{const s=await api('status'),st=s.stats;
 $('summary').textContent=`${s.enabled?'受信中':'停止'} ｜入力 ${s.input} ｜フレーム ${st.frames} ｜解読 ${st.decoded} ｜不正 ${st.errors} ｜航空機 ${s.aircraft.length}機 ｜最終受信 ${when(s.last_frame)}`;
 $('outputs').replaceChildren(...s.outputs.map(o=>{const d=document.createElement('div');d.className='output';d.textContent=`${o.fixed?'固定':'追加'} ${o.protocol.toUpperCase()} ${o.host}:${o.port} ｜${o.connected===null?'UDP':o.connected?'接続中':'未接続'} ｜送信 ${o.sent} ｜接続エラー ${o.failures} ${o.error}`;return d}));
 $('aircraft').replaceChildren(...s.aircraft.map(a=>{const tr=document.createElement('tr');tr.append(cell(a.icao),cell(a.callsign),cell(a.lat?.toFixed(4),1),cell(a.lon?.toFixed(4),1),cell(a.altitude_ft,1),cell(a.ground_speed_kt?.toFixed(0),1),cell(a.track_deg?.toFixed(0),1),cell(a.messages,1));return tr}));
 $('stats').textContent=JSON.stringify({stats:st,avr_outputs:s.avr_outputs},null,2);
 }catch(e){notice(e.message)}}
$('login').onsubmit=async e=>{e.preventDefault();token=$('token').value;try{await load();$('controls').hidden=false;notice('接続しました');clearInterval(timer);await status();timer=setInterval(status,2000)}catch(e){notice(e.message)}};
$('add').onclick=()=>{if($('destinations').children.length<16)destination();else notice('最大16件です')};
$('settings').onsubmit=async e=>{e.preventDefault();
 const outputs=[...$('destinations').children].map(row=>Object.fromEntries([...row.querySelectorAll('[data-key]')].map(i=>[i.dataset.key,i.type==='checkbox'?i.checked:i.type==='number'?Number(i.value):i.value])));
 try{await api('config',{outputs});notice('保存しました');await status()}catch(e){notice(e.message)}};
for(const action of ['start','stop'])$(action).onclick=async()=>{const b=$(action);b.disabled=true;try{await api(action,{});notice(action==='start'?'受信を開始しました':'受信を停止しました');await status()}catch(e){notice(e.message)}finally{b.disabled=false}};

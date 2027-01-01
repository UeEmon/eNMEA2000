'use strict';
/* System screen: architecture diagram with running / connection state, traffic and DB size, trends, failures. */
const $=id=>document.getElementById(id);
const SVG='http://www.w3.org/2000/svg';
const LABEL={ok:'✓ 稼働',warn:'! 注意',bad:'× 異常',off:'– 未接続'};
let latest=null, hist=null, hours=72, selected='app', timer=null;

function el(tag,attrs={},text){const e=document.createElementNS(SVG,tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v);if(text!=null)e.textContent=text;return e}
function cell(tr,text,cls){const td=document.createElement('td');td.textContent=text;if(cls)td.className=cls;tr.append(td);return td}
function pill(td,state,text){td.textContent='';const s=document.createElement('span');s.className='pill '+state;s.textContent=text;td.append(s)}
function toast(s){$('toast').textContent=s;$('toast').style.display='block';setTimeout(()=>$('toast').style.display='none',6500)}
function bytes(n){if(n==null)return '—';const u=['B','KB','MB','GB','TB'];let i=0;while(n>=1024&&i<u.length-1){n/=1024;i++}return (i?n.toFixed(n<10?2:1):n)+' '+u[i]}
function num(n,d=0){return n==null?'—':Number(n).toLocaleString(undefined,{maximumFractionDigits:d})}
function time(s){return s?new Date(s).toLocaleString():'—'}
function ago(s){if(!s)return '受信なし';const sec=Math.max(0,(Date.now()-new Date(s))/1000);return sec<90?Math.round(sec)+'秒前':sec<5400?Math.round(sec/60)+'分前':Math.round(sec/3600)+'時間前'}
async function api(url,options={}){const r=await fetch(url,options);if(r.status===401){location.href='/';throw Error('ログインが必要です')}
  if(r.status===403&&!options.method){denied();throw Error('管理者のみの画面です')}
  if(!r.ok){const body=await r.json().catch(()=>({}));const d=body.detail;throw Error(typeof d==='string'?d:Array.isArray(d)?d.map(x=>x.msg).join('、'):'HTTP '+r.status)}return r.json()}
function send(url,method,body){return api(url,{method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)})}
function denied(){clearInterval(timer);const main=document.querySelector('main');main.replaceChildren();const p=document.createElement('p');p.className='denied';
  p.textContent='システム管理画面は管理者だけが使えます。';const a=document.createElement('a');a.href='/';a.className='button';a.textContent='受信画面へ';main.append(p,a)}

/* ---- state of each part ---- */
function container(name){return (latest.watchdog.containers||[]).find(c=>c.name===name)}
function containerState(c){if(!c)return null;if(c.given_up)return 'bad';if(c.state!=='running')return 'bad';
  return c.health==='unhealthy'?'bad':c.health==='starting'?'warn':'ok'}
function groupState(prefix){const cs=(latest.watchdog.containers||[]).filter(c=>c.name.startsWith(prefix+'/'));
  if(!cs.length)return null;const states=cs.map(containerState);return states.includes('bad')?'bad':states.includes('warn')?'warn':'ok'}
function worst(...states){for(const s of ['bad','warn','ok','off'])if(states.includes(s))return s;return 'off'}
function receiverState(r){if(!r.connected)return 'bad';const fresh=r.last_received&&Date.now()-new Date(r.last_received)<60000;return fresh?'ok':'warn'}
function rate(key){return latest.rates?latest.rates[key]:null}
function receiverRate(id){return latest.rates?.receivers?.[id]}

function parts(){
  const d=latest, wd=d.watchdog, real=d.receivers.filter(r=>r.kind!=='simulated'), sim=d.receivers.filter(r=>r.kind==='simulated');
  const appC=containerState(container('nmea-observatory/app')), dbC=containerState(container('nmea-observatory/db'));
  const problems=(rate('queue_dropped')||0)+(rate('db_errors')||0);
  const app=worst(appC||'ok',problems?'warn':'ok',d.maintenance?'warn':'ok');
  const db=worst(dbC||'ok',(rate('db_errors')||0)?'bad':'ok');
  const adsb=groupState('enmea-adsb');
  const simState=sim.length?worst(adsb||'ok',...sim.map(receiverState)):(adsb||'off');
  const watchdog=!wd.configured?'off':wd.error||wd.docker_error?'bad':'ok';
  // The ADS-B simulated path is drawn as its own chain only when it runs beside the main app (the watchdog sees its
  // containers: deploy/production.sh). Elsewhere, e.g. a cloud main app fed by receivers at another site, every
  // registered receiver, simulated or not, is drawn as a receiver of its own.
  const localSim=adsb!=null, rx=localSim?real:d.receivers;
  const list=[];
  rx.forEach((r,i)=>list.push({id:'rx:'+r.id,col:0,row:i,title:r.name||r.id,sub:`${r.id}${r.kind==='simulated'?'（模擬）':''} · ${r.address||'未接続'}`,state:receiverState(r),
    detail:[['受信部ID',r.id],['名前',r.name],['種別',r.kind==='simulated'?'模擬（送信模擬部の電波を受信）':'実受信部'],['接続',r.connected?Object.entries(r.connections).filter(([,n])=>n).map(([k,n])=>`${k.toUpperCase()} ${n}`).join('・'):'未接続'],
      ['接続元',r.address||'—'],['最終受信',time(r.last_received)+'（'+ago(r.last_received)+'）'],['受信（/分）',num(receiverRate(r.id),1)],['現地の受信時刻との差',r.delay_s==null?'—（時刻なし）':num(r.delay_s,1)+' 秒'+(r.delay_s>30?'（溜めていた分を送信中）':'')],['時刻のずれで不採用',num(r.site_time_rejected)],['受信（起動後の累計）',num(r.sentences)],['登録日時',time(r.created_at)]],
    edge:{to:'app',state:receiverState(r),label:r.connected?num(receiverRate(r.id))+' /分':'未接続'}}));
  if(!rx.length)list.push({id:'rx:none',col:0,row:0,title:'受信部（未登録）',sub:'python -m app.receivers で登録',state:'off',
    detail:[['状態','登録された実受信部はありません'],['登録','docker compose -p nmea-observatory exec app python -m app.receivers set <ID>']],
    edge:{to:'app',state:'off',label:''}});
  const simRow=Math.max(rx.length,1);
  if(localSim){
  list.push({id:'sinorcas-in',col:0,row:simRow,title:'SIN-ORCAS',sub:'A/C（$PADSB）→ TCP 30010',state:simState==='ok'?'ok':simState==='off'?'off':'warn',
    detail:[['役割','SIN-ORCASが模擬のA/Cを送る口'],['宛先','ADS-B模擬経路のTCP 30010'],['状態の見方','ADS-B模擬経路から本体へ届く量で判断します（模擬経路自身の試験機は0機）']],
    edge:{to:'adsb',state:simState,label:''}});
  list.push({id:'adsb',col:1,row:simRow,title:'ADS-B模擬経路',sub:sim.map(r=>r.id).join('・')||'受信部の登録なし',state:simState,
    detail:[['構成','シミュレータ → 送信模擬部 → 受信部 → 受信部ルータ'],...(wd.containers||[]).filter(c=>c.name.startsWith('enmea-adsb/')).map(c=>[c.name.split('/')[1],LABEL[containerState(c)]+'（'+c.status+'）']),
      ...sim.map(r=>['受信部 '+r.id,(r.connected?'接続':'未接続')+' · '+num(receiverRate(r.id),1)+' /分 · 最終受信 '+ago(r.last_received)])],
    edge:{to:'app',state:sim.length?worst(...sim.map(receiverState)):'off',label:sim.length?num(sim.reduce((a,r)=>a+(receiverRate(r.id)||0),0))+' /分（模擬）':'未接続'}});
  }
  const rows=Math.max(simRow+(localSim?1:0),5);
  list.push({id:'app',col:2,row:0.5,title:'本体',sub:`受信 ${num(inRate())} /分 · 保存 ${num(rate('stored'))} /分`,state:app,
    detail:[['起動',time(d.started_at)],['コンテナ',container('nmea-observatory/app')?.status||'（監視役なし）'],['受信部の認証',d.receiver_auth==='required'?'登録した受信部のみ':'なし（誰でも受け付け）'],
      ['TCP入力 / AVR入力',`${d.inputs.tcp_port} / ${d.inputs.avr_port}`+(d.inputs.udp_enabled?` · UDP ${d.inputs.udp_port}`:' · UDPは受け付けない')],
      ['TCP接続数',num(d.gauges.tcp_connections)],['受信待ち',num(d.gauges.queue)],['最終受信',time(d.last_received)],
      ['受信待ちあふれ（累計）',num(d.counters.queue_dropped)],['名乗りの拒否（累計）',num(d.counters.receiver_rejected)],['許可外の接続元（累計）',num(d.counters.rejected_sources)]]});
  list.push({id:'db',col:2,row:2.1,title:'DB（PostgreSQL）',sub:`${bytes(d.db.bytes)} · ${num(d.db.rows)}件`,state:db,
    detail:[['容量',bytes(d.db.bytes)],['受信履歴',num(d.db.rows)+'件'+(d.db.rows_estimated?'（概数）':'')],['保存期間',num(d.db.retention_hours,1)+'時間'+(d.db.auto_delete?'（自動削除）':'（自動削除しない）')],
      ['最後の自動削除',time(d.db.last_purge?.run_at)+'（'+num(d.db.last_purge?.events_deleted)+'件）'],['書き込み失敗（累計）',num(d.db.errors)],['コンテナ',container('nmea-observatory/db')?.status||'（監視役なし）']],
    edge:{from:'app',to:'db',state:db,label:num(rate('stored'))+' /分'}});
  const raw=d.outputs.raw, avr=d.outputs.avr;
  list.push({id:'out-raw',col:3,row:0,title:'SIN-ORCAS（受信原文）',sub:`TCP ${raw.port} · 接続 ${raw.clients.length}`,state:raw.clients.length?'ok':'off',
    detail:[['役割','受信した文を原文のまま出力（SIN-ORCASは !AIVDM を使用）'],['ポート','TCP '+raw.port],['接続中',raw.clients.join('、')||'なし'],['出力（/分）',num(rate('raw_out'))],['出力の破棄（累計）',num(d.counters.raw_out_dropped)]],
    edge:{from:'app',to:'out-raw',state:raw.clients.length?'ok':'off',label:raw.clients.length?num(rate('raw_out'))+' /分':'接続なし'}});
  const dds=d.outputs.dds||{}, ddsState=!dds.domain&&dds.domain!==0?'off':!dds.running?'bad':dds.subscribers?'ok':'warn';
  list.push({id:'out-dds',col:3,row:1,title:'SIN-ORCAS（DDS）',sub:dds.domain==null?'使っていない（DDS_DOMAIN）':`ドメイン ${dds.domain} · 受け手 ${num(dds.subscribers)}`,state:ddsState,
    detail:[['役割','船（AisVessel）と航空機（AircraftState）の最新をDDSで配信'],['ドメイン',dds.domain==null?'未設定（DDS_DOMAIN を設定すると配信します）':String(dds.domain)],
      ['状態',dds.domain==null?'停止':dds.running?'配信中':'DDSを開けません: '+(dds.error||'')],['受け手（読み手）',num(dds.subscribers)],
      ['配信中の船 / 航空機',num(dds.vessels)+' / '+num(dds.aircraft)],['配信（/分）',num(rate('dds_out'))],['破棄した船・航空機（累計）',num(dds.dds_disposed)],['書き込み失敗（累計）',num(dds.dds_errors)]],
    edge:{from:'app',to:'out-dds',state:ddsState,label:dds.running?num(rate('dds_out'))+' /分':''}});
  list.push({id:'out-avr',col:3,row:2,title:'ADS-B AVR出力',sub:`TCP ${avr.port} · 接続 ${avr.clients.length}`,state:avr.clients.length?'ok':'off',
    detail:[['ポート','TCP '+avr.port],['接続中',avr.clients.join('、')||'なし'],['出力（/分）',num(rate('avr_out'))]],
    edge:{from:'app',to:'out-avr',state:avr.clients.length?'ok':'off',label:avr.clients.length?num(rate('avr_out'))+' /分':'接続なし'}});
  list.push({id:'out-web',col:3,row:3,title:'画面（ブラウザ）',sub:`表示中 ${d.gauges.browsers}`,state:d.gauges.browsers?'ok':'off',
    detail:[['表示中の画面',num(d.gauges.browsers)]],edge:{from:'app',to:'out-web',state:d.gauges.browsers?'ok':'off',label:''}});
  const n=(wd.containers||[]).length, bad=(wd.containers||[]).filter(c=>containerState(c)==='bad').length;
  list.push({id:'watchdog',col:3,row:rows-1,title:'監視役',sub:!wd.configured?'この構成では動いていません':wd.error?'接続できません':`コンテナ ${n} · 異常 ${bad}`,state:watchdog==='ok'&&bad?'warn':watchdog,
    detail:[['役割','応答しないコンテナを自動で再起動し、記録します'],['状態',!wd.configured?'未設定（deploy/production.sh で起動すると動きます）':wd.error?'接続できません: '+wd.error:wd.docker_error?'Dockerに接続できません: '+wd.docker_error:'稼働'],
      ['最終確認',time(wd.last_check)],['ディスク空き',wd.disk?bytes(wd.disk.free_bytes)+' / '+bytes(wd.disk.total_bytes):'—']]});
  return {list,rows};
}
function inRate(){if(!latest.rates)return null;return (rate('tcp_sentences')||0)+(rate('udp_datagrams')||0)}

/* ---- diagram ---- */
const COLX=[30,330,600,900], W=250, H=64, ROWH=96, TOP=40;
function drawDiagram(){
  const {list,rows}=parts(), svg=$('diagram');
  const height=TOP+rows*ROWH;svg.setAttribute('viewBox',`0 0 1180 ${height}`);
  [...svg.querySelectorAll(':scope > :not(title)')].forEach(n=>n.remove());
  const pos=Object.fromEntries(list.map(p=>[p.id,{x:COLX[p.col],y:TOP+p.row*ROWH}]));
  const labels=[['受信部（各設置場所）',0],['模擬経路',1],['eNMEA2000 本体',2],['出力・監視',3]];
  for(const[t,c]of labels)svg.append(el('text',{class:'group-label',x:COLX[c],y:22},t));
  svg.append(el('rect',{class:'group',x:COLX[2]-14,y:TOP-14,width:W+28,height:2.1*ROWH+H+28,rx:12}));
  const edges=el('g'),texts=el('g');svg.append(edges);
  for(const p of list){if(!p.edge)continue;const from=pos[p.edge.from||p.id],to=pos[p.edge.to];if(!from||!to)continue;
    let x1,y1,x2,y2,d;
    if(from.x===to.x){x1=from.x+W/2;y1=from.y+H;x2=to.x+W/2;y2=to.y;d=`M${x1},${y1} L${x2},${y2}`}
    else{x1=from.x+W;y1=from.y+H/2;x2=to.x;y2=to.y+H/2;const mx=(x1+x2)/2;d=`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`}
    edges.append(el('path',{class:'edge '+p.edge.state,d}));
    if(p.edge.label){let a;   // vertical: beside the line; into the main app: at its source; out of it: at its target
      if(from.x===to.x)a={x:x1+8,y:(y1+y2)/2+4,'text-anchor':'start'};
      else if(p.edge.from)a={x:x2-8,y:y2-8,'text-anchor':'end'};
      else a={x:x1+8,y:y1-8,'text-anchor':'start'};
      texts.append(el('text',{class:'edge-label',...a},p.edge.label))}}
  for(const p of list){const {x,y}=pos[p.id];
    const g=el('g',{class:'node'+(p.id===selected?' selected':''),tabindex:0,role:'button','aria-label':`${p.title} ${LABEL[p.state]} ${p.sub}`,transform:`translate(${x},${y})`});
    g.append(el('rect',{class:'box',width:W,height:H,rx:8}),el('rect',{class:'bar '+p.state,width:5,height:H-16,x:6,y:8,rx:2}),
      el('text',{class:'title',x:20,y:25},p.title),el('text',{class:'badge '+p.state,x:W-12,y:25,'text-anchor':'end'},LABEL[p.state]),
      el('text',{class:'sub',x:20,y:47},p.sub.length>34?p.sub.slice(0,33)+'…':p.sub));
    const choose=()=>{selected=p.id;drawDiagram()};
    g.addEventListener('click',choose);g.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();choose()}});
    svg.append(g)}
  svg.append(texts);
  const chosen=list.find(p=>p.id===selected)||list.find(p=>p.id==='app');showDetail(chosen);
  return list;
}
function showDetail(p){const box=$('nodeDetail');box.replaceChildren();if(!p)return;
  const h=document.createElement('h3');h.textContent=`${p.title}　`;const s=document.createElement('span');s.className='st '+p.state;s.textContent=LABEL[p.state];h.append(s);
  const dl=document.createElement('dl');for(const[k,v]of p.detail||[]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=k;dd.textContent=v??'—';dl.append(dt,dd)}
  box.append(h,dl)}

/* ---- tiles, containers, events ---- */
function drawTiles(list){
  const states=list.map(p=>p.state), overall=states.includes('bad')?'bad':states.includes('warn')?'warn':'ok';
  const o=$('overall');o.className='state '+overall;o.textContent={ok:'✓ 正常',warn:'! 注意',bad:'× 異常'}[overall];
  const bad=list.filter(p=>p.state==='bad'||p.state==='warn').map(p=>p.title);$('overallNote').textContent=bad.length?bad.join('・'):'すべて稼働';
  $('inRate').textContent=num(inRate());$('inNote').textContent=`保存 ${num(rate('stored'))} /分（重複を除く）· AVR ${num(rate('avr_frames'))} /分`;
  $('outRate').textContent=num(latest.rates?(rate('raw_out')||0)+(rate('avr_out')||0):null);
  $('outNote').textContent=`10120 ${num(rate('raw_out'))} · 10121 ${num(rate('avr_out'))}`;
  $('dbSize').textContent=bytes(latest.db.bytes);$('dbNote').textContent=`${num(latest.db.rows)}件 · 保存期間 ${num(latest.db.retention_hours,1)}時間`;
  const disk=latest.watchdog.disk;$('diskFree').textContent=disk?bytes(disk.free_bytes):'—';
  $('diskNote').textContent=disk?`空き ${Math.round(disk.free_bytes/disk.total_bytes*100)}%（全体 ${bytes(disk.total_bytes)}）`:'監視役が動いていません';
  $('updated').textContent='更新 '+new Date(latest.now).toLocaleTimeString();$('light').className='live';
}
function drawContainers(){const body=$('containerRows');body.replaceChildren();const wd=latest.watchdog;
  $('watchdogNote').textContent=!wd.configured?'監視役なし':wd.error?'監視役に接続できません':'最終確認 '+time(wd.last_check);
  for(const c of wd.containers||[]){const tr=document.createElement('tr'),st=containerState(c),u=c.usage;cell(tr,c.name);
    pill(cell(tr,''),st,c.given_up?'× 自動再起動停止中':c.state!=='running'?'× '+c.state:c.health==='healthy'?'✓ healthy':c.health==='none'?'✓ 稼働':(st==='bad'?'× ':'! ')+c.health);
    cell(tr,u?u.cpu_percent.toFixed(1)+'%':'—');cell(tr,u?bytes(u.memory_bytes):'—');cell(tr,u?`↓${bytes(u.net_rx_bytes)} ↑${bytes(u.net_tx_bytes)}`:'—');
    cell(tr,c.restarts_in_window?c.restarts_in_window+'回（1時間）':'—');cell(tr,c.status||'');body.append(tr)}
  if(!(wd.containers||[]).length){const tr=document.createElement('tr');const td=cell(tr,wd.configured?'監視役から一覧を受け取れません。':'監視役が動いていないため、コンテナの一覧はありません（deploy/production.sh で起動すると表示します）。');td.colSpan=7;body.append(tr)}}
const KIND={late_not_relayed:'warn',site_time_rejected:'warn',watchdog_reachable:'ok',restarted:'bad',gave_up:'bad',restart_failed:'bad',recovered:'ok',started:'off',receiver_connected:'ok',receiver_disconnected:'warn',
  db_errors:'bad',queue_dropped:'warn',raw_out_dropped:'warn',receiver_rejected:'warn',watchdog_unreachable:'bad'};
function drawEvents(){const body=$('eventRows');body.replaceChildren();const events=hist?.events||[];$('eventCount').textContent=events.length+'件';
  for(const e of events){const tr=document.createElement('tr');cell(tr,time(e.at));cell(tr,e.by);cell(tr,e.subject);
    const td=cell(tr,'');const s=document.createElement('span');s.className='pill '+(KIND[e.kind]||'off');s.textContent=e.kind;td.append(s,' ',e.message);body.append(tr)}
  if(!events.length){const tr=document.createElement('tr');cell(tr,'この期間の記録はありません。').colSpan=4;body.append(tr)}}

/* ---- trend charts: one axis each, thin lines, crosshair tooltip ---- */
function nice(max){if(!(max>0))return 1;const p=10**Math.floor(Math.log10(max)),f=max/p;return (f<=1?1:f<=2?2:f<=5?5:10)*p}
function chart(box,samples,series,format){
  box.replaceChildren();const w=box.clientWidth||600,h=box.clientHeight||220,m={l:58,r:14,t:10,b:26};
  const svg=el('svg',{viewBox:`0 0 ${w} ${h}`,role:'img','aria-label':series.map(s=>s.name).join('・')+'の推移'});box.append(svg);
  const end=Date.now(),start=end-hours*3600e3,x=t=>m.l+(t-start)/(end-start)*(w-m.l-m.r);
  const pts=samples.map(s=>({t:new Date(s.at).getTime(),s})).filter(p=>p.t>=start);
  const max=nice(Math.max(0,...pts.flatMap(p=>series.map(se=>se.value(p.s)??0)))),y=v=>h-m.b-(v/max)*(h-m.t-m.b);
  for(let i=0;i<=4;i++){const v=max*i/4;svg.append(el('line',{class:'grid',x1:m.l,x2:w-m.r,y1:y(v),y2:y(v)}),el('text',{class:'axis',x:m.l-6,y:y(v)+3,'text-anchor':'end'},format(v)))}
  const ticks=hours<=3?6:hours<=24?6:6;for(let i=0;i<=ticks;i++){const t=start+(end-start)*i/ticks,d=new Date(t);
    svg.append(el('text',{class:'axis',x:x(t),y:h-8,'text-anchor':i===0?'start':i===ticks?'end':'middle'},hours>24?`${d.getMonth()+1}/${d.getDate()} ${String(d.getHours()).padStart(2,'0')}時`:d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})))}
  for(const p of pts)if(p.s.restart)svg.append(el('line',{class:'restart',x1:x(p.t),x2:x(p.t),y1:m.t,y2:h-m.b}));
  if(!pts.length){svg.append(el('text',{class:'empty',x:w/2,y:h/2,'text-anchor':'middle'},'まだ記録がありません（1分ごとに記録します）'));return}
  for(const se of series){let d='',pen=false;for(const p of pts){const v=se.value(p.s);if(v==null||p.s.restart){pen=false;continue}d+=(pen?'L':'M')+x(p.t).toFixed(1)+','+y(v).toFixed(1);pen=true}
    svg.append(el('path',{class:'line',d,stroke:se.color}))}
  const cross=el('line',{class:'cross',y1:m.t,y2:h-m.b,visibility:'hidden'}),dots=series.map(se=>el('circle',{class:'dot',r:4,fill:se.color,visibility:'hidden'}));
  svg.append(cross,...dots);const hit=el('rect',{x:m.l,y:m.t,width:w-m.l-m.r,height:h-m.t-m.b,fill:'transparent'});svg.append(hit);
  const tip=$('tooltip');
  hit.addEventListener('pointermove',e=>{const r=svg.getBoundingClientRect(),px=(e.clientX-r.left)*w/r.width;
    let best=pts[0];for(const p of pts)if(Math.abs(x(p.t)-px)<Math.abs(x(best.t)-px))best=p;
    cross.setAttribute('x1',x(best.t));cross.setAttribute('x2',x(best.t));cross.setAttribute('visibility','visible');
    tip.replaceChildren();const b=document.createElement('b');b.textContent=new Date(best.t).toLocaleString()+(best.s.restart?'（本体の再起動を含む）':'');tip.append(b);
    series.forEach((se,i)=>{const v=se.value(best.s);dots[i].setAttribute('cx',x(best.t));dots[i].setAttribute('cy',y(v??0));dots[i].setAttribute('visibility',v==null?'hidden':'visible');
      const row=document.createElement('span'),k=document.createElement('i');k.style.setProperty('--c',se.color);row.append(k,`${se.name} ${v==null?'—':format(v)}`);tip.append(row)});
    tip.hidden=false;tip.style.left=Math.min(e.clientX+14,innerWidth-290)+'px';tip.style.top=(e.clientY+14)+'px'});
  hit.addEventListener('pointerleave',()=>{tip.hidden=true;cross.setAttribute('visibility','hidden');dots.forEach(d=>d.setAttribute('visibility','hidden'))});
}
function inOf(s){const r=s.rates;return r.tcp_sentences==null?null:(r.tcp_sentences||0)+(r.udp_datagrams||0)}
function outOf(s){const r=s.rates;return r.raw_out==null?null:(r.raw_out||0)+(r.avr_out||0)}
function drawCharts(){if(!hist)return;const css=getComputedStyle(document.body);
  chart($('trafficChart'),hist.samples,[{name:'受信',color:css.getPropertyValue('--series-1').trim(),value:inOf},{name:'出力',color:css.getPropertyValue('--series-2').trim(),value:outOf}],v=>num(v));
  chart($('dbChart'),hist.samples,[{name:'DB量',color:css.getPropertyValue('--series-1').trim(),value:s=>s.db_bytes}],bytes);
  const body=$('historyRows');body.replaceChildren();
  for(const s of [...hist.samples].reverse().slice(0,500)){const tr=document.createElement('tr');cell(tr,time(s.at)+(s.restart?'（再起動）':''));
    cell(tr,num(inOf(s),1));cell(tr,num(s.rates.stored,1));cell(tr,num(outOf(s),1));cell(tr,bytes(s.db_bytes));body.append(tr)}}

/* ---- receivers and accounts (administrators) ---- */
let me=null;
function button(text,onclick,cls){const b=document.createElement('button');b.type='button';b.textContent=text;if(cls)b.className=cls;b.addEventListener('click',onclick);return b}
function showIssued(title,value){$('issuedTitle').textContent=title;$('issuedValue').textContent=value;$('issued').hidden=false}
async function loadReceivers(){const body=$('receiverRows');body.replaceChildren();
  for(const r of latest?.receivers||[]){const tr=document.createElement('tr');cell(tr,r.id);cell(tr,r.name);cell(tr,r.kind==='simulated'?'模擬':'実受信部');
    pill(cell(tr,''),receiverState(r),r.connected?(receiverState(r)==='ok'?'✓ 受信中':'! 接続・無信号'):'× 未接続');cell(tr,time(r.created_at));
    const td=cell(tr,''),box=document.createElement('div');box.className='row-actions';
    box.append(button('トークン再発行',async()=>{if(!confirm(`${r.id} のトークンを発行し直しますか？今のトークンは使えなくなります。`))return;
      try{const out=await send('/api/receivers','POST',{id:r.id,name:r.name,kind:r.kind});showIssued(`${r.id} の新しいトークン`,out.token)}catch(e){toast(e.message)}}),
      button('削除',async()=>{if(!confirm(`${r.id} の登録を削除しますか？この受信部からの受信は受け付けなくなります。`))return;try{await send('/api/receivers/'+encodeURIComponent(r.id),'DELETE');await refresh()}catch(e){toast(e.message)}}));
    td.append(box);body.append(tr)}
  if(!(latest?.receivers||[]).length){const tr=document.createElement('tr');cell(tr,'登録された受信部はありません。').colSpan=6;body.append(tr)}}
async function loadAccounts(){const data=await api('/api/accounts'),body=$('accountRows');body.replaceChildren();
  $('tokenLogin').textContent=data.token_login?'アクセストークンでのログイン: 有効（アカウントを作ったら TOKEN_LOGIN=off に）':'アクセストークンでのログイン: 停止';
  for(const a of data.accounts){const tr=document.createElement('tr'),self=me&&a.name===me.name;cell(tr,a.name+(self?'（自分）':''));cell(tr,a.role==='admin'?'管理者':'利用者');
    pill(cell(tr,''),a.disabled?'off':'ok',a.disabled?'– 停止中':'✓ 有効');cell(tr,time(a.created_at));
    const td=cell(tr,''),box=document.createElement('div');box.className='row-actions';
    const act=async(fn)=>{try{await fn();await loadAccounts()}catch(e){toast(e.message)}};
    if(!self)box.append(button(a.role==='admin'?'利用者にする':'管理者にする',()=>act(()=>send('/api/accounts/'+encodeURIComponent(a.name),'PUT',{role:a.role==='admin'?'user':'admin'}))),
      button(a.disabled?'再開':'停止',()=>act(()=>send('/api/accounts/'+encodeURIComponent(a.name),'PUT',{disabled:!a.disabled}))));
    box.append(button('パスワード再設定',()=>{const pw=prompt(`${a.name} の新しいパスワード（10文字以上）`);if(pw)act(()=>send('/api/accounts/'+encodeURIComponent(a.name),'PUT',{password:pw}))}));
    if(!self)box.append(button('削除',()=>{if(confirm(`${a.name} を削除しますか？`))act(()=>send('/api/accounts/'+encodeURIComponent(a.name),'DELETE'))}));
    td.append(box);body.append(tr)}}
$('receiverForm').addEventListener('submit',async e=>{e.preventDefault();try{const out=await send('/api/receivers','POST',{id:$('receiverId').value.trim(),name:$('receiverName').value.trim(),kind:$('receiverKind').value});
  showIssued(`${out.id} のトークン`,out.token);$('receiverForm').reset();await refresh()}catch(err){toast(err.message)}});
$('issuedClose').addEventListener('click',()=>{$('issued').hidden=true;$('issuedValue').textContent=''});
$('accountForm').addEventListener('submit',async e=>{e.preventDefault();$('accountError').textContent='';
  try{await send('/api/accounts','POST',{name:$('accountName').value.trim(),role:$('accountRole').value,password:$('accountPassword').value});$('accountForm').reset();await loadAccounts()}
  catch(err){$('accountError').textContent=err.message}});

async function refresh(){try{latest=await api('/api/system');const list=drawDiagram();drawTiles(list);drawContainers();loadReceivers()}
  catch(err){$('light').className='';$('updated').textContent='更新できません: '+err.message}}
async function refreshHistory(){try{hist=await api('/api/system/history?hours='+hours);drawCharts();drawEvents()}catch(err){toast(err.message)}}
document.querySelectorAll('.ranges button').forEach(b=>b.addEventListener('click',()=>{hours=Number(b.dataset.hours);
  document.querySelectorAll('.ranges button').forEach(o=>o.setAttribute('aria-pressed',String(o===b)));refreshHistory()}));
let resize=null;addEventListener('resize',()=>{clearTimeout(resize);resize=setTimeout(drawCharts,150)});
(async()=>{try{me=await api('/api/me')}catch{return}if(me.role!=='admin'){denied();return}
  $('who').textContent=me.setup_token?'アクセストークン（管理者）':`${me.name}（管理者）`;
  refresh();refreshHistory();loadAccounts().catch(e=>toast(e.message));timer=setInterval(refresh,5000);setInterval(refreshHistory,60000)})();

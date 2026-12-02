/* BTC // KXBTC15M dashboard — vanilla JS + canvas, no dependencies, works offline on a LAN. PAPER TRADING ONLY. */
'use strict';
const $ = (id) => document.getElementById(id);
const C = {teal:'#3ee6c9', green:'#37d98c', red:'#ff4d5e', amber:'#ffb224', text:'#e9eef3', muted:'#7b8794', dim:'#56606b', line:'#242b33', blue:'#6aa8ff'};
const FONT = getComputedStyle(document.documentElement).getPropertyValue('--mono') || 'monospace';
const S = {state:null, chart:null, sb:null, res:null, pat:null, bt:null, off:0, tzoff:0, range:90, lastFetch:0};

const money = (n, d=2) => (n==null||isNaN(n)) ? '—' : (n<0?'-':'')+'$'+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const smoney = (n, d=2) => (n==null||isNaN(n)) ? '—' : (n>=0?'+':'-')+'$'+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const cts = (n, d=1) => (n==null||isNaN(n)) ? '—' : (n>=0?'+':'-')+Math.abs(n).toFixed(d)+'¢';
const pct = (x, d=1) => x==null ? '—' : (x*100).toFixed(d)+'%';
const cents = (x) => x==null ? '—' : (x*100).toFixed(x*100%1===0?0:1)+'¢';
const nf = (n) => n==null ? '—' : Number(n).toLocaleString('en-US');
const pad = (n) => String(n).padStart(2,'0');
const hhmm = (ts) => { const d = new Date((ts+S.tzoff)*1000); return pad(d.getUTCHours())+':'+pad(d.getUTCMinutes()); };
const hms  = (ts) => { const d = new Date((ts+S.tzoff)*1000); return pad(d.getUTCHours())+':'+pad(d.getUTCMinutes())+':'+pad(d.getUTCSeconds()); };
const nowSrv = () => (Date.now()+S.off)/1000;
const mmss = (s) => { s=Math.max(0,Math.floor(s)); return pad(Math.floor(s/60))+':'+pad(s%60); };

async function api(path) { const r = await fetch('/api/'+path, {cache:'no-store'}); if(!r.ok) throw new Error(r.status); return r.json(); }

function setup(canvas) {
  const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w*dpr) || canvas.height !== Math.round(h*dpr)) { canvas.width = Math.round(w*dpr); canvas.height = Math.round(h*dpr); }
  const ctx = canvas.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0); ctx.clearRect(0,0,w,h);
  return {ctx, w, h};
}
const font = (px, wt=600) => `${wt} ${px}px ${FONT}`;

/* ============================== header / live state ============================== */
function renderState() {
  const st = S.state; if (!st) return;
  S.tzoff = st.tz_off; $('tz').textContent = st.tz; $('series').textContent = st.series;
  const w = st.window, now = nowSrv();
  $('clock').textContent = hms(now);
  $('spot').textContent = st.spot ? money(st.spot) : '—';
  if (w) {
    const left = Math.max(0, w.close_ts - now);
    $('countdown').textContent = mmss(left);
    $('ticker').textContent = w.ticker;
    $('yes').textContent = w.yes_ask!=null ? cents(w.yes_ask) : '—';
    const mid = w.p_mid; $('chance').innerHTML = "market's chance of up: <b style='color:#e9eef3'>"+(mid!=null?pct(mid,0):'—')+'</b>';
    if (w.vs_strike!=null) { $('spot-sub').innerHTML = `<span class="${w.vs_strike>=0?'up':'down'}">${smoney(w.vs_strike)}</span> vs target ${money(w.strike)}`; }
  } else {
    $('countdown').textContent = '--:--'; $('ticker').textContent = st.recorder.live ? 'between windows…' : 'recorder not running';
    $('yes').textContent = '—'; $('chance').textContent = "market's chance of up"; $('spot-sub').innerHTML = '&nbsp;';
  }
  const rec = st.recorder, pill = $('pill');
  pill.className = 'pill ' + (!rec.live ? 'off' : (st.feeds_ok < st.feeds_total ? 'warn' : 'live'));
  pill.querySelector('span').textContent = !rec.live ? 'RECORDER OFFLINE' : (st.feeds_ok < st.feeds_total ? 'RECORDER LIVE · DEGRADED' : 'RECORDER LIVE');
  const fl = $('feeds-live'); fl.textContent = `${st.feeds_ok}/${st.feeds_total} FEEDS LIVE`; fl.className = 'right ' + (st.feeds_ok===st.feeds_total && rec.live ? 'ok':'bad');
  renderChips(); renderStrip(); renderRecorder();
}

function renderStrip() {
  const st = S.state; if (!st) return;
  $('strip').innerHTML = (st.strip||[]).map(s => {
    const up = s.result==='yes';
    return `<div class="it ${up?'u':'d'}">${s.label}<b>${up?'▲ UP':'▼ DOWN'}</b>${s.strike?money(s.strike,0):'—'} → ${s.final?money(s.final,0):'—'}</div>`;
  }).join('') || '<div class="it">no settled windows yet</div>';
}

function renderChips() {
  const st = S.state, el = $('chips'); if (!st) return;
  const w = st.window; if (!w) { el.innerHTML = '<span class="chip">waiting for an active window…</span>'; return; }
  const m = w.model, now = nowSrv(), out = [];
  out.push(`<span class="chip a">elapsed<b>${mmss(now-w.open_ts)}</b></span>`);
  if (w.vs_strike!=null) out.push(`<span class="chip ${w.vs_strike>=0?'g':'r'}">vs target<b>${smoney(w.vs_strike)}</b></span>`);
  if (m) {
    const p = m.p[st.primary];
    out.push(`<span class="chip t">model P(up) now<b>${pct(p,0)}</b></span>`);
    out.push(`<span class="chip">market P(up)<b>${w.p_mid!=null?pct(w.p_mid,0):'—'}</b></span>`);
    out.push(`<span class="chip">σ/min<b>${money(m.sigma)}</b></span>`);
    out.push(`<span class="chip" title="Coinbase minus the official index, measured at window open">Coinbase basis<b>${smoney(m.basis)}</b></span>`);
  }
  const pp = w.paper;
  if (pp) {
    out.push(`<span class="chip ${pp.side==='YES'?'g':'r'}">PAPER CALL @${st.decision_min}m<b>${pp.side==='YES'?'▲ UP':'▼ DOWN'} · bought ${cents(pp.entry)} · model ${pct(pp.side==='YES'?pp.p_model:1-pp.p_model,0)}</b></span>`);
  } else {
    const din = Math.max(0, w.open_ts + st.decision_min*60 - now);
    out.push(`<span class="chip">paper call in<b>${din>0?mmss(din):'next window'}</b></span>`);
  }
  el.innerHTML = out.join('');
}

function renderRecorder() {
  const st = S.state; if (!st) return; const r = st.recorder;
  $('feeds').innerHTML = st.feeds.map(f => `<div class="feed ${f.ok?'ok':''}"><i></i><span class="n">${f.name}</span><span class="v">${f.price?money(f.price):'—'}</span></div>`).join('')
    + `<div class="feed ${r.live && st.window?'ok':''}"><i></i><span class="n">Kalshi API</span><span class="v">${st.window?'LIVE':'idle'}</span></div>`;
  const rows = [
    ['rows logged', nf(r.ticks_total)], ['rows today (24h)', nf(r.ticks_24h)], ['sample every', r.interval+'s'],
    ['last write', r.last_tick_age==null?'—':r.last_tick_age.toFixed(1)+'s ago'],
    ['windows settled live', nf(r.live_windows)],
  ];
  const bf = st.backfill;
  if (bf) rows.push(['history backfill', bf.phase==='evaluating' ? `${nf(bf.done)}/${nf(bf.total)}` : (bf.phase==='idle'?'complete':bf.phase+'…')]);
  $('kv').innerHTML = rows.map(([a,b]) => `<span>${a}</span><span>${b}</span>`).join('');
  $('rec-sub').textContent = r.live ? 'writing to SQLite' : 'no recent writes';
  const days = r.ticks_total * r.interval / 86400;
  $('goal-days').textContent = r.goal_days;
  const frac = Math.min(1, days / r.goal_days);
  $('goal-bar').style.width = (frac*100).toFixed(1)+'%';
  $('goal-txt').textContent = `Day ${days.toFixed(days<10?2:1)} of ${r.goal_days}`;
  $('goal-note').textContent = r.first_tick_ts ? `since ${new Date(r.first_tick_ts*1000).toLocaleString('en-US',{timeZone:'UTC',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})} UTC · ${nf(r.live_windows)} settled live · ${(frac*100).toFixed(1)}% of goal` : 'recorder has not logged any rows yet';
}

/* ============================== BTC chart ============================== */
function drawChart() {
  const cv = $('c-chart'); const {ctx, w, h} = setup(cv); const d = S.chart; if (!d || !d.series.length) {
    ctx.fillStyle = C.muted; ctx.font = font(13); ctx.fillText('waiting for data…', 20, 30); return; }
  const padL=12, padR=84, padT=14, padB=24, now = nowSrv(), from = now - S.range*60, to = now + S.range*60*0.06;
  const ser = d.series.filter(p => p[0] >= from - 60).sort((a,b)=>a[0]-b[0]);
  const wins = d.windows.filter(x => x.close_ts >= from);
  let lo = Infinity, hi = -Infinity;
  for (const p of ser) { lo = Math.min(lo,p[1]); hi = Math.max(hi,p[1]); }
  for (const x of wins) if (x.strike && x.open_ts <= now) { lo = Math.min(lo,x.strike); hi = Math.max(hi,x.strike); }
  const span = Math.max(hi-lo, 20), mid = (hi+lo)/2; lo = mid - span*0.58; hi = mid + span*0.58;
  const X = t => padL + (t-from)/(to-from)*(w-padL-padR), Y = v => padT + (1-(v-lo)/(hi-lo))*(h-padT-padB);
  // grid + y labels
  ctx.font = font(10.5); ctx.textAlign='left'; ctx.textBaseline='middle';
  for (let i=0;i<=5;i++) { const v = lo+(hi-lo)*i/5, y = Y(v); ctx.strokeStyle='rgba(255,255,255,.05)'; ctx.beginPath(); ctx.moveTo(padL,y); ctx.lineTo(w-padR,y); ctx.stroke();
    ctx.fillStyle=C.dim; ctx.fillText(Math.round(v).toLocaleString('en-US'), w-padR+8, y); }
  // x labels
  ctx.textAlign='center'; ctx.textBaseline='top'; const stepMin = S.range<=30?5:(S.range<=90?15:30);
  for (let t = Math.ceil(from/(stepMin*60))*stepMin*60 - S.tzoff % 60; t < to; t += stepMin*60) {
    const tt = Math.ceil((from+S.tzoff)/(stepMin*60))*stepMin*60 - S.tzoff + Math.round((t-Math.ceil(from/(stepMin*60))*stepMin*60)/(stepMin*60))*stepMin*60;
    if (tt<from||tt>to) continue; ctx.fillStyle=C.dim; ctx.fillText(hhmm(tt), X(tt), h-padB+6);
    ctx.strokeStyle='rgba(255,255,255,.035)'; ctx.beginPath(); ctx.moveTo(X(tt),padT); ctx.lineTo(X(tt),h-padB); ctx.stroke();
  }
  // window boundaries, target lines, results
  for (const x of wins) {
    const x0 = Math.max(padL, X(x.open_ts)), x1 = Math.min(w-padR, X(x.close_ts)), cur = x.open_ts <= now && now < x.close_ts;
    if (X(x.open_ts) >= padL) { ctx.strokeStyle='rgba(255,255,255,.12)'; ctx.setLineDash([2,4]); ctx.beginPath(); ctx.moveTo(X(x.open_ts),padT); ctx.lineTo(X(x.open_ts),h-padB); ctx.stroke(); ctx.setLineDash([]); }
    if (x.result==='yes'||x.result==='no') { const up = x.result==='yes'; ctx.fillStyle = up ? 'rgba(55,217,140,.07)' : 'rgba(255,77,94,.07)'; ctx.fillRect(x0, padT, Math.max(0,x1-x0), h-padT-padB);
      if (x1-x0 > 22) { ctx.fillStyle = up?C.green:C.red; ctx.font=font(12,800); ctx.textAlign='center'; ctx.textBaseline='bottom'; ctx.fillText(up?'▲':'▼', (x0+x1)/2, h-padB-4); } }
    if (x.strike) { const y = Y(x.strike); ctx.strokeStyle = cur ? C.amber : 'rgba(255,178,36,.4)'; ctx.lineWidth = cur?1.6:1; ctx.setLineDash([5,4]); ctx.beginPath(); ctx.moveTo(x0,y); ctx.lineTo(x1,y); ctx.stroke(); ctx.setLineDash([]); ctx.lineWidth=1;
      if (cur) { const tx = Math.max(x0+4, padL+4), ty = y; ctx.font=font(10,800); const label='TARGET '+x.strike.toLocaleString('en-US',{minimumFractionDigits:2}); const tw=ctx.measureText(label).width+12;
        ctx.fillStyle=C.amber; ctx.fillRect(tx, ty-19, tw, 16); ctx.fillStyle='#0a0c0f'; ctx.textAlign='left'; ctx.textBaseline='middle'; ctx.fillText(label, tx+6, ty-11); } }
  }
  // area + line
  const g = ctx.createLinearGradient(0,padT,0,h-padB); g.addColorStop(0,'rgba(62,230,201,.28)'); g.addColorStop(1,'rgba(62,230,201,0)');
  ctx.beginPath(); ser.forEach((p,i)=>{ const x=X(p[0]), y=Y(p[1]); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
  const lastP = ser[ser.length-1]; ctx.lineTo(X(lastP[0]), h-padB); ctx.lineTo(X(ser[0][0]), h-padB); ctx.closePath(); ctx.fillStyle=g; ctx.fill();
  ctx.beginPath(); ser.forEach((p,i)=>{ const x=X(p[0]), y=Y(p[1]); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
  ctx.strokeStyle=C.teal; ctx.lineWidth=2; ctx.lineJoin='round'; ctx.shadowColor='rgba(62,230,201,.6)'; ctx.shadowBlur=8; ctx.stroke(); ctx.shadowBlur=0; ctx.lineWidth=1;
  // last price tag + dot
  const cw = wins.find(x => x.open_ts <= now && now < x.close_ts); const above = cw && cw.strike ? lastP[1] >= cw.strike : true;
  const ly = Y(lastP[1]), lx = X(lastP[0]); ctx.fillStyle = above?C.green:C.red; ctx.beginPath(); ctx.arc(lx,ly,4,0,7); ctx.fill();
  ctx.globalAlpha = .25 + .2*Math.sin(Date.now()/300); ctx.beginPath(); ctx.arc(lx,ly,9,0,7); ctx.fill(); ctx.globalAlpha=1;
  ctx.font=font(11.5,800); const lab = lastP[1].toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}); const tw = ctx.measureText(lab).width+14;
  ctx.fillStyle = above?C.green:C.red; ctx.fillRect(w-padR+2, ly-9, tw, 18); ctx.fillStyle='#07090b'; ctx.textAlign='left'; ctx.textBaseline='middle'; ctx.fillText(lab, w-padR+9, ly);
}

/* ============================== results grid ============================== */
function renderResults() {
  const r = S.res; if (!r) return; const n = 35; $('res-n').textContent = n;
  const rows = r.rows.slice(0, n);
  $('rgrid').innerHTML = rows.map(x => {
    const up = x.result === 'yes'; const hit = x.win==null ? '' : (x.win ? '<span class="ck up">✓</span>' : '<span class="ck down">✗</span>');
    const pnl = x.pnl_net==null ? '—' : smoney(x.pnl_net);
    const tip = `${x.ticker}\nopen ${x.label} ${r.tz}\ntarget ${x.strike?money(x.strike):'—'} → final ${x.final?money(x.final):'—'}\n${x.side?`paper call ${x.side==='YES'?'UP':'DOWN'} @ ${cents(x.entry)} (edge ${(x.edge*100).toFixed(1)}¢)`:'no paper call'}`;
    return `<div class="rt ${up?'u':'d'}" title="${tip}"><div class="t"><span>${x.label}</span><i>${up?'▲':'▼'}</i></div>`
      + `<div class="c">${x.yes_open!=null?Math.round(x.yes_open*100)+'¢':'—'}</div>`
      + `<div class="p ${x.pnl_net==null?'':(x.pnl_net>=0?'w':'l')}">${pnl}</div>${hit}</div>`;
  }).join('');
}

/* ============================== scoreboard ============================== */
function renderScore() {
  const s = S.sb; if (!s) return; const m = s.model || {n:0}, ml = s.model_live || {n:0};
  const upCls = s.up_rate==null?'':(s.up_rate>=.5?'up':'down');
  const tiles = [
    ['WINDOWS', nf(s.windows), `${nf(s.up)} up · ${nf(s.down)} down`, ''],
    ['UP %', pct(s.up_rate), `coin flip = 50% · 7d ${pct(s.week_up_rate)}`, upCls],
    ['MODEL HIT RATE', m.n? pct(m.hit):'—', m.n? `mkt favorite ${pct(m.mkt_hit)} · n=${nf(m.n)}`:'no paper calls yet', ''],
    ['PAPER P&L', m.n? smoney(m.net):'—', m.n? `${nf(m.n)} calls · ${cts(m.avg_net*100)}/call`:'', m.n? (m.net>=0?'up':'down'):''],
    ['STAND-IN AGREE', s.standin_n? pct(s.standin_agree,1) : (s.proxy_n? pct(s.proxy_agree,1):'—'), s.standin_n? `live feeds · n=${s.standin_n}` : `Coinbase 1m proxy · n=${nf(s.proxy_n)}`, ''],
    ['STAND-IN GAP', s.standin_gap!=null? money(s.standin_gap): '—', s.standin_gap!=null? `avg |ours−official| · max ${money(s.standin_gap_max,0)}` : 'needs a live settle', ''],
  ];
  $('tiles').innerHTML = tiles.map(([l,v,sub,cls]) => `<div class="tile"><div class="tl">${l}</div><div class="tv ${cls}">${v}</div><div class="ts">${sub}</div></div>`).join('');
  $('sb-range').textContent = `${nf(s.live_windows)} live · ${nf(s.backfilled)} backfilled`;
}

/* ============================== ring + bars ============================== */
const DOW = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
let ringGeo = null;
function drawRing() {
  const cv = $('c-ring'); const {ctx, w, h} = setup(cv); const p = S.pat; if (!p) return;
  const cx = w/2, cy = h/2, R = Math.min(w,h)/2 - 13, r0 = R*0.22, gap = (R-r0)/7; ringGeo = {cx,cy,R,r0,gap,w,h};
  ctx.font = font(10); ctx.textAlign='center'; ctx.textBaseline='middle';
  for (let k=0;k<7;k++) { const rr = r0 + gap*(7-k-0.5); ctx.strokeStyle='rgba(255,255,255,.07)'; ctx.beginPath(); ctx.arc(cx,cy,rr,0,Math.PI*2); ctx.stroke(); }
  for (let hr of [0,6,12,18]) { const a = hr/24*Math.PI*2 - Math.PI/2; ctx.fillStyle=C.muted; ctx.fillText(pad(hr), cx+Math.cos(a)*(R+7), cy+Math.sin(a)*(R+7)); }
  for (let k=0;k<7;k++) {
    const base = r0 + gap*(7-k-0.5);
    for (let s=0;s<96;s++) {
      const [up,n] = p.grid[k][s]; if (!n) continue; const rate = up/n, dev = rate-0.5, a = (s+0.5)/96*Math.PI*2 - Math.PI/2;
      const len = Math.min(gap*0.48, Math.abs(dev)/0.14*gap*0.48), dir = dev>=0?1:-1;
      const sig = Math.min(1, Math.abs(dev)/(1.96*0.5/Math.sqrt(n)));   // how far outside coin-flip noise
      ctx.strokeStyle = dev>=0 ? `rgba(55,217,140,${0.35+0.65*sig})` : `rgba(255,77,94,${0.35+0.65*sig})`; ctx.lineWidth = 2.2;
      ctx.beginPath(); ctx.moveTo(cx+Math.cos(a)*base, cy+Math.sin(a)*base); ctx.lineTo(cx+Math.cos(a)*(base+dir*Math.max(1.5,len)), cy+Math.sin(a)*(base+dir*Math.max(1.5,len))); ctx.stroke();
    }
  }
  // now marker
  const nowD = new Date((nowSrv()+S.tzoff)*1000), dow = (nowD.getUTCDay()+6)%7, slot = nowD.getUTCHours()*4+Math.floor(nowD.getUTCMinutes()/15);
  const a = (slot+0.5)/96*Math.PI*2 - Math.PI/2, rr = r0 + gap*(7-dow-0.5);
  ctx.fillStyle=C.amber; ctx.shadowColor=C.amber; ctx.shadowBlur=10; ctx.beginPath(); ctx.arc(cx+Math.cos(a)*rr, cy+Math.sin(a)*rr, 4.5, 0, 7); ctx.fill(); ctx.shadowBlur=0;
  
}

function barChart(cv, labels, rates, ns, opts) {
  const {ctx, w, h} = setup(cv); const padL=30, padB=16, padT=4, bw = (w-padL-4)/labels.length; const range = opts.range || 0.08;
  const y0 = padT + (h-padT-padB)/2, Y = r => y0 - (r-0.5)/range*((h-padT-padB)/2);
  ctx.font = font(9.5); ctx.textBaseline='middle'; ctx.textAlign='right'; ctx.fillStyle=C.dim;
  for (const v of [0.5-range, 0.5, 0.5+range]) { ctx.fillText((v*100).toFixed(0)+'%', padL-5, Y(v)); ctx.strokeStyle = v===0.5?'rgba(255,255,255,.25)':'rgba(255,255,255,.06)'; ctx.beginPath(); ctx.moveTo(padL,Y(v)); ctx.lineTo(w,Y(v)); ctx.stroke(); }
  // noise band (95% for a fair coin) using the median n
  const med = [...ns].filter(x=>x>0).sort((a,b)=>a-b)[Math.floor(ns.length/2)] || 1, ci = 1.96*0.5/Math.sqrt(med);
  ctx.fillStyle='rgba(255,255,255,.045)'; ctx.fillRect(padL, Y(0.5+ci), w-padL, Y(0.5-ci)-Y(0.5+ci));
  rates.forEach((r,i) => { if (r==null) return; const x = padL + i*bw + bw*0.16, ww = bw*0.68; const top = Math.min(Y(r), y0), hh = Math.abs(Y(r)-y0);
    ctx.fillStyle = r>=0.5 ? C.green : C.red; ctx.globalAlpha=.85; ctx.fillRect(x, top, ww, Math.max(1,hh)); ctx.globalAlpha=1; });
  ctx.fillStyle=C.muted; ctx.textAlign='center'; ctx.textBaseline='top';
  labels.forEach((l,i) => { if (labels.length>12 && i%3) return; ctx.fillText(l, padL + i*bw + bw/2, h-padB+3); });
  return {ci, med};
}
function drawBars() {
  const p = S.pat; if (!p) return;
  const hr = barChart($('c-hour'), p.by_hour.map((_,i)=>pad(i)), p.by_hour.map(([u,n])=>n?u/n:null), p.by_hour.map(x=>x[1]), {range:0.06});
  barChart($('c-dow'), DOW, p.by_dow.map(([u,n])=>n?u/n:null), p.by_dow.map(x=>x[1]), {range:0.06});
  $('hour-note').textContent = `grey band = ±${(hr.ci*100).toFixed(1)}% noise for a fair coin (n≈${nf(hr.med)}/bar)`;
  $('ring-sub').textContent = `${p.tz} · rings = Mon (outer) → Sun · spikes = distance from 50%`;
}

/* ============================== model / backtest ============================== */
function lineChart(cv, series, opts={}) {
  const {ctx, w, h} = setup(cv); const padL=44, padR=8, padT=8, padB=18;
  let xs=[], ys=[]; series.forEach(s => s.pts.forEach(p => { xs.push(p[0]); ys.push(p[1]); })); if (!xs.length) { ctx.fillStyle=C.muted; ctx.font=font(12); ctx.fillText('no data yet', 14, 22); return; }
  let x0=Math.min(...xs), x1=Math.max(...xs), y0=Math.min(0,...ys), y1=Math.max(0,...ys); if (y1-y0<1) { y1+=1; y0-=1; } const m=(y1-y0)*.08; y0-=m; y1+=m;
  const X = t => padL + (t-x0)/(x1-x0||1)*(w-padL-padR), Y = v => padT + (1-(v-y0)/(y1-y0))*(h-padT-padB);
  ctx.font=font(9.5); ctx.textAlign='right'; ctx.textBaseline='middle';
  for (let i=0;i<=4;i++) { const v=y0+(y1-y0)*i/4; ctx.fillStyle=C.dim; ctx.fillText(smoney(v,0), padL-5, Y(v)); ctx.strokeStyle='rgba(255,255,255,.05)'; ctx.beginPath(); ctx.moveTo(padL,Y(v)); ctx.lineTo(w-padR,Y(v)); ctx.stroke(); }
  ctx.strokeStyle='rgba(255,255,255,.3)'; ctx.beginPath(); ctx.moveTo(padL,Y(0)); ctx.lineTo(w-padR,Y(0)); ctx.stroke();
  ctx.textAlign='center'; ctx.textBaseline='top'; ctx.fillStyle=C.dim; for (const f of [0,.5,1]) { const t=x0+(x1-x0)*f; const d=new Date((t+S.tzoff)*1000); ctx.fillText(`${d.getUTCMonth()+1}/${d.getUTCDate()}`, X(t), h-padB+4); }
  series.forEach(s => { ctx.beginPath(); s.pts.forEach((p,i)=>{ const x=X(p[0]),y=Y(p[1]); i?ctx.lineTo(x,y):ctx.moveTo(x,y); }); ctx.strokeStyle=s.color; ctx.lineWidth=s.w||1.4; ctx.globalAlpha=s.a||1; ctx.stroke(); ctx.globalAlpha=1; });
  ctx.lineWidth=1; let ly=padT+6; ctx.textBaseline='middle'; series.forEach(s => { const lab=`${s.name} ${smoney(s.pts[s.pts.length-1][1],0)}`; ctx.font=font(9.5); const tw=ctx.measureText(lab).width; ctx.fillStyle=s.color; ctx.fillRect(w-padR-tw-18, ly-4, 8, 8); ctx.fillStyle=C.muted; ctx.textAlign='left'; ctx.fillText(lab, w-padR-tw-6, ly); ly+=13; });
}
function drawCal() {
  const b = S.bt; const cv = $('c-cal'); const {ctx, w, h} = setup(cv); if (!b) return;
  const padL=32, padB=20, padT=8, padR=8, X=v=>padL+v*(w-padL-padR), Y=v=>padT+(1-v)*(h-padT-padB);
  ctx.font=font(9.5); ctx.fillStyle=C.dim; ctx.textAlign='right'; ctx.textBaseline='middle';
  for (const v of [0,.5,1]) { ctx.fillText((v*100)+'%', padL-5, Y(v)); ctx.strokeStyle='rgba(255,255,255,.06)'; ctx.beginPath(); ctx.moveTo(padL,Y(v)); ctx.lineTo(w-padR,Y(v)); ctx.stroke(); }
  ctx.textAlign='center'; ctx.textBaseline='top'; for (const v of [0,.5,1]) ctx.fillText((v*100)+'%', X(v), h-padB+4);
  ctx.strokeStyle='rgba(255,255,255,.3)'; ctx.setLineDash([4,4]); ctx.beginPath(); ctx.moveTo(X(0),Y(0)); ctx.lineTo(X(1),Y(1)); ctx.stroke(); ctx.setLineDash([]);
  const plot = (arr, col) => { if (!arr.length) return; ctx.strokeStyle=col; ctx.fillStyle=col; ctx.lineWidth=1.5; ctx.beginPath(); arr.forEach((p,i)=>{ const x=X(p.pred),y=Y(p.real); i?ctx.lineTo(x,y):ctx.moveTo(x,y); }); ctx.stroke();
    arr.forEach(p => { ctx.beginPath(); ctx.arc(X(p.pred), Y(p.real), Math.max(2,Math.min(5,Math.sqrt(p.n)/5)), 0, 7); ctx.fill(); }); };
  plot(b.calib_market, C.amber); plot(b.calib_model, C.teal);
  ctx.textAlign='left'; ctx.textBaseline='middle'; ctx.fillStyle=C.amber; ctx.fillRect(padL+8,padT+6,8,8); ctx.fillStyle=C.muted; ctx.fillText('market P(up)', padL+21, padT+10);
  ctx.fillStyle=C.teal; ctx.fillRect(padL+8,padT+20,8,8); ctx.fillStyle=C.muted; ctx.fillText('model P(up)', padL+21, padT+24);
  ctx.textAlign='right'; ctx.fillStyle=C.dim; ctx.fillText('predicted →', w-padR, h-4);
}
function renderModel() {
  const b = S.bt; if (!b) return;
  const colors = {dist:C.teal, mom:C.blue, blend:'#c58bff'};
  lineChart($('c-pnl'), b.models.map(m => ({name:m.model, color:colors[m.model], w: m.model===b.primary?2.2:1.2, a: m.model===b.primary?1:.75, pts:b.curves[m.model]||[]})).filter(s=>s.pts.length));
  drawCal();
  const fmtD = (t)=>{ if(!t) return '—'; const d=new Date((t+S.tzoff)*1000); return `${d.getUTCMonth()+1}/${d.getUTCDate()}`; };
  $('bt-sub').textContent = b.n ? `${nf(b.n)} windows · ${fmtD(b.first)}–${fmtD(b.last)} · decision at minute ${b.minute} · fee ≈ ⌈7%·p·(1−p)⌉` : 'backfilling…';
  const row = m => `<tr class="${m.model===b.primary?'prim':''}"><td>${m.label}</td><td>${nf(m.n)}</td><td>${m.n?pct(m.hit):'—'}</td><td>${m.n?pct(m.brier,3).replace('%',''):'—'}</td><td class="${m.net>=0?'up':'down'}">${m.n?smoney(m.net,0):'—'}</td><td>${m.n?cts(m.avg_net*100):'—'}</td><td>${m.edge_n?nf(m.edge_n)+' · '+pct(m.edge_hit,0):'—'}</td><td class="${(m.edge_net||0)>=0?'up':'down'}">${m.edge_n?smoney(m.edge_net,0):'—'}</td></tr>`;
  $('tbl-models').innerHTML = `<tr><th>MODEL</th><th>CALLS</th><th>HIT</th><th>BRIER×100</th><th>NET P&amp;L</th><th>/CALL</th><th>EDGE≥${Math.round(b.min_edge*100)}¢</th><th>NET</th></tr>`
    + b.models.map(row).join('')
    + `<tr><td class="mut">Market favorite (buy the likelier side)</td><td>${nf(b.n)}</td><td>${b.models[0]&&b.models[0].mkt_hit!=null?pct(b.models[0].mkt_hit):'—'}</td><td>${b.market_brier!=null?(b.market_brier*100).toFixed(3):'—'}</td><td colspan="4" class="mut" style="text-align:right">coin-flip Brier = 25.000 · always-up hit ${b.always_up!=null?pct(b.always_up):'—'}</td></tr>`;
  $('tbl-sens').innerHTML = `<tr><th>DECISION AT</th><th>CALLS</th><th>MODEL HIT</th><th>MKT FAV HIT</th><th>NET P&amp;L</th><th>/CALL</th></tr>`
    + b.sensitivity.map(s => `<tr class="${s.minute===b.minute?'prim':''}"><td>minute ${s.minute} (${15-s.minute}m left)</td><td>${nf(s.n)}</td><td>${s.n?pct(s.hit):'—'}</td><td>${s.mkt_hit!=null?pct(s.mkt_hit):'—'}</td><td class="${s.net>=0?'up':'down'}">${s.n?smoney(s.net,0):'—'}</td><td>${s.n?cts(s.avg_net*100):'—'}</td></tr>`).join('');
}

/* ============================== loops ============================== */
function redrawAll() { drawChart(); drawRing(); drawBars(); renderModel(); }
async function pollState() { try { const t0 = Date.now(); const st = await api('state'); S.off = st.now*1000 - (t0+Date.now())/2; S.state = st; S.tzoff = st.tz_off; renderState(); } catch(e) { $('pill').className='pill off'; $('pill').querySelector('span').textContent='DASHBOARD OFFLINE'; } }
async function pollChart() { try { S.chart = await api('chart?minutes='+S.range); drawChart(); } catch(e){} }
async function pollSlow() {
  try { [S.sb, S.res] = await Promise.all([api('scoreboard'), api('results?n=35')]); renderScore(); renderResults(); } catch(e){}
}
async function pollHeavy() { try { [S.pat, S.bt] = await Promise.all([api('patterns'), api('backtest')]); drawRing(); drawBars(); renderModel(); } catch(e){} }
function tickClock() { if (!S.state) return; const w = S.state.window, now = nowSrv(); $('clock').textContent = hms(now); if (w) $('countdown').textContent = mmss(w.close_ts-now); }
document.querySelectorAll('.ranges button').forEach(b => b.addEventListener('click', () => { document.querySelectorAll('.ranges button').forEach(x=>x.classList.remove('on')); b.classList.add('on'); S.range = +b.dataset.m; $('range-lbl').textContent = S.range>=240?'4H':S.range; pollChart(); }));
// ring hover
const rw = $('c-ring').parentElement, tip = $('ring-tip');
rw.addEventListener('mousemove', e => { if (!ringGeo || !S.pat) return; const rc = $('c-ring').getBoundingClientRect(), x = e.clientX-rc.left-ringGeo.cx, y = e.clientY-rc.top-ringGeo.cy, r = Math.hypot(x,y);
  if (r < ringGeo.r0 || r > ringGeo.R) { tip.style.display='none'; return; } const k = 6 - Math.floor((r-ringGeo.r0)/ringGeo.gap), ang = (Math.atan2(y,x)+Math.PI/2+Math.PI*2)%(Math.PI*2), s = Math.floor(ang/(Math.PI*2)*96);
  if (k<0||k>6) { tip.style.display='none'; return; } const [u,n] = S.pat.grid[k][s]; tip.style.display='block'; tip.style.left = Math.min(e.clientX-rc.left+12, rc.width-170)+'px'; tip.style.top=(e.clientY-rc.top+12)+'px';
  tip.textContent = `${DOW[k]} ${pad(Math.floor(s/4))}:${pad((s%4)*15)} · ${n?pct(u/n):'—'} up (n=${n})`; });
rw.addEventListener('mouseleave', () => tip.style.display='none');
window.addEventListener('resize', redrawAll);
pollState(); pollChart(); pollSlow(); pollHeavy();
setInterval(pollState, 1500); setInterval(pollChart, 2500); setInterval(pollSlow, 6000); setInterval(pollHeavy, 30000);
setInterval(tickClock, 250); setInterval(drawChart, 1000);

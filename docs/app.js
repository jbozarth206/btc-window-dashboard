/* BTC 15-min windows — client-side PWA. PAPER TRADING ONLY.
   Live in the browser: Coinbase/Kraken/Gemini prices (CORS-friendly), countdown, live model P(up).
   From GitHub Actions JSON (data branch): Kalshi target + quote snapshot, forward test log, results, history, backtest.
   (Kalshi's API blocks browser CORS, so the browser cannot call it directly.) */
'use strict';
const REPO = 'jbozarth206/btc-window-dashboard';
const DATA = (window.DATA_BASE || `https://raw.githubusercontent.com/${REPO}/data/`);
const $ = id => document.getElementById(id);
const C = {teal:'#3ee6c9', green:'#37d98c', red:'#ff4d5e', amber:'#ffb224', text:'#e9eef3', muted:'#7b8794', dim:'#56606b', line:'#242b33', blue:'#6aa8ff', purple:'#c58bff'};
const FONT = 'ui-monospace,"SF Mono",Menlo,Consolas,"DejaVu Sans Mono",monospace';
const S = {swing:null, review:null, tabt:null, fwd:null, cur:null, recent:null, bt:null, pat:null, candles:{}, ticks:[], feeds:{}, live:null};

/* ---------------- formatting ---------------- */
const pad = n => String(n).padStart(2,'0');
const money = (n,d=2) => n==null||isNaN(n) ? '—' : (n<0?'-':'')+'$'+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const smoney = (n,d=2) => n==null||isNaN(n) ? '—' : (n>=0?'+':'-')+'$'+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const pct = (x,d=1) => x==null ? '—' : (x*100).toFixed(d)+'%';
const cents = x => x==null ? '—' : Math.round(x*100)+'¢';
const cts = (n,d=1) => n==null||isNaN(n) ? '—' : (n>=0?'+':'-')+Math.abs(n).toFixed(d)+'¢';
const nf = n => n==null ? '—' : Number(n).toLocaleString('en-US');
const hhmm = ts => { const d = new Date(ts*1000); return pad(d.getHours())+':'+pad(d.getMinutes()); };
const hms = ts => { const d = new Date(ts*1000); return pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds()); };
const mmss = s => { s = Math.max(0,Math.floor(s)); return pad(Math.floor(s/60))+':'+pad(s%60); };
const ago = s => s < 90 ? Math.round(s)+'s' : s < 5400 ? Math.round(s/60)+' min' : (s/3600).toFixed(1)+' h';
const dayfmt = ts => new Date(ts*1000).toLocaleString('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
const nowS = () => Date.now()/1000;
const font = (px,w=600) => `${w} ${px}px ${FONT}`;
function setup(canvas){ const dpr = Math.min(3, window.devicePixelRatio||1), w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w*dpr) || canvas.height !== Math.round(h*dpr)) { canvas.width = Math.round(w*dpr); canvas.height = Math.round(h*dpr); }
  const ctx = canvas.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0); ctx.clearRect(0,0,w,h); return {ctx,w,h}; }
async function jget(url, bust=true){ const u = url + (bust ? (url.includes('?')?'&':'?') + 't=' + Math.floor(Date.now()/60000) : ''); const r = await fetch(u, {cache:'no-store'}); if(!r.ok) throw new Error(r.status); return r.json(); }

/* ---------------- model (same maths as the Python recorder) ---------------- */
function erf(x){ const s = x<0?-1:1; x=Math.abs(x); const t=1/(1+0.3275911*x); const y=1-(((((1.061405429*t-1.453152027)*t)+1.421413741)*t-0.284496736)*t+0.254829592)*t*Math.exp(-x*x); return s*y; }
const Phi = z => 0.5*(1+erf(z/Math.SQRT2));
function liveModel(openTs, closeTs, price){
  const cm = S.candles; const t = Math.floor(nowS()/60)*60;
  const a = cm[openTs-60]; if (!a || price==null) return null;
  const aOpen = (a[0]+a[1])/2;
  const closes = []; for (let k=120;k>=1;k--){ const v = cm[t-60*k]; closes.push(v?v[1]:null); }
  const diffs = []; for (let i=1;i<closes.length;i++) if (closes[i]!=null && closes[i-1]!=null) diffs.push(closes[i]-closes[i-1]);
  if (diffs.length < 20) return null;
  const mean = diffs.reduce((x,y)=>x+y,0)/diffs.length, sg = Math.sqrt(diffs.reduce((x,y)=>x+(y-mean)**2,0)/diffs.length); if (!(sg>0)) return null;
  const tau = Math.max(0.05,(closeTs-nowS())/60), d = price-aOpen;
  return {p: Math.min(.99,Math.max(.01,Phi(d/(sg*Math.sqrt(tau+0.33))))), d, sigma:sg, aOpen};
}

/* ---------------- live feeds ---------------- */
async function pollPrices(){
  const jobs = {
    Coinbase: async()=>+(await jget('https://api.exchange.coinbase.com/products/BTC-USD/ticker',false)).price,
    Kraken: async()=>+Object.values((await jget('https://api.kraken.com/0/public/Ticker?pair=XBTUSD',false)).result)[0].c[0],
    Gemini: async()=>+(await jget('https://api.gemini.com/v1/pubticker/btcusd',false)).last,
  };
  const res = await Promise.allSettled(Object.values(jobs).map(f=>f()));
  const names = Object.keys(jobs), feeds = {};
  res.forEach((r,i)=>{ feeds[names[i]] = r.status==='fulfilled' && r.value>0 ? r.value : null; });
  S.feeds = feeds; const v = Object.values(feeds).filter(Boolean).sort((a,b)=>a-b);
  if (v.length){ const spot = v.length%2 ? v[(v.length-1)/2] : (v[v.length/2-1]+v[v.length/2])/2; S.spot = spot; S.spotTs = nowS(); S.ticks.push([nowS(), spot]); S.ticks = S.ticks.filter(p=>p[0]>nowS()-3*3600); }
  renderLive();
}
async function pollCandles(){
  try {
    const end = Math.floor(nowS()/60)*60+60, start = end-60*140;
    const iso = t => new Date(t*1000).toISOString().replace(/\.\d+Z$/,'Z');
    const rows = await jget(`https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=60&start=${iso(start)}&end=${iso(end)}`,false);
    rows.forEach(r => { S.candles[r[0]] = [r[3], r[4]]; });          // [open, close] keyed by candle start
    renderLive();
  } catch(e){}
}

/* ---------------- current window helpers ---------------- */
function windowNow(){ const n = nowS(); const o = Math.floor(n/900)*900; return {open:o, close:o+900}; }
function targetInfo(w){
  const cur = S.cur;
  if (cur && cur.open_ts === w.open && cur.strike) return {strike:cur.strike, official:true};
  const rows = S.recent ? S.recent.rows : [];
  const prev = rows.find(r => r.c === w.open && r.f);           // previous window's final == this window's target
  if (prev) return {strike:prev.f, official:true};
  const a = S.candles[w.open-60]; if (a) return {strike:(a[0]+a[1])/2, official:false};
  return null;
}

/* ---------------- rendering: live card ---------------- */
function renderLive(){
  const w = windowNow(), n = nowS();
  $('clock').textContent = hms(n);
  $('countdown').textContent = mmss(w.close-n);
  const feeds = S.feeds||{}, ok = Object.values(feeds).filter(Boolean).length, tot = Object.keys(feeds).length||3;
  $('feeds-live').textContent = `${ok}/${tot} feeds live`; $('feeds-live').style.color = ok===tot ? C.teal : (ok? C.amber : C.red);
  if (S.spot) $('spot').textContent = money(S.spot);
  const ti = targetInfo(w);
  $('ticker').textContent = (S.cur && S.cur.open_ts===w.open) ? S.cur.ticker : 'window '+hhmm(w.open)+'–'+hhmm(w.close);
  if (ti && S.spot){ const d = S.spot-ti.strike; $('spot-sub').innerHTML = `<span class="${d>=0?'up':'down'}">${smoney(d)}</span> vs ${ti.official?'target':'open level ~'} ${money(ti.strike)}`; }
  const m = liveModel(w.open, w.close, S.spot);
  if (m){ $('mp').textContent = pct(m.p,0); $('mp').style.color = m.p>=.5?C.green:C.red; $('mp-sub').textContent = `${smoney(m.d)} from open · σ ${money(m.sigma)}/min`; }
  else { $('mp').textContent = '—'; $('mp-sub').textContent = 'warming up…'; }
  const cur = S.cur, same = cur && cur.open_ts===w.open;
  if (same && cur.p_mid!=null){ $('mkt').textContent = pct(cur.p_mid,0); $('mkt-sub').textContent = `Yes ${cents(cur.yes_ask)} · snapshot ${ago(n-cur.snapshot_ts)} old`; }
  else { $('mkt').textContent = '—'; $('mkt').style.color = C.muted; $('mkt-sub').textContent = cur ? `waiting for next refresh (last: ${hhmm(cur.snapshot_ts)})` : 'waiting for data'; }
  // chips
  const chips = [];
  chips.push(`<span class="chip a">elapsed<b>${mmss(n-w.open)}</b></span>`);
  if (same && cur.pending && cur.pending.length){
    cur.pending.filter(p=>p.status==='ok'||p.status==='skip_edge').forEach(p => chips.push(`<span class="chip ${p.took?(p.side==='YES'?'g':'r'):''}">${p.id}<b>${p.took?(p.side==='YES'?'▲ UP ':'▼ DOWN ')+cents(p.entry):'skip (edge '+cts(p.edge*100,0)+')'}</b></span>`));
  } else {
    const din = w.open + 300 - n; chips.push(`<span class="chip">default call (min 5)<b>${din>0?'in '+mmss(din):'see forward log'}</b></span>`);
  }
  if (ti && !ti.official) chips.push(`<span class="chip">target estimated from Coinbase until the next refresh</span>`);
  $('chips').innerHTML = chips.join('');
  drawLive();
}
function drawLive(){
  const cv = $('c-live'); const {ctx,w,h} = setup(cv); const win = windowNow(), n = nowS(), from = n-3600, to = n+300;
  const pts = []; Object.keys(S.candles).map(Number).sort((a,b)=>a-b).forEach(t => { const tt=t+60; if (tt>=from && tt<=n && !(S.ticks.length && tt>S.ticks[0][0])) pts.push([tt,S.candles[t][1]]); });
  S.ticks.forEach(p => { if (p[0]>=from) pts.push(p); });
  if (pts.length<2){ ctx.fillStyle=C.muted; ctx.font=font(12); ctx.fillText('loading prices…',14,24); return; }
  const ti = targetInfo(win); let lo=Infinity, hi=-Infinity; pts.forEach(p=>{lo=Math.min(lo,p[1]);hi=Math.max(hi,p[1]);}); if (ti){lo=Math.min(lo,ti.strike);hi=Math.max(hi,ti.strike);}
  const sp=Math.max(hi-lo,20), mid=(hi+lo)/2; lo=mid-sp*.6; hi=mid+sp*.6;
  const pl=8, pr=58, pt=10, pb=20, X=t=>pl+(t-from)/(to-from)*(w-pl-pr), Y=v=>pt+(1-(v-lo)/(hi-lo))*(h-pt-pb);
  ctx.font=font(10); ctx.textBaseline='middle'; ctx.textAlign='left';
  for(let i=0;i<=4;i++){ const v=lo+(hi-lo)*i/4,y=Y(v); ctx.strokeStyle='rgba(255,255,255,.05)'; ctx.beginPath(); ctx.moveTo(pl,y); ctx.lineTo(w-pr,y); ctx.stroke(); ctx.fillStyle=C.dim; ctx.fillText(Math.round(v).toLocaleString('en-US'),w-pr+5,y); }
  ctx.textAlign='center'; ctx.textBaseline='top';
  for(let t=Math.ceil(from/900)*900;t<=to;t+=900){ ctx.strokeStyle='rgba(255,255,255,.1)'; ctx.setLineDash([2,4]); ctx.beginPath(); ctx.moveTo(X(t),pt); ctx.lineTo(X(t),h-pb); ctx.stroke(); ctx.setLineDash([]); ctx.fillStyle=C.dim; ctx.fillText(hhmm(t),X(t),h-pb+5); }
  if (ti){ const y=Y(ti.strike); ctx.strokeStyle=ti.official?C.amber:'rgba(255,178,36,.55)'; ctx.lineWidth=1.5; ctx.setLineDash([5,4]); ctx.beginPath(); ctx.moveTo(Math.max(pl,X(win.open)),y); ctx.lineTo(X(win.close),y); ctx.stroke(); ctx.setLineDash([]); ctx.lineWidth=1;
    ctx.font=font(9.5,800); const lab=(ti.official?'TARGET ':'OPEN ~')+Math.round(ti.strike).toLocaleString('en-US'); const tw=ctx.measureText(lab).width+10; const tx=Math.max(pl+2,X(win.open)+3);
    ctx.fillStyle=C.amber; ctx.fillRect(tx,y-17,tw,15); ctx.fillStyle='#0a0c0f'; ctx.textAlign='left'; ctx.textBaseline='middle'; ctx.fillText(lab,tx+5,y-9.5); }
  const g=ctx.createLinearGradient(0,pt,0,h-pb); g.addColorStop(0,'rgba(62,230,201,.25)'); g.addColorStop(1,'rgba(62,230,201,0)');
  ctx.beginPath(); pts.forEach((p,i)=>{const x=X(p[0]),y=Y(p[1]); i?ctx.lineTo(x,y):ctx.moveTo(x,y);}); const lp=pts[pts.length-1];
  ctx.lineTo(X(lp[0]),h-pb); ctx.lineTo(X(pts[0][0]),h-pb); ctx.closePath(); ctx.fillStyle=g; ctx.fill();
  ctx.beginPath(); pts.forEach((p,i)=>{const x=X(p[0]),y=Y(p[1]); i?ctx.lineTo(x,y):ctx.moveTo(x,y);}); ctx.strokeStyle=C.teal; ctx.lineWidth=2; ctx.lineJoin='round'; ctx.stroke(); ctx.lineWidth=1;
  const above = ti ? lp[1]>=ti.strike : true, ly=Y(lp[1]); ctx.fillStyle=above?C.green:C.red; ctx.beginPath(); ctx.arc(X(lp[0]),ly,3.5,0,7); ctx.fill();
  ctx.font=font(10.5,800); const lab=Math.round(lp[1]).toLocaleString('en-US'); const tw=ctx.measureText(lab).width+10; ctx.fillRect(w-pr+2,ly-8,tw,16); ctx.fillStyle='#07090b'; ctx.textAlign='left'; ctx.textBaseline='middle'; ctx.fillText(lab,w-pr+7,ly);
}

/* ---------------- rendering: forward test ---------------- */
const LBL = {dist5:'Default · min 5 · all', dist5e3:'Min 5 · edge ≥3¢', dist10e3:'Min 10 · edge ≥3¢', dist12e3:'Min 12 · edge ≥3¢', fav5:'Control · market favorite', learn:'Self-learning · retunes daily'};
function renderForward(){
  const f = S.fwd; if (!f) return;
  const d = f.strategies.find(s=>s.id==='dist5');
  const net = d ? d.net : 0;
  $('fwd-net').textContent = d && d.trades ? smoney(net) : '$0.00'; $('fwd-net').className = 'bignum '+(net>=0?'up':'down');
  $('fwd-n').textContent = d ? nf(d.trades) : '0'; $('fwd-hit').textContent = d && d.trades ? pct(d.hit) : '—';
  $('fwd-avg').textContent = d && d.avg_net!=null ? cts(d.avg_net*100) : '—';
  const days = f.days_elapsed; const left = Math.max(0, f.goal_days - days);
  $('fwd-days').textContent = `day ${Math.min(days,f.goal_days).toFixed(1)} of ${f.goal_days} · ends ${new Date(f.goal_end_ts*1000).toLocaleDateString('en-US',{month:'short',day:'numeric'})}`;
  $('fwd-bar').style.width = Math.min(100, days/f.goal_days*100).toFixed(1)+'%';
  $('fwd-sub').textContent = d && d.trades ? `1 contract/trade · fees ${money(d.fees)} · started ${dayfmt(f.start_ts)} · ${f.coverage.windows_logged} windows logged` : `started ${dayfmt(f.start_ts)} — first result appears after the first window settles`;
  const row = s => `<tr class="${s.role==='default'?'def':(s.role==='control'?'ctl':(s.role==='learner'?'lrn':(s.role==='ta'?'ta':'')))}"><td>${LBL[s.id]||s.label}</td><td>${nf(s.trades)}</td><td>${s.trades?pct(s.hit,0):'—'}</td><td class="${s.net>=0?'up':'down'}">${s.trades?smoney(s.net):'—'}</td><td>${s.avg_net!=null?cts(s.avg_net*100):'—'}${s.ci95!=null?' <span class="mut">±'+(s.ci95*100).toFixed(1)+'</span>':''}</td><td class="${s.max_dd<0?'down':''}">${s.trades?money(s.max_dd):'—'}</td></tr>`;
  $('tbl-fwd').innerHTML = '<tr><th>STRATEGY</th><th>TRADES</th><th>HIT</th><th>NET</th><th>AVG/TRADE ±95%</th><th>MAX DD</th></tr>' + f.strategies.map(row).join('');
  $('fwd-evidence').innerHTML = `<b>Reading it:</b> ${f.evidence} Go-live bar you set: profitable after ~2 weeks. Compare against the <i>control</i> (just buy the favorite) and the ± interval — a few dollars of luck either way is noise.`;
  $('fwd-note').textContent = `Forward-only: rules frozen at start (hash ${f.strategies_sha256}), only windows that opened after ${dayfmt(f.start_ts)} count, log is append-only + hash-chained (head ${f.chain_head||'—'}). ${f.coverage.missed? f.coverage.missed+' listed window(s) not logged yet. ':''}${f.assumptions}`;
  drawFwd(); renderLearner(); renderTA(); renderHealth(); renderReality();
}
const pidShort = p => p ? `${p.model==='fav'?'favorite':'dist'} @${p.minute} · ${p.min_edge==null?'all':'≥'+Math.round(p.min_edge*100)+'¢'}` : '—';
const pidText = p => p ? `${p.model==='fav'?'market favorite':'distance model'} @ minute ${p.minute}${p.min_edge==null?' · every window':' · edge ≥ '+Math.round(p.min_edge*100)+'¢'}` : '—';
function renderLearner(){
  const f = S.fwd; if (!f || !f.learner) { $('learn').style.display='none'; return; } $('learn').style.display='';
  const L = f.learner, cur = L.current, st = f.strategies.find(s=>s.id==='learn');
  if (!cur) { $('learn-params').textContent='waiting for first retune…'; return; }
  $('learn-params').innerHTML = pidText(cur.params) + (cur.fallback ? '<span class="fb">FALLBACK</span>' : '');
  $('learn-when').textContent = `retuned ${dayfmt(cur.chosen_ts)}`;
  const sm = cur.sample || {};
  $('learn-sub').textContent = `${cur.reason}. Tuning sample: ${nf(sm.windows)} windows, best set had ${nf(sm.trades)} trades, ${smoney(sm.net)} in-sample (hindsight — not a forward result).`;
  const started = L.started && st;
  $('learn-net').textContent = started && st.trades ? smoney(st.net) : (L.started ? '$0.00' : '—'); $('learn-net').className = 'num '+(st && st.net>=0?'up':'down');
  $('learn-n').textContent = started ? nf(st.trades) : '—'; $('learn-hit').textContent = started && st.trades ? pct(st.hit,0) : '—';
  const hist = (L.history||[]).slice().reverse();
  $('tbl-learn').innerHTML = '<tr><th>DATE</th><th>PARAMS</th><th>TRADES*</th><th>NET*</th></tr>' + hist.map(h=>`<tr><td>${h.date}</td><td>${pidShort(h.params)}${h.fallback?' (fb)':''}</td><td>${nf(h.sample&&h.sample.trades)}</td><td class="${h.sample&&h.sample.net>=0?'up':'down'}">${h.sample?smoney(h.sample.net):'—'}</td></tr>`).join('');
  const w = L.walk_forward;
  $('learn-wf').innerHTML = w ? `<b>Backtest, walk-forward (reference only, not forward):</b> over ${w.days} days (${w.from} → ${w.to}) retuning each day on the prior ${w.lookback_days} days, this learner would have made <b>${smoney(w.net)}</b> on ${nf(w.trades)} trades (hit ${pct(w.hit,0)}). Same period, fixed rules: default ${smoney(w.same_period_baselines_net.dist5)}, min-10/3¢ ${smoney(w.same_period_baselines_net.dist10e3)}, favorite ${smoney(w.same_period_baselines_net.fav5)}.` : 'Walk-forward backtest appears after the first daily run.';
  $('learn-note').textContent = `Forward-only from ${L.start_ts?dayfmt(L.start_ts):'—'}. Parameters are re-picked once per ET day using only windows that had settled before the retune (min ${L.spec.min_trades} trades else fallback ${pidText(L.spec.fallback)}). Every trade is logged with the params used. *TUNE NET is in-sample hindsight. ${L.n_retunes} retune(s) so far.`;
}
function renderHealth(){
  const f = S.fwd; if (!f) return;
  const h = f.health || {}, cov = f.coverage || {}, age = nowS() - (f.generated_ts||0);
  let st = h.status || 'ok', issues = (h.issues||[]).slice();
  if (age > 45*60) { st = 'bad'; issues.unshift(`No recorder run for ${ago(age)}. GitHub's own schedule only fires every few hours here and the box poller only runs while the box is awake - results back-fill on the next run, but this page is behind.`); }
  else if (age > 20*60 && st === 'ok') { st = 'warn'; issues.unshift(`Last recorder run ${ago(age)} ago (normally every ~10 min).`); }
  const chip = $('hl-status'); chip.className = 'hl-chip ' + st; chip.textContent = {ok:'OK', warn:'CHECK', bad:'PROBLEM'}[st] || st;
  const ev = h.runs_24h_by_event || {}, evs = Object.entries(ev).map(([k,v])=>`${k==='workflow_dispatch'?'box poller/manual':k} ${v}`).join(', ');
  const gap = h.max_gap_24h_min!=null ? `${Math.floor(h.max_gap_24h_min/60)}h${pad(h.max_gap_24h_min%60)}m` : '—';
  const listed = cov.listed_settled!=null ? `${nf(cov.windows_logged)} of ${nf(cov.listed_settled)} windows Kalshi listed are logged${cov.not_listed?` (${cov.not_listed} slot${cov.not_listed>1?'s':''} had no market - Kalshi's Thursday maintenance)`:''}` : `${nf(cov.windows_logged)} of ${nf(cov.windows_elapsed)} windows logged`;
  $('hl-body').innerHTML = `Data <b>${ago(age)}</b> old · runs in last 24h: <b>${h.runs_24h ?? '—'}</b>${evs?` (${evs})`:''} · longest gap <b>${gap}</b><br>`+
    `Coverage: <b>${listed}</b>${h.median_log_lag_24h_min!=null?` · windows logged ~${h.median_log_lag_24h_min} min after they settle (median, 24h)`:''}<br>`+
    `Nightly job: ${h.daily_ran_today?`<b>ran today</b> ${h.last_daily_ts?hhmm(h.last_daily_ts):''}${h.last_daily_secs!=null?` (${h.last_daily_secs}s)`:''}`:'<b>not yet today</b>'} · learner retune ${h.learn_retuned_today?'✓':'—'} · TA fit ${h.ta_fitted_today?'✓':'—'}`+
    issues.map(t=>`<div class="iss ${st==='bad'?'bad':''}">${t}</div>`).join('');
}
function renderReality(){
  const f = S.fwd; if (!f) return;
  const rs = f.strategies.filter(s=>s.reality && s.trades);
  if (!rs.length) { $('fwd-real').innerHTML=''; return; }
  $('fwd-real').innerHTML = `<div class="cap">REALITY CHECK · same trades, re-priced</div><table><tr><th>STRATEGY</th><th>LOGGED</th><th>FILL 1 MIN LATER</th><th>EXACT FEE</th></tr>`+
    rs.map(s=>{ const r=s.reality, cls=v=>v>=0?'up':'down';
      return `<tr><td>${s.id}</td><td class="${cls(r.net_logged_same)}">${smoney(r.net_logged_same)}<span class="mut sm"> ${r.n}</span></td><td class="${cls(r.net_fill_1min_later)}">${smoney(r.net_fill_1min_later)}</td><td class="${cls(r.net_exact_fee)}">${smoney(r.net_exact_fee)}</td></tr>`; }).join('')+
    `</table><div class="mut sm" style="white-space:normal;margin-top:4px">Fill 1 min later = bought at the ask one minute after the decision (a slow order). Exact fee = Kalshi's formula rounded to 1/100¢ (direct accounts) instead of the whole cent we charge. Separate view - the logged results above are never edited.</div>`;
}
function renderReview(){
  const R = S.review; if (!R) return;
  $('review').style.display='';
  $('rv-when').textContent = R.date_label;
  $('rv-verdict').innerHTML = `<b>Bottom line:</b> ${R.verdict}`;
  $('rv-list').innerHTML = R.findings.map((x,i)=>`<div class="rv"><span class="sev ${x.severity}">${x.severity.toUpperCase()}</span><span class="t">${i+1}. ${x.title}</span><div>${x.evidence}</div><div class="imp">P&amp;L impact: ${x.impact}</div>${x.fix?`<div class="fix">Done: ${x.fix}</div>`:''}</div>`).join('');
  const t = R.research;
  $('tbl-rv').innerHTML = '<tr><th>RULE</th><th>TRADES</th><th>NET</th><th>1 MIN LATER</th><th>LAST 21D</th><th>PASS</th></tr>' + t.rows.map(r=>`<tr class="${r.candidate?'pick':'ctl'}"><td>${r.id}</td><td>${nf(r.trades)}</td><td class="${r.net>=0?'up':'down'}">${smoney(r.net)}</td><td class="${r.net1>=0?'up':'down'}">${smoney(r.net1)}</td><td class="${r.hold>=0?'up':'down'}">${smoney(r.hold)}</td><td>${r.candidate?(r.passes?'yes':'no'):'—'}</td></tr>`).join('');
  $('rv-note').textContent = t.note;
}
function renderHourly(){
  const H = S.hourly, R = S.hrref; if (!H) return;
  $('hourly').style.display='';
  const start = Math.min(...H.strategies.map(s=>s.start_ts||1e12));
  $('hr-when').textContent = `since ${dayfmt(start)}`;
  $('hr-intro').innerHTML = `<b>Pre-registered forward test.</b> 30 min before each hourly Bitcoin market closes, buy 1 NO at the ask in every strike whose YES ask is 20–40¢ (second id: only the strike closest to 30¢). Hold to Kalshi's result, exact fees. Wins are small (≈+26¢), losses big (≈−72¢) and the backtest edge is only a few cents per trade, so this is <b>not</b> a big-swing strategy. Rule written and committed before the first decision (${dayfmt(start)}).`;
  const c = v => v>=0?'up':'down';
  $('hr-cards').innerHTML = H.strategies.map(s=>{
    const p = s.profile, q = s.profile_1min;
    const few = !p.events || p.events < 10;
    const ci = p.ci95 && !few ? `${cts(p.ci95[0]*100)} … ${cts(p.ci95[1]*100)}` : (p.trades? 'too few events (<10)' : '—');
    return `<div class="tacard"><div class="hd"><span class="nm">${s.label} <span class="mut sm">(${s.id})</span></span><span class="big ${c(p.net)}">${p.trades?smoney(p.net):'$0.00'}</span></div>
      <div class="row"><span>trades <b>${nf(p.trades)}</b></span><span>events <b>${nf(s.events_logged)}</b></span><span>no-trade hours <b>${nf(s.events_no_trade)}</b></span></div>
      ${p.trades?`<div class="row"><span>hit <b>${pct(p.hit,0)}</b> <span class="mut sm">need ${pct(p.be_hit,0)}</span></span><span>win <b class="up">+${(p.avg_win*100).toFixed(0)}¢</b></span><span>loss <b class="down">−${(p.avg_loss*100).toFixed(0)}¢</b></span></div>
      <div class="row"><span>avg/trade <b class="${c(p.mean)}">${cts(p.mean*100)}</b></span><span>max drawdown <b class="down">${smoney(p.max_dd)}</b></span><span>worst streak <b>${p.streak}</b></span></div>
      <div class="why">95% CI of avg/trade, errors clustered by hourly event: <b>${ci}</b>. At the +1 min fill: ${q.trades?smoney(q.net)+' on '+q.trades+' trades':'—'}.</div>
      <div class="why">Last trades: ${s.recent.slice(-4).map(r=>`${(r.ticker||'').split('-T')[1]} NO@${(r.entry*100).toFixed(0)}¢ <b class="${c(r.net)}">${smoney(r.net)}</b>`).join(' · ')}</div>`:'<div class="why">No trade yet — waiting for the first decision (30 min before an hourly close).</div>'}
    </div>`; }).join('');
  if (R) {
    const rows = [];
    for (const [per, lab] of [['pre','Oct 9–Nov 17'],['hold','last 21 d']]) for (const id of ['hr_no2040','hr_no2040_1pe']) {
      const a = R[per][id].logged_fill, b = R[per][id].plus1min_fill;
      rows.push(`<tr><td>${id.replace('hr_no2040','NO 20–40').replace('_1pe',' · 1/event')}<br><span class="mut sm">${lab}</span></td><td>${nf(a.trades)}<br><span class="mut sm">${nf(a.events)} ev</span></td><td>${pct(a.hit,0)}<br><span class="mut sm">need ${pct(a.be_hit,0)}</span></td><td>+${(a.avg_win*100).toFixed(0)}¢<br><span class="mut sm">−${(a.avg_loss*100).toFixed(0)}¢</span></td><td class="${c(a.net)}">${smoney(a.net)}<br><span class="mut sm ${c(b.net)}">${smoney(b.net)}</span></td><td>${ciTxt(a.ci95)}<br><span class="mut sm">dd ${smoney(a.max_dd,0)} · streak ${a.streak}</span></td></tr>`);
    }
    $('tbl-hr').innerHTML = '<tr><th>RULE / PERIOD</th><th>TRADES</th><th>HIT</th><th>WIN<br>LOSS</th><th>NET<br>+1 MIN</th><th>CI/TRADE<br>(clustered)</th></tr>' + rows.join('');
  }
  const lv = H.live_captures ? `Live-quote snapshots: ${H.live_captures} (median ${H.live_median_lag_s}s after the decision)${H.strategies[0].live_n?`; live NO ask vs candle replay averaged ${H.strategies[0].live_vs_candle_no_ask_gap_c>=0?'+':''}${H.strategies[0].live_vs_candle_no_ask_gap_c}¢ over ${H.strategies[0].live_n} trades.`:'.'} ` : '';
  $('hr-note').textContent = `${lv}BACKTEST rows come from Kalshi candles Oct 9–Dec 8, 2026 using this exact rule. The idea was found in that same data after 9 pre-registered ideas failed, so the backtest is in-sample for it; only the forward numbers above are evidence. Events have several correlated strikes, hence event-clustered CIs. Expect roughly 3–4 weeks before the CI can separate a ~2¢ edge from zero. Quotes are 1-minute candle closes, not a live order book.`;
}
function renderSwing(){
  const R = S.swing; if (!R) return;
  $('swing').style.display='';
  $('sw-when').textContent = `${R.oos_from} → ${R.oos_to}`;
  $('sw-verdict').innerHTML = `<b>Bottom line:</b> ${R.verdict}`;
  const c = v => v>=0?'up':'down';
  $('tbl-sw').innerHTML = '<tr><th>IDEA</th><th>TRADES<br>HIT</th><th>WIN / LOSS<br>AVG</th><th>NET<br>+1 MIN</th><th>LAST 21D</th><th>$100<br>KELLY</th><th>PASS</th></tr>' +
    R.rows.map(r=>`<tr class="${r.passes?'pick':''}"><td>${r.name.replace(/_/g," ")}</td><td>${nf(r.trades)}${r.trades?'<br><span class="mut sm">'+pct(r.hit,0)+' (need '+pct(r.be,0)+')</span>':''}</td>`+
      `<td>${r.trades?'+'+(r.avg_win*100).toFixed(0)+'¢<br><span class="mut sm">−'+(r.avg_loss*100).toFixed(0)+'¢</span>':'—'}</td>`+
      `<td class="${c(r.net)}">${r.trades?smoney(r.net):'—'}<br><span class="mut sm ${c(r.net1)}">${r.trades?smoney(r.net1):''}</span></td>`+
      `<td class="${c(r.hold)}">${r.hold_n?smoney(r.hold):'—'}<br><span class="mut sm">${r.hold_n?r.hold_n+' tr':''}</span></td>`+
      `<td class="${c(r.kelly-100)}">${r.trades?'$'+r.kelly.toFixed(0):'—'}</td><td>${r.passes?'yes':'no'}</td></tr>`).join('');
  $('sw-note').textContent = R.note;
  $('sw-info').innerHTML = R.rows.map(r=>`<p><b>${r.name}.</b> ${r.info}</p>`).join('');
}
const ciTxt = c => c ? `${cts(c[0]*100)}…${cts(c[1]*100)}` : '—';
function renderTA(){
  const f = S.fwd, T = f && f.ta, R = S.tabt;
  if (T && T.strategies && T.strategies.length) {
    $('ta-fwd').style.display='';
    const cm = T.current_model;
    $('ta-when').textContent = cm ? `models fit ${dayfmt(cm.chosen_ts)}` : 'waiting for first nightly fit';
    $('ta-intro').textContent = `Forward paper bots chosen by the walk-forward research below (${T.research?('picked: '+(T.research.picked.join(', ')||'none')+' + the ensemble'):'research pending'}). Models are re-fit once per ET night on the prior ${cm&&cm.n_train?cm.n_train+' windows':'4 weeks'} that had already settled; every trade records the model date it used. Decision at minute 5, trade only if the model's probability beats the Kalshi ask by ≥3¢.`;
    const info = id => { const sg = R && R.signals.find(x=>x.id===(id==='ta_ens'?'ensemble':id.replace(/^ta_/,''))); return sg; };
    $('ta-cards').innerHTML = T.strategies.map(t => {
      const st = f.strategies.find(s=>s.id===t.id), r = info(t.id), started = !!t.start_ts;
      let model = '';
      if (cm) {
        if (t.kind==='ensemble') { const e = cm.ensemble||{}; model = e.abstain ? `<b style="color:var(--amber)">ABSTAINING today</b> — ${e.reason||''}` : `trading today (λ=${e.lam}; ${e.reason||''})${e.top_weights?' · strongest inputs: '+e.top_weights.slice(0,4).map(w=>w[0]+(w[1]>=0?'↑':'↓')).join(', '):''}`; }
        else { const g = (cm.signals||{})[t.signal]; model = g ? `tonight's fit: signal shifts P by ${(g.b>=0?'+':'')}${g.b.toFixed(2)} logit (${g.active} of ${g.n} training windows had the signal)${g.b<=0?' — currently NOT pointing the right way, so it will rarely trade':''}` : 'no fit yet'; }
      }
      const bt = r ? `Backtest (walk-forward OOS): ${nf(r.full.trades)} trades, ${smoney(r.full.net)}, holdout ${smoney(r.holdout.net)}` : '';
      return `<div class="tacard"><div class="hd"><span class="nm">${t.label}</span><span class="big ${st&&st.net<0?'down':'up'}">${st&&st.trades?smoney(st.net):(started?'$0.00':'—')}</span></div>
        <div class="row"><span>trades <b>${st?nf(st.trades):'—'}</b></span><span>hit <b>${st&&st.trades?pct(st.hit,0):'—'}</b></span><span>since <b>${started?dayfmt(t.start_ts):'—'}</b></span></div>
        <div class="why">${r?r.info:''}</div><div class="why">${model}</div><div class="why">${bt}</div></div>`; }).join('');
  }
  if (!R) return;
  $('ta-bt').style.display='';
  $('ta-bt-sub').textContent = `${R.oos_from} → ${R.oos_to} · ${nf(R.windows)} windows`;
  const fv = R.fav5.full;
  const row = r => `<tr class="${R.picked.includes(r.id)||r.id==='ensemble'?'pick':''}"><td>${r.title}${R.picked.includes(r.id)?' ★':''}</td><td>${nf(r.full.trades)}${r.full.trades?'<br><span class="mut sm">'+pct(r.full.hit,0)+' hit</span>':''}</td><td class="${r.full.net>=0?'up':'down'}">${r.full.trades?smoney(r.full.net):'—'}</td><td>${r.full.avg!=null?cts(r.full.avg*100)+'<br><span class="mut sm">'+ciTxt(r.full.ci95)+'</span>':'<span class="mut sm">never ≥3¢ edge</span>'}</td><td class="${r.holdout.net>=0?'up':'down'}">${r.holdout.trades?smoney(r.holdout.net)+'<br><span class="mut sm">'+r.holdout.trades+' tr</span>':'—'}</td><td>${r.full.trades?(r.beats_fav5?'yes':'no'):'—'}</td></tr>`;
  $('tbl-ta').innerHTML = '<tr><th>SIGNAL</th><th>TRADES</th><th>NET</th><th>AVG<br>95% CI</th><th>LAST 21D</th><th>&gt;FAV</th></tr>' + R.signals.map(row).join('') +
    `<tr class="ctl"><td>Control: market favorite</td><td>${nf(fv.trades)}<br><span class="mut sm">${pct(fv.hit,0)} hit</span></td><td class="${fv.net>=0?'up':'down'}">${smoney(fv.net)}</td><td>${cts(fv.avg*100)}<br><span class="mut sm">${ciTxt(fv.ci95)}</span></td><td>${smoney(R.fav5.holdout.net)}</td><td>—</td></tr>`;
  $('ta-mt').innerHTML = `<b>Luck check:</b> ${R.multiple_testing} ${R.signals.some(x=>x.bonf_positive)?'Signals passing the Bonferroni bar: '+R.signals.filter(x=>x.bonf_positive).map(x=>x.title).join(', ')+'.':'<b>None pass the Bonferroni bar.</b>'} ★ = sent to the forward test (${R.pick_rule}). Ensemble abstained on ${R.ensemble_abstain_days} of ${R.oos_days} days.`;
  $('ta-method').textContent = `${R.method} Holdout = the last ${R.holdout_days} days (from ${R.holdout_from}). Backtest only — the forward test above is what counts.`;
  $('ta-info').innerHTML = R.signals.map(r=>`<p><b>${r.title}.</b> ${r.info}</p>`).join('');
}
function lineChart(cv, series, o={}){
  const {ctx,w,h}=setup(cv); const pl=o.pl||40, pr=6, pt=8, pb=18; let xs=[],ys=[]; series.forEach(s=>s.pts.forEach(p=>{xs.push(p[0]);ys.push(p[1]);}));
  if(!xs.length){ctx.fillStyle=C.muted;ctx.font=font(12);ctx.fillText(o.empty||'no data yet',12,24);return;}
  let x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(0,...ys),y1=Math.max(0,...ys); if(x1===x0)x1=x0+1; if(y1-y0<1){y1+=.5;y0-=.5;} const m=(y1-y0)*.1;y0-=m;y1+=m;
  const X=t=>pl+(t-x0)/(x1-x0)*(w-pl-pr),Y=v=>pt+(1-(v-y0)/(y1-y0))*(h-pt-pb);
  ctx.font=font(9.5);ctx.textAlign='right';ctx.textBaseline='middle';
  for(let i=0;i<=4;i++){const v=y0+(y1-y0)*i/4;ctx.fillStyle=C.dim;ctx.fillText(smoney(v,0),pl-4,Y(v));ctx.strokeStyle='rgba(255,255,255,.05)';ctx.beginPath();ctx.moveTo(pl,Y(v));ctx.lineTo(w-pr,Y(v));ctx.stroke();}
  ctx.strokeStyle='rgba(255,255,255,.3)';ctx.beginPath();ctx.moveTo(pl,Y(0));ctx.lineTo(w-pr,Y(0));ctx.stroke();
  ctx.textAlign='center';ctx.textBaseline='top';ctx.fillStyle=C.dim;[0,.5,1].forEach(f=>{const t=x0+(x1-x0)*f;const d=new Date(t*1000);ctx.fillText(`${d.getMonth()+1}/${d.getDate()}`,Math.min(w-14,Math.max(pl+8,X(t))),h-pb+4);});
  series.forEach(s=>{ctx.beginPath();s.pts.forEach((p,i)=>{const x=X(p[0]),y=Y(p[1]);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.strokeStyle=s.color;ctx.lineWidth=s.w||1.4;ctx.globalAlpha=s.a||1;ctx.stroke();ctx.globalAlpha=1;
    if(s.pts.length===1){ctx.fillStyle=s.color;ctx.beginPath();ctx.arc(X(s.pts[0][0]),Y(s.pts[0][1]),3,0,7);ctx.fill();}});
  ctx.lineWidth=1;let ly=pt+7;ctx.textBaseline='middle';series.forEach(s=>{const lab=`${s.name} ${smoney(s.pts[s.pts.length-1][1],0)}`;ctx.font=font(9.5);const tw=ctx.measureText(lab).width;ctx.fillStyle=s.color;ctx.fillRect(w-pr-tw-17,ly-4,8,8);ctx.fillStyle=C.muted;ctx.textAlign='left';ctx.fillText(lab,w-pr-tw-6,ly);ly+=12;});
}
function drawFwd(){
  const f=S.fwd; if(!f) return; const colors={dist5:C.teal,dist5e3:C.green,dist10e3:C.amber,dist12e3:C.purple,fav5:C.dim,learn:C.blue}; const extra=['#ff9fd2','#f2e86d','#8ef0ff','#ffa37a']; f.strategies.filter(s=>!colors[s.id]).forEach((s,i)=>colors[s.id]=extra[i%extra.length]);
  lineChart($('c-fwd'), f.strategies.map(s=>({name:s.id,color:colors[s.id],w:s.id==='dist5'||s.id==='learn'?2.4:1.3,a:s.id==='fav5'?.8:1,pts:(f.curves[s.id]||[]).length?f.curves[s.id]:[[f.start_ts,0]]})),{empty:'first windows settle soon…'});
}

/* ---------------- results grid ---------------- */
function renderResults(){
  const r=S.recent; if(!r) return; const rows=r.rows.slice(0,35); $('res-n').textContent=rows.length;
  $('rgrid').innerHTML = rows.map(x=>{
    const up=x.r==='yes', big = x.ent!=null ? Math.round(x.ent*100)+'¢' : (x.yo!=null?Math.round(x.yo*100)+'¢':'—'); const pnl = x.net==null?'—':smoney(x.net);
    const hit = x.win==null?'':(x.win?'<span class="ck up">✓</span>':'<span class="ck down">✗</span>');
    const tip=`${x.t}\ntarget ${x.k?money(x.k):'—'} → final ${x.f?money(x.f):'—'}${x.side?`\ndefault call ${x.side==='YES'?'UP':'DOWN'} @ ${cents(x.ent)}`:''}${x.src==='forward'?'\nFORWARD logged':'\nreplayed'}`;
    return `<div class="rt ${up?'u':'d'} ${x.src==='forward'?'fw':''}" title="${tip}"><div class="t"><span>${hhmm(x.o)}</span><i>${up?'▲':'▼'}</i></div><div class="c">${big}</div><div class="p ${x.net==null?'':(x.net>=0?'w':'l')}">${pnl}</div>${hit}</div>`; }).join('');
}

/* ---------------- backtest ---------------- */
function drawCal(){
  const b=S.bt; const {ctx,w,h}=setup($('c-cal')); if(!b) return; const pl=30,pb=20,pt=8,pr=8,X=v=>pl+v*(w-pl-pr),Y=v=>pt+(1-v)*(h-pt-pb);
  ctx.font=font(9.5);ctx.fillStyle=C.dim;ctx.textAlign='right';ctx.textBaseline='middle';[0,.5,1].forEach(v=>{ctx.fillText(v*100+'%',pl-4,Y(v));ctx.strokeStyle='rgba(255,255,255,.06)';ctx.beginPath();ctx.moveTo(pl,Y(v));ctx.lineTo(w-pr,Y(v));ctx.stroke();});
  ctx.textAlign='center';ctx.textBaseline='top';[0,.5,1].forEach(v=>ctx.fillText(v*100+'%',X(v),h-pb+4));
  ctx.strokeStyle='rgba(255,255,255,.3)';ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(X(0),Y(0));ctx.lineTo(X(1),Y(1));ctx.stroke();ctx.setLineDash([]);
  const plot=(arr,col)=>{ctx.strokeStyle=col;ctx.fillStyle=col;ctx.lineWidth=1.5;ctx.beginPath();arr.forEach((p,i)=>{const x=X(p.pred),y=Y(p.real);i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();arr.forEach(p=>{ctx.beginPath();ctx.arc(X(p.pred),Y(p.real),Math.max(2,Math.min(4.5,Math.sqrt(p.n)/5)),0,7);ctx.fill();});};
  plot(b.calib_market,C.amber);plot(b.calib_model,C.teal);
  ctx.textAlign='left';ctx.textBaseline='middle';ctx.fillStyle=C.amber;ctx.fillRect(pl+8,pt+6,8,8);ctx.fillStyle=C.muted;ctx.fillText('market',pl+20,pt+10);ctx.fillStyle=C.teal;ctx.fillRect(pl+8,pt+20,8,8);ctx.fillStyle=C.muted;ctx.fillText('model',pl+20,pt+24);
}
function renderBacktest(){
  const b=S.bt; if(!b) return; const col={dist:C.teal,mom:C.blue,blend:C.purple};
  lineChart($('c-pnl'), b.models.map(m=>({name:m.model,color:col[m.model],w:m.model==='dist'?2.2:1.2,pts:b.curves[m.model]||[]})).filter(s=>s.pts.length));
  drawCal();
  const d=t=>{const x=new Date(t*1000);return `${x.getMonth()+1}/${x.getDate()}`;};
  $('bt-sub').textContent=`${nf(b.n)} windows · ${d(b.first)}–${d(b.last)} · decision at min ${b.minute}`;
  const row=m=>`<tr class="${m.model===b.primary?'def':''}"><td>${m.label}</td><td>${nf(m.n)}</td><td>${pct(m.hit)}</td><td class="${m.net>=0?'up':'down'}">${smoney(m.net,0)}</td><td>${cts(m.avg_net*100)}</td><td>${m.edge_n?nf(m.edge_n)+' · '+smoney(m.edge_net,0):'—'}</td></tr>`;
  $('tbl-bt').innerHTML='<tr><th>MODEL</th><th>CALLS</th><th>HIT</th><th>NET</th><th>/CALL</th><th>EDGE≥3¢ n·net</th></tr>'+b.models.map(row).join('')+`<tr class="ctl"><td>Market favorite</td><td>${nf(b.n)}</td><td>${pct(b.models[0].mkt_hit)}</td><td colspan="3" class="mut" style="text-align:right">Brier: market ${(b.market_brier*100).toFixed(2)} · model ${(b.model_brier*100).toFixed(2)} · coin 25.00</td></tr>`;
  $('tbl-sens').innerHTML='<tr><th>DECISION AT</th><th>CALLS</th><th>MODEL HIT</th><th>MKT FAV HIT</th><th>NET</th><th>/CALL</th></tr>'+b.sensitivity.map(s=>`<tr class="${s.minute===b.minute?'def':''}"><td>minute ${s.minute}</td><td>${nf(s.n)}</td><td>${pct(s.hit)}</td><td>${pct(s.mkt_hit)}</td><td class="${s.net>=0?'up':'down'}">${smoney(s.net,0)}</td><td>${cts(s.avg_net*100)}</td></tr>`).join('');
}

/* ---------------- patterns ---------------- */
const DOW=['Mon','Tue','Wed','Thu','Fri','Sat','Sun']; let ringGeo=null;
function drawRing(){
  const p=S.pat; const {ctx,w,h}=setup($('c-ring')); if(!p) return; const cx=w/2,cy=h/2,R=Math.min(w,h)/2-13,r0=R*.22,gap=(R-r0)/7; ringGeo={cx,cy,R,r0,gap};
  ctx.font=font(10);ctx.textAlign='center';ctx.textBaseline='middle';
  for(let k=0;k<7;k++){ctx.strokeStyle='rgba(255,255,255,.07)';ctx.beginPath();ctx.arc(cx,cy,r0+gap*(7-k-.5),0,7);ctx.stroke();}
  [0,6,12,18].forEach(hr=>{const a=hr/24*Math.PI*2-Math.PI/2;ctx.fillStyle=C.muted;ctx.fillText(pad(hr),cx+Math.cos(a)*(R+8),cy+Math.sin(a)*(R+8));});
  for(let k=0;k<7;k++){const base=r0+gap*(7-k-.5);for(let s=0;s<96;s++){const [up,n]=p.grid[k][s];if(!n)continue;const dev=up/n-.5,a=(s+.5)/96*Math.PI*2-Math.PI/2,len=Math.min(gap*.48,Math.abs(dev)/.14*gap*.48),dir=dev>=0?1:-1,sig=Math.min(1,Math.abs(dev)/(1.96*.5/Math.sqrt(n)));
    ctx.strokeStyle=dev>=0?`rgba(55,217,140,${.35+.65*sig})`:`rgba(255,77,94,${.35+.65*sig})`;ctx.lineWidth=2.2;ctx.beginPath();ctx.moveTo(cx+Math.cos(a)*base,cy+Math.sin(a)*base);ctx.lineTo(cx+Math.cos(a)*(base+dir*Math.max(1.5,len)),cy+Math.sin(a)*(base+dir*Math.max(1.5,len)));ctx.stroke();}}
  // "now" in the table's timezone (America/New_York)
  const parts=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',weekday:'short',hour:'numeric',minute:'numeric',hour12:false}).formatToParts(new Date()); const g=t=>parts.find(x=>x.type===t).value;
  const dow=DOW.indexOf(g('weekday')), slot=(+g('hour')%24)*4+Math.floor(+g('minute')/15);
  if(dow>=0){const a=(slot+.5)/96*Math.PI*2-Math.PI/2,rr=r0+gap*(7-dow-.5);ctx.fillStyle=C.amber;ctx.shadowColor=C.amber;ctx.shadowBlur=8;ctx.beginPath();ctx.arc(cx+Math.cos(a)*rr,cy+Math.sin(a)*rr,4.5,0,7);ctx.fill();ctx.shadowBlur=0;}
}
function barChart(cv,labels,rates,ns,range){
  const {ctx,w,h}=setup(cv); const pl=30,pb=15,pt=4,bw=(w-pl-4)/labels.length,y0=pt+(h-pt-pb)/2,Y=r=>y0-(r-.5)/range*((h-pt-pb)/2);
  ctx.font=font(9);ctx.textBaseline='middle';ctx.textAlign='right';ctx.fillStyle=C.dim;[.5-range,.5,.5+range].forEach(v=>{ctx.fillText((v*100).toFixed(0)+'%',pl-4,Y(v));ctx.strokeStyle=v===.5?'rgba(255,255,255,.25)':'rgba(255,255,255,.06)';ctx.beginPath();ctx.moveTo(pl,Y(v));ctx.lineTo(w,Y(v));ctx.stroke();});
  const med=[...ns].filter(x=>x>0).sort((a,b)=>a-b)[Math.floor(ns.length/2)]||1,ci=1.96*.5/Math.sqrt(med);ctx.fillStyle='rgba(255,255,255,.05)';ctx.fillRect(pl,Y(.5+ci),w-pl,Y(.5-ci)-Y(.5+ci));
  rates.forEach((r,i)=>{if(r==null)return;const x=pl+i*bw+bw*.16,ww=bw*.68,top=Math.min(Y(r),y0);ctx.fillStyle=r>=.5?C.green:C.red;ctx.globalAlpha=.85;ctx.fillRect(x,top,ww,Math.max(1,Math.abs(Y(r)-y0)));ctx.globalAlpha=1;});
  ctx.fillStyle=C.muted;ctx.textAlign='center';ctx.textBaseline='top';labels.forEach((l,i)=>{if(labels.length>12&&i%3)return;ctx.fillText(l,pl+i*bw+bw/2,h-pb+2);}); return {ci,med};
}
function renderPatterns(){
  const p=S.pat; if(!p) return; drawRing();
  const hr=barChart($('c-hour'),p.by_hour.map((_,i)=>pad(i)),p.by_hour.map(([u,n])=>n?u/n:null),p.by_hour.map(x=>x[1]),.06);
  barChart($('c-dow'),DOW,p.by_dow.map(([u,n])=>n?u/n:null),p.by_dow.map(x=>x[1]),.06);
  $('hour-note').textContent=`(±${(hr.ci*100).toFixed(1)}% = fair-coin noise, ${p.tz})`; $('pat-sub').textContent=`${nf(p.by_dow.reduce((a,x)=>a+x[1],0))} windows · ${p.tz}`;
}
const rw=$('c-ring').parentElement, tip=$('ring-tip');
function ringHover(e){ if(!ringGeo||!S.pat) return; const t=e.touches?e.touches[0]:e, rc=$('c-ring').getBoundingClientRect(), x=t.clientX-rc.left-ringGeo.cx, y=t.clientY-rc.top-ringGeo.cy, r=Math.hypot(x,y);
  if(r<ringGeo.r0||r>ringGeo.R){tip.style.display='none';return;} const k=6-Math.floor((r-ringGeo.r0)/ringGeo.gap),ang=(Math.atan2(y,x)+Math.PI/2+Math.PI*2)%(Math.PI*2),s=Math.floor(ang/(Math.PI*2)*96); if(k<0||k>6)return;
  const [u,n]=S.pat.grid[k][s]; tip.style.display='block'; tip.style.left=Math.min(t.clientX-rc.left+10,rc.width-170)+'px'; tip.style.top=Math.max(0,t.clientY-rc.top-30)+'px'; tip.textContent=`${DOW[k]} ${pad(Math.floor(s/4))}:${pad((s%4)*15)} · ${n?pct(u/n):'—'} up (n=${n})`; }
rw.addEventListener('mousemove',ringHover); rw.addEventListener('touchstart',ringHover,{passive:true}); rw.addEventListener('mouseleave',()=>tip.style.display='none');

/* ---------------- data loading ---------------- */
async function loadFast(){ // every ~60s: small files
  let [f,c,r] = await Promise.allSettled([jget(DATA+'forward/summary.json'), jget(DATA+'live/current.json'), jget(DATA+'history/recent.json')]);
  // raw.githubusercontent.com is a CDN and sometimes serves a copy that is many minutes old. If the data looks stale,
  // re-read the three small files through the GitHub API (CORS-enabled, ~60s cache; rate-limited, so at most every 5 min).
  const tsOf = x => x.status==='fulfilled' ? (x.value.generated_ts||x.value.snapshot_ts||0) : 0;
  const skew = Math.abs(tsOf(f) - tsOf(c));       // summary + snapshot are written by the same run: a big gap means the CDN served an old copy of one
  if ((nowS() - Math.max(tsOf(f), tsOf(c)) > 12*60 || (tsOf(f) && tsOf(c) && skew > 180)) && nowS() - (window.__apiTry||0) > 300) {
    window.__apiTry = nowS();
    const api = p => `https://api.github.com/repos/${REPO}/contents/${p}?ref=data`;
    const g = p => fetch(api(p), {headers:{Accept:'application/vnd.github.raw+json'}}).then(x => { if(!x.ok) throw new Error(x.status); return x.json(); });
    const [f2,c2,r2] = await Promise.allSettled([g('forward/summary.json'), g('live/current.json'), g('history/recent.json')]);
    if (tsOf(f2) > tsOf(f)) f = f2; if (tsOf(c2) > tsOf(c)) c = c2; if (r2.status==='fulfilled' && (r.status!=='fulfilled' || (r2.value.generated_ts||0) > (r.value.generated_ts||0))) r = r2;
  }
  try { S.hourly = await jget(DATA+'hourly/summary.json'); renderHourly(); } catch(e) { console.warn('hourly summary:', String(e)); }
  [f,c,r].forEach(x=>{ if(x.status==='rejected') console.warn('data fetch failed:', String(x.reason)); });
  if (f.status==='fulfilled') S.fwd=f.value; if (c.status==='fulfilled') S.cur=c.value; if (r.status==='fulfilled') S.recent=r.value;
  const gen = Math.max(S.fwd?S.fwd.generated_ts:0, S.cur?S.cur.snapshot_ts:0);
  $('fresh').textContent = gen ? `Actions data ${ago(nowS()-gen)} old` : 'data unavailable (offline?)';
  renderForward(); renderResults(); renderLive();
}
async function loadSlow(){ // history + backtest change daily
  const [b,p,tb,rv] = await Promise.allSettled([jget(DATA+'backtest/summary.json'), jget(DATA+'history/patterns.json'), jget(DATA+'ta/backtest.json'), jget('review.json')]);
  if (rv.status==='fulfilled'){ S.review=rv.value; renderReview(); }
  try { S.swing = await jget('swing.json'); renderSwing(); } catch(e) {}
  try { S.hrref = await jget('hourly_reference.json'); renderHourly(); } catch(e) {}
  if (tb.status==='fulfilled'){ S.tabt=tb.value; renderTA(); }
  if (b.status==='fulfilled'){ S.bt=b.value; renderBacktest(); } if (p.status==='fulfilled'){ S.pat=p.value; renderPatterns(); }
}
$('links').innerHTML = `<a href="https://github.com/${REPO}" target="_blank" rel="noopener">source &amp; README</a><a href="${DATA}forward/summary.json" target="_blank" rel="noopener">forward summary JSON</a><a href="https://github.com/${REPO}/actions" target="_blank" rel="noopener">Actions runs</a>`;
window.addEventListener('resize', () => { drawFwd(); drawLive(); renderBacktest(); renderPatterns(); });
loadFast(); loadSlow(); pollCandles(); pollPrices();
setInterval(loadFast, 60000); setInterval(loadSlow, 15*60000); setInterval(pollPrices, 4000); setInterval(pollCandles, 20000);
setInterval(() => { $('clock').textContent = hms(nowS()); const w=windowNow(); $('countdown').textContent = mmss(w.close-nowS()); }, 500);
if ('serviceWorker' in navigator && location.protocol==='https:') navigator.serviceWorker.register('sw.js').catch(()=>{});

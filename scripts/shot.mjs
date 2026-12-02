// Real-time headless mobile screenshot via CDP (Node >= 22, no deps).
// usage: node scripts/shot.mjs <url> <out.png> [width=390] [height=844] [waitSec=12] [fullpage=0] [freshProfile=1]
import { spawn } from 'node:child_process'; import fs from 'node:fs';
const [url, out, W='390', H='844', wait='12', full='0'] = process.argv.slice(2);
const port = 9300 + Math.floor(Math.random()*500), prof = fs.mkdtempSync('/tmp/shot-');
const chrome = spawn(process.env.CHROME || 'google-chrome', ['--headless=new','--no-sandbox','--disable-gpu','--hide-scrollbars','--disable-http2',`--remote-debugging-port=${port}`,`--user-data-dir=${prof}`,'about:blank'], {stdio:'ignore'});
const sleep = ms => new Promise(r => setTimeout(r, ms));
let tabs; for (let i=0;i<50;i++){ try { tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); if (tabs.length) break; } catch {} await sleep(200); }
const ws = new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
let id=0; const pend=new Map(); const logs=[];
ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) { pend.get(d.id)(d.result||d.error); pend.delete(d.id); }
  else if (d.method==='Runtime.consoleAPICalled') logs.push('console.'+d.params.type+': '+d.params.args.map(a=>a.value??a.description).join(' '));
  else if (d.method==='Runtime.exceptionThrown') logs.push('EXC: '+(d.params.exceptionDetails.exception?.description||d.params.exceptionDetails.text));
  else if (d.method==='Network.responseReceived' && (d.params.response.status>=400 || process.env.VERBOSE) && /raw.github/.test(d.params.response.url)) logs.push('HTTP '+d.params.response.status+' '+d.params.response.url+' sw='+d.params.response.fromServiceWorker+' ip='+d.params.response.remoteIPAddress+' '+JSON.stringify(d.params.response.headers).slice(0,300));
  else if (d.method==='Network.loadingFailed') logs.push('NETFAIL: '+d.params.errorText+' '+(d.params.blockedReason||'')); };
const send = (method, params={}) => new Promise(r => { const i=++id; pend.set(i,r); ws.send(JSON.stringify({id:i,method,params})); });
await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable');
await send('Emulation.setDeviceMetricsOverride',{width:+W,height:+H,deviceScaleFactor:2,mobile:true});
await send('Emulation.setUserAgentOverride',{userAgent:'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148'});
await send('Page.navigate',{url}); await sleep(+wait*1000);
if (full==='1'){ const h = (await send('Runtime.evaluate',{expression:'document.documentElement.scrollHeight',returnByValue:true})).result.value;
  await send('Emulation.setDeviceMetricsOverride',{width:+W,height:h,deviceScaleFactor:2,mobile:true}); await sleep(1500); }
const shot = await send('Page.captureScreenshot',{format:'png'}); fs.writeFileSync(out, Buffer.from(shot.data,'base64'));
const txt = (await send('Runtime.evaluate',{expression:"document.getElementById('fresh')&&document.getElementById('fresh').textContent",returnByValue:true})).result.value;
console.log('fresh label:', txt);
if (process.env.EVAL){ const r=await send('Runtime.evaluate',{expression:process.env.EVAL,awaitPromise:true,returnByValue:true}); console.log('EVAL:', JSON.stringify(r.result?.value ?? r)); } console.log(logs.join('\n')||'(no console errors)');
ws.close(); chrome.kill(); try{fs.rmSync(prof,{recursive:true,force:true,maxRetries:5})}catch{}; process.exit(0);

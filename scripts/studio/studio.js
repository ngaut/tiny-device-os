'use strict';
const by=id=>document.getElementById(id);
const write=(id,value)=>{if(by(id).textContent!==value)by(id).textContent=value};
const c=by('badge'), ctx=c.getContext('2d'), img=ctx.createImageData(360,360);
const control=by('allow'), keys=new Set();
let token, session, expires, mode, version=0, events=[], gesture=[], start, online=false, busy=false;
let frame='', authVersion=0, retryDelay=500;
let controlling = false;
const diagnostics = by('diagnostics');
try {
  diagnostics.open = localStorage.getItem('studio.diagnostics.open') === 'true';
} catch {}
diagnostics.ontoggle = () => {
  try { localStorage.setItem('studio.diagnostics.open', String(diagnostics.open)); } catch {}
};
const identity=browserIdentity().catch(()=>null);
const wait=t=>new Promise(r=>setTimeout(r,t));
function post(path, input=[]) {
  return fetch('/'+path,{method:'POST',credentials:'omit',signal:AbortSignal.timeout(12000),
    headers:{'X-Session':token,'X-Frame':frame,'X-Control':controlling?'on':'off'},body:JSON.stringify(input)});
}
function setControl(enabled) {
  controlling = enabled;
  gesture = [];
  start = null;
  control.setAttribute('aria-pressed', String(enabled));
  write('allow', enabled ? 'Stop badge control' : 'Enable badge control');
}

function clearScreen() {
  version++;
  frame = '';
  control.disabled = true;
  online = busy = false;
  setControl(false);
  events = [];
  keys.clear();
  img.data.fill(0);
  ctx.clearRect(0, 0, 360, 360);
  for (const value of document.querySelectorAll('[data-reading]')) value.textContent = '—';
  for (const note of document.querySelectorAll('[data-note]')) note.textContent = '';
  write('hint', '');
}

function select(source) {
  clearScreen();
  mode = source;
  const simulated = source === 'sim';
  by('layout').classList.toggle('single', simulated);
  by('details').hidden = simulated;
  if (simulated) events.push(['p', 0, 180, 180]);
  control.hidden = simulated || !session.control;
  by('home').hidden = !simulated;
  for (const name of ['usb','sim']) by(name).setAttribute('aria-pressed', source === name);
  write('status', simulated ? 'Offline simulator' : 'Connecting');
  write('placeholder', simulated ? 'Starting simulator…' : 'Waiting for badge…');
  write('connection', 'Reading badge over USB…');
  write('device', session.badge);
  if (simulated) write('hint', 'Click to tap, drag to swipe, or use the arrow keys to tilt.');
}

function gate(message, retry=true){
  authVersion++;
  clearScreen();
  session=null;
  by('access').open=false;
  by('access').hidden=true;
  by('workspace').hidden=true;by('gate').hidden=false;
  by('instructions').hidden=true;
  write('renew','Reconnect');write('reason',message);write('code','');by('renew').hidden=!retry;
}
function enter(grant){
  session=grant;
  expires=grant.trusted?Infinity:Date.now()+grant.seconds*1000;
  by('gate').hidden=true;by('workspace').hidden=false;write('code','');
  by('access').hidden=false;
  write('timer',grant.trusted?'Trusted browser':'Temporary access');
  write('permission',grant.control?'You can enable gesture control for this badge.':'This browser has view-only access.');
  write('lock',grant.trusted?'Forget browser':'Lock tab');
  select(mode || (by('offline').checked?'sim':'usb'));
}
async function connect(){
  gate('Checking browser…',false);
  const attempt=authVersion;
  token=hex(crypto.getRandomValues(new Uint8Array(32)));
  try{
    const id=await identity;
    if(attempt!==authVersion)return;
    if(id){
      const challenge=await post('challenge',[id.key]);
      if(challenge.ok){
        const proof=await id.sign(await challenge.text(),token);
        if(attempt!==authVersion)return;
        const response=await post('resume',[proof]);
        if(!response.ok)throw Error();
        const grant=await response.json();
        if(attempt===authVersion)enter(grant);
        return;
      }
      if(challenge.status!==403)throw Error();
    }
    if(attempt!==authVersion)return;
    const response=await post('pair',id?[id.key]:[]);
    if(!response.ok)throw Error();
    const code=await response.text();
    if(attempt!==authVersion)return;
    write('reason','Approve this browser');
    by('instructions').hidden=false;
    by('offline').checked=mode==='sim'||by('offline').checked;
    write('policy',id?
      'Choose trust to remember this browser until you forget it. Temporary access lasts 30 minutes.':
      'Browser storage is unavailable. Only temporary access is available for this tab.');
    write('code',code);
    const end=Date.now()+180000;
    while(attempt===authVersion){
      await wait(1200);
      if(attempt!==authVersion)return;
      const r=await post('session');
      if(r.ok){
        const grant=await r.json();
        if(attempt===authVersion){mode=null;enter(grant)}
        return;
      }
      if(![401,403].includes(r.status))throw Error();
      if(Date.now()>=end)break;
    }
    if(attempt===authVersion){gate('Approval ID expired');write('renew','Get a new ID')}
  }catch{
    if(attempt!==authVersion)return;
    gate('Studio unavailable · Retrying…',false);
    const current=authVersion;
    await wait(3000);
    if(current===authVersion)connect();
  }
}
by('renew').onclick=connect;
by('lock').onclick=async()=>{
  const trusted=session.trusted;
  if(trusted&&!confirm('Forget this browser? You’ll need Mac approval to reconnect.'))return;
  gate(trusted?'Forgetting this browser…':'Locking tab…',false);
  try{
    if(!(await post('lock')).ok)throw Error();
    gate(trusted?'Browser forgotten':'Tab locked');
  }catch{
    gate('Revocation unconfirmed. Open Approve Studio.command and type lock.');
  }
};
for(const id of ['usb','sim'])by(id).onclick=()=>select(id);
control.onclick = () => {
  if (!online || control.disabled || !session?.control || mode !== 'usb') return;
  setControl(!controlling);
  write('hint', controlling ? 'Gestures reach your badge when you release.' : 'View only');
};
by('access').addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    by('access').open = false;
    by('access').querySelector('summary').focus();
  }
});
by('home').onclick=()=>events.push(['h']);
const pt=e=>{const b=c.getBoundingClientRect();return [e.clientX-b.left,e.clientY-b.top].map(v=>Math.max(0,Math.min(359,Math.floor(360*v/b.width))))};
c.onpointerdown=e=>{
  if(!online||start||e.button!==0||mode==='usb'&&(!controlling||gesture.length||busy))return;
  c.setPointerCapture(e.pointerId);start=[e.pointerId,pt(e),performance.now()];
  if(mode==='sim')events.push(['p',1,...pt(e)]);
};
c.onpointermove=e=>{if(mode==='sim'&&start?.[0]===e.pointerId)events.push(['p',2,...pt(e)])};
c.onpointercancel=c.onpointerup=e=>{
  if(start?.[0]!==e.pointerId)return;
  if(mode==='sim')events.push(['p',0,...pt(e)]);
  else if(e.type==='pointerup'&&controlling)gesture=[...start[1],...pt(e),Math.min(5000,Math.max(80,Math.round(performance.now()-start[2])))];
  start=null;
};
window.onkeydown=e=>{if(session&&mode==='sim'&&e.key.startsWith('Arrow')){e.preventDefault();keys.add(e.key)}};
window.onkeyup=e=>keys.delete(e.key);
window.onblur=()=>keys.clear();
document.onvisibilitychange=()=>{if(session)select(mode)};
window.onpagehide=()=>gate('Tab closed');
window.onpageshow=e=>{if(e.persisted)connect()};

function telemetry(s){
  const m=s.motion,live=Number.isFinite(m.age_ms);
  const num=(v,n=1,unit='')=>Number.isFinite(v)?v.toFixed(n)+unit:'—';
  write('motion',live?(m.still?'Still':'Moving'):m.running===false?'Paused':'No fresh sample');
  for(const k of ['pitch','roll','yaw'])write(k,num(m[k],1,'°'));
  for(let i=0;i<3;i++){
    write('a'+i,num(m.accel_g?.[i],3));
    write('b'+i,num(m.gyro_dps?.[i],1));
  }
  const quality=[];
  if(live)quality.push(num(m.hz,0,' Hz'),num(m.age_ms,0,' ms at capture'));
  if(m.calibrated!=null)quality.push(m.calibrated?'Calibrated':'Uncalibrated');
  if(m.read_errors!=null)quality.push(m.read_errors+' errors');
  write('quality',quality.join(' · '));
  write('sensorHint',m.override_active?'App tilt is simulated. These readings are physical.':
    m.running===false?'Wake the badge or run a motion app for readings.':'');
  write('wifi',s.wifi+(s.rssi==null?'':' · '+s.rssi+' dBm'));
  const state=['Finding','Pairing','Connecting','Online','Offline'][s.link]||'Unknown';
  write('cloud',[state,s.route].filter(Boolean).join(' · '));
  write('voice',['Idle','Listening','Thinking','Speaking'][s.voice]||'Unknown');
  write('battery',num(s.battery,0,'%'));
  write('heap',s.heap==null?'—':num(s.heap/1024,1,' KiB'));
  write('psram',s.psram==null?'—':num(s.psram/1048576,2,' MiB'));
  const t=Math.floor(s.uptime/1000);
  write('up',s.uptime==null?'—':[Math.floor(t/3600),Math.floor(t/60)%60,t%60].map(v=>String(v).padStart(2,'0')).join(':'));

}
setInterval(()=>{
  if(!session||session.trusted)return;
  if(Date.now()>=expires)gate('Temporary access expired');
  else write('timer','Temporary · '+Math.ceil((expires-Date.now())/60000)+' min left');
},500);
async function run(){
  for(;;){
    if(!session||document.hidden){await wait(200);continue}
    const v=version,m=mode;
    let delay=m==='sim'?30:250;
    const input=m==='sim'?events.splice(0,150):gesture.splice(0);
    if(m==='sim')input.push(['t',25*(keys.has('ArrowRight')-keys.has('ArrowLeft')),25*(keys.has('ArrowUp')-keys.has('ArrowDown'))]);
    busy=m==='usb'&&input.length>0;
    if(busy)write('status','Applying gesture…');
    try{
      const r=await post(m,input);
      if(version!==v)continue;
      if(r.status===401&&session.trusted){await connect();continue}
      if([401,403].includes(r.status)){gate('Tab access ended');continue}
      if(m==='sim'&&r.status===503){
        clearScreen();
        write('status','Unavailable');
        write('placeholder','Simulator unavailable');
        write('hint','Check the local BrowserSimulator build.');
        await wait(1000);
        continue;
      }
      if(!r.ok)throw Object.assign(new Error(),{status:r.status});
      const data=new Uint8Array(await r.arrayBuffer());
      if(version!==v||Date.now()>=expires||document.hidden)continue;
      if(data.length!==259200)throw Error();
      for(let i=0,j=0;i<data.length;i+=2){
        const x=data[i]*256+data[i+1];
        img.data[j++]=(x>>11)*255/31;img.data[j++]=((x>>5)&63)*255/63;
        img.data[j++]=(x&31)*255/31;img.data[j++]=255;
      }
      ctx.putImageData(img,0,0);
      if(m==='usb'){
        const info=JSON.parse(r.headers.get('X-Badge'));
        const asleep = info.light === 0;
        frame = r.headers.get('X-Frame') || '';
        control.disabled = !frame || asleep;
        if (control.disabled && controlling) setControl(false);
        telemetry(info);
        write('status', asleep ? 'Last frame · Screen asleep' : 'Live');
        write('connection', 'Connected over USB.');
        write('hint', asleep ? 'Press the physical button to wake the badge.' :
          controlling ? 'Gestures reach your badge when you release.' : 'View only');
        if (asleep && !info.motion.running) delay = 950;
      } else {
        write('status','Offline simulator');
        write('hint','Click to tap, drag to swipe, or use the arrow keys to tilt.');
      }
      write('placeholder', '');
      online=true;retryDelay=500;
    }catch(error){
      if(v!==version)continue;
      if(!session.trusted){gate('Connection interrupted · Temporary access ended');continue}
      clearScreen();
      write('status', 'Reconnecting');
      if (m === 'sim') {
        write('placeholder', 'Waiting for simulator');
        write('hint', 'Studio will retry automatically.');
      } else {
        write('placeholder', 'Waiting for USB');
        const recovery = {
          409: 'Connect your trusted badge. Studio will resume viewing automatically.',
          412: 'The screen changed. Studio discarded the gesture and is reading a fresh frame.',
          503: 'Check the USB cable. Studio will resume viewing automatically.'
        };
        write('connection', recovery[error.status] || 'Waiting for Studio to respond. Reconnecting automatically.');
        write('hint', 'View only');
      }
      await wait(retryDelay);
      retryDelay=Math.min(5000,retryDelay*2);
    }finally{busy=false}
    for(let t=0;t<delay&&v===version&&!gesture.length;t+=30)await wait(30);
  }
}
connect();run();

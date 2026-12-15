'use strict';
const by=id=>document.getElementById(id);
const write=(id,value)=>{if(by(id).textContent!==value)by(id).textContent=value};
const c=by('badge'), ctx=c.getContext('2d'), img=ctx.createImageData(360,360);
const control=by('allow'), keys=new Set();
let token, session, mode, version=0, events=[], gesture=[], start, online=false, busy=false;
let frame='', authVersion=0, retryDelay=500;
let controlling = false;
const review = touchReview(c);
let usbIdle=Promise.resolve();
const diagnostics = by('diagnostics');
try {
  diagnostics.open = localStorage.getItem('studio.diagnostics.open') === 'true';
} catch {}
diagnostics.ontoggle = () => {
  try { localStorage.setItem('studio.diagnostics.open', String(diagnostics.open)); } catch {}
};
// The owner link carries the key once, in the fragment (never sent to a server or a log).
// Keep it in this origin's storage and remove it from the address bar and history.
const tab=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
function ownerKey(){
  const fromLink=/^#key=([0-9a-f]{64})$/.exec(location.hash);
  try{
    if(fromLink)localStorage.setItem('studio.key',fromLink[1]);
    if(location.hash)history.replaceState(null,'',location.pathname);
    return localStorage.getItem('studio.key')||fromLink?.[1]||'';
  }catch{return fromLink?.[1]||''}
}
function forgetKey(){try{localStorage.removeItem('studio.key')}catch{}}
const wait=t=>new Promise(r=>setTimeout(r,t));
function post(path, input=[], extra={}) {
  return fetch('/'+path,{method:'POST',credentials:'omit',signal:AbortSignal.timeout(12000),
    headers:{'X-Session':token,'X-Tab':tab,'X-Frame':frame,'X-Control':controlling?'on':'off',...extra},body:JSON.stringify(input)});
}
function setControl(enabled) {
  controlling = enabled;
  gesture = [];
  start = null;
  control.setAttribute('aria-pressed', String(enabled));
  write('allow', enabled ? 'Stop badge control' : 'Enable badge control');
}

function clearScreen(preserveReview=false) {
  if(preserveReview)review.interrupt();else review.reset();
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

function select(source,preserveReview=false) {
  const release=mode==='usb' && review.releaseHeader();
  if(release){
    const grant=session;
    // A pending start must reach the badge before its matching stop.
    usbIdle=usbIdle.then(async()=>{
      if(session && session===grant){
        const response=await post('usb',[],release);
        await response.arrayBuffer();
      }
    }).catch(()=>{}); // An unplugged badge expires its capture lease.
  }
  clearScreen(preserveReview);
  mode = source;
  const simulated = source === 'sim';
  by('layout').classList.toggle('single', simulated);
  by('details').hidden = simulated;
  if (simulated) events.push(['p', 0, 180, 180]);
  control.hidden = simulated;
  by('home').hidden = !simulated;
  for (const name of ['usb','sim']) by(name).setAttribute('aria-pressed', source === name);
  write('status', simulated ? 'Offline simulator' : 'Connecting');
  write('placeholder', simulated ? 'Starting simulator…' : 'Waiting for badge…');
  write('connection', 'Reading badge over USB…');
  write('device', session.badge);
  if (simulated) write('hint', 'Click to tap, drag to swipe, or use the arrow keys to tilt.');
}

function gate(message, retry=true, help=false){
  authVersion++;
  clearScreen();
  session=null;
  by('access').open=false;
  by('access').hidden=true;
  by('workspace').hidden=true;by('gate').hidden=false;
  by('instructions').hidden=!help;
  write('renew','Reconnect');write('reason',message);by('renew').hidden=!retry;
}
function enter(grant){
  session={...grant,control:true};
  by('gate').hidden=true;by('workspace').hidden=false;
  by('access').hidden=false;
  select(mode || 'usb');
}
async function connect(){
  gate('Connecting…',false);
  const attempt=authVersion;
  token=ownerKey();
  if(!token){gate('Open Studio from your Mac',true,true);return}
  try{
    const response=await post('session');
    if(attempt!==authVersion)return;
    if(response.status===401){
      forgetKey();
      gate('This link was locked',true,true);
      return;
    }
    if(!response.ok)throw Error();
    enter(await response.json());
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
  if(!confirm('Lock Studio? Every browser loses access until you open Badge Studio again on the Mac.'))return;
  gate('Locking…',false);
  try{
    if(!(await post('lock')).ok)throw Error();
    forgetKey();
    gate('Studio locked',true,true);
  }catch{
    gate('Lock unconfirmed. Run badge_studio --lock on the Mac.');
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
function pt(e) {
  const box = c.getBoundingClientRect();
  return [(e.clientX-box.left)/box.width, (e.clientY-box.top)/box.height]
    .map(v => Math.max(0, Math.min(359, Math.floor(360*v))));
}

// Remove the sample best predicted by its neighbors at the same instant.
// This retains pauses and changes of direction within the USB packet limit.
function recordPoint(points, ms, xy) {
  const last = points[points.length-1];
  if (ms <= last[0]) {
    if (ms === last[0] && ms > 0) points[points.length-1] = [ms,...xy];
    return;
  }
  points.push([ms,...xy]);
  if (points.length <= 32) return;
  let drop = 1, smallest = Infinity;
  for (let i=1; i<points.length-1; i++) {
    const [a,b,c] = points.slice(i-1,i+2);
    const t = (b[0]-a[0])/(c[0]-a[0]);
    const error = Math.hypot(b[1]-a[1]-(c[1]-a[1])*t, b[2]-a[2]-(c[2]-a[2])*t);
    if (error < smallest) { smallest=error; drop=i; }
  }
  points.splice(drop,1);
}
c.onpointerdown=e=>{
  if(!online||start||e.button!==0||mode==='usb'&&(!controlling||gesture.length||busy))return;
  c.setPointerCapture(e.pointerId);
  start={id:e.pointerId, time:e.timeStamp, points:[[0,...pt(e)]]};
  if(mode==='sim'){events.push(['p',1,...pt(e)]);review.simPoint(1,pt(e));}
};
c.onpointermove=e=>{
  if(start?.id!==e.pointerId)return;
  if(mode==='sim') { events.push(['p',2,...pt(e)]);review.simPoint(2,pt(e)); return; }
  for(const sample of e.getCoalescedEvents?.() || []) {
    recordPoint(start.points,Math.round(sample.timeStamp-start.time),pt(sample));
  }
  recordPoint(start.points,Math.round(e.timeStamp-start.time),pt(e));
};
c.onpointercancel=c.onpointerup=e=>{
  if(start?.id!==e.pointerId)return;
  if(mode==='sim') {
    review.simPoint(e.type==='pointercancel'?3:0,pt(e));
    if(e.type==='pointercancel')events.push(['p',3,...pt(e)]);
    events.push(['p',0,...pt(e)]);
  }
  else if(e.type==='pointerup'&&controlling) {
    const ms=Math.max(40,Math.round(e.timeStamp-start.time));
    if(ms>5000)write('hint','Touch exceeded five seconds. Gesture discarded.');
    else {
      recordPoint(start.points,ms,pt(e));
      const points=start.points;
      gesture=points.length===2 ? [...points[0].slice(1),...points[1].slice(1),ms] : points;
    }
  }
  start=null;
};
window.onkeydown=e=>{if(session&&mode==='sim'&&e.key.startsWith('Arrow')){e.preventDefault();keys.add(e.key)}};
window.onkeyup=e=>keys.delete(e.key);
window.onblur=()=>keys.clear();
document.onvisibilitychange=()=>{if(session)select(mode,true)};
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
async function run(){
  for(;;){
    if(!session||document.hidden){await wait(200);continue}
    const v=version,m=mode;
    if(m==='usb'){
      await usbIdle;
      if(v!==version)continue;
    }
    let delay=m==='sim'?30:250;
    const input=m==='sim'?events.splice(0,150):gesture.splice(0);
    if(m==='sim')input.push(['t',25*(keys.has('ArrowRight')-keys.has('ArrowLeft')),25*(keys.has('ArrowUp')-keys.has('ArrowDown'))]);
    busy=m==='usb'&&input.length>0;
    if(busy)write('status','Applying gesture…');
    try{
      const captureHeaders=review.headers(input.length===0);
      const request=post(m,input,captureHeaders);
      if(m==='usb')usbIdle=request.then(()=>{},()=>{});
      const r=await request;
      if(version!==v)continue;
      if(r.status===401){await connect();continue}
      if(r.status===403){gate('Studio refused this page. Reload it.');continue}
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
      if(version!==v||document.hidden)continue;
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
        review.update(info,session.control,captureHeaders,data);
        write('status', asleep ? 'Last frame · Screen asleep' : 'Live');
        write('connection', 'Connected over USB.');
        write('hint', asleep ? 'Press the physical button to wake the badge.' :
          controlling ? 'Gestures reach your badge when you release.' : 'View only');
        // A sleeping screen does not change: ask every 5 s (each ask is a status the badge builds, about
        // 80 ms of its CPU; once a second it was a steady 4% of a core while a Studio tab stayed open).
        if (asleep && !info.motion.running) delay = 5000;
      } else {
        review.update(JSON.parse(r.headers.get('X-Badge')||'{}'),true,captureHeaders,data);
        write('status','Offline simulator');
        write('hint','Click to tap, drag to swipe, or use the arrow keys to tilt.');
      }
      write('placeholder', '');
      online=true;retryDelay=500;
    }catch(error){
      if(v!==version)continue;
      clearScreen(true);
      write('status', 'Reconnecting');
      if (m === 'sim') {
        write('placeholder', 'Waiting for simulator');
        write('hint', 'Studio will retry automatically.');
      } else {
        write('placeholder', 'Waiting for USB');
        const recovery = {
          409: 'Connect a badge enrolled to this Mac. Studio will resume viewing automatically.',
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

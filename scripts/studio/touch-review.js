'use strict';

// Shared-library coordinates are half-open screen rectangles. Match display.hit
// exactly: topmost core first, then one unambiguous expanded target.
function targetAt(map,x,y) {
  if(!map?.known || !map.complete)return {label:'Map unavailable'};
  if(map.surface==='app' && (y<60 || y>=300))return {label:'System gesture strip'};
  const contains=r=>x>=r[0] && x<r[2] && y>=r[1] && y<r[3];
  const core=map.boxes.slice().reverse().find(contains);
  if(core)return {rect:core,label:core[4]?'Target '+core[4]:'Disabled area'};
  const pads=map.padding.filter(contains);
  if(new Set(pads.map(r=>r[4])).size>1)return {label:'Overlapping padding'};
  if(!pads.length)return {label:'Outside registered targets'};
  return {rect:pads[0],label:pads[0][4]?'Padding of target '+pads[0][4]:'Disabled area'};
}
function hitAt(map,x,y){return targetAt(map,x,y).label;}

// The USB input stream reports x/y. Model a fingertip in badge pixels.
const fingerRadius=22;
// A pixel belongs to the footprint when its center lies inside the round
// display and within the radius of a segment between two reported samples.
function touchCoverage(map){
  const size=360, canvas=document.createElement('canvas');
  canvas.width=canvas.height=size;
  const ctx=canvas.getContext('2d'), image=ctx.createImageData(size,size);
  const owners=new Uint16Array(size*size), targets=new Set();
  if(map?.known && map.complete){
    for(const [l,t,r,b,id] of map.boxes){
      const top=Math.max(t,map.surface==='app'?60:0), bottom=Math.min(b,map.surface==='app'?300:size);
      for(let y=top;y<bottom;y++)owners.fill(id || 65535,y*size+Math.max(0,l),y*size+Math.min(size,r));
    }
  }
  let previous=null;
  const result={canvas, count:0, targets, disabled:false, append(x,y){
    if(previous && previous[0]===x && previous[1]===y)return;
    const [ax,ay]=previous||[x,y];
    previous=[x,y];
    const dx=x-ax,dy=y-ay,length=dx*dx+dy*dy;
    const left=Math.max(0,Math.min(ax,x)-fingerRadius),right=Math.min(size-1,Math.max(ax,x)+fingerRadius);
    const top=Math.max(0,Math.min(ay,y)-fingerRadius),bottom=Math.min(size-1,Math.max(ay,y)+fingerRadius);
    for(let py=top;py<=bottom;py++){
      for(let px=left;px<=right;px++){
        const index=py*size+px,rgba=index*4;
        if(image.data[rgba+3] || (px-179.5)**2+(py-179.5)**2>180**2)continue;
        const u=length?Math.max(0,Math.min(1,((px-ax)*dx+(py-ay)*dy)/length)):0;
        if((px-ax-u*dx)**2+(py-ay-u*dy)**2>=fingerRadius**2)continue;
        image.data[rgba]=255;image.data[rgba+1]=100;image.data[rgba+2]=152;image.data[rgba+3]=255;
        result.count++;
        if(owners[index]===65535)result.disabled=true;
        else if(owners[index])targets.add(owners[index]);
      }
    }
    ctx.putImageData(image,0,0,left,top,right-left+1,bottom-top+1);
  }};
  return result;
}

function coverageLabel(row){
  const coverage=row.coverage;
  const labels=Array.from(coverage.targets,id=>'#'+id);
  if(coverage.disabled)labels.push('disabled');
  return coverage.count+' estimated pixels'+(row.map?.complete && row.map.known?
    ' · target cores '+(labels.join(', ')||'none'):' · map unavailable');
}

// Compare the full screen. A pan can replace pieces while leaving target rectangles unchanged.
function sameTouchScene(a,b){
  if(a===b)return true;
  if(a.layout!==b.layout || a.slot!==b.slot || a.words.length!==b.words.length)return false;
  for(let i=0;i<a.words.length;i++)if(a.words[i]!==b.words[i])return false;
  return true;
}

function touchReview(screen) {
  const el=id=>document.getElementById(id);
  const overlay=el('trail'), panel=el('touchReview'), areas=el('showAreas');
  const toggle=el('recordTouch'), list=el('contactList');
  const live=el('liveTouches'), liveStatus=el('liveTouchStatus');
  let recording=false, streamError='';
  let recorder=null, previous=null, oldMap=null, oldSlot=null, current=null, history=[], lost=0;
  let simulated=false, simSamples=[], simStart=0;
  let recent=[], sampled=null, total=0;
  function paintLive(){
    const now=performance.now();
    recent=recent.filter(touch=>touch.until>now);
    const contacts=current?[...recent,current]:recent;
    paint(overlay,null,areas.checked?oldMap:null,null);
    const g=overlay.getContext('2d');
    g.save();g.globalAlpha=.48;
    let prior=null;
    for(const touch of contacts){
      if(!sampled || !touch.scene || touch.scene!==sampled){
        if(touch.scene)prior=touch.scene;
        continue;
      }
      g.drawImage(touch.coverage.canvas,0,0);
    }
    g.restore();
    el('sceneNotice').hidden=!prior;
    if(prior){
      const canvas=el('priorTouchFrame');
      paint(canvas,prior.image,areas.checked?prior.map:null,null);
      const ctx=canvas.getContext('2d');ctx.save();ctx.globalAlpha=.48;
      for(const touch of contacts)if(touch.scene===prior)ctx.drawImage(touch.coverage.canvas,0,0);
      ctx.restore();
    }
  }
  function copy() {
    const pic=document.createElement('canvas');
    pic.width=pic.height=360;
    pic.getContext('2d').drawImage(screen,0,0);
    return pic;
  }
  function paint(canvas,pic,map,coverage) {
    const g=canvas.getContext('2d');g.clearRect(0,0,360,360);
    if(pic)g.drawImage(pic,0,0);
    g.save();
    if(map?.surface==='app'){
      g.beginPath();g.rect(0,60,360,240);g.clip();
    }
    for(const [rows,dashed] of [[map?.padding,true],[map?.boxes,false]]) {
      g.setLineDash(dashed?[4,3]:[]);
      for(const [x,y,r,b,id] of rows||[]) {
        g.lineWidth=1.5;g.strokeStyle=id?(dashed?'#ffbe55':'#51e5ee'):'#ac9aa5';
        if(!dashed && id){g.fillStyle="rgba(81,229,238,.09)";g.fillRect(x,y,r-x,b-y);}
        g.strokeRect(x+.5,y+.5,r-x-1,b-y-1);
      }
    }
    g.restore();
    if(coverage){
      g.save();g.globalAlpha=.48;g.drawImage(coverage.canvas,0,0);g.restore();
    }
  }
  function meta(row) {
    const a=row.points[0],b=row.points.at(-1);
    return 'Slot '+row.slot+' · '+a[2]+', '+a[3]+' → '+b[2]+', '+b[3]+' · '+
      (b[0]-a[0])+' ms · '+coverageLabel(row)+' · '+hitAt(row.map,a[2],a[3])+' at touchdown'+' on the previous sampled map'+
      (b[1]===3?' · cancelled':'');
  }
  function select() {
    const row=history.find(item=>item.id===Number(list.value));
    el('contactFrames').hidden=!row;
    el('contactMeta').textContent=row?meta(row):'';
    if(row){
      paint(el('landFrame'),row.before,areas.checked?row.map:null,row.coverage);
      paint(el('resultFrame'),row.after,null,null);
    }
  }
  function reset() {
    recorder=previous=oldMap=oldSlot=current=sampled=null;recent=[];el('sceneNotice').hidden=true;
    el('priorTouchFrame').getContext('2d').clearRect(0,0,360,360);
    history=[];simSamples=[];simulated=false;lost=total=0;
    recording=live.checked=false;streamError='';liveStatus.hidden=true;liveStatus.textContent='';
    panel.hidden=true; areas.checked=false; list.replaceChildren();
    el('footprintKey').hidden=true;
    el('saveTouches').hidden=el('touchPick').hidden=true;
    toggle.textContent='Record physical taps';el('recordState').textContent='';
    paint(overlay,null,null,null);select();
  }
  function add(row) {
    if(history.length===32){history.shift();list.remove(0);}
    row.id=++total;history.push(row);
    const option=new Option('#'+row.id+' · '+row.points[0][2]+', '+row.points[0][3], row.id);
    list.add(option);list.value=String(row.id);
    el('saveTouches').hidden=el('touchPick').hidden=false;select();
  }
  function interrupt() {
    if(!recorder && !history.length){reset();return;}
    recorder=current=previous=oldMap=sampled=null;recent=[];el('sceneNotice').hidden=true;
    recording=live.checked=false;live.disabled=true;liveStatus.hidden=true;liveStatus.textContent='';
    toggle.disabled=true;toggle.textContent='Record physical taps';
    areas.disabled=true;
    el('recordState').textContent='Recording paused · '+history.length+' contacts available to save';
    paint(overlay,null,null,null);
  }
  function startStream(){
    streamError='';
    if(!recorder)recorder={id:(crypto.getRandomValues(new Uint32Array(1))[0]%2147483647)+1,after:0,started:false};
  }
  live.onchange=()=>{
    if(live.checked)startStream();
    else if(recorder && !recording){recorder.stop=true;toggle.disabled=live.disabled=true;}
    liveStatus.hidden=!live.checked;
    liveStatus.textContent=live.checked?(recorder.started?'Touch the badge to see its tap here.':'Connecting to touch sensor…'):'';
    if(!live.checked && !recording){
      recent=[];el('sceneNotice').hidden=true;paint(overlay,null,areas.checked?oldMap:null,null);
    }
  };
  toggle.onclick=()=>{
    if(recording){
      if(live.checked){
        recording=false;previous=null;
        if(current)current.before=null;
        toggle.textContent='Record physical taps';el('recordState').textContent='Stopped · '+total+' contacts';
      }else{recorder.stop=true;toggle.disabled=live.disabled=true;}
      return;
    }
    list.replaceChildren();history=[];current=null;recent=[];el('sceneNotice').hidden=true;total=lost=0;
    el('saveTouches').hidden=el('touchPick').hidden=true;select();
    previous=copy();simStart=performance.now();simSamples=[];
    recording=true;startStream();
    areas.checked=true;
    toggle.textContent='Stop recording';el('recordState').textContent='Starting recorder…';
  };
  screen.addEventListener('pointermove',event=>{
    if(!areas.checked || !oldMap){screen.removeAttribute('title');return;}
    const b=screen.getBoundingClientRect();
    const x=Math.floor(360*(event.clientX-b.left)/b.width),y=Math.floor(360*(event.clientY-b.top)/b.height);
    screen.title=x+', '+y+' · '+hitAt(oldMap,x,y);
  });
  areas.onchange=()=>{select();paintLive();};
  list.onchange=select;
  function headers(idle) {
    const result={};
    if(areas.checked || recorder)result['X-Hit-Areas']='on';
    if(recorder && idle && !simulated){
      const op=!recorder.started?'start':recorder.stop?'stop':'read';
      result['X-Touch-Recording']=op+'/'+recorder.id+'/'+recorder.after;
      recorder.requested=true;
    }
    return result;
  }
  function update(info,canControl,sent,pixels) {
    simulated=info.simulated===true;
    if(simulated){
      info.physical_capture=true;
      if(recorder){
        info.capture={total:recorder.after+simSamples.length,lost:0,samples:simSamples.splice(0),slot:'sim'};
        sent['X-Touch-Recording']=recorder.stop?'stop/':'read/';
      }
    }
    if(!recording)toggle.textContent=simulated?'Record simulated taps':'Record physical taps';
    panel.hidden=false;toggle.disabled=!canControl || !info.physical_capture || !!recorder?.stop;
    el('liveTouchOption').hidden=simulated;
    live.disabled=!canControl || !info.physical_capture || !!recorder?.stop;
    areas.disabled=!info.physical_capture;
    // Say why recording is unavailable instead of leaving a dead button.
    const why=!canControl?'Recording badge taps needs badge control.':
      !info.physical_capture?'This badge firmware cannot record taps.':'';
    toggle.title=live.parentElement.title=why;
    if(info.capture_error){
      streamError=info.capture_error;
      recorder=current=previous=sampled=null;recent=[];el('sceneNotice').hidden=true;recording=live.checked=false;
      liveStatus.hidden=true;toggle.textContent='Record physical taps';
      el('recordState').textContent='Touch capture unavailable · '+streamError;
    } else if(recorder && info.capture && sent['X-Touch-Recording']){
      const batch=info.capture;
      if(!recorder.started && live.checked)liveStatus.textContent='Touch the badge to see its tap here.';
      recorder.after=batch.total;recorder.started=true;
      if(batch.lost){lost+=batch.lost;current=null;}
      const snapshot=recording?copy():null;
      for(const p of batch.samples){
        if(p[1]===1){
          current={points:[],scene:sampled,before:sampled?.image||previous||snapshot,map:oldMap,
            slot:oldSlot??batch.slot,coverage:touchCoverage(oldMap)};
        }
        if(!current)continue;
        if(current.points.length>=2048){current.points.splice(1,1);lost++;}
        current.points.push(p);
        current.coverage.append(p[2],p[3]);
        if(live.checked){
          const down=current.points[0];
          liveStatus.textContent=coverageLabel(current)+' · touchdown '+down[2]+', '+down[3]+' · '+hitAt(current.map,down[2],down[3])+' on preceding map';
        }
        if(p[1]===0 || p[1]===3){
          delete current.coverage.append; // Release working pixel buffers when the contact ends.
          current.after=snapshot;current.afterMap=info.areas||null;
          if(live.checked || recording){
            recent.push({scene:current.scene,coverage:current.coverage,until:performance.now()+1800});
            if(recent.length>32)recent.shift();
          }
          delete current.scene;
          if(recording && current.before)add(current);
          current=null;
        }
      }
      previous=snapshot;
      const stop=sent['X-Touch-Recording'].startsWith('stop/');
      if(recording)el('recordState').textContent=(stop?'Stopped':simulated?'Recording simulated input':'Recording physical input')+' · '+total+' contacts'+
        (lost?' · '+lost+' samples missing':'')+(total>32?' · showing latest 32':'');
      if(stop){recorder=current=previous=null;recording=false;toggle.textContent='Record physical taps';toggle.disabled=false;live.disabled=false;}
    } else if(!recorder && !history.length && !streamError){
      el('recordState').textContent=info.physical_capture ?
        [!canControl&&!simulated?why:'',
         areas.checked?(info.areas?.known?'Cyan outlines show targets · Dashed amber shows padding':'No shared hit map on this screen'):'']
          .filter(Boolean).join(' · ') :
        'Install recorder firmware to inspect physical touches.';
    }
    oldMap=info.areas||null;oldSlot=info.capture?.slot??null;
    if(recorder || recent.length || current || live.checked){
      const next={words:new Uint32Array(pixels.buffer,pixels.byteOffset,pixels.byteLength/4),
        layout:JSON.stringify(oldMap),slot:oldSlot};
      if(!sampled || !sameTouchScene(sampled,next)){
        next.map=oldMap;next.image=recording && info.capture && previous?previous:copy();sampled=next;
      }
    }else sampled=null;
    el('footprintKey').hidden=!(live.checked || recording || history.length);
    paintLive();
  }
  el('saveTouches').onclick=()=>{
    // Each saved frame, timestamped contact and source map stays in a local file.
    const escape=text=>text.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
    const rows=history.map(row=>{
      const canvas=document.createElement('canvas');canvas.width=canvas.height=360;
      paint(canvas,row.before,row.map,row.coverage);
      return '<section><h2>Contact '+row.id+'</h2><p>'+escape(meta(row))+'</p><img alt="Previous frame and estimated coverage" src="'+
        canvas.toDataURL()+'"> <img alt="Following frame" src="'+row.after.toDataURL()+'"><details><summary>Original screen and touch data</summary>'+
        '<img alt="Full-resolution estimated pixel coverage mask" src="'+row.coverage.canvas.toDataURL()+'"> <img alt="Full preceding frame without overlays" src="'+row.before.toDataURL()+'"><pre>'+
        escape(JSON.stringify({samples:row.points,map:row.map,afterMap:row.afterMap,estimatedFootprintDiameterPx:2*fingerRadius,estimatedPixelCount:row.coverage.count,overlappedCoreIds:[...row.coverage.targets],overlapsDisabled:row.coverage.disabled}))+'</pre></details></section>';
    });
    const doc='<!doctype html><meta charset="utf-8"><title>Badge touch report</title><style>body{font:16px system-ui;max-width:780px;margin:auto}img{width:46%;border-radius:50%}pre{white-space:pre-wrap}</style><h1>Badge touch report</h1><p>Previous and following mirror frames. Multiple contacts can share the same frames. Cyan shows registered targets, dashed amber shows padding. The shaded trail shows an estimated '+2*fingerRadius+' px fingertip. Each shaded pixel is counted once across the full gesture.</p><p>'+total+' contacts; '+lost+' missing samples.</p>'+rows.join('');
    const url=URL.createObjectURL(new Blob([doc],{type:'text/html'}));
    const link=document.createElement('a');link.href=url;link.download='badge-touch-report.html';link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  function simPoint(phase,xy) {
    if(recorder && simulated)simSamples.push([Math.round(performance.now()-simStart),phase,...xy]);
  }
  function releaseHeader(){
    if(recorder?.requested)return {'X-Touch-Recording':'stop/'+recorder.id+'/'+recorder.after};
  }
  return {reset,interrupt,update,headers,simPoint,releaseHeader};
}

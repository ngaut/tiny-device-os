# Isolated Chrome profile, ephemeral port and simulated USB only.
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import MagicMock
from scripts import badge_studio as studio


def main():
    traces = []
    done = threading.Event()

    class Fake(studio.Handler):
        def send(self, *args, **kwargs):
            if self.path == "/studio.js":
                args = (
                    args[0]
                    + """
    (async()=>{
      async function until(test) { while (!test()) await wait(40); }
      function check(ok, description) { if (!ok) throw Error(description); }
      const pressed = () => control.getAttribute('aria-pressed') === 'true';
      await until(() => online);
      check(location.hash === '' && localStorage.getItem('studio.key')?.length === 64,
            'Key kept in storage, removed from the address bar');
      check(!control.disabled && !pressed(), 'Initial view only');
      check(by('status').textContent === 'Live', 'Live status');
      check(document.documentElement.scrollWidth <= window.innerWidth, 'Responsive width');
      if (!sessionStorage.reloaded) {
        by('diagnostics').querySelector('summary').click();
        await until(() => localStorage.getItem('studio.diagnostics.open') === 'true');
        sessionStorage.reloaded = 'yes';
        location.reload();
        return;
      }
      check(by('diagnostics').open, 'Diagnostics restored');
      by('sim').click();
      await until(() => by('status').textContent === 'Offline simulator' && online);
      check(by('details').hidden && control.hidden, 'Simulator hides USB data and controls');
      by('showAreas').click();
      await until(()=>by('recordState').textContent.includes('padding'));
      by('recordTouch').click();
      await until(()=>by('recordState').textContent.includes('Recording simulated input'));
      const simBox=c.getBoundingClientRect();
      const simPress={pointerId:3,button:0,clientX:simBox.left+100.5*simBox.width/360,clientY:simBox.top+110.5*simBox.height/360};
      c.setPointerCapture=()=>{};
      c.onpointerdown({...simPress,type:'pointerdown'});
      c.onpointerup({...simPress,type:'pointerup'});
      await until(()=>by('contactList').options.length===1);
      check(by('contactMeta').textContent.includes('Target 1'), 'Simulated finger matches displayed target');
      by('recordTouch').click();
      await until(()=>by('recordState').textContent.startsWith('Stopped'));
      by('usb').click();
      await until(() => online);
      by('liveTouches').click();
      await until(()=>by('liveTouchStatus').textContent.includes('100, 110 · Target 1'));
      const ink=by('trail').getContext('2d');
      await until(()=>!by('footprintKey').hidden);
      const fingerPixel=ink.getImageData(117,118,1,1).data;
      check(fingerPixel[0]>fingerPixel[1] && fingerPixel[3]>0,'Fingertip fills pixels away from the centerline');
      const swept=touchCoverage({known:true,complete:true,boxes:[[50,80,95,140,1],[135,80,165,140,2]]});
      swept.append(75,110);swept.append(150,110);
      const once=swept.count;
      swept.append(75,110);
      check(swept.count===once && swept.targets.size===2, 'Whole sweep counts both controls and deduplicates the return');
      const mask=swept.canvas.getContext('2d');
      check(mask.getImageData(110,130,1,1).data[3]===255 && mask.getImageData(110,133,1,1).data[3]===0,'Mask covers the swept width between samples');
      const edge=touchCoverage(null);edge.append(5,160);
      check(edge.canvas.getContext('2d').getImageData(0,142,1,1).data[3]===0,'Off-glass pixels excluded');
      check(ink.getImageData(81,91,1,1).data[3]===0,'Unreached portion of touched control stays clear');
      check(!by('showAreas').checked && !pressed(),'Physical preview works with badge control off');
      check(!by('contactList').length && by('saveTouches').hidden,'Preview does not save contacts');
      await post('test-board-pan');
      await until(()=>!by('sceneNotice').hidden);
      check(ink.getImageData(100,110,1,1).data[3]===0,'Old tap is absent from the panned live board');
      const prior=by('priorTouchFrame').getContext('2d');
      const first=prior.getImageData(100,110,1,1).data,second=prior.getImageData(220,200,1,1).data;
      check(first[0]>first[1] && second[0]>second[1],'Both taps in the batch remain on the preceding frame');
      check(prior.getImageData(180,180,1,1).data[0]===0 && ctx.getImageData(180,180,1,1).data[0]===255,
        'Preceding and live screens have distinct pixels');
      by('sim').click();
      await until(()=>online && by('status').textContent==='Offline simulator');
      by('usb').click();
      await until(()=>online);
      by('liveTouches').click();
      await until(()=>by('liveTouchStatus').textContent.includes('100, 110 · Target 1') ||
        by('recordState').textContent.includes('recorder busy'));
      check(by('liveTouches').checked && !by('liveTouchStatus').hidden,'Physical tap preview restarts after switching sources');
      by('liveTouches').click();
      await until(()=>!by('liveTouches').disabled);
      check(ink.getImageData(95,100,1,1).data[3]===0,'Preview clears on stop');
      control.click();
      check(pressed(), 'Enable control');
      const box = c.getBoundingClientRect();
      function sample(t,x,y,type) {
        return {pointerId:7,button:0,timeStamp:t,type,
          clientX:box.left+(x+.5)*box.width/360,clientY:box.top+(y+.5)*box.height/360};
      }
      // Synthetic DOM inputs cannot acquire an OS pointer capture.
      c.setPointerCapture=()=>{};
      c.onpointerdown(sample(0,255,146,'pointerdown'));
      for(let i=1;i<=45;i++)c.onpointermove(sample(i*5,255-i,146,'pointermove'));
      c.onpointermove(sample(400,210,146,'pointermove'));
      c.onpointerup(sample(650,255,146,'pointerup'));
      check(gesture.length<=32 && gesture.some(p=>p[1]===210), 'Excursion kept within packet budget');
      await until(()=>gesture.length===0 && !busy);
      c.onpointerdown(sample(700,180,180,'pointerdown'));
      c.onpointercancel(sample(800,184,185,'pointercancel'));
      check(!gesture.length,'Cancelled contact discarded');
      by('showAreas').click();
      await until(()=>by('recordState').textContent.includes('padding'));
      check(hitAt({known:true,complete:true,boxes:[[80,90,140,150,1]],padding:[]},100,110)==='Target 1','Core hit');
      by('recordTouch').click();
      await until(()=>by('contactList').options.length===1);
      check(by('contactMeta').textContent.includes('Target 1'),'Matched physical contact to previous map');
      check(!by('contactFrames').hidden,'Before and after available');
      const createURL=URL.createObjectURL, clickLink=HTMLAnchorElement.prototype.click;
      let report;
      try {
        URL.createObjectURL=blob=>{report=blob;return createURL.call(URL,blob);};
        HTMLAnchorElement.prototype.click=()=>{};
        by('saveTouches').click();
      } finally {
        URL.createObjectURL=createURL;HTMLAnchorElement.prototype.click=clickLink;
      }
      const exported=new DOMParser().parseFromString(await report.text(),'text/html');
      const maps=JSON.parse(exported.querySelector('pre').textContent);
      check(maps.estimatedFootprintDiameterPx===44,'Export identifies the estimated footprint');
      check(maps.map.boxes.length && maps.afterMap.boxes.length,'Both sampled maps exported');
      const pics=exported.querySelectorAll('img');
      check(pics.length===4 && maps.estimatedPixelCount>0 && maps.overlappedCoreIds.includes(1),'Mask, coverage count, overlay and both full screens exported');
      for(const pic of pics){
        const src=pic.getAttribute('src');
        check(src.startsWith('data:image/png;base64,'),'Embedded PNG screen');
        const bytes=Uint8Array.from(atob(src.split(',')[1]),c=>c.charCodeAt(0));
        const header=new DataView(bytes.buffer);
        check(header.getUint32(16)===360 && header.getUint32(20)===360,'Full-resolution screen');
      }
      by('recordTouch').click();
      await until(()=>by('recordState').textContent.startsWith('Stopped'));
      await post('sleep');
      await until(() => by('status').textContent.includes('Screen asleep'));
      check(!pressed() && control.disabled && by('placeholder').textContent === '', 'Asleep last frame');
      await post('wake');
      await until(() => !control.disabled);
      check(!pressed(), 'Wake returns view only');
      control.click();
      await post('interrupt');
      await until(() => !online);
      check(!pressed() && control.disabled, 'Disconnect disarms');
      check(!by('details').hidden && by('up').textContent === '—', 'Device stays, readings clear');
      check(by('placeholder').textContent === 'Waiting for USB', 'Empty mirror');
      check(ctx.getImageData(0,0,1,1).data[3] === 0, 'Pixels cleared');
      await until(() => online);
      check(!pressed() && !control.disabled && by('placeholder').textContent === '', 'Recovery');
      by('access').querySelector('summary').click();
      check(by('lock').checkVisibility(), 'Revocation visible in access settings');
      await post('lock');
      await until(() => !session);
      await post('pass');
    })();
    """.encode(),
                )
            if self.path == "/session":
                traces.append("owner link" if kwargs.get("status", 200) == 200 else "refused after lock")
            return super().send(*args, **kwargs)

        def do_POST(self):
            if self.path == "/test-board-pan":
                pan["pending"] = True
                return self.send()
            if self.path in ("/sleep", "/wake"):
                status["backlight"] = 0 if self.path == "/sleep" else 50
                return self.send()
            if self.path == "/interrupt":
                def fail_once():
                    studio.Client.return_value.status.side_effect = None
                    raise OSError("Simulated disconnect")
                studio.Client.return_value.status.side_effect = fail_once
                traces.append("interrupt")
                return self.send()
            if self.path == "/pass":
                traces.append("reconnected, disarmed, revoked")
                done.set()
                return self.send()
            super().do_POST()

    badge = "00:00:00:01:02:03"
    status = dict(badge=badge, usb_security="mutual TLS", uptime_ms=100, backlight=50, physical_touch_capture=True)
    studio.connection = MagicMock()
    studio.Client = MagicMock()
    studio.Client.return_value.status.return_value = status
    studio.Client.return_value.hit_map.return_value = dict(surface="app",known=True,complete=True,
                                                        boxes=[[80,90,140,150,1]],padding=[[76,86,144,154,1]])
    capture_owner = None
    pan = {"pending": False, "changed": False}
    def capture(op, **kw):
        nonlocal capture_owner
        import json
        if op == "screen": return "rgb565be", (b"\xff\xff" if pan["changed"] else b"\0\0")*129600
        assert op == "touch.capture"
        if kw["action"] == "start":
            if capture_owner not in (None, kw["session"]):
                raise RuntimeError("recorder busy")
            capture_owner = kw["session"]
        elif capture_owner != kw["session"]:
            raise RuntimeError("recording ended")
        if kw["action"] == "stop":
            capture_owner = None
        samples = [[10,1,100,110],[90,0,104,112]] if kw["action"] == "read" and kw["after"] == 0 else []
        if pan["pending"] and kw["action"] == "read":
            pan.update(pending=False,changed=True)
            samples=[[120,1,100,110],[190,0,100,110],[250,1,220,200],[300,0,220,200]]
        return "json", json.dumps(dict(total=kw["after"]+len(samples),lost=0,samples=samples)).encode()
    studio.Client.return_value.request.side_effect = capture
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    with (
        tempfile.TemporaryDirectory() as temp,
        studio.ThreadingHTTPServer(("127.0.0.1", 0), Fake) as server,
    ):
        studio.HOST = f"127.0.0.1:{server.server_port}"
        server.sim = MagicMock()
        server.sim.areas = studio.Client.return_value.hit_map.return_value
        server.sim.frame.return_value = bytes(259200)
        server.badge = "02:03"
        server.key = studio.OwnerKey(Path(temp) / "studio")
        server.access = studio.Access(server.key, server.badge)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen(
            [
                chrome,
                "--headless",
                "--window-size=600,800",
                "--no-first-run",
                "--disable-background-networking",
                "--disable-sync",
                "--user-data-dir=" + temp + "/testChrome",
                studio.link(server.key.get()),
            ],
            stderr=subprocess.DEVNULL,
        )
        try:
            assert done.wait(25), traces
            # Opened once by link, again after a reload from storage alone; then locked.
            assert server.key.current() is None and traces.count("owner link") == 2, traces
            studio.Client.return_value.gesture.assert_not_called()
            studio.Client.return_value.trace.assert_called_once()
            path, = studio.Client.return_value.trace.call_args.args
            assert path[0] == [0, 255, 146] and path[-1] == [650, 255, 146]
            assert [400, 210, 146] in path and [225, 210, 146] in path
            print(traces)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    main()

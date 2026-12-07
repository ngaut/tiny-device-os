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
      if (!sessionStorage.reloaded) {
        await until(() => by('code').textContent.length === 10);
        check(!by('instructions').hidden && by('access').hidden, 'Approval gate');
      }
      await until(() => online);
      check(session.trusted && !control.disabled && !pressed(), 'Initial view only');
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
      by('usb').click();
      await until(() => online);
      control.click();
      check(pressed(), 'Enable control');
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
            if self.path == "/pair":
                assert len(traces) == 0
                code = args[0].decode()
                self.server.access.approve(code, True, badge)
                traces.append("enroll")
            if self.path == "/resume":
                assert kwargs.get("status", 200) == 200
                traces.append("signed resume")
            return super().send(*args, **kwargs)

        def do_POST(self):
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
    status = dict(badge=badge, usb_security="mutual TLS", uptime_ms=100, backlight=50)
    studio.connection = MagicMock()
    studio.Client = MagicMock()
    studio.Client.return_value.status.return_value = status
    studio.decode_screen = lambda *a: bytes(259200)
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    with (
        tempfile.TemporaryDirectory() as temp,
        studio.ThreadingHTTPServer(("127.0.0.1", 0), Fake) as server,
    ):
        studio.HOST = f"127.0.0.1:{server.server_port}"
        server.sim = MagicMock()
        server.sim.frame.return_value = bytes(259200)
        server.badge = "02:03"
        server.access = studio.Access(studio.TrustStore(Path(temp)), server.badge)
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
                "http://" + studio.HOST,
            ],
            stderr=subprocess.DEVNULL,
        )
        try:
            assert done.wait(25), traces
            assert not server.access.grant and len(traces) == 4
            studio.Client.return_value.gesture.assert_not_called()
            print(traces)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            server.shutdown()


if __name__ == "__main__":
    main()

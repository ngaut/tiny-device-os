"""Actual badge TLS code: trusted peer, wrong name, untrusted root and stalled handshake.
Build mbedTLS once with CMake into /tmp/jarvis-mbedtls-host (ESP-IDF's vendored source).
"""
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
MBED=Path(os.environ.get('IDF_PATH',str(Path.home()/'esp/esp-idf')))/'components/mbedtls/mbedtls'

class UsbTls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Build the local ESP-IDF dependency on fresh checkouts too. The full
        # audit must not silently depend on an earlier manual /tmp build.
        build=Path('/tmp/jarvis-mbedtls-host')
        if not (build/'library/libmbedtls.a').exists():
            subprocess.run(['cmake','-S',str(MBED),'-B',str(build),
                            '-DENABLE_TESTING=OFF','-DENABLE_PROGRAMS=OFF'],check=True)
            subprocess.run(['cmake','--build',str(build),'-j4'],check=True)
        cls.tmp=tempfile.TemporaryDirectory();cls.path=Path(cls.tmp.name)
        cls.exe=cls.path/'tls_usb'
        for name in ('server','other'):
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                            '-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost',
                            '-keyout',str(cls.path/(name+'.key')),'-out',str(cls.path/(name+'.pem'))],
                           check=True,capture_output=True)
        source=ROOT/'firmware/ear-voice/main/jarvis';host=ROOT/'firmware/ear-voice/tests/host'
        subprocess.run(['cc','-O1','-g','-fsanitize=address,undefined',
                        '-I'+str(host/'tls_usb_stubs'),'-I'+str(source),
                        '-I'+str(ROOT/'firmware/common/kernel_abi/include'),'-I'+str(MBED/'include'),
                        str(host/'test_tls_usb.c'),str(source/'jv_tls_usb.c'),
                        '/tmp/jarvis-mbedtls-host/library/libmbedtls.a',
                        '/tmp/jarvis-mbedtls-host/library/libmbedx509.a',
                        '/tmp/jarvis-mbedtls-host/library/libmbedcrypto.a','-o',str(cls.exe)],check=True)

    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()

    def exercise(self,host='localhost',trust='server',stall=False):
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen()
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.maximum_version=ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(self.path/'server.pem'),str(self.path/'server.key'))
        def serve():
            conn,_=listener.accept()
            with conn:
                try:
                    if stall:time.sleep(1)
                    else:
                        with context.wrap_socket(conn,server_side=True) as secure:
                            data=secure.recv(5)
                            if data:secure.sendall(data)
                except (ssl.SSLError,OSError):pass
        thread=threading.Thread(target=serve);thread.start()
        try:
            result=subprocess.run([str(self.exe),str(listener.getsockname()[1]),host,str(self.path/(trust+'.pem'))],
                                  capture_output=True,text=True,timeout=4,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=0'))
        finally:listener.close();thread.join(2)
        self.assertNotIn('AddressSanitizer',result.stderr,result.stderr)
        self.assertNotIn('runtime error:',result.stderr,result.stderr)
        return result

    def test_verified_round_trip_and_read_timeout(self):
        r=self.exercise();self.assertEqual(r.returncode,0,r.stdout+r.stderr)
    def test_wrong_hostname_rejected(self):
        r=self.exercise(host='wrong.invalid');self.assertEqual(r.returncode,2,r.stdout+r.stderr)
    def test_untrusted_root_rejected(self):
        r=self.exercise(trust='other');self.assertEqual(r.returncode,2,r.stdout+r.stderr)
    def test_stalled_handshake_has_deadline(self):
        r=self.exercise(stall=True);self.assertEqual(r.returncode,2,r.stdout+r.stderr)

if __name__=='__main__':unittest.main()

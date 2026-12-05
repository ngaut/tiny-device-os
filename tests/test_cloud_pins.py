"""Cloud registration survives a fresh instance without transferring a long-term secret."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import auth


class CloudPins(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.public = self.private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex()
        self.device = "123456789abc"
        self.pin = hashlib.sha256(f"{self.device}:{self.public}".encode()).hexdigest()

    def store(self, pins):
        return auth.DeviceStore(Path(self.tmp.name) / "missing.json", "", pins=pins)

    async def connect(self, pins, bad_proof=False):
        cn = auth.new_nonce()
        hello = {"cnonce": cn, "device": self.device, "p256": self.public}
        sent = []

        async def send_str(raw):
            sent.append(json.loads(raw))

        async def close(**kwargs):
            pass

        async def receive(**kwargs):
            challenge = sent[-1]
            sn = challenge["snonce"]
            point = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(challenge["p256"]))
            shared = self.private.exchange(ec.ECDH(), point)
            info = f"jarvis-cloud-v1:{self.device}:{cn}:{sn}".encode()
            key = hashlib.sha256(shared + bytes([0, 0, 0, 1]) + info).hexdigest()
            self.assertEqual(challenge["proof"], auth.server_proof(key, cn, sn))
            mac = "0"*64 if bad_proof else auth.client_mac(key, sn, cn)
            return SimpleNamespace(data=json.dumps({"type": "auth", "mac": mac}))

        ws = SimpleNamespace(send_str=send_str, close=close, receive=receive)
        return await auth.handshake(ws, hello, self.store(pins)), sent

    async def test_fresh_instances(self):
        a, _ = await self.connect([self.pin])
        b, _ = await self.connect([self.pin])
        self.assertEqual(a[0], b[0])
        self.assertNotEqual(a[3], b[3])

    async def test_bad_proof(self):
        result, sent = await self.connect([self.pin], bad_proof=True)
        self.assertIsNone(result)
        self.assertEqual(sent[-1]["message"], "bad key")

    async def test_removed_pin(self):
        result, sent = await self.connect([])
        self.assertIsNone(result)
        self.assertEqual(sent[0]["message"], "unknown device")

    async def test_wrong_id(self):
        self.device = "123456789abd"
        result, _ = await self.connect([self.pin])
        self.assertIsNone(result)

    async def test_invalid_curve_point(self):
        self.public = "04" + "00"*64
        pin = hashlib.sha256(f"{self.device}:{self.public}".encode()).hexdigest()
        result, _ = await self.connect([pin])
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()

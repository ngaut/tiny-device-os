"""One Mac/badge pair per Keychain item. USB identity is independent of Jarvis Cloud."""
import ctypes as C
import datetime
import hashlib
import json
import os
import re
import ssl
import struct
import tempfile

SERVICE = b"tiny-device-os.usb.v1"
MARKER = b"JUSB-CERT-SET-v1"
SPACE = 1536


def address(value):
    name = value.replace(":", "").lower()
    if not re.fullmatch("[0-9a-f]{12}", name):
        raise ValueError("USB enrollment needs the badge's full serial number")
    return name


def keychain(mac, create=False):
    """Use the login Keychain directly. No password bytes in argv or terminal output."""
    api = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
    account = address(mac).encode()
    args = (None, len(SERVICE), SERVICE, len(account), account)
    n, data = C.c_uint32(), C.c_void_p()
    rc = api.SecKeychainFindGenericPassword(*args, C.byref(n), C.byref(data), None)
    if rc == -25300 and create:
        item = new_pair()
        blob = json.dumps(item).encode()
        rc = api.SecKeychainAddGenericPassword(*args, len(blob), blob, None)
        if rc == 0:
            return keychain(mac)
    if rc:
        raise PermissionError(f"USB identity unavailable (Keychain {rc}). Use the enrolled Mac account.")
    try:
        return json.loads(C.string_at(data, n.value))
    finally:
        api.SecKeychainItemFreeContent(None, data)


def new_pair():
    from cryptography import x509
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    from cryptography.hazmat.primitives import hashes, serialization as enc
    from cryptography.hazmat.primitives.asymmetric import ec

    def make(role, purpose):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, role)])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc))
                .not_valid_after(datetime.datetime(2050, 1, 1, tzinfo=datetime.timezone.utc))
                .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
                .add_extension(x509.ExtendedKeyUsage([purpose]),critical=False).sign(key,hashes.SHA256()))
        return dict(cert=cert.public_bytes(enc.Encoding.PEM).decode(),
                    key=key.private_bytes(enc.Encoding.PEM, enc.PrivateFormat.TraditionalOpenSSL,
                                          enc.NoEncryption()).decode())
    return dict(host=make("Owner",ExtendedKeyUsageOID.CLIENT_AUTH),
                badge=make("Badge",ExtendedKeyUsageOID.SERVER_AUTH))


def tls_context(pair):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("ECDHE-ECDSA-AES128-GCM-SHA256")
    ctx.check_hostname = False  # dedicated pinned leaf, no public CAs
    ctx.load_verify_locations(cadata=pair["badge"]["cert"])
    if pair.get("host"):
        # load_cert_chain needs paths. Use separate unlinked files, never the checkout.
        with tempfile.TemporaryFile() as cert, tempfile.TemporaryFile() as key:
            for stream, part in ((cert,"cert"),(key,"key")):
                stream.write(pair["host"][part].encode())
                stream.seek(0)
            ctx.load_cert_chain(f"/dev/fd/{cert.fileno()}", f"/dev/fd/{key.fileno()}")
    return ctx


def personalize(image, pair):
    """Patch only the reserved identity in an unsigned IDF app image. Never embed the Mac key."""
    if __package__:
        from .badge import image_ok, image_layout
    else:
        from badge import image_ok, image_layout
    from cryptography.hazmat.primitives import serialization as enc
    blank = MARKER + bytes(SPACE-len(MARKER))
    if not image_ok(image) or image.count(blank)!=1:
        raise ValueError("Expected an intact, unpersonalized USB-secure firmware build")
    pos=image.index(blank)
    check, hashed, segments=image_layout(image)
    if not hashed or check+33!=len(image) or not any(off<=pos and pos+SPACE<=off+n for off,n in segments):
        raise ValueError("Unexpected image layout")
    key=enc.load_pem_private_key(pair["badge"]["key"].encode(),password=None)
    fields=[ssl.PEM_cert_to_DER_cert(pair[role]["cert"]) for role in ("host","badge")]
    fields.append(key.private_bytes(enc.Encoding.DER, enc.PrivateFormat.TraditionalOpenSSL, enc.NoEncryption()))
    payload=b"".join(struct.pack(">H",len(f))+f for f in fields)
    if len(MARKER)+len(payload)>SPACE:
        raise ValueError("Oversized USB identity")
    buf=bytearray(image)
    start=pos+len(MARKER)
    buf[start:start+len(payload)]=payload
    for b in payload:
        buf[check]^=b
    buf[check+1:]=hashlib.sha256(buf[:check+1]).digest()
    if not image_ok(buf):
        raise ValueError("USB personalization image verification failed")
    return bytes(buf)

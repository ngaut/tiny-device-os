"""Finding Jarvis on the LAN, and pairing a new badge without putting the key into its firmware.

Discovery (UDP, port server.discovery_port, default 8766): a badge broadcasts
    {"v":1,"type":"discover","node":"badge"}
and every Jarvis server on the LAN answers the sender with
    {"v":1,"type":"here","port":8765,"name":"Jarvis"}

Pairing (over the normal WebSocket): a badge without a key opens /badge and sends
    {"v":1,"type":"pair","node":"badge","code":"482913"}
The server immediately issues a device key. Access follows the approval policy in Jarvis Admin.
"""
import asyncio
import json
import logging
import re

from . import protocol as P

log = logging.getLogger("jarvis.pairing")
_CODE = re.compile(r"[0-9]{6}")


class Discovery(asyncio.DatagramProtocol):
    def __init__(self, ws_port, name="Jarvis"):
        self.reply = json.dumps({"v": P.VERSION, "type": P.HERE, "port": ws_port, "name": name}).encode()
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if len(data) > 512:
            return
        try:
            m = json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if isinstance(m, dict) and m.get("type") == P.DISCOVER:
            self.transport.sendto(self.reply, addr)


async def start_discovery(host, udp_port, ws_port):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: Discovery(ws_port), local_addr=(host, udp_port), allow_broadcast=True)
    log.info("discovery on udp %s:%d", host, udp_port)
    return transport


async def pair(ws, ctx, m, remote):
    """Give the badge a stable credential so its owner can review it after disconnect."""
    code = m.get("code")
    node = str(m.get("node") or "badge")[:40]
    if not isinstance(code, str) or not _CODE.fullmatch(code):
        message = "pairing code must be six digits"
        await ws.send_str(json.dumps({"v": P.VERSION, "type": P.ERROR, "message": message}))
        await ws.close(message=message.encode())
        return ws
    device, key = await asyncio.to_thread(ctx["devices"].add, node, remote, code)
    await ws.send_str(json.dumps({"v": P.VERSION, "type": P.PAIRED, "device": device, "key": key}))
    log.info("paired %s (%s) as device %s", node, remote, device)
    await ws.close(message=b"paired")
    return ws

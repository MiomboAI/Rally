"""Bounded RFC 6455 server frames for the dashboard terminal. No extensions."""
from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct

from .terminal_wire import MAX_INPUT, read_exact

PROTOCOL = "rally.terminal.v1"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def upgrade(handler):
    headers = handler.headers
    keys = headers.get_all("Sec-WebSocket-Key", [])
    if (handler.request_version != "HTTP/1.1"
            or [v.lower() for v in headers.get_all("Upgrade", [])] != ["websocket"]
            or "upgrade" not in {t.strip().lower() for t in headers.get("Connection", "").split(",")}
            or headers.get_all("Sec-WebSocket-Version") != ["13"]
            or headers.get_all("Sec-WebSocket-Protocol") != [PROTOCOL]
            or "Transfer-Encoding" in headers or "Content-Length" in headers or len(keys) != 1):
        return False
    try:
        if len(base64.b64decode(keys[0], validate=True)) != 16:
            return False
    except ValueError:
        return False
    accept = hashlib.sha1((keys[0] + GUID).encode("ascii")).digest()
    handler.close_connection = True
    handler.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    handler.connection.settimeout(5)
    handler.send_response_only(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", base64.b64encode(accept).decode("ascii"))
    handler.send_header("Sec-WebSocket-Protocol", PROTOCOL)
    handler.end_headers()
    return True


def frame(sock, code, data=b""):
    size = len(data)
    if size < 126:
        header = bytes((128 | code, size))
    elif size <= 65535:
        header = struct.pack("!BBH", 128 | code, 126, size)
    else:
        header = struct.pack("!BBQ", 128 | code, 127, size)
    sock.sendall(header + data)


def send(sock, message):
    if isinstance(message, bytes):
        frame(sock, 2, message)
    else:
        frame(sock, 1, json.dumps(message).encode())


def receive(sock):
    """Read one browser message, including interleaved ping or pong frames."""
    kind, data = None, bytearray()
    while True:
        first, second = read_exact(sock, 2)
        opcode, final, length = first & 15, first & 128, second & 127
        if (first & 112 or not second & 128 or opcode not in (0, 1, 2, 8, 9, 10)
                or opcode >= 8 and (not final or length > 125) or length == 127):
            raise ValueError("invalid client frame")
        if length == 126:
            length, = struct.unpack("!H", read_exact(sock, 2))
            if length < 126:
                raise ValueError("invalid extended length")
        if opcode < 8 and (length + len(data) > MAX_INPUT or not length):
            raise ValueError("invalid browser message length")
        mask = read_exact(sock, 4)
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(read_exact(sock, length)))
        if opcode == 8:
            raise EOFError
        if opcode in (9, 10):
            if opcode == 9:
                frame(sock, 10, payload)
            if kind is None:
                return None
            continue
        if (kind is None) != (opcode != 0):
            raise ValueError("invalid continuation")
        kind = kind or opcode
        data.extend(payload)
        if final:
            if kind == 2:
                return bytes(data)
            control = json.loads(data.decode())
            if not isinstance(control, dict):
                raise ValueError("expected a control message")
            return control

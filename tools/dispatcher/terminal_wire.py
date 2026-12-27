"""Bounded terminal frames on a single, already authenticated peer connection."""
from __future__ import annotations

import json
import struct

from . import terminal

MAX_OUTPUT = 65536
MAX_INPUT = 4096
HEADER = struct.Struct("!cI")


def dimensions(message):
    if (not isinstance(message, dict) or message.keys() != {"cols", "rows"}
            or type(message["cols"]) is not int or type(message["rows"]) is not int
            or not 20 <= message["cols"] <= 500 or not 5 <= message["rows"] <= 200):
        raise terminal.Unavailable("Invalid terminal dimensions.")
    return message["cols"], message["rows"]


def read_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError
        data.extend(chunk)
    return bytes(data)


def send(sock, message):
    kind, data = (b"B", message) if isinstance(message, bytes) else (b"J", json.dumps(message).encode())
    if not 0 < len(data) <= MAX_OUTPUT:
        raise ValueError("invalid terminal frame size")
    sock.sendall(HEADER.pack(kind, len(data)) + data)


def receive(sock, *, limit=MAX_INPUT):
    kind, size = HEADER.unpack(read_exact(sock, HEADER.size))
    if kind not in (b"B", b"J") or not 0 < size <= limit:
        raise ValueError("invalid terminal frame")
    raw = read_exact(sock, size)
    if kind == b"B":
        return raw
    message = json.loads(raw.decode())
    if not isinstance(message, dict):
        raise ValueError("expected terminal control frame")
    return message

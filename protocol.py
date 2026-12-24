"""CDDAP v2 wire format shared by the coordinator and clients.

The fixed header is exactly 13 bytes, in network byte order (``!BBHQB``):
  byte 0      : version (high 4 bits) + message type (low 4 bits)
  byte 1      : client ID (0 represents the server)
  bytes 2-3   : sequence / command ID
  bytes 4-11  : timestamp in microseconds since the Unix epoch
  byte 12     : action command

Message-specific payloads are fixed: SYNC_REPLY carries the server receive
stamp (8 bytes); ACTION_CONFIRM carries the client's signed server-minus-local
offset estimate (8 bytes). The entire UDP application datagram is <=256 bytes.
"""
from __future__ import annotations

import math
import struct
import time

HEADER_FMT = "!BBHQB"
HEADER_SIZE = struct.calcsize(HEADER_FMT)
MAX_PACKET_SIZE = 256
VERSION = 2

SYNC_REQ = 0
SYNC_REPLY = 1
EXECUTE_AT = 2
ACTION_CONFIRM = 3
TYPE_NAMES = {
    SYNC_REQ: "SYNC_REQ",
    SYNC_REPLY: "SYNC_REPLY",
    EXECUTE_AT: "EXECUTE_AT",
    ACTION_CONFIRM: "ACTION_CONFIRM",
}
ACTION_CONFIRM_PAYLOAD_FMT = "!q"
ACTION_CONFIRM_PAYLOAD_SIZE = struct.calcsize(ACTION_CONFIRM_PAYLOAD_FMT)


def now_us() -> int:
    """Wall-clock timestamp, microseconds since the Unix epoch."""
    return time.time_ns() // 1_000


def _validate_payload(msg_type: int, payload: bytes) -> None:
    expected = {
        SYNC_REQ: 0,
        SYNC_REPLY: 8,
        EXECUTE_AT: 0,
        ACTION_CONFIRM: ACTION_CONFIRM_PAYLOAD_SIZE,
    }[msg_type]
    if len(payload) != expected:
        raise ValueError(f"{TYPE_NAMES[msg_type]} payload must be exactly {expected} bytes")


def pack(msg_type: int, client_id: int, seq: int, timestamp: int,
         command: int = 0, payload: bytes = b"") -> bytes:
    """Serialize one CDDAP v2 datagram in network byte order."""
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    if msg_type not in TYPE_NAMES:
        raise ValueError("unsupported message type")
    _validate_payload(msg_type, payload)
    for name, value, maximum in (
        ("client_id", client_id, 255),
        ("seq", seq, 65535),
        ("timestamp", timestamp, (1 << 64) - 1),
        ("command", command, 255),
    ):
        if not isinstance(value, int) or not 0 <= value <= maximum:
            raise ValueError(f"{name} must be an integer in [0, {maximum}]")
    if HEADER_SIZE + len(payload) > MAX_PACKET_SIZE:
        raise ValueError("UDP application packet exceeds 256 bytes")
    version_and_type = (VERSION << 4) | msg_type
    return struct.pack(HEADER_FMT, version_and_type, client_id,
                       seq, timestamp, command) + payload


def unpack(data: bytes) -> dict:
    """Validate and deserialize one CDDAP v2 datagram."""
    if not HEADER_SIZE <= len(data) <= MAX_PACKET_SIZE:
        raise ValueError("invalid packet size")
    vt, client_id, seq, ts, cmd = struct.unpack(HEADER_FMT, data[:HEADER_SIZE])
    version, msg_type = vt >> 4, vt & 0x0F
    if version != VERSION:
        raise ValueError(f"unsupported version: {version}")
    if msg_type not in TYPE_NAMES:
        raise ValueError(f"unsupported message type: {msg_type}")
    payload = data[HEADER_SIZE:]
    _validate_payload(msg_type, payload)
    return {
        "version": version,
        "type": msg_type,
        "client_id": client_id,
        "seq": seq,
        "timestamp": ts,
        "command": cmd,
        "payload": payload,
    }


def pack_execute_at(command_id: int, execute_at_us: int, command: int = 1) -> bytes:
    """Create a future-deadline command (server sends with client ID 0)."""
    return pack(EXECUTE_AT, 0, command_id, execute_at_us, command)


def pack_action_confirm(client_id: int, command_id: int, executed_at_us: int,
                        offset_us: int | float, command: int = 1) -> bytes:
    """Encode local execution time and the client's signed server-clock offset.

    ``offset_us`` is defined as server clock minus client clock. The server can
    estimate the execution time in its own domain as timestamp + offset_us.
    The reported value is an estimate, not an independently authenticated fact.
    """
    if client_id == 0:
        raise ValueError("ACTION_CONFIRM must have non-zero client_id")
    if isinstance(offset_us, bool) or not isinstance(offset_us, (int, float)):
        raise TypeError("offset_us must be a finite number")
    if not math.isfinite(offset_us):
        raise ValueError("offset_us must be finite")
    offset = int(round(offset_us))
    if not -(1 << 63) <= offset < (1 << 63):
        raise ValueError("offset_us is outside the signed 64-bit range")
    payload = struct.pack(ACTION_CONFIRM_PAYLOAD_FMT, offset)
    return pack(ACTION_CONFIRM, client_id, command_id, executed_at_us,
                command, payload)

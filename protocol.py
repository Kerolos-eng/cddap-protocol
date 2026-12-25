"""CDDAP v2 wire format, shared by the server and clients.

The header is exactly 13 bytes, in network byte order:
  byte 0      : version (high 4 bits) + message type (low 4 bits)
  byte 1      : client ID (0 represents the server)
  bytes 2-3   : sequence / command ID
  bytes 4-11  : timestamp in microseconds since the Unix epoch
  byte 12     : action command
The remaining bytes (if any) are the payload. Entire datagram <= 256 bytes.

Type-specific payloads (v2):
  SYNC_REPLY     : 8 bytes, unsigned 64-bit server receive time t2 (!Q)
  ACTION_CONFIRM : 8 bytes, signed 64-bit offset_us estimate (!q);
                   server-domain execution time = timestamp + offset_us
  SYNC_REQ       : no payload
  EXECUTE_AT     : no payload

Receivers reject unknown versions/types, invalid sizes, and wrong
type-specific payload lengths (see validate_payload_lengths).
"""
from __future__ import annotations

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

# Exact payload lengths enforced per message type in v2.
EXPECTED_PAYLOAD_SIZES = {
    SYNC_REQ: 0,
    SYNC_REPLY: 8,
    EXECUTE_AT: 0,
    ACTION_CONFIRM: 8,
}


def now_us() -> int:
    """Wall-clock timestamp, microseconds since the Unix epoch."""
    return time.time_ns() // 1_000


def pack(msg_type: int, client_id: int, seq: int, timestamp: int,
         command: int = 0, payload: bytes = b"") -> bytes:
    """Serialize a single CDDAP datagram.

    `seq` is the command ID for EXECUTE_AT and ACTION_CONFIRM. All three
    transmissions of the same command must use exactly the same ID.
    """
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    if msg_type not in TYPE_NAMES:
        raise ValueError("unsupported message type")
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
    """Validate and deserialize one CDDAP datagram."""
    if not HEADER_SIZE <= len(data) <= MAX_PACKET_SIZE:
        raise ValueError("invalid packet size")
    vt, client_id, seq, ts, cmd = struct.unpack(HEADER_FMT, data[:HEADER_SIZE])
    version, msg_type = vt >> 4, vt & 0x0F
    if version != VERSION:
        raise ValueError(f"unsupported version: {version}")
    if msg_type not in TYPE_NAMES:
        raise ValueError(f"unsupported message type: {msg_type}")
    return {
        "version": version,
        "type": msg_type,
        "client_id": client_id,
        "seq": seq,
        "timestamp": ts,
        "command": cmd,
        "payload": data[HEADER_SIZE:],
    }


def validate_payload_lengths(msg: dict) -> None:
    """Reject packets whose payload length does not match the v2 type spec."""
    expected = EXPECTED_PAYLOAD_SIZES[msg["type"]]
    actual = len(msg["payload"])
    if actual != expected:
        raise ValueError(
            f"{TYPE_NAMES[msg['type']]} payload must be {expected} bytes, got {actual}")


def pack_sync_reply(seq: int, t3: int, t2: int) -> bytes:
    """Server -> client sync reply: timestamp carries t3, payload carries t2."""
    return pack(SYNC_REPLY, 0, seq, t3, payload=struct.pack("!Q", t2))


def pack_execute_at(command_id: int, execute_at_us: int, command: int = 1) -> bytes:
    """Create a future-deadline command (server sends with client ID 0)."""
    return pack(EXECUTE_AT, 0, command_id, execute_at_us, command)


def pack_action_confirm(client_id: int, command_id: int,
                        executed_at_us: int, command: int = 1,
                        offset_us: float = 0.0) -> bytes:
    """Create a client's execution confirmation (v2, offset-bearing).

    `executed_at_us` is the actual execution instant in the client's
    *local* clock domain. The signed 64-bit payload carries the offset
    estimate used at execution (server clock minus client clock), so the
    server computes the estimated server-domain execution time as
    `executed_at_us + offset_us`. The value is client-reported and
    unauthenticated; it is a measurement aid, not proof against a faulty
    or malicious client.
    """
    if client_id == 0:
        raise ValueError("ACTION_CONFIRM must have non-zero client_id")
    return pack(ACTION_CONFIRM, client_id, command_id, executed_at_us, command,
                payload=struct.pack("!q", int(round(offset_us))))


def unpack_offset_us(msg: dict) -> int:
    """Extract the signed offset payload from an ACTION_CONFIRM message."""
    if msg["type"] != ACTION_CONFIRM:
        raise ValueError("offset payload only exists on ACTION_CONFIRM")
    if len(msg["payload"]) != 8:
        raise ValueError("ACTION_CONFIRM payload must be 8 bytes")
    (offset,) = struct.unpack("!q", msg["payload"])
    return offset

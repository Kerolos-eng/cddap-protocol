"""protocol.py - the header "contract" shared by server and clients.

Header layout (13 bytes total), network byte order:
  byte 0      : version (high 4 bits) + message type (low 4 bits)
  byte 1      : client_id
  bytes 2-3   : sequence number
  bytes 4-11  : timestamp, microseconds since 1970 (64 bits)
  byte 12     : action command
Everything after the 13 bytes is the payload.
"""
import struct
import time

HEADER_FMT = "!BBHQB"                       # 1 + 1 + 2 + 8 + 1 bytes
HEADER_SIZE = struct.calcsize(HEADER_FMT)   # = 13
VERSION = 1

# Message types (our "dictionary")
SYNC_REQ = 0
SYNC_REPLY = 1
EXECUTE_AT = 2
ACTION_CONFIRM = 3
TYPE_NAMES = {0: "SYNC_REQ", 1: "SYNC_REPLY", 2: "EXECUTE_AT", 3: "ACTION_CONFIRM"}


def now_us():
    """Current time in microseconds."""
    return int(time.time() * 1_000_000)


def pack(msg_type, client_id, seq, timestamp, command=0, payload=b""):
    """Turn fields into bytes."""
    version_and_type = (VERSION << 4) | msg_type
    return struct.pack(HEADER_FMT, version_and_type, client_id,
                       seq % 65536, timestamp, command) + payload


def unpack(data):
    """Turn bytes back into fields."""
    if len(data) < HEADER_SIZE:
        raise ValueError("packet too short")
    vt, client_id, seq, ts, cmd = struct.unpack(HEADER_FMT, data[:HEADER_SIZE])
    return {"version": vt >> 4, "type": vt & 0x0F, "client_id": client_id,
            "seq": seq, "timestamp": ts, "command": cmd,
            "payload": data[HEADER_SIZE:]}

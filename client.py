"""client.py - usage: python client.py <client_id>
Sends SYNC_REQ, receives SYNC_REPLY, computes RTT and clock offset."""
import socket
import struct
import sys
from protocol import *

SERVER = ("127.0.0.1", 5000)
client_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.settimeout(2.0)                             # don't wait forever

seq = 1
t1 = now_us()                                    # client send time
sock.sendto(pack(SYNC_REQ, client_id, seq, t1), SERVER)
print(f"[client {client_id}] TX SYNC_REQ seq={seq} t={t1}", flush=True)

try:
    data, _ = sock.recvfrom(1024)
except socket.timeout:
    print(f"[client {client_id}] no reply (timeout)")
    sys.exit(1)

t4 = now_us()                                    # client receive time
msg = unpack(data)
t3 = msg["timestamp"]                            # server send time
(t2,) = struct.unpack("!Q", msg["payload"])      # server receive time

rtt = (t4 - t1) - (t3 - t2)                      # network time only
offset = ((t2 - t1) + (t3 - t4)) / 2             # server clock minus my clock
print(f"[client {client_id}] RX SYNC_REPLY seq={msg['seq']} "
      f"RTT={rtt} us  offset={offset:.0f} us", flush=True)

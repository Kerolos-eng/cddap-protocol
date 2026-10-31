"""server.py - listens for SYNC_REQ and answers with SYNC_REPLY."""
import socket
import struct
from protocol import *

HOST, PORT = "127.0.0.1", 5000

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)   # DGRAM = UDP
sock.bind((HOST, PORT))
print(f"[server] listening on {HOST}:{PORT}", flush=True)

while True:
    data, addr = sock.recvfrom(1024)
    t2 = now_us()                                # time the request arrived
    try:
        msg = unpack(data)
    except ValueError:
        continue                                 # ignore broken packets
    print(f"[server] RX {TYPE_NAMES.get(msg['type'])} from client "
          f"{msg['client_id']} seq={msg['seq']} t={t2}", flush=True)

    if msg["type"] == SYNC_REQ:
        t3 = now_us()                            # time we send the reply
        reply = pack(SYNC_REPLY, 0, msg["seq"], t3, payload=struct.pack("!Q", t2))
        sock.sendto(reply, addr)
        print(f"[server] TX SYNC_REPLY to client {msg['client_id']} "
              f"seq={msg['seq']} t={t3}", flush=True)

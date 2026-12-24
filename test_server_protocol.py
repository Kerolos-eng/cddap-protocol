"""Task-2 tests; run with python -m unittest -v."""
import csv
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from protocol import (
    ACTION_CONFIRM, EXECUTE_AT, HEADER_SIZE, MAX_PACKET_SIZE, SYNC_REPLY,
    SYNC_REQ, VERSION, now_us, pack, pack_action_confirm, pack_execute_at, unpack,
)
from server import SyncTechServer


class ProtocolTests(unittest.TestCase):
    def test_header_and_roundtrip(self):
        self.assertEqual(HEADER_SIZE, 13)
        self.assertEqual(VERSION, 2)
        data = pack_execute_at(42, 1_700_000_000_000_000, command=7)
        self.assertEqual(len(data), 13)
        msg = unpack(data)
        self.assertEqual((msg["type"], msg["seq"], msg["command"]), (EXECUTE_AT, 42, 7))
        self.assertEqual(msg["timestamp"], 1_700_000_000_000_000)
        confirmation = unpack(pack_action_confirm(2, 42, 123, offset_us=-9_250, command=7))
        self.assertEqual(confirmation["client_id"], 2)
        self.assertEqual(struct.unpack("!q", confirmation["payload"])[0], -9_250)

    def test_validations(self):
        with self.assertRaises(ValueError):
            pack(SYNC_REQ, 1, 1, now_us(), payload=b"a" * MAX_PACKET_SIZE)
        with self.assertRaises(ValueError):
            unpack(b"short")
        with self.assertRaises(ValueError):
            unpack(bytes([0xF0]) + b"\x00" * (HEADER_SIZE - 1))
        with self.assertRaises(ValueError):
            unpack(bytes([0x1F]) + b"\x00" * (HEADER_SIZE - 1))
        with self.assertRaises(ValueError):
            unpack(pack(SYNC_REQ, 1, 1, now_us()) + b"x" * 244)
        with self.assertRaises(ValueError):
            pack_action_confirm(0, 1, now_us(), offset_us=0)

    def test_message_specific_payload_lengths(self):
        with self.assertRaises(ValueError):
            unpack(pack(SYNC_REQ, 1, 1, now_us()) + b"x")
        with self.assertRaises(ValueError):
            pack(ACTION_CONFIRM, 1, 1, now_us(), payload=b"")

    def test_phase1_sync_compat(self):
        t2 = now_us()
        reply = pack(SYNC_REPLY, 0, 8, t2 + 9, payload=struct.pack("!Q", t2))
        self.assertEqual(struct.unpack("!Q", unpack(reply)["payload"])[0], t2)


class ServerIntegrationTests(unittest.TestCase):
    def test_four_client_50_command_simulation(self):
        """Simulated responders confirm every unique command and ignore copies.

        This tests the server/protocol in-process on loopback; it does not
        certify timing accuracy of the separate client implementation.
        """
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "events.jsonl"
            summary = Path(folder) / "summary.csv"
            port_probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            port_probe.bind(("127.0.0.1", 0))
            port = port_probe.getsockname()[1]
            port_probe.close()
            srv = SyncTechServer(
                port=port, client_count=4, command_count=50,
                lead_ms=300, spacing_ms=2, interval_ms=300,
                registration_timeout=5, confirmation_timeout=0.15,
                log_path=str(log), summary_path=str(summary),
            )
            errors = []

            def run_server():
                try:
                    srv.run()
                except BaseException as error:
                    errors.append(error)

            thread = threading.Thread(target=run_server, daemon=True)
            thread.start()
            clients = []
            try:
                time.sleep(0.08)
                for client_id in range(1, 5):
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.settimeout(0.04)
                    sock.sendto(pack(SYNC_REQ, client_id, 1, now_us()), ("127.0.0.1", port))
                    clients.append(sock)
                received = {i: set() for i in range(1, 5)}
                # Each simulated client's local clock differs from the server.
                offsets = {1: 120_000, 2: -80_000, 3: 30_000, 4: -70_000}
                end = time.monotonic() + 20
                while thread.is_alive() and time.monotonic() < end:
                    for client_id, sock in enumerate(clients, 1):
                        try:
                            data, _ = sock.recvfrom(257)
                        except socket.timeout:
                            continue
                        msg = unpack(data)
                        if msg["type"] != EXECUTE_AT or msg["seq"] in received[client_id]:
                            continue
                        received[client_id].add(msg["seq"])
                        # Loopback simulation: timestamp exactly at the deadline.
                        local_execution_us = msg["timestamp"] - offsets[client_id]
                        sock.sendto(pack_action_confirm(
                                        client_id, msg["seq"], local_execution_us,
                                        offset_us=offsets[client_id], command=msg["command"]),
                                    ("127.0.0.1", port))
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())
                self.assertFalse(errors, errors)
                self.assertTrue(all(len(ids) == 50 for ids in received.values()), received)
                with summary.open(newline="", encoding="utf-8") as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 50)
                self.assertTrue(all(int(r["received_count"]) == 4 for r in rows))
                self.assertTrue(all(float(r["divergence_ms"]) == 0 for r in rows))
                self.assertTrue(all(r["time_basis"] == "client_reported_offset_estimate" for r in rows))
                self.assertTrue(all(float(r["max_abs_target_error_ms"]) == 0 for r in rows))
            finally:
                for sock in clients:
                    sock.close()


if __name__ == "__main__":
    unittest.main()

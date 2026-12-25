"""CDDAP v2 protocol + server tests; run with ``python -m unittest -v``."""
import csv
import json
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from protocol import (
    ACTION_CONFIRM, EXECUTE_AT, HEADER_SIZE, MAX_PACKET_SIZE, SYNC_REPLY,
    SYNC_REQ, now_us, pack, pack_action_confirm, pack_execute_at, unpack,
    unpack_offset_us, validate_payload_lengths,
)
from server import SyncTechServer

HERE = Path(__file__).resolve().parent


def free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class ProtocolTests(unittest.TestCase):
    def test_header_and_roundtrip(self):
        self.assertEqual(HEADER_SIZE, 13)
        data = pack_execute_at(42, 1_700_000_000_000_000, command=7)
        self.assertEqual(len(data), 13)
        msg = unpack(data)
        self.assertEqual((msg["type"], msg["seq"], msg["command"]), (EXECUTE_AT, 42, 7))
        self.assertEqual(msg["timestamp"], 1_700_000_000_000_000)
        self.assertEqual(unpack(pack_action_confirm(2, 42, 123, 7))["client_id"], 2)

    def test_v2_exact_payload_sizes(self):
        # EXECUTE_AT / SYNC_REQ carry no payload; SYNC_REPLY and
        # ACTION_CONFIRM carry exactly 8 bytes in v2.
        self.assertEqual(len(pack_execute_at(1, now_us())), 13)
        self.assertEqual(len(pack(SYNC_REQ, 1, 1, now_us())), 13)
        t2 = now_us()
        reply = pack(SYNC_REPLY, 0, 8, t2 + 9, payload=struct.pack("!Q", t2))
        self.assertEqual(len(reply), 21)
        self.assertEqual(struct.unpack("!Q", unpack(reply)["payload"])[0], t2)
        confirm = pack_action_confirm(2, 42, 123_456, 7, offset_us=-2_500)
        self.assertEqual(len(confirm), 21)
        self.assertEqual(unpack_offset_us(unpack(confirm)), -2_500)

    def test_v2_payload_length_validation(self):
        good = unpack(pack_action_confirm(2, 1, now_us(), 1, offset_us=10))
        validate_payload_lengths(good)  # must not raise
        bad = unpack(pack(EXECUTE_AT, 0, 1, now_us(), 1, payload=b"x"))
        with self.assertRaises(ValueError):
            validate_payload_lengths(bad)
        bad2 = unpack(pack(SYNC_REPLY, 0, 1, now_us(), payload=b"short"))
        with self.assertRaises(ValueError):
            validate_payload_lengths(bad2)

    def test_validations(self):
        with self.assertRaises(ValueError):
            pack(SYNC_REQ, 1, 1, now_us(), payload=b"a" * MAX_PACKET_SIZE)
        with self.assertRaises(ValueError):
            unpack(b"short")
        with self.assertRaises(ValueError):
            unpack(bytes([0xF0]) + b"\x00" * (HEADER_SIZE - 1))  # bad version
        with self.assertRaises(ValueError):
            unpack(bytes([0x1F]) + b"\x00" * (HEADER_SIZE - 1))  # bad type
        with self.assertRaises(ValueError):
            unpack(pack(SYNC_REQ, 1, 1, now_us()) + b"x" * 244)
        with self.assertRaises(ValueError):
            pack_action_confirm(0, 1, now_us())

    def test_v2_confirm_offset_calibration(self):
        # Server-domain time = local timestamp + client-reported offset.
        confirm = pack_action_confirm(3, 7, 1_000_000, 1, offset_us=250)
        msg = unpack(confirm)
        self.assertEqual(msg["timestamp"] + unpack_offset_us(msg), 1_000_250)

    def test_v1_packets_rejected(self):
        # A v1 datagram (version nibble 1) must not be accepted by v2 code.
        v1 = struct.pack("!BBHQB", (1 << 4) | EXECUTE_AT, 0, 1, now_us(), 1)
        with self.assertRaises(ValueError):
            unpack(v1)


class ServerIntegrationTests(unittest.TestCase):
    def test_four_client_50_command_simulation(self):
        """Simulated responders confirm every unique command and ignore copies.

        This tests the server/protocol in-process on loopback; it does not
        certify timing accuracy of the separate client implementation.
        """
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "events.jsonl"
            summary = Path(folder) / "summary.csv"
            port = free_port()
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
                        # Loopback simulation: confirm exactly at the deadline
                        # with a zero offset (v2 offset-bearing confirmation).
                        sock.sendto(pack_action_confirm(client_id, msg["seq"],
                                                        msg["timestamp"], msg["command"],
                                                        offset_us=0),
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
                self.assertTrue(all(r["time_basis"] == "calibrated_server_clock" for r in rows))
            finally:
                for sock in clients:
                    sock.close()


class LatePacketRelayIntegrationTests(unittest.TestCase):
    """v2 late-packet check through the user-space relay (not kernel netem).

    The relay delays server->client traffic by 350 ms while the command
    lead time is 300 ms, so every EXECUTE_AT arrives after its deadline.
    Synchronized clients must log a late drop and send neither an
    execution nor a confirmation.
    """

    def test_delayed_command_dropped_without_execution(self):
        from client import CDDAPClient

        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            server_port = free_port()
            relay_port = free_port()
            ready = folder / "relay_ready.json"
            relay = subprocess.Popen(
                [sys.executable, str(HERE / "netem_relay.py"),
                 "--scenario", "late_packet", "--seed", "101",
                 "--server-port", str(server_port), "--relay-port", str(relay_port),
                 "--ready-file", str(ready),
                 "--counts-file", str(folder / "relay_counts.json")],
                cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            server = SyncTechServer(
                port=server_port, client_count=4, command_count=1,
                lead_ms=300, spacing_ms=20, interval_ms=400,
                registration_timeout=8, confirmation_timeout=0.3,
                log_path=str(folder / "server.jsonl"),
                summary_path=str(folder / "server.csv"))
            server_errors = []

            def run_server():
                try:
                    server.run()
                except BaseException as exc:  # noqa: BLE001
                    server_errors.append(exc)

            server_thread = threading.Thread(target=run_server, daemon=True)
            clients = [CDDAPClient(
                cid, port=relay_port, expected_commands=1, sync_interval_ms=20,
                max_runtime_s=6,
                log_path=folder / f"client_{cid}.jsonl",
                metrics_path=folder / f"client_{cid}.csv")
                for cid in range(1, 5)]
            client_threads = [threading.Thread(target=c.run, daemon=True) for c in clients]
            try:
                deadline = time.monotonic() + 8
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists(), "relay did not start")
                server_thread.start()
                time.sleep(0.1)
                for thread in client_threads:
                    thread.start()
                for thread in client_threads:
                    thread.join(timeout=8)
                server_thread.join(timeout=4)
            finally:
                relay.terminate()
                try:
                    relay.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    relay.kill()
            # Every EXECUTE_AT arrived after its deadline: dropped, never
            # executed, and no confirmation sent by any client.
            for client in clients:
                self.assertGreaterEqual(client.deadline_miss_count, 1)
                self.assertEqual(client.execution_rows, [])
                events = [json.loads(line) for line in
                          client.log_path.read_text().splitlines() if line.strip()]
                kinds = [e["event"] for e in events]
                self.assertIn("deadline_miss", kinds)
                self.assertNotIn("action_executed", kinds)
                self.assertNotIn("confirmation_sent", kinds)


if __name__ == "__main__":
    unittest.main()

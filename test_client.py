"""Phase-2 client tests; run with ``python -m unittest -v``."""
import csv
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from client import CDDAPClient, OffsetEstimator
from protocol import now_us
from server import SyncTechServer


class OffsetEstimatorTests(unittest.TestCase):
    def test_four_timestamp_math_and_rolling_mean(self):
        estimator = OffsetEstimator(max_samples=2)
        rtt, offset = estimator.add_exchange(1_000_000, 1_010_000, 1_012_000, 1_004_000)
        self.assertEqual(rtt, 2_000)
        self.assertEqual(offset, 9_000)
        estimator.add_exchange(2_000_000, 2_010_200, 2_012_200, 2_004_200)
        estimator.add_exchange(3_000_000, 3_010_400, 3_012_400, 3_004_400)
        self.assertEqual(estimator.sample_count, 2)
        self.assertAlmostEqual(estimator.offset_us, 9_100)
        self.assertAlmostEqual(estimator.rtt_variance_us2, 10_000)

    def test_negative_rtt_rejected(self):
        with self.assertRaises(ValueError):
            OffsetEstimator().add_exchange(10, 20, 30, 15)


class ClientPacketHandlingTests(unittest.TestCase):
    def make_client(self, folder):
        client = CDDAPClient(1, expected_commands=1,
                             log_path=Path(folder) / "events.jsonl",
                             metrics_path=Path(folder) / "metrics.csv")
        client.estimator.add_exchange(1_000_000, 1_001_000, 1_002_000, 1_001_000)
        return client

    def test_late_command_is_dropped_and_logged(self):
        with tempfile.TemporaryDirectory() as folder:
            client = self.make_client(folder)
            client.handle_execute_at({"client_id": 0, "seq": 9, "timestamp": now_us() - 1,
                                      "command": 1, "payload": b""})
            self.assertEqual(client.deadline_miss_count, 1)
            self.assertFalse(client.pending)
            self.assertIn(9, client.seen_commands)

    def test_duplicate_command_is_not_buffered_twice(self):
        with tempfile.TemporaryDirectory() as folder:
            client = self.make_client(folder)
            packet = {"client_id": 0, "seq": 9, "timestamp": now_us() + 1_000_000,
                      "command": 1, "payload": b""}
            client.handle_execute_at(packet)
            client.handle_execute_at(packet)
            self.assertEqual(len(client.pending), 1)
            self.assertIn(9, client.seen_commands)

    def test_command_before_first_sync_can_be_retried_after_sync(self):
        with tempfile.TemporaryDirectory() as folder:
            client = CDDAPClient(1, expected_commands=1,
                                 log_path=Path(folder) / "events.jsonl",
                                 metrics_path=Path(folder) / "metrics.csv")
            packet = {"client_id": 0, "seq": 1, "timestamp": now_us() + 1_000_000,
                      "command": 1, "payload": b""}
            client.handle_execute_at(packet)
            self.assertNotIn(1, client.seen_commands)
            self.assertEqual(client.deadline_miss_count, 1)

            client.estimator.add_exchange(1_000, 1_000, 1_000, 1_000)
            client.handle_execute_at(packet)
            self.assertIn(1, client.seen_commands)
            self.assertIn(1, client.pending)


class FourClientEndToEndTests(unittest.TestCase):
    def test_four_clients_execute_each_command_once(self):
        with tempfile.TemporaryDirectory() as folder:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            server = SyncTechServer(
                port=port, client_count=4, command_count=50,
                lead_ms=300, spacing_ms=2, interval_ms=300,
                registration_timeout=4, confirmation_timeout=0.4,
                log_path=str(Path(folder) / "server.jsonl"),
                summary_path=str(Path(folder) / "server.csv"),
            )
            failures = []

            def run_server():
                try:
                    server.run()
                except BaseException as exc:
                    failures.append(exc)

            server_thread = threading.Thread(target=run_server, daemon=True)
            server_thread.start()
            clients = [CDDAPClient(
                i, port=port, expected_commands=50, sync_interval_ms=20,
                max_runtime_s=25,
                log_path=Path(folder) / f"client_{i}.jsonl",
                metrics_path=Path(folder) / f"client_{i}.csv",
            ) for i in range(1, 5)]
            results = {}
            threads = [threading.Thread(target=lambda c=c: results.setdefault(c.client_id, c.run()),
                                        daemon=True) for c in clients]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=22)
            server_thread.join(timeout=3)
            self.assertTrue(all(not thread.is_alive() for thread in threads), "clients timed out")
            self.assertFalse(server_thread.is_alive(), "server did not finish")
            self.assertFalse(failures, failures)
            self.assertEqual(results, {1: 0, 2: 0, 3: 0, 4: 0})
            self.assertTrue(all(len(client.execution_rows) == 50 for client in clients))
            self.assertTrue(all(client.estimator.sample_count > 1 for client in clients))
            for client in clients:
                ids = [row["command_id"] for row in client.execution_rows]
                self.assertEqual(len(ids), len(set(ids)))
                with (Path(folder) / f"client_{client.client_id}.csv").open(
                        newline="", encoding="utf-8") as metrics_stream:
                    self.assertEqual(len(list(csv.DictReader(metrics_stream))), 51)
            with (Path(folder) / "server.csv").open(newline="", encoding="utf-8") as stream:
                summaries = list(csv.DictReader(stream))
            self.assertEqual(len(summaries), 50)
            self.assertTrue(all(int(row["received_count"]) == 4 for row in summaries))
            with (Path(folder) / "server.jsonl").open(encoding="utf-8") as stream:
                events = [json.loads(line)["event"] for line in stream]
            self.assertGreater(events.count("duplicate_confirmation"), 0)


if __name__ == "__main__":
    unittest.main()

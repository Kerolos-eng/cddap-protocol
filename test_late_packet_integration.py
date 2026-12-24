"""End-to-end v2 late-packet test over the deterministic user-space relay."""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from netem_relay import Relay
from server import SyncTechServer

ROOT = Path(__file__).resolve().parent


def choose_free_ports() -> tuple[int, int]:
    """Choose a server port and a contiguous four-port client relay block."""
    for _ in range(40):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            server_port = sock.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            base_port = sock.getsockname()[1] - 1
        if base_port < 1024 or base_port + 4 > 65535:
            continue
        held: list[socket.socket] = []
        try:
            for port in [server_port, *(base_port + cid for cid in range(1, 5))]:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.bind(("127.0.0.1", port))
                held.append(sock)
            return server_port, base_port
        except OSError:
            continue
        finally:
            for sock in held:
                sock.close()
    raise RuntimeError("could not reserve a server port and four-port relay block")


def read_events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class WarmupServer(SyncTechServer):
    """Test server that allows the long-delay sync replies to reach all clients."""

    def register_clients(self) -> None:
        super().register_clients()
        time.sleep(0.8)


class LatePacketIntegrationTests(unittest.TestCase):
    def test_v2_clients_drop_command_delayed_beyond_its_deadline(self) -> None:
        server_port, base_port = choose_free_ports()
        with tempfile.TemporaryDirectory(prefix="cddap-late-") as directory:
            out = Path(directory)
            relay = Relay("late_packet", 4, server_port, base_port,
                          "127.0.0.1", seed=101)
            relay_thread = threading.Thread(target=relay.run, args=(None,), daemon=True)
            relay_thread.start()

            server = WarmupServer(
                host="127.0.0.1", port=server_port, client_count=4,
                command_count=1, lead_ms=300, spacing_ms=20, interval_ms=800,
                registration_timeout=8, confirmation_timeout=0.2,
                log_path=str(out / "server.jsonl"),
                summary_path=str(out / "summary.csv"),
            )
            server_errors: list[BaseException] = []

            def run_server() -> None:
                try:
                    server.run()
                except BaseException as exc:
                    server_errors.append(exc)

            server_thread = threading.Thread(target=run_server, daemon=True)
            server_thread.start()
            clients = []
            try:
                deadline = time.monotonic() + 5
                while not (out / "server.jsonl").exists():
                    if time.monotonic() >= deadline:
                        self.fail("server did not start")
                    time.sleep(0.02)

                import subprocess
                import sys

                for client_id in range(1, 5):
                    clients.append(subprocess.Popen(
                        [sys.executable, str(ROOT / "client.py"), str(client_id),
                        "--host", "127.0.0.1", "--port", str(base_port + client_id),
                         "--commands", "1", "--sync-interval-ms", "1000",
                         "--max-runtime-s", "3",
                         "--log", str(out / f"client_{client_id}.jsonl"),
                         "--metrics", str(out / f"client_{client_id}.csv")],
                        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    ))

                server_thread.join(timeout=8)
                self.assertFalse(server_thread.is_alive(), "server did not finish its one-command run")
                self.assertEqual(server_errors, [], f"server failed: {server_errors}")
                for client_id, client in enumerate(clients, start=1):
                    self.assertEqual(client.wait(timeout=5), 1,
                                     f"client {client_id} should time out after dropping the late command")

                for client_id in range(1, 5):
                    events = read_events(out / f"client_{client_id}.jsonl")
                    late = [event for event in events if event.get("event") == "deadline_miss"
                            and event.get("reason") == "packet_arrived_after_deadline"]
                    executed = [event for event in events if event.get("event") == "action_executed"]
                    confirmations = [event for event in events
                                     if event.get("event") == "confirmation_sent"]
                    diagnostics = [(event.get("event"), event.get("reason"),
                                    event.get("command_id")) for event in events
                                   if event.get("event") in {
                                       "sync_sample", "command_buffered", "deadline_miss",
                                       "action_executed", "client_timeout"}]
                    self.assertEqual(len(late), 1,
                                     f"client {client_id} did not log exactly one late arrival; "
                                     f"observed {diagnostics}")
                    self.assertEqual(executed, [], f"client {client_id} executed a late command")
                    self.assertEqual(confirmations, [],
                                     f"client {client_id} confirmed a dropped command")
            finally:
                for client in clients:
                    if client.poll() is None:
                        client.terminate()
                        client.wait(timeout=3)
                relay.stopped = True
                relay_thread.join(timeout=2)
                for sock in [*relay.client_socks.values(), *relay.server_socks.values()]:
                    sock.close()


if __name__ == "__main__":
    unittest.main()

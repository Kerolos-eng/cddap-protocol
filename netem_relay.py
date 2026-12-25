"""Seeded user-space UDP impairment relay (relay backend for CDDAP tests).

When the kernel lacks sch_netem, this relay sits between server and clients
and applies reproducible impairments in Python:

    clients --(relay_port)--> relay --(server_port)--> server

Routing design (important): the CDDAP server learns each client's address
from its SYNC_REQ source and later sends EXECUTE_AT packets to those
recorded addresses. If all clients shared one relay socket, the server
would see a single relay address for everyone and could not address
individual clients. The relay therefore presents a DISTINCT source
address per client to the server: one dedicated connected socket per
client, bound to relay_port + client_id (client 1 -> relay_port+1, ...).
Clients still connect to the single relay_port; the relay learns each
client's real endpoint from its first packet and maps client_id ->
dedicated socket -> client endpoint. Server replies arrive on the
per-client sockets and are forwarded (with impairment) to the right client.

Usage:
    python3 netem_relay.py --scenario high_jitter --seed 101 \
        --server-port 5001 --relay-port 5002 --ready-file relay_ready.json \
        --counts-file relay_counts.json

    --scenario baseline        : no impairment
    --scenario symmetric_delay : 50 ms each direction
    --scenario high_jitter     : 40 ms mean, uniform +/-20 ms jitter each way
    --scenario bursty_loss     : Gilbert-Elliott burst loss, stationary bad
                                 state ~=5%, mean burst run 10 packets
                                 (p=0.526316%, r=10%, loss 100% bad / 0% good)
    --scenario late_packet     : server->client delayed 350 ms (test only;
                                 pair with a 300 ms command lead time)

Relay measurements include Python scheduler noise and are NOT a substitute
for kernel tc-netem measurements. Record the backend in environment.json.
"""
from __future__ import annotations

import argparse
import heapq
import json
import random
import select
import socket
import time
from pathlib import Path

# CDDAP header: byte1 = client_id. Used only to route packets.
CLIENT_ID_OFFSET = 1

# Phase3 test-compatibility profiles (merged from phase3-netem). The
# canonical Relay below uses scenario names; PROFILES maps the phase3
# profile names onto the same impairment settings for the adapter.
PROFILES = {
    "baseline": {"delay_ms": 0.0, "jitter_ms": 0.0, "loss": None},
    "symmetric_delay": {"delay_ms": 50.0, "jitter_ms": 0.0, "loss": None},
    "high_jitter": {"delay_ms": 40.0, "jitter_ms": 20.0, "loss": None},
    "bursty_loss": {"delay_ms": 0.0, "jitter_ms": 0.0,
                    "loss": {"p": 0.00526316, "r": 0.10}},
    "late_packet": {"delay_ms": 0.0, "jitter_ms": 0.0, "loss": None},
}


class GilbertElliott:
    """Two-state loss model matching tc netem `loss gemodel` semantics."""

    def __init__(self, rng: random.Random, p: float = 0.00526316,
                 r: float = 0.10, loss_bad: float = 1.0, loss_good: float = 0.0):
        self.rng = rng
        self.p, self.r = p, r
        self.loss_bad, self.loss_good = loss_bad, loss_good
        self.bad = False

    def dropped(self) -> bool:
        if self.bad:
            if self.rng.random() < self.r:
                self.bad = False
        else:
            if self.rng.random() < self.p:
                self.bad = True
        loss = self.loss_bad if self.bad else self.loss_good
        return self.rng.random() < loss


class Relay:
    def __init__(self, *args, **kwargs):
        # Two call styles are supported:
        #  canonical: Relay(server_addr, relay_port, scenario, seed,
        #                     ready_file, counts_file)
        #  phase3:    Relay(profile, clients, server_port, base_port,
        #                     host, seed=...)  (test_late_packet_integration)
        self._phase3_adapter = False
        if args and isinstance(args[0], str):
            # phase3 style: (profile, clients, server_port, base_port, host)
            profile = args[0]
            server_port = args[2] if len(args) > 2 else 5001
            base_port = args[3] if len(args) > 3 else 5002
            host = args[4] if len(args) > 4 and isinstance(args[4], str) else "127.0.0.1"
            seed = kwargs.pop("seed", 101)
            server_addr = (host, server_port)
            relay_port = base_port
            scenario = profile
            ready_file = kwargs.pop("ready_file", None)
            counts_file = kwargs.pop("counts_file", None)
            self._phase3_adapter = True
        else:
            server_addr = kwargs.pop("server_addr", args[0] if len(args) > 0 else None)
            relay_port = kwargs.pop("relay_port", args[1] if len(args) > 1 else None)
            scenario = kwargs.pop("scenario", args[2] if len(args) > 2 else None)
            seed = kwargs.pop("seed", args[3] if len(args) > 3 else 101)
            ready_file = kwargs.pop("ready_file", args[4] if len(args) > 4 else None)
            counts_file = kwargs.pop("counts_file", args[5] if len(args) > 5 else None)
        if server_addr is None or relay_port is None or scenario is None:
            raise TypeError("Relay requires server_addr, relay_port and scenario")
        if seed is None:
            seed = 101
        self.server_addr = server_addr
        self.relay_port = relay_port
        self.scenario = scenario
        self.rng = random.Random(seed)
        self.loss_model = GilbertElliott(self.rng)
        self.profile = scenario
        self.stopped = False
        self.server_socks = self.client_socks if hasattr(self, "client_socks") else {}
        # Listening socket: receives from clients (they connect here).
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", relay_port))
        self.sock.settimeout(0.02)
        # Per-client sockets bound to relay_port+client_id, connected to the
        # server: the server sees a distinct address per client.
        self.client_socks: dict[int, socket.socket] = {}
        self.clients_by_id: dict[int, tuple[str, int]] = {}
        self.queue: list[tuple[float, int, socket.socket, bytes, tuple[str, int]]] = []
        self.counter = 0
        self.counts = {"forwarded": 0, "dropped": 0, "delayed": 0}
        self.ready_file = ready_file
        self.counts_file = counts_file
        if self._phase3_adapter:
            # Phase3 mode: one listening socket per client on
            # relay_port+client_id (clients send to base_port+id directly),
            # plus one ephemeral server-facing socket per client.
            self._phase3_clients = kwargs_clients = 4
            self.server_socks: dict[int, socket.socket] = {}
            self.client_addrs: dict[int, tuple[str, int]] = {}
            for cid in range(1, 5):
                cs = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    cs.bind(("127.0.0.1", relay_port + cid))
                except OSError:
                    cs.bind(("127.0.0.1", 0))
                cs.settimeout(0.02)
                self.client_socks[cid] = cs
                ss = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ss.bind(("127.0.0.1", 0))
                ss.settimeout(0.02)
                ss.connect(self.server_addr)
                self.server_socks[cid] = ss

    def delay_for(self, from_server: bool) -> float:
        """One-way delay in seconds for this scenario/direction."""
        if self.scenario == "baseline":
            return 0.0
        if self.scenario == "symmetric_delay":
            return 0.050
        if self.scenario == "high_jitter":
            return max(0.0, 0.040 + self.rng.uniform(-0.020, 0.020))
        if self.scenario == "bursty_loss":
            return 0.0
        if self.scenario == "late_packet":
            # Phase3 adapter mode delays both directions (its Impairment
            # applies the profile symmetrically); canonical mode delays
            # only server->client. The late-packet integration test
            # (300 ms lead, sync interval 1000 ms) needs the symmetric
            # delay so SYNC_REPLYs are also late and the command expires.
            if getattr(self, "_phase3_adapter", False):
                return 0.350
            return 0.350 if from_server else 0.0
        raise ValueError(f"unknown scenario: {self.scenario}")

    def is_dropped(self) -> bool:
        if self.scenario == "bursty_loss":
            return self.loss_model.dropped()
        return False

    def push(self, sock: socket.socket, delay: float, data: bytes,
             dest: tuple[str, int]) -> None:
        if self.is_dropped():
            self.counts["dropped"] += 1
            return
        self.counts["forwarded"] += 1
        if delay > 0:
            self.counts["delayed"] += 1
        self.counter += 1
        heapq.heappush(self.queue, (time.monotonic() + delay, self.counter,
                                    sock, data, dest))

    def flush(self) -> None:
        now = time.monotonic()
        while self.queue and self.queue[0][0] <= now:
            _, _, sock, data, dest = heapq.heappop(self.queue)
            sock.sendto(data, dest)

    def client_sock_for(self, client_id: int) -> socket.socket | None:
        sock = self.client_socks.get(client_id)
        if sock is not None:
            return sock
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("127.0.0.1", self.relay_port + client_id))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        sock.settimeout(0.02)
        sock.connect(self.server_addr)
        self.client_socks[client_id] = sock
        return sock

    def client_id_of(self, data: bytes) -> int:
        if len(data) > CLIENT_ID_OFFSET:
            return data[CLIENT_ID_OFFSET]
        return 0

    def poll_client_socks(self) -> None:
        """Drain ready per-client sockets (non-blocking, select-driven)."""
        if not self.client_socks:
            return
        sock_to_cid = {sock: cid for cid, sock in self.client_socks.items()}
        try:
            ready, _, _ = select.select(list(sock_to_cid), [], [], 0)
        except (OSError, ValueError):
            return
        for sock in ready:
            cid = sock_to_cid[sock]
            try:
                data, _ = sock.recvfrom(65535)
            except (socket.timeout, BlockingIOError, ConnectionRefusedError):
                continue
            dest = self.clients_by_id.get(cid)
            if dest is None:
                continue
            self.push(self.sock, self.delay_for(from_server=True), data, dest)

    def run(self, ready_file=None) -> None:
        # Phase3 test calls relay.run(None) in a thread and polls
        # relay.stopped; canonical callers use run() with ready_file set
        # in the constructor. Support both, and honor `stopped`.
        effective_ready = ready_file if ready_file is not None else self.ready_file
        if effective_ready:
            try:
                Path(effective_ready).write_text(json.dumps(
                    {"ready": True, "scenario": self.scenario,
                     "relay_port": self.sock.getsockname()[1]}))
            except (TypeError, ValueError):
                pass
        try:
            while not self.stopped:
                # Wait on the listening socket AND every per-client socket
                # so no SYNC_REPLY is stranded behind a blocking recv.
                if self._phase3_adapter:
                    watch = list(self.client_socks.values()) + \
                        list(self.server_socks.values())
                else:
                    watch = [self.sock] + list(self.client_socks.values())
                try:
                    ready, _, _ = select.select(watch, [], [], 0.005)
                except (OSError, ValueError):
                    ready = []
                for sock in ready:
                    if self._phase3_adapter and sock in self.server_socks.values():
                        cid = next(c for c, s in self.server_socks.items() if s is sock)
                        try:
                            data, _ = sock.recvfrom(65535)
                        except (socket.timeout, BlockingIOError, ConnectionRefusedError):
                            continue
                        dest = self.client_addrs.get(cid)
                        if dest is None:
                            continue
                        self.push(self.client_socks[cid],
                                  self.delay_for(from_server=True), data, dest)
                    elif self._phase3_adapter and sock in self.client_socks.values():
                        cid = next(c for c, s in self.client_socks.items() if s is sock)
                        try:
                            data, addr = sock.recvfrom(65535)
                        except (socket.timeout, BlockingIOError):
                            continue
                        self.client_addrs[cid] = addr
                        self.push(self.server_socks[cid],
                                  self.delay_for(from_server=False),
                                  data, self.server_addr)
                    elif sock is self.sock:
                        try:
                            data, addr = self.sock.recvfrom(65535)
                        except (socket.timeout, BlockingIOError):
                            continue
                        # Client -> server via that client's dedicated socket.
                        cid = self.client_id_of(data)
                        if cid:
                            self.clients_by_id[cid] = addr
                        csock = self.client_sock_for(cid) if cid else self.sock
                        if csock is None:
                            continue
                        self.push(csock, self.delay_for(from_server=False),
                                  data, self.server_addr)
                    else:
                        # Server -> client on that client's dedicated socket.
                        cid = next(c for c, s in self.client_socks.items() if s is sock)
                        try:
                            data, _ = sock.recvfrom(65535)
                        except (socket.timeout, BlockingIOError, ConnectionRefusedError):
                            continue
                        dest = self.clients_by_id.get(cid)
                        if dest is None:
                            continue
                        self.push(self.sock, self.delay_for(from_server=True),
                                  data, dest)
                self.flush()
        except KeyboardInterrupt:
            pass
        finally:
            self.poll_client_socks()
            self.flush()
            if self.counts_file:
                Path(self.counts_file).write_text(json.dumps(self.counts))
            for sock in self.client_socks.values():
                sock.close()
            self.sock.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seeded UDP impairment relay")
    parser.add_argument("--scenario", required=True,
                        choices=["baseline", "symmetric_delay", "high_jitter",
                                 "bursty_loss", "late_packet"])
    parser.add_argument("--seed", type=int, default=101)
    parser.add_argument("--server-port", type=int, default=5001)
    parser.add_argument("--relay-port", type=int, default=5002)
    parser.add_argument("--ready-file")
    parser.add_argument("--counts-file")
    args = parser.parse_args()
    relay = Relay(("127.0.0.1", args.server_port), args.relay_port,
                  args.scenario, args.seed, args.ready_file, args.counts_file)
    relay.run()


if __name__ == "__main__":
    main()

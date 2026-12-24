#!/usr/bin/env python3
"""User-space UDP impairment relay for hosts without Linux ``tc netem``.

Some containers, Windows machines, and restricted Linux kernels have no
``sch_netem`` module. This relay reproduces the four CDDAP experiment profiles
in user space so the same client and server binaries can still be exercised.

Profiles mirror ``run_experiments.py``:

  baseline         no impairment
  symmetric_delay  50 ms added in each direction
  high_jitter      40 ms mean delay, 20 ms uniform jitter, each direction
  bursty_loss      Gilbert-Elliott burst loss, ~5% stationary loss,
                   mean burst length 10 packets
  late_packet      350 ms fixed delay in each direction, for a 300 ms deadline test

The relay is an emulator, not a kernel qdisc. Delays pass through a Python
scheduler and therefore include interpreter and scheduling noise. Use
``tc netem`` for the course's prescribed evidence when the host supports it,
and label relay output as relay-emulated.

Wiring: the relay binds one client-facing socket per client and one
server-facing socket per client, so the server still sees four distinct
peer addresses.

    client i -> 127.0.0.1:(base_port + i) -> relay -> 127.0.0.1:server_port

Example:
    python3 netem_relay.py --profile symmetric_delay --clients 4 \
        --server-port 5000 --base-port 6000 --seed 101
"""
from __future__ import annotations

import argparse
import heapq
import random
import select
import socket
import sys
import time
from pathlib import Path

PROFILES = {
    "baseline": {"delay_ms": 0.0, "jitter_ms": 0.0, "loss": None},
    "symmetric_delay": {"delay_ms": 50.0, "jitter_ms": 0.0, "loss": None},
    "high_jitter": {"delay_ms": 40.0, "jitter_ms": 20.0, "loss": None},
    "late_packet": {"delay_ms": 350.0, "jitter_ms": 0.0, "loss": None},
    # p=0.526316%, r=10%, loss in bad state=100%, loss in good state=0%.
    # Stationary bad-state probability = p / (p + r) = 5%.
    "bursty_loss": {"delay_ms": 0.0, "jitter_ms": 0.0,
                    "loss": {"p": 0.00526316, "r": 0.10, "bad": 1.0, "good": 0.0}},
}


class Impairment:
    """Per-direction delay, jitter, and Gilbert-Elliott loss."""

    def __init__(self, delay_ms: float, jitter_ms: float, loss: dict | None,
                 rng: random.Random) -> None:
        if delay_ms < 0 or jitter_ms < 0:
            raise ValueError("delay and jitter must be non-negative")
        self.delay_s = delay_ms / 1000.0
        self.jitter_s = jitter_ms / 1000.0
        self.loss = loss
        self.rng = rng
        self.bad = False
        self.dropped = 0
        self.forwarded = 0

    def delay_for_packet(self) -> float:
        if self.jitter_s <= 0:
            return self.delay_s
        return max(0.0, self.delay_s + self.rng.uniform(-self.jitter_s, self.jitter_s))

    def drop(self) -> bool:
        if self.loss is None:
            return False
        if not self.bad and self.rng.random() < self.loss["p"]:
            self.bad = True
        if self.bad:
            dropped = self.rng.random() < self.loss["bad"]
            if self.rng.random() < self.loss["r"]:
                self.bad = False
            if dropped:
                self.dropped += 1
                return True
        if self.rng.random() < self.loss["good"]:
            self.dropped += 1
            return True
        return False


class Relay:
    def __init__(self, profile: str, clients: int, server_port: int,
                 base_port: int, host: str, seed: int) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unknown profile: {profile}")
        self.profile = profile
        self.host = host
        self.server_addr = (host, server_port)
        self.rng = random.Random(seed)
        self.settings = PROFILES[profile]
        self.client_socks: dict[int, socket.socket] = {}
        self.server_socks: dict[int, socket.socket] = {}
        self.client_addrs: dict[int, tuple[str, int]] = {}
        self.upstream: dict[int, Impairment] = {}
        self.downstream: dict[int, Impairment] = {}
        for client_id in range(1, clients + 1):
            client_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            client_sock.bind((host, base_port + client_id))
            client_sock.setblocking(False)
            server_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            server_sock.bind((host, 0))
            server_sock.setblocking(False)
            self.client_socks[client_id] = client_sock
            self.server_socks[client_id] = server_sock
            self.upstream[client_id] = Impairment(
                self.settings["delay_ms"], self.settings["jitter_ms"],
                self.settings["loss"], self.rng)
            self.downstream[client_id] = Impairment(
                self.settings["delay_ms"], self.settings["jitter_ms"],
                self.settings["loss"], self.rng)
        self.queue: list[tuple[float, int, str, int, bytes]] = []
        self.counter = 0
        self.stopped = False

    def describe(self) -> str:
        settings = self.settings
        text = f"relay profile={self.profile} delay={settings['delay_ms']:g}ms"
        if settings["jitter_ms"]:
            text += f" jitter={settings['jitter_ms']:g}ms"
        if settings["loss"]:
            text += " loss=gemodel p=0.526316% r=10% 1-h=100% 1-k=0%"
        return text

    def schedule(self, kind: str, client_id: int, data: bytes, impairment: Impairment) -> None:
        if impairment.drop():
            return
        self.counter += 1
        due = time.monotonic() + impairment.delay_for_packet()
        heapq.heappush(self.queue, (due, self.counter, kind, client_id, data))
        impairment.forwarded += 1

    def flush_due(self) -> None:
        now = time.monotonic()
        while self.queue and self.queue[0][0] <= now:
            _, _, kind, client_id, data = heapq.heappop(self.queue)
            try:
                if kind == "up":
                    self.server_socks[client_id].sendto(data, self.server_addr)
                else:
                    address = self.client_addrs.get(client_id)
                    if address:
                        self.client_socks[client_id].sendto(data, address)
            except OSError:
                pass

    def run(self, ready_file: Path | None) -> None:
        if ready_file is not None:
            ready_file.write_text("ready\n", encoding="utf-8")
        listeners = list(self.client_socks.items()) + list(self.server_socks.items())
        socks = [sock for _, sock in listeners]
        try:
            while not self.stopped:
                timeout = 0.02
                if self.queue:
                    timeout = min(timeout, max(0.0, self.queue[0][0] - time.monotonic()))
                readable, _, _ = select.select(socks, [], [], timeout)
                for sock in readable:
                    data, addr = sock.recvfrom(2048)
                    client_id = next(cid for cid, candidate in listeners if candidate is sock)
                    if sock in self.client_socks.values():
                        self.client_addrs[client_id] = addr
                        self.schedule("up", client_id, data, self.upstream[client_id])
                    else:
                        self.schedule("down", client_id, data, self.downstream[client_id])
                self.flush_due()
        except KeyboardInterrupt:
            pass

    def report(self) -> str:
        parts = []
        for client_id in self.client_socks:
            up, down = self.upstream[client_id], self.downstream[client_id]
            parts.append(f"client {client_id}: up {up.forwarded} fwd/{up.dropped} drop, "
                         f"down {down.forwarded} fwd/{down.dropped} drop")
        return "\n".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser(description="User-space UDP impairment relay")
    parser.add_argument("--profile", required=True, choices=sorted(PROFILES))
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--server-port", type=int, default=5000)
    parser.add_argument("--base-port", type=int, default=6000)
    parser.add_argument("--seed", type=int, default=101)
    parser.add_argument("--ready-file")
    args = parser.parse_args()
    if not 1 <= args.clients <= 32:
        sys.exit("--clients must be in [1, 32]")
    relay = Relay(args.profile, args.clients, args.server_port, args.base_port,
                  args.host, args.seed)
    try:
        relay.run(Path(args.ready_file) if args.ready_file else None)
    finally:
        print(relay.report(), flush=True)


if __name__ == "__main__":
    main()

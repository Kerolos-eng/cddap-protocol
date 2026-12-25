"""CDDAP phase-2 client: synchronize clocks and execute UDP deadlines.

Example: python client.py 1 --host 127.0.0.1 --port 5000 --commands 50
The action is a safe simulation hook; replace execute_action() when integrating
the real workload. All timestamps on the wire remain Unix microseconds.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import logging
import socket
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from protocol import EXECUTE_AT, SYNC_REPLY, SYNC_REQ, TYPE_NAMES, now_us, pack, pack_action_confirm, unpack

LOGGER = logging.getLogger("cddap.client")
SYNC_INTERVAL_MS = 100
MAX_SYNC_SAMPLES = 8
MAX_POLL_SECONDS = 0.1
SPIN_WINDOW_US = 1_000


@dataclass
class OffsetEstimator:
    """Rolling mean of offset samples; offset is server clock minus client clock."""
    max_samples: int = MAX_SYNC_SAMPLES
    samples: collections.deque[tuple[float, float]] = field(init=False)

    def __post_init__(self) -> None:
        if self.max_samples < 1:
            raise ValueError("max_samples must be positive")
        self.samples = collections.deque(maxlen=self.max_samples)

    def add_exchange(self, t1: int, t2: int, t3: int, t4: int) -> tuple[float, float]:
        rtt = (t4 - t1) - (t3 - t2)
        if rtt < 0:
            raise ValueError("negative network RTT")
        offset = ((t2 - t1) + (t3 - t4)) / 2.0
        self.samples.append((float(rtt), offset))
        return float(rtt), offset

    @property
    def offset_us(self) -> float | None:
        if not self.samples:
            return None
        best_samples = sorted(self.samples, key=lambda item: item[0])
        best_half = best_samples[:max(1, len(best_samples) // 2)]
        return sum(item[1] for item in best_half) / len(best_half)

    @property
    def latest_rtt_us(self) -> float | None:
        return self.samples[-1][0] if self.samples else None

    @property
    def rtt_variance_us2(self) -> float | None:
        if not self.samples:
            return None
        values = [item[0] for item in self.samples]
        mean = sum(values) / len(values)
        return sum((value - mean) ** 2 for value in values) / len(values)

    @property
    def sample_count(self) -> int:
        return len(self.samples)


@dataclass
class PendingCommand:
    command_id: int
    deadline_server_us: int
    action: int


class CDDAPClient:
    def __init__(self, client_id: int, host: str = "127.0.0.1", port: int = 5000, *,
                 expected_commands: int = 50, sync_interval_ms: int = SYNC_INTERVAL_MS,
                 max_runtime_s: float = 120.0, log_path: str | Path | None = None,
                 metrics_path: str | Path | None = None) -> None:
        if not 1 <= client_id <= 255:
            raise ValueError("client_id must be in [1, 255]")
        if not 1 <= expected_commands <= 65535:
            raise ValueError("commands must be in [1, 65535]")
        if sync_interval_ms < 10 or max_runtime_s <= 0:
            raise ValueError("sync interval must be >=10 ms and runtime must be positive")
        self.client_id = client_id
        self.server = (host, port)
        self.expected_commands = expected_commands
        self.sync_interval_s = sync_interval_ms / 1000.0
        self.max_runtime_s = max_runtime_s
        self.log_path = Path(log_path or f"client_{client_id}_events.jsonl")
        self.metrics_path = Path(metrics_path or f"client_{client_id}_metrics.csv")
        self.estimator = OffsetEstimator()
        self.sock: socket.socket | None = None
        self.log_stream = None
        self.sync_seq = 0
        self.sync_send_times: dict[int, int] = {}
        self.pending: dict[int, PendingCommand] = {}
        self.seen_commands: set[int] = set()
        self.execution_rows: list[dict[str, Any]] = []
        self.deadline_miss_count = 0
        self.sync_timeout_count = 0
        self.started_monotonic = 0.0
        self.next_sync_monotonic = 0.0
        self.request_timeout_monotonic = 0.0

    def log(self, event: str, **fields: Any) -> None:
        row = {"local_time_us": now_us(), "event": event, "client_id": self.client_id, **fields}
        if self.log_stream is not None:
            self.log_stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
            self.log_stream.flush()
        LOGGER.info("%s", row)

    def send_sync_request(self) -> None:
        assert self.sock is not None
        self.sync_seq = self.sync_seq % 65535 + 1
        t1 = now_us()
        self.sock.send(pack(SYNC_REQ, self.client_id, self.sync_seq, t1))
        self.sync_send_times[self.sync_seq] = t1
        if len(self.sync_send_times) > 16:
            self.sync_send_times.pop(next(iter(self.sync_send_times)))
        self.request_timeout_monotonic = time.monotonic() + self.sync_interval_s
        self.log("sync_request", seq=self.sync_seq, client_send_us=t1)

    def handle_sync_reply(self, message: dict[str, Any]) -> None:
        t1 = self.sync_send_times.pop(message["seq"], None)
        if t1 is None:
            self.log("stale_sync_reply", seq=message["seq"])
            return
        if len(message["payload"]) != 8:
            self.log("invalid_sync_reply", seq=message["seq"], payload_length=len(message["payload"]))
            return
        t4 = now_us()
        (t2,) = struct.unpack("!Q", message["payload"])
        try:
            rtt, offset = self.estimator.add_exchange(t1, t2, message["timestamp"], t4)
        except ValueError as exc:
            self.log("invalid_sync_sample", seq=message["seq"], error=str(exc))
            return
        self.log("sync_sample", seq=message["seq"], rtt_us=rtt, offset_sample_us=offset,
                 rolling_offset_us=self.estimator.offset_us,
                 rolling_rtt_variance_us2=self.estimator.rtt_variance_us2,
                 sample_count=self.estimator.sample_count)

    def execute_action(self, action: int) -> None:
        """Simulation hook; deliberately has no external side effect."""
        _ = action

    def handle_execute_at(self, message: dict[str, Any]) -> None:
        command_id = message["seq"]
        if message["client_id"] != 0 or message["payload"]:
            self.log("invalid_execute_at", command_id=command_id)
            return
        if command_id in self.seen_commands:
            self.log("duplicate_command", command_id=command_id)
            return
        offset = self.estimator.offset_us
        if offset is None:
            self.deadline_miss_count += 1
            self.log("deadline_miss", command_id=command_id, reason="not_synchronized",
                     deadline_server_us=message["timestamp"])
            return
        self.seen_commands.add(command_id)
        server_now = now_us() + offset
        if message["timestamp"] <= server_now:
            self.deadline_miss_count += 1
            self.log("deadline_miss", command_id=command_id,
                     reason="packet_arrived_after_deadline", deadline_server_us=message["timestamp"],
                     estimated_server_receive_us=server_now, offset_us=offset)
            return
        self.pending[command_id] = PendingCommand(command_id, message["timestamp"], message["command"])
        self.log("command_buffered", command_id=command_id, command=message["command"],
                 deadline_server_us=message["timestamp"],
                 lead_time_us=message["timestamp"] - server_now, offset_us=offset)

    def receive_one(self) -> None:
        assert self.sock is not None
        try:
            data = self.sock.recv(257)
        except socket.timeout:
            if self.sync_send_times and time.monotonic() >= self.request_timeout_monotonic:
                self.sync_timeout_count += 1
                self.log("sync_timeout", total=self.sync_timeout_count)
                self.sync_send_times.clear()
            return
        try:
            message = unpack(data)
        except (ValueError, struct.error) as exc:
            self.log("invalid_packet", byte_length=len(data), error=str(exc))
            return
        if message["type"] == SYNC_REPLY:
            self.handle_sync_reply(message)
        elif message["type"] == EXECUTE_AT:
            self.handle_execute_at(message)
        else:
            self.log("unexpected_message", type=TYPE_NAMES[message["type"]])

    def execute_due_commands(self) -> None:
        offset = self.estimator.offset_us
        if offset is None:
            return
        due = sorted((item for item in self.pending.values()
                      if item.deadline_server_us <= now_us() + offset),
                     key=lambda item: (item.deadline_server_us, item.command_id))
        for item in due:
            offset = self.estimator.offset_us
            assert offset is not None
            self.execute_action(item.action)
            local_execution_us = now_us()
            estimated_server_us = local_execution_us + offset
            target_error_ms = (estimated_server_us - item.deadline_server_us) / 1000.0
            row = {
                "record_type": "execution", "client_id": self.client_id,
                "command_id": item.command_id, "deadline_server_us": item.deadline_server_us,
                "execution_local_us": local_execution_us,
                "estimated_server_execution_us": round(estimated_server_us),
                "offset_us": round(offset, 3), "target_error_ms": round(target_error_ms, 3),
                "rtt_us": self.estimator.latest_rtt_us,
                "rolling_rtt_variance_us2": self.estimator.rtt_variance_us2,
                "deadline_miss_count": self.deadline_miss_count,
                "sync_sample_count": self.estimator.sample_count,
            }
            self.execution_rows.append(row)
            self.log("action_executed", command_id=item.command_id, action=item.action,
                     deadline_server_us=item.deadline_server_us,
                     execution_local_us=local_execution_us,
                     estimated_server_execution_us=round(estimated_server_us),
                     target_error_ms=round(target_error_ms, 3), offset_us=round(offset, 3))
            try:
                assert self.sock is not None
                confirmation = pack_action_confirm(self.client_id, item.command_id,
                                                   local_execution_us, item.action,
                                                   offset_us=offset)
                # Repeated confirmations are safe: the server counts one result
                # per (client_id, command_id) and logs subsequent copies as duplicates.
                for copy_index in range(1, 4):
                    self.sock.send(confirmation)
                    self.log("confirmation_sent", command_id=item.command_id,
                             execution_local_us=local_execution_us, copy=copy_index)
            except (OSError, ValueError) as exc:
                self.log("confirmation_error", command_id=item.command_id, error=str(exc))
            self.pending.pop(item.command_id, None)

    def next_wait_seconds(self) -> float:
        now_mono = time.monotonic()
        waits = [MAX_POLL_SECONDS, max(0.0, self.next_sync_monotonic - now_mono)]
        offset = self.estimator.offset_us
        if self.pending and offset is not None:
            deadline = min(item.deadline_server_us for item in self.pending.values())
            remaining = deadline - (now_us() + offset)
            waits.append(max(0.0, remaining / 1_000_000.0 - SPIN_WINDOW_US / 1_000_000.0))
            if remaining <= SPIN_WINDOW_US:
                waits.append(min(0.0001, max(0.0, remaining / 1_000_000.0)))
        return min(waits)

    def write_metrics(self) -> None:
        self.metrics_path.parent.mkdir(parents=True, exist_ok=True)
        fields = ["record_type", "client_id", "command_id", "deadline_server_us",
                  "execution_local_us", "estimated_server_execution_us", "offset_us",
                  "target_error_ms", "rtt_us", "rolling_rtt_variance_us2",
                  "deadline_miss_count", "sync_sample_count"]
        with self.metrics_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(self.execution_rows)
            writer.writerow({
                "record_type": "summary", "client_id": self.client_id,
                "offset_us": round(self.estimator.offset_us, 3) if self.estimator.offset_us is not None else "",
                "rtt_us": self.estimator.latest_rtt_us if self.estimator.latest_rtt_us is not None else "",
                "rolling_rtt_variance_us2": self.estimator.rtt_variance_us2 if self.estimator.rtt_variance_us2 is not None else "",
                "deadline_miss_count": self.deadline_miss_count,
                "sync_sample_count": self.estimator.sample_count,
            })

    def run(self) -> int:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.metrics_path.parent.mkdir(parents=True, exist_ok=True)
        self.started_monotonic = time.monotonic()
        self.next_sync_monotonic = self.started_monotonic
        with self.log_path.open("w", encoding="utf-8") as self.log_stream:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as self.sock:
                self.sock.connect(self.server)
                self.sock.settimeout(0.001)
                self.log("client_started", server=f"{self.server[0]}:{self.server[1]}",
                         expected_commands=self.expected_commands)
                try:
                    while len(self.execution_rows) < self.expected_commands:
                        now_mono = time.monotonic()
                        if now_mono - self.started_monotonic >= self.max_runtime_s:
                            self.log("client_timeout", completed=len(self.execution_rows),
                                     expected=self.expected_commands,
                                     deadline_miss_count=self.deadline_miss_count)
                            break
                        if now_mono >= self.next_sync_monotonic:
                            try:
                                self.send_sync_request()
                            except OSError as exc:
                                self.log("sync_send_error", error=str(exc))
                            self.next_sync_monotonic = now_mono + self.sync_interval_s
                        self.execute_due_commands()
                        if len(self.execution_rows) >= self.expected_commands:
                            break
                        self.sock.settimeout(max(0.0001, self.next_wait_seconds()))
                        self.receive_one()
                finally:
                    self.write_metrics()
                    self.log("client_finished", completed=len(self.execution_rows),
                             expected=self.expected_commands,
                             deadline_miss_count=self.deadline_miss_count,
                             sync_sample_count=self.estimator.sample_count,
                             mean_offset_us=self.estimator.offset_us,
                             rtt_variance_us2=self.estimator.rtt_variance_us2)
        return 0 if len(self.execution_rows) == self.expected_commands else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="CDDAP synchronized UDP action client")
    parser.add_argument("client_id", type=int, help="unique ID in [1,255]")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--commands", type=int, default=50)
    parser.add_argument("--sync-interval-ms", type=int, default=SYNC_INTERVAL_MS)
    parser.add_argument("--max-runtime-s", type=float, default=120.0)
    parser.add_argument("--log", help="JSONL event log; defaults to client_<id>_events.jsonl")
    parser.add_argument("--metrics", help="CSV metrics; defaults to client_<id>_metrics.csv")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    try:
        client = CDDAPClient(args.client_id, args.host, args.port,
                             expected_commands=args.commands,
                             sync_interval_ms=args.sync_interval_ms,
                             max_runtime_s=args.max_runtime_s,
                             log_path=args.log, metrics_path=args.metrics)
        raise SystemExit(client.run())
    except (OSError, ValueError) as exc:
        LOGGER.error("client failed: %s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()

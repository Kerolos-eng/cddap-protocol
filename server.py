"""SyncTech v1 server: clock authority, scheduled UDP command dispatcher.

Run: python server.py --clients 4 --commands 50 --log server_events.jsonl

The server retains the Phase 1 SYNC_REQ/SYNC_REPLY behavior, discovers clients
from their SYNC_REQ datagrams, and sends three copies of each EXECUTE_AT with
20 ms spacing. Confirmation times are NOT blindly compared across clocks:
clients' offsets must be provided via --offsets-csv for calibrated divergence.
Without that, the reported range is explicitly labelled as raw/unverified.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import socket
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from protocol import (
    ACTION_CONFIRM, EXECUTE_AT, MAX_PACKET_SIZE, SYNC_REQ, SYNC_REPLY,
    TYPE_NAMES, now_us, pack, pack_execute_at, unpack, unpack_offset_us,
    validate_payload_lengths,
)

LOGGER = logging.getLogger("synctech.server")


@dataclass
class CommandRecord:
    deadline_us: int
    action: int
    confirmations: dict[int, int] = field(default_factory=dict)
    confirm_offsets: dict[int, int] = field(default_factory=dict)


class SyncTechServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 5000, *,
                 client_count: int = 4, command_count: int = 50,
                 lead_ms: int = 500, spacing_ms: int = 20,
                 interval_ms: int = 800, registration_timeout: float = 30.0,
                 confirmation_timeout: float = 2.0,
                 offsets_us: dict[int, float] | None = None,
                 log_path: str = "server_events.jsonl",
                 summary_path: str = "server_summary.csv") -> None:
        if client_count < 4:
            raise ValueError("CDDAP requires at least four clients")
        if not 300 <= lead_ms <= 1000:
            raise ValueError("command lead time must be 300..1000 ms")
        if command_count < 1 or command_count > 65535:
            raise ValueError("command count must be in [1,65535]")
        if spacing_ms < 0 or (2 * spacing_ms) >= lead_ms:
            raise ValueError("triple-send spacing must fit within the lead time")
        if interval_ms < lead_ms:
            raise ValueError("interval must be >= lead time")
        self.host, self.port = host, port
        self.client_count, self.command_count = client_count, command_count
        self.lead_ms, self.spacing_ms, self.interval_ms = lead_ms, spacing_ms, interval_ms
        self.registration_timeout = registration_timeout
        self.confirmation_timeout = confirmation_timeout
        self.offsets_us = offsets_us or {}
        self.log_path, self.summary_path = Path(log_path), Path(summary_path)
        self.peers: dict[int, tuple[str, int]] = {}
        self.records: dict[int, CommandRecord] = {}
        self.sock: socket.socket | None = None
        self.log_file = None

    def log(self, event: str, **fields) -> None:
        record = {"ts_us": now_us(), "event": event, **fields}
        self.log_file.write(json.dumps(record, separators=(",", ":")) + "\n")
        self.log_file.flush()
        LOGGER.info("%s %s", event, fields)

    def receive_once(self, timeout: float) -> None:
        assert self.sock is not None
        self.sock.settimeout(max(0.001, timeout))
        try:
            # Receive one byte beyond the allowed maximum to reject oversized packets.
            data, addr = self.sock.recvfrom(MAX_PACKET_SIZE + 1)
        except socket.timeout:
            return
        except ConnectionResetError:
            # Windows UDP may raise WSAECONNRESET after an ICMP port unreachable.
            self.log("windows_udp_connection_reset")
            return
        received_at_us = now_us()
        try:
            msg = unpack(data)
        except ValueError as exc:
            self.log("invalid_packet", from_addr=str(addr), error=str(exc))
            return
        try:
            validate_payload_lengths(msg)
        except ValueError as exc:
            self.log("invalid_payload", from_addr=str(addr), error=str(exc))
            return
        msg_type, client_id = msg["type"], msg["client_id"]
        self.log("rx", type=TYPE_NAMES[msg_type], client_id=client_id,
                 seq=msg["seq"], from_addr=str(addr))
        if msg_type == SYNC_REQ:
            if client_id == 0:
                self.log("invalid_client_id")
                return
            # Avoid allowing more registrations than the configured cohort.
            if client_id not in self.peers and len(self.peers) >= self.client_count:
                self.log("registration_rejected", client_id=client_id)
                return
            self.peers[client_id] = addr
            server_send_us = now_us()
            response = pack(SYNC_REPLY, 0, msg["seq"], server_send_us,
                            payload=struct.pack("!Q", received_at_us))
            self.sock.sendto(response, addr)
            self.log("sync_reply", client_id=client_id, seq=msg["seq"],
                     server_receive_us=received_at_us, server_send_us=server_send_us)
        elif msg_type == ACTION_CONFIRM:
            if client_id not in self.peers or addr != self.peers[client_id]:
                self.log("unknown_confirmation_sender", client_id=client_id)
                return
            record = self.records.get(msg["seq"])
            if record is None or msg["command"] != record.action:
                self.log("unknown_confirmation", client_id=client_id, command_id=msg["seq"])
                return
            if client_id in record.confirmations:
                self.log("duplicate_confirmation", client_id=client_id, command_id=msg["seq"])
                return
            # v2: the confirmation payload carries the client's signed
            # offset_us estimate, so the server-domain execution time is
            # local timestamp + offset. Stored calibrated directly.
            try:
                offset_us = unpack_offset_us(msg)
            except ValueError as exc:
                self.log("invalid_confirmation", client_id=client_id,
                         command_id=msg["seq"], error=str(exc))
                return
            record.confirmations[client_id] = msg["timestamp"] + offset_us
            record.confirm_offsets[client_id] = offset_us
            self.log("confirmation", client_id=client_id, command_id=msg["seq"],
                     client_execution_us=msg["timestamp"], offset_us=offset_us,
                     server_domain_execution_us=msg["timestamp"] + offset_us)
        else:
            self.log("unexpected_message", type=TYPE_NAMES[msg_type])

    def receive_until(self, stop_monotonic: float) -> None:
        while time.monotonic() < stop_monotonic:
            self.receive_once(min(0.05, stop_monotonic - time.monotonic()))

    def register_clients(self) -> None:
        deadline = time.monotonic() + self.registration_timeout
        while len(self.peers) < self.client_count and time.monotonic() < deadline:
            self.receive_once(min(0.1, deadline - time.monotonic()))
        if len(self.peers) < self.client_count:
            raise TimeoutError(f"only {len(self.peers)}/{self.client_count} clients registered")
        self.log("registration_complete", client_ids=sorted(self.peers))

    def broadcast_command(self, command_id: int, action: int = 1) -> None:
        assert self.sock is not None
        deadline_us = now_us() + self.lead_ms * 1_000
        self.records[command_id] = CommandRecord(deadline_us, action)
        packet = pack_execute_at(command_id, deadline_us, action)
        for copy_idx in range(3):
            for client_id, addr in sorted(self.peers.items()):
                self.sock.sendto(packet, addr)
                self.log("command_sent", command_id=command_id,
                         client_id=client_id, copy=copy_idx + 1,
                         deadline_us=deadline_us)
            if copy_idx < 2:
                self.receive_until(time.monotonic() + self.spacing_ms / 1000.0)

    def save_summary(self) -> None:
        self.summary_path.parent.mkdir(parents=True, exist_ok=True)
        with self.summary_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=[
                "command_id", "target_us", "received_count", "missing_count",
                "divergence_ms", "max_abs_target_error_ms", "time_basis",
            ])
            writer.writeheader()
            for command_id, record in sorted(self.records.items()):
                stamps = record.confirmations
                # v2 confirmations already carry a client-reported offset, so
                # stored stamps are server-domain estimates. A legacy
                # --offsets-csv, if supplied, still overrides for v1 clients.
                legacy = bool(self.offsets_us) and not record.confirm_offsets
                if legacy:
                    calibrated = all(i in self.offsets_us for i in stamps)
                    normal = ({i: ts + self.offsets_us[i] for i, ts in stamps.items()}
                              if calibrated else stamps)
                else:
                    calibrated = bool(stamps) and all(
                        i in record.confirm_offsets for i in stamps)
                    normal = stamps
                divergence = ((max(normal.values()) - min(normal.values())) / 1_000
                              if len(normal) >= 2 else None)
                target_error = (max(abs(ts - record.deadline_us) for ts in normal.values()) / 1_000
                                if normal else None)
                writer.writerow({
                    "command_id": command_id, "target_us": record.deadline_us,
                    "received_count": len(stamps),
                    "missing_count": self.client_count - len(stamps),
                    "divergence_ms": divergence if calibrated else "",
                    "max_abs_target_error_ms": target_error if calibrated else "",
                    "time_basis": "calibrated_server_clock" if calibrated else "uncalibrated_client_clocks",
                })
                self.log("command_summary", command_id=command_id,
                         confirmations=len(stamps),
                         divergence_ms=divergence if calibrated else None,
                         max_abs_target_error_ms=target_error if calibrated else None,
                         calibrated=calibrated)

    def run(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("w", encoding="utf-8") as self.log_file:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as self.sock:
                self.sock.bind((self.host, self.port))
                self.log("server_started", host=self.host, port=self.port)
                self.register_clients()
                for command_id in range(1, self.command_count + 1):
                    started = time.monotonic()
                    self.broadcast_command(command_id)
                    self.receive_until(started + self.interval_ms / 1000.0)
                self.receive_until(time.monotonic() + self.confirmation_timeout)
                self.save_summary()
                self.log("server_finished", command_count=self.command_count)


def load_offsets(path: str | None) -> dict[int, float]:
    if not path:
        return {}
    with open(path, newline="", encoding="utf-8") as stream:
        rows = csv.DictReader(stream)
        if not {"client_id", "offset_us"} <= set(rows.fieldnames or []):
            raise ValueError("offset file requires client_id,offset_us columns")
        return {int(row["client_id"]): float(row["offset_us"]) for row in rows}


def main() -> None:
    parser = argparse.ArgumentParser(description="SyncTech v1 UDP coordinator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--commands", type=int, default=50)
    parser.add_argument("--lead-ms", type=int, default=500)
    parser.add_argument("--spacing-ms", type=int, default=20)
    parser.add_argument("--interval-ms", type=int, default=800)
    parser.add_argument("--registration-timeout", type=float, default=30)
    parser.add_argument("--confirmation-timeout", type=float, default=2)
    parser.add_argument("--offsets-csv")
    parser.add_argument("--log", default="server_events.jsonl")
    parser.add_argument("--summary", default="server_summary.csv")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    server = SyncTechServer(
        host=args.host, port=args.port, client_count=args.clients,
        command_count=args.commands, lead_ms=args.lead_ms,
        spacing_ms=args.spacing_ms, interval_ms=args.interval_ms,
        registration_timeout=args.registration_timeout,
        confirmation_timeout=args.confirmation_timeout,
        offsets_us=load_offsets(args.offsets_csv),
        log_path=args.log, summary_path=args.summary,
    )
    try:
        server.run()
    except (OSError, TimeoutError, ValueError) as exc:
        LOGGER.error("server failed: %s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()

# Phase 2 — CDDAP client, server, and protocol

Phase 2 extends the Phase 1 `SYNC_REQ` / `SYNC_REPLY` protocol with clock-offset estimation, scheduled `EXECUTE_AT` commands, and `ACTION_CONFIRM` packets. Clients periodically synchronize, maintain a rolling offset estimate, buffer future deadlines, execute each command ID at most once, drop commands received after their deadline, repeat confirmations for loss tolerance (the server deduplicates them), and write execution/synchronization telemetry.

## Files
- `protocol.py` — 13-byte header, strict validation, `EXECUTE_AT` and `ACTION_CONFIRM` helpers, 256-byte packet limit.
- `server.py` — UDP coordinator, four-client registration, Sync Reply, 50 scheduled command IDs, 500 ms lead, 3 identical datagrams per client separated by 20 ms, deduplicated confirmations, JSONL logs, CSV summary.
- `client.py` — periodic four-timestamp clock synchronization, rolling offset/RTT estimation, deadline buffering/execution, late-packet rejection, duplicate suppression, and confirmation sending.
- `test_server_protocol.py` and `test_client.py` — unit tests plus a real loopback run of four clients receiving and confirming commands.

## Run locally

Run the full test suite:

```sh
python -m unittest -v
```

Start the server in one terminal:

```sh
python server.py --clients 4 --commands 50 --lead-ms 500 --spacing-ms 20 --interval-ms 800
```

In four other terminals, launch one client per unique ID:

```sh
python client.py 1 --host 127.0.0.1 --port 5000 --commands 50
python client.py 2 --host 127.0.0.1 --port 5000 --commands 50
python client.py 3 --host 127.0.0.1 --port 5000 --commands 50
python client.py 4 --host 127.0.0.1 --port 5000 --commands 50
```

The server waits for all four IDs to register. Each client exits after its requested number of commands or when `--max-runtime-s` expires. Client logs default to `client_<id>_events.jsonl` and execution/summary metrics to `client_<id>_metrics.csv`; the server writes `server_events.jsonl` and `server_summary.csv`. For a remote server, bind it with `--host 0.0.0.0` and pass its reachable address to each client.

To view CLI options: `python server.py --help`.

## Wire and time contract
- Network-byte-order struct: `!BBHQB` (13 bytes). First byte: 4-bit version, 4-bit type; client ID; 16-bit sequence / command ID; 64-bit Unix microsecond timestamp; action byte.
- `SYNC_REQ`: client's send timestamp; `SYNC_REPLY`: server's transmit timestamp and server receive timestamp as an 8-byte payload (Phase 1 layout unchanged).
- `EXECUTE_AT`: server client ID `0`, action code, command ID in `seq`, absolute **server-clock** Unix-microsecond execution deadline in `timestamp`.
- Three copies of an `EXECUTE_AT` have identical bytes including ID and deadline. The client must execute **at most once** per command ID and drop late commands.
- `ACTION_CONFIRM`: client ID, same command ID and action code; `timestamp` is the actual execution instant in the **client's local Unix clock**. Confirmations with unknown IDs or a different action are ignored; duplicates are logged but not counted twice.
- `offset = server_clock - client_clock`. Convert a client's execution time into the server clock domain by **adding** its offset before comparing different clients.

## Measurement accuracy caveat
The coordinator cannot infer reliable cross-machine execution divergence from uncorrected client wall-clock timestamps. For calibrated CSV metrics, supply `--offsets-csv offsets.csv` with columns `client_id,offset_us` (the latest offsets from each client). Without offsets, `server_summary.csv` leaves both the `divergence_ms` and the `max_abs_target_error_ms` fields blank and labels the row `uncalibrated_client_clocks`; raw values are retained in `server_events.jsonl`.

Each client's metrics CSV contains the rolling offset used at execution and the estimated server-domain execution timestamp. The client also reports offset samples and RTT variance in JSONL. To produce calibrated server-side cross-client divergence, combine the clients' final `offset_us` values into `offsets.csv` (`client_id,offset_us`) and pass `--offsets-csv offsets.csv` to the server. Clock synchronization and stable high-precision timing still require the specified `tc netem` experiments on Linux; wall-clock jumps and network asymmetry can degrade the estimate.

## What this test does and does not prove
The server test includes a 50-command simulated-response test; the client integration test runs four actual client instances against a local server for 50 commands and checks unique execution, confirmations, and generated metrics. These local tests are not experimental evidence for the ±5 ms baseline, ±15 ms symmetric-delay, ±25 ms high-jitter, or burst-loss acceptance criteria. Run and retain separate `tc netem` logs/pcaps for those scenarios.

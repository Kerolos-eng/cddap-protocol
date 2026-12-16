# Task 2 — Server & Protocol (SyncTech v1)

This branch extends the Phase 1 `SYNC_REQ` / `SYNC_REPLY` wire protocol with deadline commands and confirmations. **Keep the original `client.py` unchanged.** The Phase 1 client only synchronizes once and exits; it cannot yet execute commands. Full end-to-end timing tests require the client developer's Phase 2 client.

## Files
- `protocol.py` — 13-byte header, strict validation, `EXECUTE_AT` and `ACTION_CONFIRM` helpers, 256-byte packet limit.
- `server.py` — UDP coordinator, four-client registration, Sync Reply, 50 scheduled command IDs, 500 ms lead, 3 identical datagrams per client separated by 20 ms, deduplicated confirmations, JSONL logs, CSV summary.
- `test_server_protocol.py` — standard-library tests, including 50-command simulation with four independent simulated responders.

## Run on Windows

```powershell
python -m unittest -v test_server_protocol.py
python server.py --clients 4 --commands 50 --lead-ms 500 --spacing-ms 20 --interval-ms 800
```

The server waits for four clients to register using `SYNC_REQ`. The existing Phase 1 `client.py` sends one sync request and then exits. Running it four times will register stale addresses, **not** complete an end-to-end run. Use the simulation in `test_server_protocol.py` until the member implementing the Phase 2 client has integrated continuous sync, scheduling and confirmation.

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

For the **final** project, the client team should include its measured offset with each confirmation or expose a live offset update message, rather than relying on a fixed offsets CSV. In this task-2 branch, no unvalidated assumptions are made about that future interface. Clock synchronization and stable high-precision timing still require integration tests under `tc netem` on Linux. Wall-clock jumps and network asymmetry can degrade the estimate.

## What this test does and does not prove
The four integration tests run locally; one test has four simulated respondents acknowledge 50 commands. The simulation sends the deadline itself as the execution time to isolate server packet handling, so the resulting zero divergence is **not** experimental performance evidence. Tests do not prove ±5 ms baseline, ±15 ms symmetric-delay, ±25 ms high-jitter, or burst-loss acceptance criteria.

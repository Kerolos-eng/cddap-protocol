# CDDAP — Coordinated Deadline-Driven Action Protocol

CDDAP is a UDP prototype that schedules one simulated action across a server and four clients against a shared future deadline. This repository contains protocol v2, client/server code, tests, experiment tooling, raw results, packet captures, plots, a Mini-RFC, and a measurement report.

## Current status

The version-2 implementation and all 17 automated tests pass. A fresh five-run-per-profile suite completed on 24 December 2026 using the user-space relay emulator because this sandbox kernel does not provide `sch_netem`. All 20 runs met the harness's profile-specific verdicts. Baseline and delay/jitter profiles completed 200/200 client-command pairs in every run. Burst-loss runs completed 184–195/200 pairs and recorded zero commands both dropped as late and subsequently executed. Those burst-loss runs had no late arrivals; a separate v2 integration test now delays commands beyond their deadline and verifies that clients drop them without execution or confirmation.

The measured maximum client-to-client divergence was 6.756 ms, below the handout's general 15 ms tolerance in this single-host setup. The maximum target error was 7.601 ms in the jitter profile, below its 25 ms scenario limit. These are relay-emulated loopback results, not `tc netem` or multi-host results. Eight v2 packet captures are included, covering the first two runs of all four profiles.

## Protocol v2

The fixed header is 13 bytes, serialized with `struct.pack('!BBHQB', ...)` in network byte order. Byte 0 packs the 4-bit version and message type; byte 1 is the client ID; bytes 2–3 carry a sequence or command ID; bytes 4–11 carry a 64-bit Unix timestamp in microseconds; byte 12 is the action code. Datagram size is limited to 256 bytes.

`SYNC_REQ` has no payload. `SYNC_REPLY` includes the server receive timestamp in an 8-byte payload. `EXECUTE_AT` carries a future absolute server-clock deadline in its timestamp field. `ACTION_CONFIRM` keeps the local execution timestamp and adds the client's signed 64-bit server-minus-local offset estimate. The server adds those values to estimate execution time in the server clock domain. The client supplies that estimate, and the protocol does not authenticate it.

The client estimates offset and RTT using four timestamps. It retains eight recent samples and averages offsets from the four lowest-RTT samples. The server sends each command three times, 20 ms apart, with the same command ID and deadline. Clients suppress duplicates, execute each accepted command ID once, and drop commands received after the deadline.

## Run the implementation

Use Python 3.10 or newer. Run the tests:

```sh
python3 -m unittest discover -v
```

Start the server:

```sh
python3 server.py --clients 4 --commands 50 --lead-ms 500 --spacing-ms 20 --interval-ms 800
```

Start four clients in separate terminals:

```sh
python3 client.py 1 --host 127.0.0.1 --port 5000 --commands 50
python3 client.py 2 --host 127.0.0.1 --port 5000 --commands 50
python3 client.py 3 --host 127.0.0.1 --port 5000 --commands 50
python3 client.py 4 --host 127.0.0.1 --port 5000 --commands 50
```

The action hook is deliberately a no-op. The prototype measures scheduling and logging rather than physical actuation.

## Run experiments and regenerate figures

On Linux, install `iproute2`, `tcpdump`, and Python 3. The script checks the loopback queue discipline before changing it, removes the qdisc it installs, and requires deterministic seeds for randomized profiles. Do not run another experiment that changes `lo` at the same time.

```sh
sudo ./run_experiments.sh
```

The `netem` backend applies Linux qdisc profiles. The `relay` backend uses `netem_relay.py` to apply equivalent user-space delay, uniform jitter, and Gilbert–Elliott loss profiles. `--emulator auto` probes `sch_netem` and falls back to the relay when the qdisc is unavailable. Relay evidence must remain labeled as relay-emulated because Python scheduling adds noise not present in a kernel qdisc.

```sh
sudo ./run_experiments.sh --emulator netem
sudo ./run_experiments.sh --emulator relay
```

The full suite runs 50 commands with four clients, five seeded runs per scenario, and captures the first two runs of each scenario. To run one short profile:

```sh
sudo ./run_experiments.sh --scenario high_jitter --runs 2 --commands 10
```

Raw logs, CSVs, packet captures, environment details, and per-run plots are written under `results/<timestamp>/`. To regenerate the figures included in the report:

```sh
python3 -m pip install -r requirements-report.txt
python3 plot_results.py --input results/20261224_175519/runs.csv --out-dir docs/figures
```

## Repository artifacts

- [`docs/cddap_mini_rfc.md`](docs/cddap_mini_rfc.md) — v2 protocol specification and state flow.
- [`docs/measurement_report.md`](docs/measurement_report.md) — v2 results, interpretation, and remaining evidence gaps.
- [`docs/reproducibility.md`](docs/reproducibility.md) — exact setup, profile definitions, outputs, and reproduction commands.
- [`results/20261224_175519/`](results/20261224_175519/) — canonical v2 relay run set: 20 runs, 8 pcaps, raw JSONL logs, CSVs, plots, and environment record.
- [`results/20261219_160031/`](results/20261219_160031/) — historical v1 results; do not combine with or relabel as v2 evidence.
- `extra_tests_package.zip` — archived skew and late-packet tests from an earlier protocol patch. Use it only as historical supplementary material.

The current burst-loss profile is a seeded Gilbert–Elliott model: `p=0.526316%`, `r=10%`, loss probability 100% in the bad state and 0% in the good state. This gives a stationary bad-state probability near 5% and a mean bad-state run of ten packets. The historical v1 `loss 5% 10%` profile meant random loss with 10% correlation, not this burst model.

## Remaining before course submission

The team must run the suite with `tc netem` on the grading Linux host, test synchronization across independent hosts and asymmetric paths, record and upload a public demo of 10 minutes or less, and place its verified link in `README.txt`. Students must supply accurate contribution and originality statements and complete the LMS submission. The handout conflicts on Mini-RFC length: its deliverable table says at most four pages, while the Phase 3 timeline says five to eight. Confirm which limit applies with the instructor before uploading.

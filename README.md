# CDDAP — Coordinated Deadline-Driven Action Protocol

CSE361 Computer Networks · Project 3 · UDP time-synchronization and
coordinated deadline execution: one server (time authority) commands four
clients to execute a simulated action at the exact same absolute
timestamp, despite delay, jitter, and burst loss.

> **Submission links:** demo video and OneDrive data link live in
> [`README.txt`](README.txt) — the team fills in the two verified URLs
> there before the LMS upload.

## Repository layout

| Path | Contents |
|---|---|
| `protocol.py` | v2 wire format (13-byte header `!BBHQB`, ≤256 B datagrams) |
| `server.py` | Time authority / coordinator (registration, triple-send `EXECUTE_AT`, confirmation accounting) |
| `client.py` | Sync + deadline executor (rolling offset estimator, late-drop, dedup) |
| `netem_relay.py` | Seeded Python UDP impairment relay (fallback when the kernel lacks `sch_netem`) |
| `run_experiments.py` / `.sh` | Experiment harness: 4 clients × 50 commands × 5 seeded runs per profile |
| `plot_results.py` | Regenerates report figures from `runs.csv` (needs `requirements-report.txt`) |
| `test_*.py` | 19 automated tests (`python3 -m unittest discover -v`) |
| `docs/cddap_mini_rfc.md` | Mini-RFC: architecture, header layout, sync math, procedures, limits |
| `docs/cddap_measurement_report.md` | Measurement report with results and evidence limits |
| `docs/REPRODUCING.md` | Exact reproduction guide (backends, verdicts, outputs) |
| `docs/CDDAP_slides.pptx` | 10-slide presentation deck |
| `docs/figures/` | Report figures (local copies) |
| `results/20261225_relay_v2/` | **Canonical v2 dataset:** 20 runs, 8 pcaps, logs, CSVs, plots |
| `results/20261219_160031/` | Historical v1 dataset (separate; do not merge) |

## Protocol in one paragraph

Clients periodically exchange `SYNC_REQ`/`SYNC_REPLY` four-timestamp
samples (`t1..t4`) and compute `RTT = (t4−t1) − (t3−t2)` and
`offset = ((t2−t1) + (t3−t4)) / 2` (server clock − client clock). Each
client keeps the last 8 samples and averages the offsets of the 4
lowest-RTT samples. The server broadcasts each `EXECUTE_AT` (absolute
deadline `T = now + lead`, lead 300–1000 ms) three times, 20 ms apart,
with the same command ID. A synchronized client buffers the first timely
copy, executes once when its offset-adjusted clock reaches `T`, and
returns an offset-bearing `ACTION_CONFIRM` (local execution time +
signed `offset_us`), so the server estimates execution in its own clock
domain as `local + offset`. A command arriving after `T` is dropped,
logged as a deadline miss, and never executed or confirmed.

## Quick start

Requirements: Python ≥ 3.10 (stdlib only for the protocol). For packet
capture / kernel netem on Linux install `iproute2` and `tcpdump`:
`sudo apt install iproute2 tcpdump`. Figures need Matplotlib:
`pip install -r requirements-report.txt`.

```sh
# Tests (19 tests, no root needed)
python3 -m unittest discover -v

# Full experiment set: 4 profiles x 5 runs x 50 commands, seeds 101-105
sudo ./run_experiments.sh                  # auto backend (netem probe -> relay fallback)
sudo ./run_experiments.sh --emulator relay # force the Python relay emulator
sudo ./run_experiments.sh --emulator netem # force kernel tc-netem (needs sch_netem)

# Shorter diagnostic run
sudo ./run_experiments.sh --scenario high_jitter --runs 2 --commands 10

# Regenerate report figures from any runs.csv
python3 plot_results.py --input results/20261225_relay_v2/runs.csv --out-dir docs/figures

# Inspect a packet trace
tcpdump -nn -r results/20261225_relay_v2/baseline/run1_seed101/capture.pcap
```

Manual single-session demo (no harness):

```sh
python3 server.py --port 5000 --clients 4 --commands 50
python3 client.py 1 --port 5000 --commands 50 &   # repeat for IDs 2, 3, 4
```

## Scenarios and acceptance criteria

| Scenario | Impairment (`tc netem` form) | Acceptance check |
|---|---|---|
| Baseline | *(none)* | Max client-to-client divergence ≤ 5 ms; all 200 pairs execute |
| Symmetric delay | `delay 50ms` | Max target error ≤ 15 ms; all 200 pairs execute |
| High jitter | `delay 40ms 20ms` | Rolling offset used; max target error ≤ 25 ms; all 200 pairs execute |
| Bursty loss | `loss gemodel 0.526316% 10% 0% 100% seed N` | No late-dropped command is ever executed (completion reported separately) |

The handout phrase `loss 5% burst 10%` is not literal `tc` syntax; the
Gilbert–Elliott parameters above target a ≈5% stationary bad-state share
with a mean burst run of 10 packets (see `tc-netem(8)`). Exact commands
are recorded per run in `runs.csv`.

## Results (canonical v2 relay dataset)

`results/20261225_relay_v2/` — 20/20 profile-specific verdicts pass:

| Profile | Max divergence (ms) | Max target error (ms) | Median RTT variance (ms²) | Executed pairs/run |
|---|---:|---:|---:|---|
| Baseline | 2.843 | 2.875 | 0.012 | 200/200 |
| Symmetric delay 50 ms | 1.112 | 1.129 | 1.960 | 200/200 |
| High jitter 40±20 ms | 4.226 | 5.187 | 268.964 | 200/200 |
| Burst loss (gemodel) | 1.102 | 1.356 | 0.036 | 176–199/200 |

**Backend honesty:** these runs used the seeded Python relay on one
loopback host because the build kernel rejects `sch_netem`
(“Specified qdisc kind is unknown”). Relay timing includes scheduler
noise; treat the numbers as relay-emulator evidence, not kernel-netem
measurements. Re-running with `--emulator netem` on a grading host with
`sch_netem` is the recommended next step (see report § limits).

## Honest limitations

- One host / loopback only: all clients share one physical clock; no
  independent-host, drift, or asymmetric-path validation yet. Path
  asymmetry Δ biases the midpoint offset estimate by ≈ Δ/2.
- No authentication / replay protection; client-reported offsets are
  trusted measurements, not proof.
- Redundancy + duplicate suppression only — **not** exactly-once: if all
  copies of a command (or all confirmations) are lost, a gap remains.
- The action hook is a no-op simulation; actuator latency is unmeasured.
- Mini-RFC page limit is ambiguous in the handout (≤4 pages in the
  deliverables table vs 5–8 pages in the Phase 3 timeline) — confirm
  with the instructor before submission.

## References

- RFC 5905 — Network Time Protocol Version 4 (four-timestamp method).
- `tc-netem(8)` Linux manual — delay/jitter/loss models, gemodel, seeds.

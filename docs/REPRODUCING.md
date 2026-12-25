# Reproducing CDDAP experiments

The experiment harness runs one UDP server and four local clients through either Linux `tc netem` or the user-space `netem_relay.py` emulator. It records five repetitions for each of four profiles, uses seeds 101–105, captures the first two runs per profile on Linux, and writes raw logs, CSV metrics, environment information, and plots.

## Requirements

- Python 3.10 or newer. The implementation and unit tests use only the Python standard library.
- Linux for automated packet capture and the `tc netem` backend. Install `iproute2` and `tcpdump`.
- Matplotlib to generate plots. Install it with `python3 -m pip install -r requirements-report.txt`.
- Root permission for qdisc changes and packet capture.

The harness checks the current root qdisc on loopback and refuses to replace one it did not install. It removes its own qdisc after each run. Do not run another experiment that changes `lo` concurrently. The relay backend does not alter qdiscs, but packet capture still needs suitable privileges on Linux.

## Standard run

From the repository root:

```sh
sudo ./run_experiments.sh
```

This runs 50 commands for four clients, five repetitions per profile, and seeds 101 through 105. A shorter diagnostic run is:

```sh
sudo ./run_experiments.sh --scenario high_jitter --runs 2 --commands 10
```

The harness refuses unseeded random impairment when the installed `tc` version does not support deterministic seeds.

## Impairment backends

`--emulator netem` applies the profiles with the Linux qdisc. `--emulator relay` schedules impairment in user space through separate client/server sockets. The default `--emulator auto` probes whether this kernel supports `sch_netem`; it selects the relay when the probe fails.

```sh
sudo ./run_experiments.sh --emulator relay
```

The relay applies the configured delay in both directions. Its jitter is uniform from -20 ms to +20 ms around a 40 ms mean delay, floored at zero. It uses a seeded Gilbert–Elliott model for burst loss. The relay's Python scheduler adds processing and wake-up variation, so relay measurements are not a substitute for kernel-qdisc measurements. Record the backend and keep its results distinct. `environment.json` stores the backend and `runs.csv` stores the profile description and seed.

## Scenario profiles and verdicts

| Name | Impairment | Profile-specific verdict |
|---|---|---|
| `baseline` | None | Maximum client-to-client execution divergence ≤5 ms; all 200 expected pairs complete. |
| `symmetric_delay` | 50 ms added in each direction | Maximum absolute target error ≤15 ms; all 200 expected pairs complete. |
| `high_jitter` | 40 ms mean delay with uniform ±20 ms jitter in each direction | Rolling offset estimate and maximum absolute target error ≤25 ms; all 200 expected pairs complete. |
| `bursty_loss` | Seeded Gilbert–Elliott burst loss targeting a 5% stationary bad-state probability | No command marked as a late-arrival drop is also executed. Completion is recorded separately and does not alter this loss-profile verdict. |

The handout's example phrase `loss 5% burst 10%` is not literal `tc netem` syntax. This harness uses `loss gemodel 0.526316% 10% 100% 0% seed N`. In this model, the bad state begins with probability `p=0.526316%` and ends with probability `r=10%`; all packets in the bad state are dropped and none in the good state are dropped. The stationary bad-state share is approximately 5%, with a mean bad-state run of ten packets. These settings follow the Linux `tc-netem(8)` model description [1].

The loss verdict is intentionally separate from command completion. The v2 relay run set had 176–199 executed client-command pairs out of 200 in each burst-loss run. It had zero late-arrival events, so it did not exercise a packet arriving after its deadline. The 19-test suite includes a synchronized current-v2 integration test using the `late_packet` relay profile: server-to-client traffic is delayed 350 ms while the command lead is 300 ms. The clients log the late drop and send neither an execution nor a confirmation. Three additional safety tests verify that netem probing preserves an existing custom qdisc and only removes a temporary qdisc after successful installation. The integration test uses the sandbox relay; a separate kernel-`tc netem` run on the grading host remains desirable.

The reported `execution_divergence_ms` and `target_error_ms` are based on calibrated server-domain estimates from client execution logs. `deadline_miss_count` counts logged late or unsynchronized command drops. `late_executed_count` counts command IDs present in both the late-drop and execution event sets; it should be zero. `executed_count` counts actual client execution events and is also written as `completed` in the aggregate rows.

## Output files

Each execution creates `results/<timestamp>/` with:

- `runs.csv`: one row per scenario/run, including backend, seed, metrics, completed and expected pairs, and verdict.
- `summary.csv`: minimum, median, and maximum for each metric across the repetitions.
- `environment.json`: Python, OS, architecture, selected backend, `tc` and `tcpdump` versions, scenarios, run count, and seeds.
- `<scenario>/run<N>_seed<S>/`: server/client JSONL logs, per-command and sync CSV files, server summaries, errors, relay readiness and counts, and `capture.pcap` for the first two runs where packet capture is available.
- `plots/`: acceptance, clock-quality, and delivery figures when Matplotlib is installed.

Regenerate the report figures from the canonical v2 relay dataset with:

```sh
python3 plot_results.py --input results/20261225_relay_v2/runs.csv --out-dir docs/figures
```

To inspect a packet trace, use `tcpdump -nn -r results/20261225_relay_v2/baseline/run1_seed101/capture.pcap` or open it in Wireshark.

## Archived evidence and limits

`results/20261225_relay_v2/` is the canonical v2 relay evidence set. It contains 20 runs, 8 packet captures, per-client and server logs, CSV metrics, three plots, and the environment record. The sandbox kernel rejected the `netem` qdisc with “Specified qdisc kind is unknown,” so this run set is explicitly relay-emulated. The `tc netem` backend must be run on a Linux host that provides `sch_netem`.

`results/20261219_160031/` is a separate historical v1 dataset. Its earlier loss profile used `loss 5% 10%`, which means random 5% loss with 10% correlation, not the current burst model. Its captures predate the v2 offset-bearing confirmation. Do not merge the two datasets.

All runs in the current and historical sets used one host over loopback. They do not validate independent wall clocks, drift, asymmetric routing, or physical actuation. The four-timestamp estimate is sensitive to path asymmetry; if the one-way paths differ by `Δ`, its midpoint estimate can be wrong by roughly `Δ/2` [2].

[1]: https://man7.org/linux/man-pages/man8/tc-netem.8.html "tc-netem(8) Linux manual"
[2]: https://www.rfc-editor.org/rfc/rfc5905 "RFC 5905: Network Time Protocol Version 4"

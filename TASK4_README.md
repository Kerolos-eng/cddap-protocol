# Phase 2: testing and data

`run_experiments.py` runs 50 commands with 4 clients, 5 times per scenario. It needs Python 3 only, plus `tc` and `tcpdump` on Linux.

## Run on Linux

```sh
sudo apt install iproute2 tcpdump
sudo python3 run_experiments.py
```

One scenario or a short run:

```sh
sudo python3 run_experiments.py --scenario high_jitter --runs 2 --commands 10
```

On WSL2, clone the repo inside the Linux home folder. Logging to `/mnt/c` or `/mnt/d` is slow and can disturb the timing.

On Windows, `python run_experiments.py` runs the baseline only, with no packet capture.

## Scenarios

| Scenario | netem command | Pass condition |
|---|---|---|
| baseline | none | every command: clients within 5 ms of each other |
| symmetric_delay | `tc qdisc replace dev lo root netem delay 50ms` | every command: within 15 ms of the target |
| high_jitter | `tc qdisc replace dev lo root netem delay 40ms 20ms` | every command: within 25 ms of the target |
| bursty_loss | `tc qdisc replace dev lo root netem loss 5% 10%` | no late command is executed |

The first three scenarios also need every client to execute every command. The script removes netem after each run with `tc qdisc del dev lo root`.

The project text writes the loss profile as `loss 5% burst 10%`. `tc` has no `burst` word for loss, so the 10% is passed as the loss correlation.

The seeds are 101 to 105. They are passed to netem when the installed `tc` supports `seed`. The exact command used is saved in `runs.csv`.

## Results

Everything goes to `results/<date_time>/`:

- `summary.csv`: min, median and max of each metric over the runs
- `runs.csv`: one row per run with the metrics, netem command and PASS or FAIL
- `<scenario>/run<N>_seed<S>/commands.csv`: execution time of each client for each command
- `<scenario>/run<N>_seed<S>/sync.csv`: every RTT and clock offset sample
- `<scenario>/run<N>_seed<S>/capture.pcap`: packets of runs 1 and 2 (Linux)
- the server and client event logs of that run

## Metrics

- `execution_divergence_ms`: latest minus earliest client execution, worst command of the run
- `target_error_ms`: distance from the target time, worst command of the run
- `calculated_clock_offset_ms`: mean offset of the client that is furthest from 0
- `rtt_variance_ms2`: RTT variance, averaged over the clients
- `deadline_miss_count`: commands dropped because they arrived after the deadline
- `late_executed_count`: commands that arrived late but were still executed

All processes run on one machine and share one clock, so the real offset is 0. Divergence uses the raw execution times, which means a wrong offset estimate shows up as an error.

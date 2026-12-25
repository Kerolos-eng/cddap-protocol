# CDDAP measurement report: v2 implementation and evidence

**Project:** CSE361 Computer Networks, Project 3 (CDDAP)  
**Report date:** 25 December 2026  
**Status:** Final submission package (demo-video link pending team recording — see README.txt)

**Team — Sync Tech V2:**

| Name | Student ID |
|---|---|
| Mohamed Tamer Mohamed | 22P0243 |
| Yehia Ahmed Fathy | 23P0337 |
| Ahmed Mohamed Nagy | 24P0480 |
| Kerolos Ayman Naiem | 24P0298 |

## Submission links

- **Code repository (GitHub):** https://github.com/Kerolos-eng/cddap-protocol
- **Whole project on Google Drive (public, anyone with the link can view):**
  https://drive.google.com/drive/folders/1sNva3rd6jdGLGuLDNXdeCgectk3b3Lyy
- **Measurement data archive (public Google Drive ZIP):**
  https://drive.google.com/file/d/1O7tTkuqn5FNIQPXwoswSS6wTRZSMu4tS/view?usp=drivesdk
  (`CDDAP_v2_all_data_netem_relay.zip` — real tc-netem + relay + extra trials)
- **Demo video (≤10 minutes):** TODO-TEAM — paste the verified public URL here and in `README.txt` before LMS upload.

The same datasets are also committed in the repository: the canonical v2
evidence is `results/20261225_070848/` (real kernel `tc netem`); the relay
datasets `results/20261224_175519/` and `results/20261225_relay_v2/` and the
`results/extra_netem_20261225/` trials are kept for comparison. The Drive
folder above also contains this report (PDF) and the 10-slide deck
(`CDDAP_slides.pptx`). If the LMS requires a OneDrive URL specifically, upload
the same combined ZIP there and replace the Drive URL above and in
`README.txt` with that link.

The current v2 prototype passed all 25 automated tests and all 20 profile-specific checks in the real kernel `tc netem` evaluation (5 seeded runs per profile). Baseline and delay/jitter runs completed all 200 client-command pairs per run. The burst-loss runs completed 190–200 of 200 pairs, with no late executions. A separate v2 integration test delays the command beyond its deadline after synchronization and verifies that clients drop it without execution or confirmation.

## Requirements and acceptance rules

The CSE361 Project 3 specification calls for a UDP-only protocol, a custom header with precise timestamps, sequence number, and action command, periodic round-trip and clock-offset estimation, and an `EXECUTE_AT` command carrying a future absolute deadline. It requires at least four clients, a 300–1000 ms lead time, and application payloads no larger than 256 bytes. The handout gives a general synchronization tolerance of ±15 ms and names `execution_divergence_ms`, `calculated_clock_offset`, `deadline_miss_count`, and `rtt_variance` as measurements.

The scenario-specific checks differ from the general tolerance. The baseline calls for client spread no greater than 5 ms. The `delay 50ms` scenario uses a target-error bound of 15 ms. The `delay 40ms 20ms` scenario uses rolling clock-offset estimation and a target-error bound of 25 ms. The loss scenario calls for identifying and dropping late commands. This report tracks the profile-specific check and the general synchronization bound separately.

| Profile | Scenario-specific check used by the harness |
|---|---|
| Baseline | Maximum client-to-client execution divergence ≤5 ms; complete delivery |
| 50 ms symmetric delay | Maximum absolute execution error from the scheduled deadline ≤15 ms; complete delivery |
| 40 ±20 ms jitter | Rolling offset estimate and maximum absolute target error ≤25 ms; complete delivery |
| Burst loss | No command ID that was logged as a late-arrival drop is subsequently executed; completion is reported separately |

The experiment harness also records the number of executed client-command pairs. It does not classify a burst-loss run as a profile failure solely because one or more commands were lost. This keeps the late-execution safety check distinct from successful delivery.

## Protocol v2 and scheduling

The fixed header is 13 bytes and uses network byte order with the `!BBHQB` layout. It contains a four-bit version and four-bit message type, an eight-bit client ID, a 16-bit sequence or command ID, a 64-bit Unix timestamp in microseconds, and an eight-bit action code. Version 2 validates the exact payload length for each message type. Its largest current datagram is a 21-byte `ACTION_CONFIRM`, below the 256-byte course limit.

The client and server exchange four timestamps. Let `t1` be the client send time, `t2` the server receive time, `t3` the server reply time, and `t4` the client receive time. The client calculates:

```text
RTT_us    = (t4 - t1) - (t3 - t2)
offset_us = ((t2 - t1) + (t3 - t4)) / 2
```

The offset is server time minus client time. Each client keeps eight samples and averages the offsets from the four lowest-RTT samples. This reduces queueing-delay influence but cannot correct asymmetric paths. The arithmetic follows the four-timestamp method described in NTP; CDDAP does not implement NTP's complete protocol or clock discipline [1].

After four clients register, the server chooses a deadline 300–1000 ms in the future. It sends the same command ID and absolute deadline three times, 20 ms apart. A synchronized client accepts the first timely copy, buffers it, suppresses later copies, and executes at most once. A command received after its deadline is logged as `packet_arrived_after_deadline` and is not confirmed.

A client confirmation retains its local execution timestamp and carries a signed 64-bit offset estimate. The server adds that offset to estimate the execution time in its own clock domain. The offset is client-reported and unauthenticated. It supports calibrated measurement but does not prove what a faulty client actually did.

## Experiment design and evidence files

The canonical v2 dataset is `results/20261225_070848/`. It includes five runs per profile, four clients per run, and 50 commands per run. Each expected full-delivery run therefore contains 200 client-command pairs. Seeds 101–105 are recorded. The dataset contains 20 run rows, raw JSONL client and server logs, per-client metric CSVs, command and sync CSVs, server summaries, `runs.csv`, `summary.csv`, and eight packet captures (`environment.json` records `emulator: netem`). The captures are from the first two runs of each of the four profiles.

Every process ran on one host over loopback under WSL2 (x86_64). The environment record identifies Python 3.14.4, `tc`/iproute2 6.19.0, and `tcpdump` 4.99.6. Impairment was applied with the real kernel qdisc, for example `tc qdisc replace dev lo root netem delay 50ms seed 101`, `delay 40ms 20ms`, and `loss gemodel 0.526316% 10% 100% 0%`. The seeded Python relay emulator (`netem_relay.py`) datasets in `results/20261224_175519/` and `results/20261225_relay_v2/` are retained only as comparison evidence: the relay uses Python scheduling, so its timing includes interpreter and wake-up noise not present in a kernel qdisc, and relay runs must not be described as kernel `tc netem` runs.

The burst profile uses `p=0.526316%`, `r=10%`, 100% packet loss in the bad state, and 0% loss in the good state. The stationary bad-state share is approximately 5%, and the expected bad-state run is ten packets. The Linux `tc-netem(8)` documentation describes these Gilbert–Elliott parameters and the seed option [2]. This profile makes the handout's “5% loss, burst 10%” wording explicit. The historical `loss 5% 10%` profile in `results/20261219_160031/` instead represented random 5% loss with 10% correlation. That v1 data remain separate and are not relabeled as burst-model or v2 measurements.

## Results from the real tc-netem v2 runs

The following table reports the maximum metric value across the five runs, except RTT variance, which is the five-run median. Completion is the minimum-to-maximum number of executed client-command pairs among the runs.

| Profile | Max divergence (ms) | Max target error (ms) | Median RTT variance (ms²) | Executed pairs per run | Harness verdicts |
|---|---:|---:|---:|---:|---|
| Baseline | 1.562 | 2.032 | 0.081 | 200–200 / 200 | 5/5 pass |
| 50 ms symmetric delay | 1.796 | 1.888 | 0.194 | 200–200 / 200 | 5/5 pass |
| 40 ±20 ms jitter | 4.175 | 4.237 | 262.064 | 200–200 / 200 | 5/5 pass |
| Burst loss | 3.685 | 3.977 | 0.017 | 190–200 / 200 | 5/5 pass* |

\* The burst-loss verdict means no late-dropped command was subsequently executed. It does not mean every command completed. Across the five runs, 974 of 1,000 expected burst-profile client-command pairs were executed. The remaining 26 were lost or unconfirmed during burst loss.

![Acceptance metrics under real tc netem: worst-run divergence and target error per profile against their limits.](figures/acceptance_metrics.png)

![Executed client-command pairs per run under real tc netem. Burst loss reduces completion below the expected 200 pairs per run.](figures/delivery_outcome.png)

The maximum observed client-to-client divergence was 4.175 ms in the jitter profile, still below the handout's general 15 ms synchronization tolerance in this loopback evaluation. The largest absolute target error was 4.237 ms, also in the jitter profile, below the scenario-specific 25 ms limit. The maximum target error in the 50 ms delay profile was 1.888 ms, below its 15 ms criterion. Baseline divergence peaked at 1.562 ms, below its 5 ms criterion. All 20 runs passed their profile-specific checks.

The high-jitter profile produced a higher RTT variance than the other profiles. Its median across five run-level values was 262.064 ms². Its signed clock-offset summary ranged from −2.624 ms to +1.063 ms across the five run rows. These loopback figures characterize this host and the kernel netem qdisc. They do not establish the same clock performance across machines.

The burst-loss runs produced 194, 198, 200, 190, and 192 executed pairs. The three-copy transmission did not prevent every gap when packets were lost in bursts. The client/server records expose these gaps as fewer execution confirmations. All five runs reported zero late-arrival drops and zero commands both late-dropped and executed. This is consistent with the configured loss-only profile: loss removes packets but does not delay them beyond the deadline. As a result, these five runs do not provide an observed late packet for measuring the drop rule; that path is covered by the separate delayed-packet integration test below.

## Software checks and evidence limits

The automated suite contains 25 tests. It checks message encoding and exact payload sizes, the four-timestamp equations and rolling estimator, rejection and logging of a late command, duplicate suppression, calibrated divergence using a common estimated server time, late-drop counting, a four-client 50-command simulation, a current-v2 delayed-packet integration test, and three qdisc-probe safety cases. On 25 December 2026, all 25 tests passed (`python3 -m unittest discover -v`).

The current-v2 late-packet integration test establishes a valid sync sample, delays server-to-client traffic by 350 ms against a 300 ms deadline, and verifies a late-arrival drop with no execution or confirmation. It uses the user-space relay on this sandbox host; it is not a kernel `tc netem` or multi-host test. The historical `extra_tests_package.zip` includes a delayed-packet experiment using an earlier protocol patch and remains supplementary only.

All current experiments use one machine and loopback. They do not evaluate independent clocks, oscillator drift, asymmetric routing, or wall-clock adjustments during execution. A four-timestamp midpoint estimate is sensitive to directional delay imbalance; a path difference of `Δ` can produce approximately `Δ/2` offset error [1]. The action hook is a no-op, so actuator latency is not measured. There is no authentication, authorization, or replay protection. If all command copies are lost, a client misses the action; if it acts but all confirmations are lost, the server records no confirmation. This is redundancy and duplicate suppression, not exactly-once delivery across failures.

## Repository and submission status

| Deliverable | Status |
|---|---|
| UDP client/server and v2 wire format | Implemented; 25 automated tests pass |
| Experiment runner and plots | Implemented; seeded `netem` and relay backends; qdisc safety checks |
| Five runs per profile | Complete under real kernel `tc netem`; 20/20 profile-specific verdicts pass |
| CSVs, logs, plots, packet traces | Present under `results/20261225_070848/`; eight pcaps; relay datasets kept for comparison |
| Mini-RFC | `docs/cddap_mini_rfc.md`; confirm the handout's conflicting page limits (4 vs 5–8 pages) with the instructor |
| Technical report | This document (PDF on the public Drive folder; Markdown source in the repository) |
| Slides | Ten-slide deck (see `docs/CDDAP_slides.pptx` and the Drive folder) |
| Real kernel `tc netem` runs | Complete on WSL2 (`results/20261225_070848/`, `environment.json`: `emulator=netem`) |
| Independent-host and asymmetric-path runs | Pending; no independent hosts or test network were available |
| Current-v2 late-packet integration test | Complete; delayed command was safely dropped in a synchronized v2 client test |
| Public demo video and README.txt URL | Pending; the project team must record, upload, and verify access |
| Contribution/originality statements and LMS upload | Pending; these must reflect actual student work and submission |

The course handout's deliverable table gives the Mini-RFC a maximum of four pages, while its Phase 3 timeline asks for five to eight pages. The team should ask the instructor which requirement controls before final submission. The team must also verify the README demo link is viewable to anyone with the link and keep declarations specific to actual contributors.

## References

[1] RFC 5905, Network Time Protocol Version 4: Protocol and Algorithms Specification, Sections 8 and 10, 2010. https://www.rfc-editor.org/rfc/rfc5905

[2] Linux `tc-netem(8)` manual, delay, jitter, loss models, and deterministic seeds. https://man7.org/linux/man-pages/man8/tc-netem.8.html

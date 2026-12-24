# Working notes: verified sources and evidence status

Internal notes kept in the repository so the report and deck can be checked later.

## Verified external sources

- RFC 5905, Network Time Protocol Version 4. https://www.rfc-editor.org/rfc/rfc5905
  Four-timestamp offset/RTT arithmetic and the eight-sample clock filter.
- `tc-netem(8)` Linux manual. https://man7.org/linux/man-pages/man8/tc-netem.8.html
  Documents `delay TIME [JITTER [CORRELATION]]`, `loss random PERCENT [CORRELATION]`,
  `loss gemodel PERCENT [R [1-H [1-K]]]`, `state`, and `seed VALUE`.
  Gemodel semantics: PERCENT is the probability of starting in the bad state, R the
  probability of leaving it, 1-H the loss probability in the bad state, 1-K the loss
  probability in the good state.

## Course specification facts (CSE361ProjectDescription.pdf)

- Project 3, CDDAP. UDP only, 13-byte custom header is the team's choice; the handout
  requires precise timestamps, `Seq_Num`, `Action_Command`.
- Operational constraints: 4 clients minimum, 300-1000 ms command lead, 256-byte
  application payload limit, general synchronization tolerance 15 ms.
- Scenario criteria: baseline spread <= 5 ms; `delay 50ms` target error <= 15 ms;
  `delay 40ms 20ms` rolling offset with target error <= 25 ms; loss profile must
  identify and drop late packets.
- Metrics named by the handout: `execution_divergence_ms`, `calculated_clock_offset`,
  `deadline_miss_count`, `rtt_variance`.
- Deliverables: Mini-RFC (<= 4 pages in the deliverable table), implementation,
  testing scripts, CSV data, plotted graphs, pcap files.
- Phase 3: final Mini-RFC 5-8 pages, technical report 6-8 pages, 8-10 slides,
  demo video <= 10 minutes with link-only public access recorded in `README.txt`.
  The 4-page and 5-8-page Mini-RFC statements conflict; ask the instructor.

## Evidence status

- `results/20261219_160031/`: historical v1 dataset, five runs per profile, eight pcaps,
  single-host loopback. High-jitter client spread reached 19.356 ms, above the general
  15 ms tolerance, while target error stayed under the 25 ms jitter-specific limit.
- `results/20261224_175519/`: canonical v2 relay dataset; five runs per profile, with
  the corrected verdict rule separating late-execution safety from command completion.
- The five burst-loss runs completed 184-195 of 200 pairs. None had a late arrival, so
  the separate synchronized v2 integration test supplies evidence for the late-drop path.
- The sandbox kernel has no `sch_netem`, so `tc netem` evidence must be produced on the
  grading Linux host. The repository's relay emulator exists for that gap.

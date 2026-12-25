# CDDAP v2 Mini-RFC

**Coordinated Deadline-Driven Action Protocol**  
Version 2 · CSE361 Computer Networks project · Fall 2026

## 1. Introduction

CDDAP coordinates a simulated action across a server and at least four clients using UDP. The server is the time authority. Clients estimate their clock offset from the server, receive a future absolute deadline, buffer the command, and execute it when their estimated server time reaches the deadline. The prototype does not set operating-system clocks or control physical equipment.

The application datagram limit is 256 bytes. The server uses a 300–1000 ms command lead time. Four-timestamp synchronization measures round-trip time and offset. This method uses the timestamp arithmetic described in NTP, without implementing NTP's clock discipline or full packet format [1].

CDDAP's application-specific choices are an immutable command ID and deadline repeated three times, client-side execute-once suppression, a late-deadline drop rule, and an offset-bearing action confirmation. The low-RTT sample filter is an engineering choice, not a claim of a new clock-synchronization algorithm. The team should verify its originality statement against course requirements and cited protocols before submission.

## 2. Protocol architecture

The server (ID 0) registers clients when it receives `SYNC_REQ`. It replies with server receive and send timestamps. After four clients register, the server schedules commands. Each client periodically synchronizes, estimates its offset, buffers `EXECUTE_AT` commands, and sends `ACTION_CONFIRM` after its simulated action.

For client send time `t1`, server receive time `t2`, server reply time `t3`, and client receive time `t4`:

```text
RTT_us = (t4 - t1) - (t3 - t2)
offset_us = ((t2 - t1) + (t3 - t4)) / 2
```

The offset is defined as **server clock minus client clock**. A client estimates current server time as `client_now_us + offset_us`. It keeps eight recent samples, sorts them by measured RTT, and averages the offset estimates of the four lowest-RTT samples. This reduces the influence of queueing delay; it does not remove path-asymmetry error.

Client command states are:

```text
NEW --valid future deadline--> WAITING --estimated server time >= deadline--> EXECUTED
NEW --deadline already passed--> LATE_DROP
NEW --duplicate command ID--> IGNORED
WAITING --duplicate command ID--> IGNORED
```

A command received before the first valid sync sample is logged as unsynchronized and is not marked seen; a later redundant copy can be accepted after synchronization. The server counts only the first confirmation for each client and command ID.

## 3. Message formats

All integers are big-endian. The fixed header uses Python format `!BBHQB` and is 13 bytes.

| Byte offset | Field | Width | Meaning |
|---|---|---:|---|
| 0 | Version / type | 4 / 4 bits | Version 2; type values 0–3 |
| 1 | Client ID | 8 bits | 0 is the server; clients use non-zero IDs |
| 2–3 | Sequence / command ID | 16 bits | Sync request sequence or command ID |
| 4–11 | Timestamp | 64 bits | Unix epoch microseconds; meaning depends on type |
| 12 | Action command | 8 bits | 0 is none; 1 is the simulated action |

| Type | Direction | Timestamp meaning | Payload |
|---|---|---|---|
| `SYNC_REQ` (0) | Client → server | Client send time `t1` | None |
| `SYNC_REPLY` (1) | Server → client | Server send time `t3` | Server receive time `t2`, unsigned 64-bit microseconds |
| `EXECUTE_AT` (2) | Server → client | Absolute server-clock deadline | None |
| `ACTION_CONFIRM` (3) | Client → server | Actual local execution time | Signed 64-bit `offset_us` estimate |

The v2 confirmation extension keeps the required local execution timestamp intact. The server computes an estimated server-domain execution time as `timestamp + offset_us`. The value is client-reported and unauthenticated; it supports measurement across differing local clock settings but is not independent proof against a faulty or malicious client. Receivers reject unknown versions and types, invalid packet sizes, and type-specific payload lengths. The entire header and payload must be no more than 256 bytes.

Example: an `EXECUTE_AT` with command ID 7, timestamp `T`, and action 1 has header bytes `0x22 00 0007 <T:64-bit> 01`; it carries no payload. The timestamp is an unsigned 64-bit Unix-microsecond value.

## 4. Communication procedures

1. **Registration and sync.** The client sends `SYNC_REQ` with a unique sequence and `t1`. The server records `t2`, sends `SYNC_REPLY` with `t3` and `t2`, and the client records `t4` on receipt. A valid exchange updates the rolling estimator.
2. **Command scheduling.** The server sets `T = server_now_us + lead_ms × 1000`, where `lead_ms` is from 300 through 1000. It sends the same `EXECUTE_AT` datagram to all registered clients three times, 20 ms apart by default.
3. **Deadline execution.** A synchronized client accepts the first copy for a command ID only if `T` is still in the future according to `client_now_us + offset_us`. It buffers the command. At the deadline, it calls the simulation hook once and records actual local execution time.
4. **Confirmation.** The client sends its local execution timestamp and the offset used at execution. It sends three identical confirmations. The server accepts the first confirmation from the registered endpoint and ignores repeated confirmations for that client and command ID.
5. **Late packet.** A packet received after `T` is dropped and logged as `packet_arrived_after_deadline`. No confirmation is sent for a dropped command.

## 5. Reliability and performance

The server's three identical command copies provide deadline-compatible redundancy. Clients key deduplication by command ID, so reordering or copies do not cause repeated execution. A late command is never executed late. The server's confirmation table suppresses duplicate confirmations. Sync exchanges are periodic; there is no unbounded retransmission loop.

This scheme does not provide exactly-once delivery across crashes. If every command copy is lost, that client misses the command. If a client executes the command and all confirmations are lost, the server records a missing confirmation. The current simulation action is a no-op, so those failure cases do not create external side effects.

Asymmetric path delay remains a source of clock-offset error. If the two directions differ by `Δ`, the midpoint estimate can be wrong by roughly `Δ/2`. The implementation uses wall-clock microseconds for absolute wire timestamps; wall-clock adjustments during a run can affect scheduling. The project should evaluate drift and time jumps on independent hosts before making distributed guarantees.

## 6. Experimental evaluation

The current Linux harness uses four clients, 50 commands per run, five seeded repetitions, and packet captures for the first two runs of each profile. The canonical v2 dataset is `results/20261224_175519/`. It was collected over loopback through a seeded Python UDP relay because the sandbox kernel does not provide `sch_netem`. It contains 20 runs and eight v2 packet captures.

| Scenario | Configured profile | Acceptance check |
|---|---|---|
| Baseline | No impairment | Maximum client-to-client divergence ≤5 ms and 200/200 executions |
| Symmetric delay | 50 ms added in each direction | Maximum absolute target error ≤15 ms and 200/200 executions |
| High jitter | 40 ms mean, uniform ±20 ms jitter per direction | Rolling offset and maximum absolute target error ≤25 ms; 200/200 executions |
| Burst loss | Gilbert–Elliott model, stationary bad-state probability ≈5%, mean burst length 10 | No late-dropped command ID is also executed; report completion separately |

| Profile | Maximum divergence (ms) | Maximum target error (ms) | Median RTT variance (ms²) | Executed pairs per run |
|---|---:|---:|---:|---:|
| Baseline | 2.131 | 2.677 | 0.007 | 200/200 |
| 50 ms symmetric delay | 1.150 | 1.171 | 0.018 | 200/200 |
| 40 ±20 ms jitter | 6.756 | 7.601 | 267.875 | 200/200 |
| Burst loss | 2.856 | 3.680 | 0.008 | 184–195/200 |

All 20 runs passed the harness's profile-specific verdict. The maximum client-to-client divergence was 6.756 ms, below the handout's general 15 ms tolerance in this single-host setup. The high-jitter target error stayed below the scenario's 25 ms bound. Burst loss left 5–16 client-command pairs incomplete per run. No packet arrived after its command deadline during those loss runs, so the run set did not itself exercise the actual late-arrival path. The 17-test suite includes a separate current-v2 integration test that establishes synchronization, delays commands beyond the deadline, and verifies they are dropped without execution or confirmation.

The burst model translates the course's `loss 5% burst 10%` wording into a reproducible Gilbert–Elliott configuration. Its `p=0.526316%` transition probability, `r=10%` recovery probability, 100% loss in the bad state, and 0% loss in the good state target a stationary bad-state share near 5% and an expected ten-packet burst [2]. The historical v1 `loss 5% 10%` run set instead used random 5% loss with 10% correlation. Those historical measurements are kept separately in `results/20261219_160031/` and are not evidence for the current burst profile.

Relay delay and jitter are implemented by a Python scheduler and include interpreter and wake-up noise. The results are emulator evidence, not a `tc netem` run. All processes used one host and loopback. The tests do not establish independent-host clock performance, asymmetric-route accuracy, clock drift, or physical actuation latency.

## 7. Example use case

For one command, the client sends `SYNC_REQ(t1)`. The server replies with `SYNC_REPLY(t2,t3)`. The client records `t4` and computes RTT and offset. The server sends `EXECUTE_AT(command_id=7, deadline=T)` three times. The client accepts the first timely copy and ignores the other two. When its adjusted estimate reaches `T`, it performs the simulated action and sends `ACTION_CONFIRM(local_execution_us, offset_us)`. The server adds the supplied offset, records the estimated server-domain time, and ignores duplicate confirmations.

A v2 trace is available at `results/20261224_175519/baseline/run1_seed101/capture.pcap`. It records the current wire format on loopback through the relay.

## 8. Limitations and future work

The implementation has no authentication, authorization token, or replay defense. A peer able to reach the UDP socket can claim a client ID. Client-reported offsets can be inaccurate or deliberately false. The action hook has no side effect, so the experiment does not test physical actuation latency. Clock drift, asymmetric delay, independent-host operation, and real qdisc behavior remain unvalidated. The team should run the v2 suite on a grading Linux host with `sch_netem`, add multi-host and asymmetric-path runs, and attach the resulting packet captures.

The final course package also needs a team-recorded public demo of 10 minutes or less, a verified URL in `README.txt`, student-owned contribution and originality statements, and the LMS upload. The course handout states both a four-page maximum and a five-to-eight-page range for the Mini-RFC; the team should confirm the applicable limit with the instructor.

## 9. References

[1] RFC 5905, *Network Time Protocol Version 4: Protocol and Algorithms Specification*, Sections 8 and 10, 2010. https://www.rfc-editor.org/rfc/rfc5905

[2] Linux `tc-netem(8)` manual, delay, jitter, loss models, and deterministic seeds. https://man7.org/linux/man-pages/man8/tc-netem.8.html

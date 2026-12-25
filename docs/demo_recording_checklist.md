# CDDAP final demo recording checklist

The team must record and publish its own final demonstration. Keep the Phase 3 video at or below ten minutes, set access to “anyone with the link can view,” test the URL in a signed-out browser, then copy the verified link into `README.txt`. Do not upload a video or claim a successful v2 experiment until the team has actually recorded and checked it.

## Suggested 7–9 minute sequence

| Time | Show | Say |
|---|---|---|
| 0:00–0:40 | Project title and four-client/server topology | CDDAP is a UDP prototype for coordinating a simulated action at a server-selected deadline. The action hook is intentionally a no-op. |
| 0:40–1:30 | `protocol.py` header layout and packet-size validation | Explain the 13-byte header fields, big-endian encoding, timestamp units, and the 256-byte datagram limit. Show that v2 confirmations include a signed offset estimate. |
| 1:30–2:30 | Four-timestamp equations and client estimator | Define `t1`–`t4`, `RTT`, and server-minus-client offset. Explain the rolling eight-sample window and average of the four lowest-RTT samples. |
| 2:30–4:00 | Start one server and four clients; show live logs | Show registration, a shared future deadline, duplicate copies being ignored, execution at the deadline, and confirmation records. Use a short live run if time is limited. |
| 4:00–5:00 | Late-packet rejection test and log | Show the `packet_arrived_after_deadline` event. Explain that the client drops the command and sends no confirmation. Label any archived relay run as supplemental and from an older patch. |
| 5:00–6:30 | Current v2 experiment results and plots | Show the exact run directory, seeds, `environment.json`, CSV, and pcap files. State the v2 version and host setup. Discuss the 15 ms general tolerance separately from scenario-specific limits. |
| 6:30–7:30 | One packet trace excerpt | Use a trace captured from the exact v2 run being presented. Point out sync exchange, repeated `EXECUTE_AT` packets, and confirmations. Do not use a historical v1 trace as v2 proof. |
| 7:30–8:30 | Limitations and next steps | Mention loopback versus multi-host evidence, asymmetric delay, unauthenticated client-reported offsets, no-op action hook, and the exact loss model used. |

## Before recording

- Rerun the full impairment suite using the current v2 code on Linux. Save all five runs per scenario and at least two current-version captures per scenario.
- Confirm the environment metadata and packet trace timestamps correspond to the run you show.
- Run `python3 -m unittest discover -v` and save the passing output.
- Test the exact commands on the recording host. Do not show secrets, private student data, or unrelated browser tabs.
- Agree as a team on speaker roles, contribution statements, and the originality statement. Do not invent or attribute work to a person without the team's confirmation.
- Record the presentation slides as 8–10 slides. Confirm the Mini-RFC length with the instructor because the handout gives conflicting limits.
- Upload the video, verify public-link access in a signed-out browser, and replace the README template URL.

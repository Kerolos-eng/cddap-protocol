CDDAP — Coordinated Deadline-Driven Action Protocol
CSE361 Computer Networks — Fall 2026

Repository: https://github.com/Kerolos-eng/cddap-protocol
Project documentation: README.md and docs/
Canonical v2 relay results: results/20261224_175519/

RUN TESTS
  python3 -m unittest discover -v

RUN A LOCAL FOUR-CLIENT SESSION
  Terminal 1: python3 server.py --clients 4 --commands 50
  Terminals 2–5: python3 client.py 1 --host 127.0.0.1 --port 5000 --commands 50
                python3 client.py 2 --host 127.0.0.1 --port 5000 --commands 50
                python3 client.py 3 --host 127.0.0.1 --port 5000 --commands 50
                python3 client.py 4 --host 127.0.0.1 --port 5000 --commands 50

RUN THE LINUX IMPAIRMENT SUITE
  sudo ./run_experiments.sh --emulator netem
  See docs/reproducibility.md for Linux requirements, exact profiles, outputs, and safety behavior.
  This sandbox's canonical v2 run used --emulator relay because sch_netem is unavailable.

PUBLIC FINAL DEMO VIDEO (REQUIRED BEFORE COURSE SUBMISSION)
  URL: ADD THE TEAM'S VERIFIED PUBLIC VIDEO URL HERE
  Access setting: Anyone with the link can view
  Duration: 10 minutes or less for the Phase 3 final demo

Submission status: Replace the URL placeholder only after the team uploads its own video and verifies public access. No public demo URL was supplied. Team members must also provide accurate contribution and originality statements and complete the LMS submission.

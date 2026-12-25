CDDAP — Coordinated Deadline-Driven Action Protocol (CSE361 Project 3)
========================================================================

START HERE: read README.md for full build/run instructions.
This file holds the two submission links (fill in before uploading to LMS):

  Demo video (<= 10 minutes, public link):
    TODO-TEAM: paste verified video URL here before submission

  Data link (all measurement data / pcaps / logs) — Google Drive (public):
    https://drive.google.com/file/d/1O7tTkuqn5FNIQPXwoswSS6wTRZSMu4tS/view?usp=drivesdk
    (CDDAP_v2_all_data_netem_relay.zip — netem + relay + extra trials)
    Relay-only archive: https://drive.google.com/file/d/1TD5FlTv4S-7Cz3ktE9rDu3wUjxxP1X7z/view?usp=drivesdk
    Folder: https://drive.google.com/drive/folders/1sNva3rd6jdGLGuLDNXdeCgectk3b3Lyy
    (If the LMS asks for a OneDrive link specifically, upload the same
    CDDAP_v2_all_data_netem_relay.zip there and replace the URL above.)

Canonical v2 datasets (in this repo):
  results/20261225_070848/     (20 runs, REAL tc netem on WSL2 x86_64,
                                8 pcaps, runs.csv, summary.csv, environment.json)
  results/20261224_175519/     (20 runs, relay emulator, 8 pcaps, plots/)
  results/20261225_relay_v2/   (20 runs, relay emulator, 8 pcaps, plots/)
  results/extra_netem_20261225/ (late-packet + fixed-offset trials)
Historical v1 dataset (kept separate, do not merge):
  results/20261219_160031/

Key documents:
  docs/cddap_mini_rfc.md            Mini-RFC (v2 wire format, sync math)
  docs/cddap_measurement_report.md  Measurement report (results + limits)
  docs/REPRODUCING.md               Exact reproduction commands
  docs/CDDAP_slides.pptx            10-slide presentation deck
  docs/figures/                     Report figures (local copies)

Quick start (Linux):
  sudo ./run_experiments.sh                          # auto: netem if available, else relay
  sudo ./run_experiments.sh --emulator relay         # relay-only evidence run
  python3 -m unittest discover -v                    # 25 tests

NOTE: results/20261225_070848 is a REAL kernel tc-netem run (WSL2 x86_64,
environment.json emulator=netem). The relay datasets were collected with
the seeded Python relay emulator and are labelled "relay" — do not
describe them as kernel tc-netem runs. See docs/REPRODUCING.md.

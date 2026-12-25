CDDAP — Coordinated Deadline-Driven Action Protocol (CSE361 Project 3)
========================================================================

START HERE: read README.md for full build/run instructions.
This file holds the two submission links (fill in before uploading to LMS):

  Demo video (<= 10 minutes, public link):
    TODO-TEAM: paste verified video URL here before submission

  Data link (all measurement data / pcaps / logs) — Google Drive (public):
    https://drive.google.com/file/d/1TD5FlTv4S-7Cz3ktE9rDu3wUjxxP1X7z/view?usp=drivesdk
    Folder: https://drive.google.com/drive/folders/1sNva3rd6jdGLGuLDNXdeCgectk3b3Lyy
    (If the LMS asks for a OneDrive link specifically, upload the same
    CDDAP_v2_data_20261225_relay_v2.zip there and replace the URL above.)

Canonical v2 relay dataset (in this repo):
  results/20261225_relay_v2/   (20 runs, 8 pcaps, runs.csv, summary.csv,
                                environment.json, plots/)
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
  python3 -m unittest discover -v                    # 19 tests

NOTE: the 20261225_relay_v2 dataset was collected with the seeded Python
relay emulator because the build host kernel lacks sch_netem. It is
labelled "relay" in runs.csv/environment.json and must not be described
as a kernel tc-netem run. See docs/REPRODUCING.md.

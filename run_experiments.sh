#!/usr/bin/env bash
# CDDAP v2 experiment entry point.
#   sudo ./run_experiments.sh [--scenario NAME] [--runs N] [--commands N]
#                             [--emulator auto|netem|relay]
# Defaults: all 4 scenarios, 5 runs/profile, 50 commands/run, emulator=auto.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 run_experiments.py "$@"

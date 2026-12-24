#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(uname -s)" == "Linux" && "${EUID}" -ne 0 ]]; then
  if ! command -v sudo >/dev/null 2>&1; then
    echo "Linux netem experiments require root; install sudo or run as root." >&2
    exit 2
  fi
  exec sudo python3 "${SCRIPT_DIR}/run_experiments.py" "$@"
fi

exec python3 "${SCRIPT_DIR}/run_experiments.py" "$@"

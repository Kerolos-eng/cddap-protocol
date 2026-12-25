"""CDDAP v2 experiment harness: 4 clients x 50 commands x 5 seeded runs/profile.

Backends:
  --emulator netem : kernel `tc netem` on loopback (needs root + sch_netem).
  --emulator relay : seeded Python UDP relay (netem_relay.py); used when the
                     kernel has no sch_netem. Relay numbers include scheduler
                     noise and must be reported as relay evidence.
  --emulator auto  : probe sch_netem, prefer netem, fall back to relay.

Safety: the harness refuses to replace a qdisc it did not install, and only
removes a qdisc it installed itself. See probe_netem() / remove_netem().

Outputs land in results/<timestamp>/ with runs.csv, summary.csv,
environment.json, per-run logs/CSVs, capture.pcap (first two runs/profile,
Linux) and plots/ (when Matplotlib is available).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LINUX = platform.system() == "Linux"
MEMORY_DIR = "/dev/shm" if LINUX else None
CLIENTS = [1, 2, 3, 4]
SERVER_PORT = 5001
RELAY_PORT = 5002
DIRECT_PORT = 5000
SEEDS = [101, 102, 103, 104, 105]
PCAP_RUNS = 2
SYNC_INTERVAL_MS = 200
COMMANDS_DEFAULT = 50

# netem token lists per scenario. Bursty loss uses the Gilbert-Elliott model
# (`loss gemodel p r loss_good loss_bad`): stationary bad share ~=5%,
# mean bad run = 1/r = 10 packets. The handout phrase `loss 5% burst 10%`
# is not literal tc syntax.
SCENARIOS = {
    "baseline": {"netem": [], "check": "execution_divergence_ms", "limit": 5,
                 "relay_desc": "relay baseline delay=0ms"},
    "symmetric_delay": {"netem": ["delay", "50ms"], "check": "target_error_ms", "limit": 15,
                        "relay_desc": "relay symmetric_delay delay=50ms"},
    "high_jitter": {"netem": ["delay", "40ms", "20ms"], "check": "target_error_ms", "limit": 25,
                    "relay_desc": "relay high_jitter delay=40ms jitter=20ms"},
    "bursty_loss": {"netem": ["loss", "gemodel", "0.526316%", "10%", "0%", "100%"],
                    "check": "late_executed_count", "limit": 0,
                    "relay_desc": "relay bursty_loss loss=gemodel p=0.526316% r=10%"},
}

METRICS = ["execution_divergence_ms", "target_error_ms", "calculated_clock_offset_ms",
           "rtt_variance_ms2", "deadline_miss_count", "late_executed_count", "executed_count"]

_INSTALLED_QDISC = False


# ---------------------------------------------------------------- netem probe
def current_qdisc() -> str:
    try:
        out = subprocess.run(["tc", "qdisc", "show", "dev", "lo"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def probe_netem() -> bool:
    """True if this kernel supports sch_netem. Never disturbs a foreign qdisc.

    Probes by inspecting the current qdisc: if `lo` already carries a custom
    (non-noqueue, non-mq) root qdisc we did not install, we refuse to touch
    it and report netem as unavailable for this harness. Otherwise we try a
    temporary install and immediately remove it.
    """
    global _INSTALLED_QDISC
    if not LINUX:
        return False
    cur = current_qdisc()
    if cur and "noqueue" not in cur and "mq " not in cur:
        # A qdisc we did not install is present: do not replace it.
        return False
    try:
        r = subprocess.run(["tc", "qdisc", "add", "dev", "lo", "root", "netem",
                            "delay", "1ms"], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0:
        return False
    _INSTALLED_QDISC = True
    remove_netem()
    return True


def apply_netem(netem: list[str], seed: int) -> str:
    """Install the scenario qdisc; prefer the seeded form when tc supports it."""
    global _INSTALLED_QDISC
    if not netem:
        return "none"
    base = ["tc", "qdisc", "replace", "dev", "lo", "root", "netem"] + netem
    seeded = base + ["seed", str(seed)]
    if subprocess.run(seeded, capture_output=True).returncode == 0:
        _INSTALLED_QDISC = True
        return " ".join(seeded)
    subprocess.run(base, check=True, capture_output=True)
    _INSTALLED_QDISC = True
    return " ".join(base)


def remove_netem() -> None:
    """Remove the qdisc only if this harness installed it."""
    global _INSTALLED_QDISC
    if LINUX and _INSTALLED_QDISC:
        subprocess.run(["tc", "qdisc", "del", "dev", "lo", "root"], capture_output=True)
        _INSTALLED_QDISC = False


def netem_available() -> bool:
    """True if this kernel supports sch_netem (phase3 probe strategy).

    Merged from phase3-netem (test_run_experiments_safety.py): refuse to
    touch a foreign qdisc; probe with `qdisc replace`; on failure do NOT
    delete root (nothing was installed); on success delete only the
    temporary qdisc we installed and verify loopback is clean. This keeps
    the same safety guarantees as probe_netem() with the call sequence
    the phase3 tests assert.
    """
    global _INSTALLED_QDISC
    if not LINUX:
        return False
    if shutil.which("tc") is None:
        return False
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        return False
    cur = current_qdisc()
    if cur and "noqueue" not in cur and "mq " not in cur:
        return False
    try:
        r = subprocess.run(["tc", "qdisc", "replace", "dev", "lo", "root",
                            "netem", "delay", "1ms"], capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0:
        return False
    _INSTALLED_QDISC = True
    try:
        d = subprocess.run(["tc", "qdisc", "del", "dev", "lo", "root"],
                           capture_output=True, text=True)
    finally:
        _INSTALLED_QDISC = False
    if d.returncode != 0:
        raise RuntimeError(
            "netem capability probe succeeded but its temporary qdisc "
            f"could not be removed: {d.stderr.strip()}")
    # Final cleanliness check mirrors phase3 ensure_clean_loopback_qdisc().
    cur2 = current_qdisc()
    if cur2 and "noqueue" not in cur2 and "mq " not in cur2:
        raise RuntimeError("loopback qdisc not clean after netem probe")
    return True


# ------------------------------------------------------------------ processes
def start_capture(run_dir: Path, port: int):
    cmd = ["tcpdump", "-i", "lo", "-U",
           "-w", str(run_dir / "capture.pcap"), "udp", "port", str(port)]
    if hasattr(os, "geteuid") and os.geteuid() != 0 and shutil.which("sudo"):
        cmd = ["sudo", "-n"] + cmd
    command = cmd
    capture = subprocess.Popen(command, stderr=subprocess.DEVNULL)
    time.sleep(1)
    if capture.poll() is not None:
        raise RuntimeError("tcpdump did not start")
    return capture


def start_python(module: str, args: list[str], run_dir: Path, quiet: bool = True):
    code = (f"import logging, {module}; "
            + ("logging.disable(logging.INFO); " if quiet else "")
            + f"{module}.main()")
    with open(run_dir / "errors.txt", "a") as errors:
        return subprocess.Popen([sys.executable, "-c", code] + args,
                                cwd=HERE, stdout=errors, stderr=errors)


def wait_for(predicate, timeout: float, process=None, what: str = "ready"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"process died while waiting for {what}")
        time.sleep(0.05)
    raise TimeoutError(f"timed out waiting for {what}")


def start_server(run_dir: Path, commands: int, port: int):
    log = run_dir / "server_events.jsonl"
    server = start_python("server", [
        "--port", str(port), "--clients", str(len(CLIENTS)), "--commands", str(commands),
        "--log", str(log), "--summary", str(run_dir / "server_summary.csv")], run_dir)
    def ready():
        return log.exists() and "server_started" in log.read_text(errors="ignore")
    wait_for(ready, timeout=10, process=server, what="server start")
    return server


def start_client(client_id: int, run_dir: Path, commands: int, port: int):
    return start_python("client", [
        str(client_id), "--port", str(port), "--commands", str(commands),
        "--sync-interval-ms", str(SYNC_INTERVAL_MS),
        "--log", str(run_dir / f"client_{client_id}_events.jsonl"),
        "--metrics", str(run_dir / f"client_{client_id}_metrics.csv")], run_dir)


def start_relay(run_dir: Path, scenario: str, seed: int):
    ready = run_dir / "relay_ready.json"
    relay = start_python("netem_relay", [
        "--scenario", scenario, "--seed", str(seed),
        "--server-port", str(SERVER_PORT), "--relay-port", str(RELAY_PORT),
        "--ready-file", str(ready),
        "--counts-file", str(run_dir / "relay_counts.json")], run_dir, quiet=False)
    def is_ready():
        return ready.exists() and '"ready": true' in ready.read_text(errors="ignore")
    wait_for(is_ready, timeout=10, process=relay, what="relay start")
    return relay


def stop(process) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def run_once(run_dir: Path, scenario: str, seed: int, commands: int,
             capture_packets: bool, backend: str) -> str:
    """Run one server+4-clients session. Returns the impairment description."""
    processes = []
    try:
        if backend == "netem":
            profile_desc = apply_netem(SCENARIOS[scenario]["netem"], seed)
            client_port = DIRECT_PORT
            capture_port = DIRECT_PORT
            server = start_server(run_dir, commands, DIRECT_PORT)
            processes.append(server)
        else:  # relay
            profile_desc = f"{SCENARIOS[scenario]['relay_desc']} seed={seed}"
            server = start_server(run_dir, commands, SERVER_PORT)
            processes.append(server)
            processes.append(start_relay(run_dir, scenario, seed))
            client_port = RELAY_PORT
            capture_port = RELAY_PORT
        if capture_packets and shutil.which("tcpdump"):
            processes.append(start_capture(run_dir, capture_port))
        for client_id in CLIENTS:
            processes.append(start_client(client_id, run_dir, commands, client_port))
        server.wait(timeout=60 + commands * 2)
        time.sleep(1)
    finally:
        for process in reversed(processes):
            stop(process)
        remove_netem()
    return profile_desc


def run_in_memory(run_dir: Path, scenario: str, seed: int, commands: int,
                  capture_packets: bool, backend: str) -> str:
    with tempfile.TemporaryDirectory(dir=MEMORY_DIR) as temp:
        try:
            return run_once(Path(temp), scenario, seed, commands, capture_packets, backend)
        finally:
            for file in Path(temp).iterdir():
                shutil.copyfile(file, run_dir / file.name)


# --------------------------------------------------------------------- metrics
def read_events(run_dir: Path, client_id: int):
    path = run_dir / f"client_{client_id}_events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def select(events, name):
    return [event for event in events if event.get("event") == name]


def command_rows(logs, commands):
    """Per-command rows using calibrated server-domain execution estimates."""
    rows = []
    for command_id in range(1, commands + 1):
        row = {"command_id": command_id}
        times, errors = [], []
        for client_id, events in logs.items():
            for event in select(events, "action_executed"):
                if event["command_id"] == command_id:
                    # estimated_server_execution_us = local + offset (v2).
                    est = event.get("estimated_server_execution_us", event["execution_local_us"])
                    row[f"client_{client_id}_us"] = est
                    times.append(est)
                    errors.append(abs(est - event["deadline_server_us"]) / 1000)
        if len(times) >= 2:
            row["execution_divergence_ms"] = (max(times) - min(times)) / 1000
        if errors:
            row["target_error_ms"] = max(errors)
        rows.append(row)
    return rows


def sync_rows(logs):
    return [{"client_id": client_id, "time_us": event["local_time_us"],
             "rtt_ms": event["rtt_us"] / 1000,
             "calculated_clock_offset_ms": event["rolling_offset_us"] / 1000}
            for client_id, events in logs.items()
            for event in select(events, "sync_sample")]


def count_late_drops(events):
    return sum(event.get("reason") == "packet_arrived_after_deadline"
               for event in select(events, "deadline_miss"))


def count_late_executed(events):
    executed = {event["command_id"] for event in select(events, "action_executed")}
    late = {event["command_id"] for event in select(events, "deadline_miss")
            if event.get("reason") == "packet_arrived_after_deadline"}
    return len(executed & late)


def worst(rows, field):
    values = [row[field] for row in rows if field in row]
    return max(values) if values else ""


def run_metrics(logs, commands, syncs):
    offsets, variances = [], []
    for client_id in logs:
        mine = [row for row in syncs if row["client_id"] == client_id]
        if mine:
            offsets.append(statistics.mean(row["calculated_clock_offset_ms"] for row in mine))
            variances.append(statistics.pvariance([row["rtt_ms"] for row in mine]))
    return {
        "execution_divergence_ms": worst(commands, "execution_divergence_ms"),
        "target_error_ms": worst(commands, "target_error_ms"),
        "calculated_clock_offset_ms": round(max(offsets, key=abs), 3) if offsets else "",
        "rtt_variance_ms2": round(statistics.mean(variances), 3) if variances else "",
        "deadline_miss_count": sum(count_late_drops(events) for events in logs.values()),
        "late_executed_count": sum(count_late_executed(events) for events in logs.values()),
        "executed_count": sum(len(select(events, "action_executed")) for events in logs.values()),
    }


def verdict(scenario_name: str, metrics, commands) -> str:
    """Profile-specific verdict (see Reproducing guide).

    baseline        : max divergence <=5 ms AND all pairs executed
    symmetric_delay : max target error <=15 ms AND all pairs executed
    high_jitter     : max target error <=25 ms AND all pairs executed
    bursty_loss     : no late-dropped command was executed (completion
                      reported separately; does not change the verdict)
    """
    scenario = SCENARIOS[scenario_name]
    expected = commands * len(CLIENTS)
    if scenario_name == "bursty_loss":
        passed = metrics["late_executed_count"] <= scenario["limit"]
    else:
        value = metrics[scenario["check"]]
        passed = (value != "" and value <= scenario["limit"]
                  and metrics["executed_count"] >= expected)
    return "PASS" if passed else "FAIL"


def summary_rows(run_rows):
    rows = []
    for name in dict.fromkeys(row["scenario"] for row in run_rows):
        for metric in METRICS:
            values = [row[metric] for row in run_rows
                      if row["scenario"] == name and row[metric] != ""]
            if values:
                rows.append({"scenario": name, "metric": metric, "min": min(values),
                             "median": statistics.median(values), "max": max(values)})
    return rows


def write_csv(path: Path, rows) -> None:
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with open(path, "w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def environment_record(backend: str, scenarios: list[str], runs: int, commands: int) -> dict:
    def version_of(cmd: list[str]) -> str:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""
    return {
        "python": platform.python_version(),
        "os": platform.system(),
        "os_release": platform.release(),
        "machine": platform.machine(),
        "backend": backend,
        "tc_version": version_of(["tc", "-V"]) if LINUX else "",
        "tcpdump_version": version_of(["tcpdump", "--version"]) if shutil.which("tcpdump") else "",
        "scenarios": scenarios,
        "runs_per_scenario": runs,
        "commands_per_run": commands,
        "clients": CLIENTS,
        "seeds": SEEDS[:runs],
        "created_unix_s": int(time.time()),
    }


def run_scenario(name: str, out_dir: Path, runs: int, commands: int, backend: str):
    rows = []
    for run in range(1, runs + 1):
        seed = SEEDS[run - 1]
        run_dir = out_dir / name / f"run{run}_seed{seed}"
        run_dir.mkdir(parents=True)
        profile_desc = run_in_memory(run_dir, name, seed, commands,
                                     LINUX and run <= PCAP_RUNS, backend)
        logs = {client_id: read_events(run_dir, client_id) for client_id in CLIENTS}
        per_command, syncs = command_rows(logs, commands), sync_rows(logs)
        write_csv(run_dir / "commands.csv", per_command)
        write_csv(run_dir / "sync.csv", syncs)
        metrics = run_metrics(logs, per_command, syncs)
        rows.append({"scenario": name, "run": run, "seed": seed, "netem": profile_desc,
                     "backend": backend, **metrics, "completed": metrics["executed_count"],
                     "expected": commands * len(CLIENTS),
                     "result": verdict(name, metrics, commands)})
        print(f"{name} run {run}: {SCENARIOS[name]['check']}={metrics[SCENARIOS[name]['check']]} "
              f"executed={metrics['executed_count']}/{commands * len(CLIENTS)} "
              f"late_dropped={metrics['deadline_miss_count']} {rows[-1]['result']}", flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="CDDAP v2 experiment harness")
    parser.add_argument("--scenario", choices=list(SCENARIOS))
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--commands", type=int, default=COMMANDS_DEFAULT)
    parser.add_argument("--emulator", choices=["auto", "netem", "relay"], default="auto",
                        help="impairment backend (default: auto-probe sch_netem)")
    parser.add_argument("--out-dir", help="results root (default: results/<timestamp>)")
    args = parser.parse_args()

    if args.emulator == "auto":
        backend = "netem" if probe_netem() else "relay"
    else:
        backend = args.emulator
    if backend == "netem":
        if not LINUX:
            sys.exit("netem backend needs Linux; use --emulator relay")
        if os.geteuid() != 0:
            sys.exit("run with sudo: tc and tcpdump need root")
        if not probe_netem():
            sys.exit("kernel lacks sch_netem (probe failed); use --emulator relay")

    names = [args.scenario] if args.scenario else list(SCENARIOS)
    out_dir = Path(args.out_dir) if args.out_dir else HERE / "results" / time.strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "environment.json").write_text(json.dumps(
        environment_record(backend, names, args.runs, args.commands), indent=2))

    run_rows = []
    for name in names:
        run_rows += run_scenario(name, out_dir, args.runs, args.commands, backend)
        write_csv(out_dir / "runs.csv", run_rows)
        write_csv(out_dir / "summary.csv", summary_rows(run_rows))

    # Plots when Matplotlib is available (failure here never fails the runs).
    try:
        plots_dir = out_dir / "plots"
        plots_dir.mkdir(exist_ok=True)
        sys.path.insert(0, str(HERE))
        import plot_results
        plot_results.make_plots(out_dir / "runs.csv", plots_dir)
        print(f"Plots: {plots_dir}")
    except Exception as exc:  # noqa: BLE001 - plotting is best-effort
        print(f"Skipping plots ({exc}); install requirements-report.txt and run plot_results.py")

    print(f"\nBackend: {backend}")
    print(f"Results: {out_dir}")
    sys.exit(0 if all(row["result"] == "PASS" for row in run_rows) else 1)


if __name__ == "__main__":
    main()

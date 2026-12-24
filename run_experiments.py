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

from netem_relay import PROFILES as RELAY_PROFILES

HERE = Path(__file__).resolve().parent
LINUX = platform.system() == "Linux"
MEMORY_DIR = "/dev/shm" if LINUX else None
CLIENTS = [1, 2, 3, 4]
PORT = 5000
RELAY_BASE = 6000
SEEDS = [101, 102, 103, 104, 105]
PCAP_RUNS = 2
SYNC_INTERVAL_MS = 200

SCENARIOS = {
    "baseline": {"netem": [], "check": "execution_divergence_ms", "limit": 5,
                 "require_complete": True},
    "symmetric_delay": {"netem": ["delay", "50ms"], "check": "target_error_ms", "limit": 15,
                        "require_complete": True},
    "high_jitter": {"netem": ["delay", "40ms", "20ms"], "check": "target_error_ms", "limit": 25,
                    "require_complete": True},
    # Gemodel parameters: p=.526316%, r=10%, loss in bad state=100%,
    # loss in good state=0%; stationary loss is ~5% with ~10 packets/burst.
    "bursty_loss": {"netem": ["loss", "gemodel", "0.526316%", "10%", "100%", "0%"],
                    "check": "late_executed_count", "limit": 0, "require_complete": False},
}

METRICS = ["execution_divergence_ms", "target_error_ms", "calculated_clock_offset_ms",
           "rtt_variance_ms2", "deadline_miss_count", "late_executed_count",
           "executed_count", "completed"]


def apply_netem(netem, seed):
    if not netem:
        return "none"
    command = ["tc", "qdisc", "replace", "dev", "lo", "root", "netem"] + netem
    seeded = command + ["seed", str(seed)]
    if subprocess.run(seeded, capture_output=True).returncode == 0:
        return " ".join(seeded)
    randomized = "loss" in netem or ("delay" in netem and len(netem) > 2)
    if randomized:
        raise RuntimeError("installed tc/netem does not support deterministic seeds; refusing an unseeded run")
    subprocess.run(command, check=True)
    return " ".join(command)


def remove_netem():
    if LINUX:
        subprocess.run(["tc", "qdisc", "del", "dev", "lo", "root"], capture_output=True)


def ensure_clean_loopback_qdisc():
    """Refuse to overwrite a loopback qdisc that did not come from this script."""
    if not LINUX:
        return
    result = subprocess.run(["tc", "qdisc", "show", "dev", "lo"],
                            capture_output=True, text=True, check=True)
    roots = [line.strip() for line in result.stdout.splitlines() if " root" in line]
    if len(roots) != 1 or not roots[0].startswith("qdisc noqueue "):
        raise RuntimeError(
            "refusing to replace loopback qdisc; restore the default noqueue qdisc first. "
            f"Current root qdiscs: {roots or result.stdout.strip()}"
        )


def start_capture(run_dir, emulator):
    if emulator == "netem":
        ports = ["udp", "port", str(PORT)]
    else:
        ports = ["udp", "portrange", f"{PORT}-{RELAY_BASE + max(CLIENTS)}"]
    command = ["tcpdump", "-i", "lo", "-U", "-Z", "root",
               "-w", str(run_dir / "capture.pcap")] + ports
    capture = subprocess.Popen(command, stderr=subprocess.DEVNULL)
    time.sleep(1)
    if capture.poll() is not None:
        raise RuntimeError("tcpdump did not start")
    return capture


def start_python(module, args, run_dir):
    code = f"import logging, {module}; logging.disable(logging.INFO); {module}.main()"
    with open(run_dir / "errors.txt", "a") as errors:
        return subprocess.Popen([sys.executable, "-c", code] + args,
                                cwd=HERE, stdout=errors, stderr=errors)


def start_server(run_dir, commands):
    log = run_dir / "server_events.jsonl"
    server = start_python("server", [
        "--port", str(PORT), "--clients", str(len(CLIENTS)), "--commands", str(commands),
        "--log", str(log), "--summary", str(run_dir / "server_summary.csv")], run_dir)
    while not (log.exists() and "server_started" in log.read_text()):
        if server.poll() is not None:
            raise RuntimeError("server did not start, see errors.txt in the results folder")
        time.sleep(0.1)
    return server


def start_client(client_id, run_dir, commands, port):
    return start_python("client", [
        str(client_id), "--port", str(port), "--commands", str(commands),
        "--sync-interval-ms", str(SYNC_INTERVAL_MS),
        "--log", str(run_dir / f"client_{client_id}_events.jsonl"),
        "--metrics", str(run_dir / f"client_{client_id}_metrics.csv")], run_dir)


def start_relay(run_dir, scenario, seed):
    ready = run_dir / "relay_ready.txt"
    relay = start_python("netem_relay", [
        "--profile", scenario, "--clients", str(len(CLIENTS)),
        "--server-port", str(PORT), "--base-port", str(RELAY_BASE),
        "--seed", str(seed), "--ready-file", str(ready)], run_dir)
    deadline = time.monotonic() + 10
    while not ready.exists():
        if relay.poll() is not None:
            raise RuntimeError("relay did not start, see errors.txt in the results folder")
        if time.monotonic() > deadline:
            raise RuntimeError("relay did not become ready")
        time.sleep(0.1)
    return relay


def relay_description(scenario, seed):
    settings = RELAY_PROFILES[scenario]
    text = f"relay {scenario} delay={settings['delay_ms']:g}ms"
    if settings["jitter_ms"]:
        text += f" jitter={settings['jitter_ms']:g}ms"
    if settings["loss"]:
        text += " loss=gemodel p=0.526316% r=10%"
    return f"{text} seed={seed}"


def stop(process):
    if process.poll() is None:
        process.terminate()
    process.wait()


def run_once(run_dir, scenario, seed, commands, capture_packets, emulator):
    processes = []
    try:
        if emulator == "netem":
            impairment = apply_netem(SCENARIOS[scenario]["netem"], seed)
        else:
            processes.append(start_relay(run_dir, scenario, seed))
            impairment = relay_description(scenario, seed)
        if capture_packets:
            processes.append(start_capture(run_dir, emulator))
        server = start_server(run_dir, commands)
        processes.append(server)
        for client_id in CLIENTS:
            port = PORT if emulator == "netem" else RELAY_BASE + client_id
            processes.append(start_client(client_id, run_dir, commands, port))
        server.wait(timeout=60 + commands)
        time.sleep(1)
    finally:
        for process in reversed(processes):
            stop(process)
        if emulator == "netem":
            remove_netem()
    return impairment


def run_in_memory(run_dir, scenario, seed, commands, capture_packets, emulator):
    with tempfile.TemporaryDirectory(dir=MEMORY_DIR) as temp:
        try:
            return run_once(Path(temp), scenario, seed, commands, capture_packets, emulator)
        finally:
            for file in Path(temp).iterdir():
                shutil.copyfile(file, run_dir / file.name)


def read_events(run_dir, client_id):
    lines = (run_dir / f"client_{client_id}_events.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def select(events, name):
    return [event for event in events if event["event"] == name]


def command_rows(logs, commands):
    rows = []
    for command_id in range(1, commands + 1):
        row = {"command_id": command_id}
        times, errors = [], []
        for client_id, events in logs.items():
            for event in select(events, "action_executed"):
                if event["command_id"] == command_id:
                    executed = event["estimated_server_execution_us"]
                    row[f"client_{client_id}_us"] = executed
                    times.append(executed)
                    errors.append(abs(executed - event["deadline_server_us"]) / 1000)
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
    return sum(event["reason"] == "packet_arrived_after_deadline"
               for event in select(events, "deadline_miss"))


def count_late_executed(events):
    late_drops = {
        event["command_id"] for event in select(events, "deadline_miss")
        if event.get("reason") == "packet_arrived_after_deadline"
    }
    executed = {event["command_id"] for event in select(events, "action_executed")}
    return len(late_drops & executed)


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


def verdict(scenario, metrics, commands):
    value = metrics[scenario["check"]]
    needed = commands * len(CLIENTS)
    complete = metrics["executed_count"] >= needed
    passed = value != "" and value <= scenario["limit"]
    if scenario.get("require_complete", True):
        passed = passed and complete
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


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with open(path, "w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def command_version(command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        text = (result.stdout or result.stderr).strip().splitlines()
        return text[0] if text else f"exit_code={result.returncode}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {exc}"


def write_environment(path, scenarios, runs, commands, emulator):
    info = {
        "python_version": sys.version,
        "platform": platform.platform(),
        "system": platform.system(),
        "machine": platform.machine(),
        "interface": "lo" if LINUX else None,
        "emulator": emulator,
        "tc_version": command_version(["tc", "-V"]) if LINUX else "not used",
        "tcpdump_version": command_version(["tcpdump", "--version"]) if LINUX else "not used",
        "scenarios": scenarios,
        "runs_per_scenario": runs,
        "commands_per_run": commands,
        "clients": CLIENTS,
        "seeds": SEEDS[:runs],
    }
    path.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")


def generate_plots_if_available(out_dir):
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        print("matplotlib is not installed; install requirements-report.txt to create plots")
        return
    subprocess.run([
        sys.executable, str(HERE / "plot_results.py"),
        "--input", str(out_dir / "runs.csv"),
        "--out-dir", str(out_dir / "plots"),
    ], check=True)


def run_scenario(name, out_dir, runs, commands, emulator):
    scenario = SCENARIOS[name]
    rows = []
    for run in range(1, runs + 1):
        seed = SEEDS[run - 1]
        run_dir = out_dir / name / f"run{run}_seed{seed}"
        run_dir.mkdir(parents=True)
        impairment = run_in_memory(run_dir, name, seed, commands,
                                   LINUX and run <= PCAP_RUNS, emulator)
        logs = {client_id: read_events(run_dir, client_id) for client_id in CLIENTS}
        per_command, syncs = command_rows(logs, commands), sync_rows(logs)
        write_csv(run_dir / "commands.csv", per_command)
        write_csv(run_dir / "sync.csv", syncs)
        metrics = run_metrics(logs, per_command, syncs)
        needed = commands * len(CLIENTS)
        rows.append({"scenario": name, "run": run, "seed": seed, "netem": impairment,
                     **metrics, "completed": metrics["executed_count"],
                     "expected": needed,
                     "result": verdict(scenario, metrics, commands)})
        print(f"{name} run {run}: {scenario['check']}={metrics[scenario['check']]} "
              f"executed={metrics['executed_count']}/{needed} "
              f"missing={needed - metrics['executed_count']} "
              f"late_dropped={metrics['deadline_miss_count']} {rows[-1]['result']}", flush=True)
    return rows


def netem_available():
    """Safely check for netem, preserving any non-default loopback qdisc."""
    if not (LINUX and shutil.which("tc") and os.geteuid() == 0):
        return False
    try:
        ensure_clean_loopback_qdisc()
    except (OSError, RuntimeError, subprocess.CalledProcessError):
        return False

    result = subprocess.run(["tc", "qdisc", "replace", "dev", "lo", "root",
                             "netem", "delay", "1ms"], capture_output=True)
    if result.returncode != 0:
        # A failed capability probe did not install anything: do not delete root.
        return False

    cleanup = subprocess.run(["tc", "qdisc", "del", "dev", "lo", "root"],
                             capture_output=True, text=True)
    if cleanup.returncode != 0:
        raise RuntimeError(
            "netem capability probe succeeded but its temporary qdisc could not be removed: "
            f"{cleanup.stderr.strip()}"
        )
    ensure_clean_loopback_qdisc()
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--commands", type=int, default=50)
    parser.add_argument("--emulator", choices=["auto", "netem", "relay"], default="auto",
                        help="netem uses the Linux qdisc; relay uses the user-space emulator")
    args = parser.parse_args()

    names = [args.scenario] if args.scenario else list(SCENARIOS)
    if args.commands < 1:
        sys.exit("--commands must be positive")

    if args.emulator == "netem":
        if not netem_available():
            sys.exit("this host cannot apply a netem qdisc; use --emulator relay")
        emulator = "netem"
    elif args.emulator == "relay":
        emulator = "relay"
    elif netem_available():
        emulator = "netem"
    else:
        emulator = "relay"
        print("netem is unavailable here; using the user-space relay emulator")

    if emulator == "netem":
        if not shutil.which("tcpdump"):
            sys.exit("tcpdump was not found; install tcpdump to create the required pcaps")
        ensure_clean_loopback_qdisc()
    if LINUX and not shutil.which("tcpdump"):
        sys.exit("tcpdump was not found; install tcpdump to create the required pcaps")
    print(f"emulator: {emulator}")

    out_dir = HERE / "results" / time.strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=False)
    write_environment(out_dir / "environment.json", names, args.runs, args.commands, emulator)
    run_rows = []
    for name in names:
        run_rows += run_scenario(name, out_dir, args.runs, args.commands, emulator)
        write_csv(out_dir / "runs.csv", run_rows)
        write_csv(out_dir / "summary.csv", summary_rows(run_rows))

    generate_plots_if_available(out_dir)

    print(f"\nResults: {out_dir}")
    sys.exit(0 if all(row["result"] == "PASS" for row in run_rows) else 1)


if __name__ == "__main__":
    main()

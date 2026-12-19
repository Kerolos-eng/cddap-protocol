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
PORT = 5000
SEEDS = [101, 102, 103, 104, 105]
PCAP_RUNS = 2
SYNC_INTERVAL_MS = 200

SCENARIOS = {
    "baseline": {"netem": [], "check": "execution_divergence_ms", "limit": 5},
    "symmetric_delay": {"netem": ["delay", "50ms"], "check": "target_error_ms", "limit": 15},
    "high_jitter": {"netem": ["delay", "40ms", "20ms"], "check": "target_error_ms", "limit": 25},
    "bursty_loss": {"netem": ["loss", "5%", "10%"], "check": "late_executed_count", "limit": 0},
}

METRICS = ["execution_divergence_ms", "target_error_ms", "calculated_clock_offset_ms",
           "rtt_variance_ms2", "deadline_miss_count", "late_executed_count", "executed_count"]


def apply_netem(netem, seed):
    if not netem:
        return "none"
    command = ["tc", "qdisc", "replace", "dev", "lo", "root", "netem"] + netem
    seeded = command + ["seed", str(seed)]
    if subprocess.run(seeded, capture_output=True).returncode == 0:
        return " ".join(seeded)
    subprocess.run(command, check=True)
    return " ".join(command)


def remove_netem():
    if LINUX:
        subprocess.run(["tc", "qdisc", "del", "dev", "lo", "root"], capture_output=True)


def start_capture(run_dir):
    command = ["tcpdump", "-i", "lo", "-U", "-Z", "root",
               "-w", str(run_dir / "capture.pcap"), "udp", "port", str(PORT)]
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


def start_client(client_id, run_dir, commands):
    return start_python("client", [
        str(client_id), "--port", str(PORT), "--commands", str(commands),
        "--sync-interval-ms", str(SYNC_INTERVAL_MS),
        "--log", str(run_dir / f"client_{client_id}_events.jsonl"),
        "--metrics", str(run_dir / f"client_{client_id}_metrics.csv")], run_dir)


def stop(process):
    if process.poll() is None:
        process.terminate()
    process.wait()


def run_once(run_dir, netem, seed, commands, capture_packets):
    processes = []
    try:
        netem_command = apply_netem(netem, seed)
        if capture_packets:
            processes.append(start_capture(run_dir))
        server = start_server(run_dir, commands)
        processes.append(server)
        for client_id in CLIENTS:
            processes.append(start_client(client_id, run_dir, commands))
        server.wait(timeout=60 + commands)
        time.sleep(1)
    finally:
        for process in reversed(processes):
            stop(process)
        remove_netem()
    return netem_command


def run_in_memory(run_dir, netem, seed, commands, capture_packets):
    with tempfile.TemporaryDirectory(dir=MEMORY_DIR) as temp:
        try:
            return run_once(Path(temp), netem, seed, commands, capture_packets)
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
                    executed = event["execution_local_us"]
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
    executed = {event["command_id"] for event in select(events, "action_executed")}
    return sum(event["local_time_us"] > event["deadline_server_us"]
               and event["command_id"] in executed
               for event in select(events, "command_buffered"))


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
    needed = 1 if "loss" in scenario["netem"] else commands * len(CLIENTS)
    passed = value != "" and value <= scenario["limit"] and metrics["executed_count"] >= needed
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


def run_scenario(name, out_dir, runs, commands):
    scenario = SCENARIOS[name]
    rows = []
    for run in range(1, runs + 1):
        seed = SEEDS[run - 1]
        run_dir = out_dir / name / f"run{run}_seed{seed}"
        run_dir.mkdir(parents=True)
        netem_command = run_in_memory(run_dir, scenario["netem"], seed, commands,
                                      LINUX and run <= PCAP_RUNS)
        logs = {client_id: read_events(run_dir, client_id) for client_id in CLIENTS}
        per_command, syncs = command_rows(logs, commands), sync_rows(logs)
        write_csv(run_dir / "commands.csv", per_command)
        write_csv(run_dir / "sync.csv", syncs)
        metrics = run_metrics(logs, per_command, syncs)
        rows.append({"scenario": name, "run": run, "seed": seed, "netem": netem_command,
                     **metrics, "result": verdict(scenario, metrics, commands)})
        print(f"{name} run {run}: {scenario['check']}={metrics[scenario['check']]} "
              f"executed={metrics['executed_count']}/{commands * len(CLIENTS)} "
              f"late_dropped={metrics['deadline_miss_count']} {rows[-1]['result']}", flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=5)
    parser.add_argument("--commands", type=int, default=50)
    args = parser.parse_args()

    names = [args.scenario] if args.scenario else list(SCENARIOS)
    if not LINUX and names != ["baseline"]:
        print("netem needs Linux, so only the baseline can run here")
        names = ["baseline"]
    if LINUX and os.geteuid() != 0:
        sys.exit("run with sudo: tc and tcpdump need root")

    out_dir = HERE / "results" / time.strftime("%Y%m%d_%H%M%S")
    run_rows = []
    for name in names:
        run_rows += run_scenario(name, out_dir, args.runs, args.commands)
        write_csv(out_dir / "runs.csv", run_rows)
        write_csv(out_dir / "summary.csv", summary_rows(run_rows))

    print(f"\nResults: {out_dir}")
    sys.exit(0 if all(row["result"] == "PASS" for row in run_rows) else 1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Plot scenario metrics from run_experiments.py's runs.csv output.

Example:
  python3 plot_results.py \
    --input results/20261224_175519/runs.csv \
    --out-dir docs/figures

Requires matplotlib; the UDP implementation itself uses only the Python standard
library.
"""
from __future__ import annotations

import argparse
import csv
import statistics
from pathlib import Path

import matplotlib.pyplot as plt

SCENARIOS = ["baseline", "symmetric_delay", "high_jitter", "bursty_loss"]
LABELS = ["Baseline", "50 ms delay", "40 ±20 ms jitter", "5% burst loss"]
COLORS = ["#1976d2", "#388e3c", "#ef6c00", "#8e44ad"]
REQUIRED = {
    "scenario", "execution_divergence_ms", "target_error_ms",
    "calculated_clock_offset_ms", "rtt_variance_ms2", "deadline_miss_count",
    "executed_count", "expected",
}


def load_runs(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} is missing required columns: {sorted(missing)}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"{path} contains no experiment rows")
    return rows


def numeric_values(rows: list[dict[str, str]], scenario: str, metric: str,
                   *, absolute: bool = False) -> list[float]:
    values = []
    for row in rows:
        if row["scenario"] == scenario and row[metric] not in ("", None):
            value = float(row[metric])
            values.append(abs(value) if absolute else value)
    return values


def ranges(rows: list[dict[str, str]], metric: str, *, absolute: bool = False):
    result = []
    for scenario in SCENARIOS:
        values = numeric_values(rows, scenario, metric, absolute=absolute)
        result.append((min(values), statistics.median(values), max(values)) if values else None)
    return result


def errorbar_panel(ax, summaries, title: str, x_label: str,
                   thresholds: dict[int, tuple[float, str]] | None = None) -> None:
    ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
    ax.set_xlabel(x_label)
    ax.set_yticks(range(len(LABELS)), LABELS)
    ax.invert_yaxis()
    ax.grid(axis="x", color="#d8dee9", linewidth=0.8)
    ax.set_axisbelow(True)
    for index, summary in enumerate(summaries):
        if summary is None:
            continue
        low, mid, high = summary
        ax.errorbar(mid, index, xerr=[[mid - low], [high - mid]], fmt="o",
                    color=COLORS[index], capsize=4, markersize=6, linewidth=2)
        ax.annotate(f"{mid:.2f}", (high, index), xytext=(6, 0),
                    textcoords="offset points", va="center", fontsize=8)
    for index, (value, label) in (thresholds or {}).items():
        ax.axvline(value, color=COLORS[index], linestyle="--", linewidth=1.2,
                   alpha=0.75, label=f"{LABELS[index]} limit: {label}")
    if thresholds:
        ax.legend(frameon=False, fontsize=8, loc="lower right")


def plot_acceptance(rows: list[dict[str, str]], out: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.2), constrained_layout=True)
    errorbar_panel(
        axes[0], ranges(rows, "execution_divergence_ms"),
        "Client-to-client execution divergence", "Worst-command divergence (ms)",
        {0: (5.0, "5 ms")},
    )
    errorbar_panel(
        axes[1], ranges(rows, "target_error_ms"),
        "Execution error from scheduled target", "Worst-client absolute target error (ms)",
        {1: (15.0, "15 ms"), 2: (25.0, "25 ms")},
    )
    fig.suptitle("Acceptance metrics across five runs per scenario", fontsize=15,
                  fontweight="bold")
    fig.savefig(out, dpi=180, bbox_inches="tight")
    plt.close(fig)


def plot_clock_quality(rows: list[dict[str, str]], out: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.2), constrained_layout=True)
    errorbar_panel(
        axes[0], ranges(rows, "calculated_clock_offset_ms", absolute=True),
        "Largest absolute estimated offset", "Absolute offset (ms)",
    )
    errorbar_panel(
        axes[1], ranges(rows, "rtt_variance_ms2"),
        "RTT variance", "Variance (ms²)",
    )
    fig.suptitle("Clock-estimation behavior by network profile", fontsize=15,
                  fontweight="bold")
    fig.savefig(out, dpi=180, bbox_inches="tight")
    plt.close(fig)


def plot_delivery(rows: list[dict[str, str]], out: Path) -> None:
    medians, lows, highs, expected = [], [], [], []
    for scenario in SCENARIOS:
        completed = numeric_values(rows, scenario, "executed_count")
        targets = numeric_values(rows, scenario, "expected")
        if not completed:
            medians.append(0)
            lows.append(0)
            highs.append(0)
            expected.append(0)
        else:
            medians.append(statistics.median(completed))
            lows.append(min(completed))
            highs.append(max(completed))
            expected.append(statistics.median(targets))
    fig, ax = plt.subplots(figsize=(8.5, 4.6), constrained_layout=True)
    x = list(range(len(LABELS)))
    bars = ax.bar(x, medians, color=COLORS, width=0.64, zorder=3)
    lower = [mid - low for mid, low in zip(medians, lows)]
    upper = [high - mid for mid, high in zip(medians, highs)]
    ax.errorbar(x, medians, yerr=[lower, upper], fmt="none", ecolor="#263238",
                capsize=4, linewidth=1.4, zorder=4, label="Run min–max")
    reference = max(expected, default=0)
    ax.axhline(reference, color="#52636B", linestyle="--", linewidth=1.2,
               label=f"Expected per run: {reference:.0f}")
    ax.set_ylim(0, max(reference * 1.13, 1))
    ax.set_ylabel("Executed client-command pairs per run")
    ax.set_title("Burst loss leaves some commands unconfirmed", loc="left",
                 fontsize=12, fontweight="bold")
    ax.set_xticks(x, LABELS, rotation=12)
    ax.grid(axis="y", color="#d8dee9", linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, fontsize=8, loc="lower left")
    for index, (bar, mid, low, high) in enumerate(zip(bars, medians, lows, highs)):
        label = f"{mid:.0f}" if low == high else f"{mid:.0f} ({low:.0f}–{high:.0f})"
        ax.text(bar.get_x() + bar.get_width() / 2, high + reference * 0.018,
                label, ha="center", va="bottom", fontsize=8)
    fig.savefig(out, dpi=180, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path,
                        default=Path("results/20261224_175519/runs.csv"))
    parser.add_argument("--out-dir", type=Path, default=Path("docs/figures"))
    args = parser.parse_args()
    rows = load_runs(args.input)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    outputs = [
        args.out_dir / "acceptance_metrics.png",
        args.out_dir / "clock_quality.png",
        args.out_dir / "delivery_outcomes.png",
    ]
    plot_acceptance(rows, outputs[0])
    plot_clock_quality(rows, outputs[1])
    plot_delivery(rows, outputs[2])
    print("Generated:")
    for output in outputs:
        print(f"  {output}")


if __name__ == "__main__":
    main()

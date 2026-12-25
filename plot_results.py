"""Regenerate CDDAP report figures from a runs.csv file.

Usage:
    python3 plot_results.py --input results/<timestamp>/runs.csv \
        --out-dir docs/figures

Figures:
    acceptance_metrics.png  max divergence / target error per profile vs limits
    clock_quality.png       |offset| and RTT variance per profile
    delivery_outcome.png    executed pairs per run (burst loss shows the gap)
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

PROFILES = ["baseline", "symmetric_delay", "high_jitter", "bursty_loss"]
LABELS = {"baseline": "Baseline", "symmetric_delay": "Delay 50ms",
          "high_jitter": "Jitter 40±20ms", "bursty_loss": "Burst loss"}
DIVERGENCE_LIMIT = 5.0    # baseline criterion (ms)
TARGET_LIMITS = {"symmetric_delay": 15.0, "high_jitter": 25.0}


def load_rows(path: Path) -> list[dict]:
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def grouped(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        out[row["scenario"]].append(row)
    return out


def nums(rows: list[dict], field: str) -> list[float]:
    return [float(r[field]) for r in rows if r.get(field) not in (None, "")]


def make_plots(input_csv: Path, out_dir: Path) -> list[Path]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out_dir.mkdir(parents=True, exist_ok=True)
    rows = load_rows(input_csv)
    by_profile = grouped(rows)
    profiles = [p for p in PROFILES if p in by_profile]
    if not profiles:
        raise ValueError("no known scenarios in runs.csv")

    # 1) Acceptance metrics: max divergence & target error with limit lines.
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    div = [max(nums(by_profile[p], "execution_divergence_ms") or [0]) for p in profiles]
    tgt = [max(nums(by_profile[p], "target_error_ms") or [0]) for p in profiles]
    axes[0].bar([LABELS[p] for p in profiles], div, color="#4C78A8")
    axes[0].axhline(DIVERGENCE_LIMIT, color="crimson", ls="--",
                    label=f"baseline limit {DIVERGENCE_LIMIT:g} ms")
    axes[0].set_ylabel("max execution divergence (ms)")
    axes[0].set_title("Client-to-client divergence (worst run)")
    axes[0].legend(fontsize=8)
    axes[0].tick_params(axis="x", rotation=20)
    axes[1].bar([LABELS[p] for p in profiles], tgt, color="#F58518")
    for p, value in zip(profiles, tgt):
        limit = TARGET_LIMITS.get(p)
        if limit:
            axes[1].plot([LABELS[p]], [limit], marker="D", color="crimson")
    axes[1].set_ylabel("max target error (ms)")
    axes[1].set_title("Target error (worst run; ◆ = profile limit)")
    axes[1].tick_params(axis="x", rotation=20)
    fig.tight_layout()
    p1 = out_dir / "acceptance_metrics.png"
    fig.savefig(p1, dpi=180)
    plt.close(fig)

    # 2) Clock quality: |offset| range + median RTT variance (twin axis).
    fig, ax1 = plt.subplots(figsize=(11, 4.2))
    x = range(len(profiles))
    offs = [[abs(v) for v in nums(by_profile[p], "calculated_clock_offset_ms")] for p in profiles]
    med_off = [statistics.median(o) if o else 0 for o in offs]
    rtt_var = [statistics.median(nums(by_profile[p], "rtt_variance_ms2") or [0]) for p in profiles]
    ax1.bar(x, med_off, color="#54A24B", alpha=0.85, label="median |offset| (ms)")
    ax1.set_xticks(list(x))
    ax1.set_xticklabels([LABELS[p] for p in profiles], rotation=20)
    ax1.set_ylabel("median |clock offset| (ms)")
    ax2 = ax1.twinx()
    ax2.plot(list(x), rtt_var, color="crimson", marker="o", label="median RTT variance (ms²)")
    ax2.set_ylabel("median RTT variance (ms²)")
    ax1.set_title("Clock quality per profile")
    fig.tight_layout()
    p2 = out_dir / "clock_quality.png"
    fig.savefig(p2, dpi=180)
    plt.close(fig)

    # 3) Delivery outcome: executed pairs per run vs expected.
    fig, ax = plt.subplots(figsize=(11, 4.2))
    for i, p in enumerate(profiles):
        executed = nums(by_profile[p], "executed_count")
        expected = nums(by_profile[p], "expected") or [200]
        xs = [i + (j - (len(executed) - 1) / 2) * 0.12 for j in range(len(executed))]
        ax.scatter(xs, executed, color="#4C78A8", zorder=3)
        ax.hlines(expected[0], i - 0.35, i + 0.35, color="crimson", ls="--",
                  label="expected pairs" if i == 0 else None)
    ax.set_xticks(range(len(profiles)))
    ax.set_xticklabels([LABELS[p] for p in profiles], rotation=20)
    ax.set_ylabel("executed client-command pairs")
    ax.set_title("Delivery outcome per run (burst loss loses pairs)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    p3 = out_dir / "delivery_outcome.png"
    fig.savefig(p3, dpi=180)
    plt.close(fig)

    return [p1, p2, p3]


def main() -> None:
    parser = argparse.ArgumentParser(description="CDDAP figure generator")
    parser.add_argument("--input", required=True, help="path to runs.csv")
    parser.add_argument("--out-dir", required=True, help="figure output directory")
    args = parser.parse_args()
    try:
        made = make_plots(Path(args.input), Path(args.out_dir))
    except ImportError:
        sys.exit("Matplotlib is required: pip install -r requirements-report.txt")
    for path in made:
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()

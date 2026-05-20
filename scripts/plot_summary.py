#!/usr/bin/env python3
"""Plot SRv6 encapsulation measurement summaries."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Literal

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


METRICS_NS = {
    "total_p5_p95_avg_ns": "Total p5-p95 avg",
    "encap_p5_p95_avg_ns": "Encap p5-p95 avg",
    "lwt_p5_p95_avg_ns": "LWT p5-p95 avg",
    "lwt_minus_encap_p5_p95_avg_ns": "LWT - Encap p5-p95 avg",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plot results/summary.csv produced by scripts/run_matrix.py."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("results/summary.csv"),
        help="Input summary CSV path.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("results/figures"),
        help="Directory for generated figures.",
    )
    parser.add_argument(
        "--format",
        choices=("png", "pdf", "svg"),
        default="png",
        help="Output image format.",
    )
    return parser.parse_args()


def load_summary(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"summary CSV not found: {path}")

    df = pd.read_csv(path)
    required = {
        "sid_count",
        "packet_len",
        "sent",
        "measured",
        "capture_pct",
        "total_avg_ns",
        "total_p5_p95_avg_ns",
        "total_p50_ns",
        "total_p99_ns",
        "encap_avg_ns",
        "encap_p5_p95_avg_ns",
        "encap_p50_ns",
        "lwt_avg_ns",
        "lwt_p5_p95_avg_ns",
        "lwt_p50_ns",
        "encap_ratio_avg",
    }
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"missing required columns: {', '.join(missing)}")

    numeric_columns = list(required)
    df[numeric_columns] = df[numeric_columns].apply(pd.to_numeric)
    df["lwt_minus_encap_p5_p95_avg_ns"] = (
        df["lwt_p5_p95_avg_ns"] - df["encap_p5_p95_avg_ns"]
    )
    return df.sort_values(["packet_len", "sid_count"]).reset_index(drop=True)


def savefig(fig: plt.Figure, out_dir: Path, stem: str, fmt: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{stem}.{fmt}"
    fig.tight_layout()
    fig.savefig(path, dpi=180)
    plt.close(fig)
    return path


def style_axis(
    ax: plt.Axes,
    title: str,
    ylabel: str,
    *,
    grid_axis: Literal["both", "x", "y"] = "y",
) -> None:
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.grid(True, axis=grid_axis, color="#d9d9d9", linewidth=0.8)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def style_sid_axis(ax: plt.Axes, sid_counts: list[int]) -> None:
    ax.set_xticks(sid_counts, labels=[str(int(value)) for value in sid_counts])
    ax.minorticks_off()
    ax.grid(True, axis="both", color="#d9d9d9", linewidth=0.8)


def style_packet_len_axis(ax: plt.Axes, packet_lens: list[int]) -> None:
    ax.set_xticks(packet_lens, labels=[str(int(value)) for value in packet_lens])
    ax.minorticks_off()
    ax.grid(True, axis="both", color="#d9d9d9", linewidth=0.8)


def plot_latency_by_sid(df: pd.DataFrame, out_dir: Path, fmt: str) -> Path:
    fig, axes = plt.subplots(1, 4, figsize=(16, 4), sharex=True)
    packet_lens = sorted(df["packet_len"].unique())
    sid_counts = sorted(df["sid_count"].unique())

    for ax, (column, label) in zip(axes, METRICS_NS.items(), strict=True):
        for packet_len in packet_lens:
            part = df[df["packet_len"] == packet_len]
            ax.plot(
                part["sid_count"],
                part[column] / 1000.0,
                marker="o",
                linewidth=1.8,
                label=f"{packet_len} B",
            )
        ax.set_xlabel("SID count")
        style_axis(ax, label, "Latency (us)")
        style_sid_axis(ax, sid_counts)

    axes[-1].legend(title="IPv4 total length", frameon=False, loc="best")
    fig.suptitle("SRv6 encapsulation p5-p95 average latency by SID count")
    return savefig(fig, out_dir, "latency_by_sid", fmt)


def plot_latency_by_packet_len(df: pd.DataFrame, out_dir: Path, fmt: str) -> Path:
    fig, axes = plt.subplots(1, 4, figsize=(16, 4), sharex=True)
    sid_counts = sorted(df["sid_count"].unique())
    packet_lens = sorted(df["packet_len"].unique())

    for ax, (column, label) in zip(axes, METRICS_NS.items(), strict=True):
        for sid_count in sid_counts:
            part = df[df["sid_count"] == sid_count]
            ax.plot(
                part["packet_len"],
                part[column] / 1000.0,
                marker="o",
                linewidth=1.8,
                label=f"{sid_count} SID",
            )
        ax.set_xlabel("IPv4 total length (bytes)")
        style_axis(ax, label, "Latency (us)")
        style_packet_len_axis(ax, packet_lens)

    axes[-1].legend(title="SID count", frameon=False, loc="best")
    fig.suptitle("SRv6 encapsulation p5-p95 average latency by packet length")
    return savefig(fig, out_dir, "latency_by_packet_len", fmt)


def plot_total_percentiles(df: pd.DataFrame, out_dir: Path, fmt: str) -> Path:
    fig, ax = plt.subplots(figsize=(8, 4.8))
    labels = [
        f"{sid_count} SID / {packet_len} B"
        for sid_count, packet_len in zip(
            df["sid_count"], df["packet_len"], strict=True
        )
    ]
    x = np.arange(len(df))
    width = 0.25

    ax.bar(x - width, df["total_p50_ns"] / 1000.0, width, label="p50")
    ax.bar(x, df["total_p5_p95_avg_ns"] / 1000.0, width, label="p5-p95 avg")
    ax.bar(x + width, df["total_p99_ns"] / 1000.0, width, label="p99")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=25, ha="right")
    style_axis(ax, "Total path latency percentiles", "Latency (us)")
    ax.legend(frameon=False)
    return savefig(fig, out_dir, "total_latency_percentiles", fmt)


def plot_encap_ratio(df: pd.DataFrame, out_dir: Path, fmt: str) -> Path:
    fig, ax = plt.subplots(figsize=(7, 4.5))
    sid_counts = sorted(df["sid_count"].unique())
    for packet_len in sorted(df["packet_len"].unique()):
        part = df[df["packet_len"] == packet_len]
        ax.plot(
            part["sid_count"],
            part["encap_ratio_avg"],
            marker="o",
            linewidth=1.8,
            label=f"{packet_len} B",
        )
    ax.set_xlabel("SID count")
    style_axis(ax, "Encap share of total path latency", "Encap ratio (%)")
    style_sid_axis(ax, sid_counts)
    ax.legend(title="IPv4 total length", frameon=False)
    return savefig(fig, out_dir, "encap_ratio", fmt)


def plot_capture_heatmap(df: pd.DataFrame, out_dir: Path, fmt: str) -> Path:
    pivot = df.pivot(index="packet_len", columns="sid_count", values="capture_pct")
    fig, ax = plt.subplots(figsize=(6.5, 4.5))
    image = ax.imshow(pivot.values, vmin=0, vmax=100, cmap="viridis", aspect="auto")
    ax.set_xticks(np.arange(len(pivot.columns)))
    ax.set_xticklabels(pivot.columns)
    ax.set_yticks(np.arange(len(pivot.index)))
    ax.set_yticklabels(pivot.index)
    ax.set_xlabel("SID count")
    ax.set_ylabel("IPv4 total length (bytes)")
    ax.set_title("Trace capture rate")

    for y in range(pivot.shape[0]):
        for x in range(pivot.shape[1]):
            value = pivot.iloc[y, x]
            ax.text(x, y, f"{value:.1f}%", ha="center", va="center", color="white")

    fig.colorbar(image, ax=ax, label="Captured packets (%)")
    return savefig(fig, out_dir, "capture_rate_heatmap", fmt)


def plot_total_latency_heatmap(df: pd.DataFrame, out_dir: Path, fmt: str) -> Path:
    pivot = (
        df.pivot(index="packet_len", columns="sid_count", values="total_p5_p95_avg_ns")
        / 1000.0
    )
    fig, ax = plt.subplots(figsize=(6.8, 4.8))
    image = ax.imshow(pivot.values, cmap="magma", aspect="auto", origin="lower")
    ax.set_xticks(np.arange(len(pivot.columns)))
    ax.set_xticklabels(pivot.columns)
    ax.set_yticks(np.arange(len(pivot.index)))
    ax.set_yticklabels(pivot.index)
    ax.set_xlabel("SID count")
    ax.set_ylabel("IPv4 total length (bytes)")
    ax.set_title("Total p5-p95 average latency")

    threshold = (np.nanmax(pivot.values) + np.nanmin(pivot.values)) / 2.0
    for y in range(pivot.shape[0]):
        for x in range(pivot.shape[1]):
            value = pivot.iloc[y, x]
            color = "black" if value > threshold else "white"
            ax.text(x, y, f"{value:.1f}", ha="center", va="center", color=color)

    fig.colorbar(image, ax=ax, label="Latency (us)")
    return savefig(fig, out_dir, "total_latency_heatmap", fmt)


def main() -> None:
    args = parse_args()
    df = load_summary(args.input)

    outputs = [
        plot_latency_by_sid(df, args.out_dir, args.format),
        plot_latency_by_packet_len(df, args.out_dir, args.format),
        plot_total_percentiles(df, args.out_dir, args.format),
        plot_encap_ratio(df, args.out_dir, args.format),
        plot_total_latency_heatmap(df, args.out_dir, args.format),
        plot_capture_heatmap(df, args.out_dir, args.format),
    ]

    print("Generated figures:")
    for path in outputs:
        print(path)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Convert bpftrace map output to raw samples and summarize sample CSVs."""

from __future__ import annotations

import argparse
import csv
import math
import re
import sys
from pathlib import Path


SUMMARY_COLUMNS = [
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
    "encap_p99_ns",
    "lwt_avg_ns",
    "lwt_p5_p95_avg_ns",
    "lwt_p50_ns",
    "lwt_p99_ns",
    "encap_ratio_avg",
]
RUN_COLUMNS = SUMMARY_COLUMNS[:2] + ["run"] + SUMMARY_COLUMNS[2:] + ["raw_csv"]

MAP_LINE_RE = re.compile(r"^@(total|encap|lwt|ratio_x100)\[(\d+)\]:\s+(\d+)$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    extract = subparsers.add_parser("extract", help="Convert bpftrace output to raw CSV.")
    extract.add_argument("--trace", type=Path, required=True)
    extract.add_argument("--raw-out", type=Path, required=True)

    summarize = subparsers.add_parser("summarize", help="Summarize one or more raw CSVs.")
    summarize.add_argument("--sid-count", required=True)
    summarize.add_argument("--packet-len", required=True)
    summarize.add_argument("--sent", type=int, required=True)
    summarize.add_argument("--raw", type=Path, nargs="+", required=True)
    summarize.add_argument("--run", type=int)
    summarize.add_argument("--raw-csv")
    summarize.add_argument("--kind", choices=("summary", "run"), default="summary")
    return parser.parse_args()


def extract_raw(trace_path: Path, raw_out: Path) -> None:
    maps: dict[str, dict[int, int]] = {
        "total": {},
        "encap": {},
        "lwt": {},
        "ratio_x100": {},
    }
    for line in trace_path.read_text().splitlines():
        match = MAP_LINE_RE.match(line.strip())
        if not match:
            continue
        name, sample, value = match.groups()
        maps[name][int(sample)] = int(value)

    indexes = set(maps["total"])
    for name, values in maps.items():
        if set(values) != indexes:
            missing = sorted(indexes - set(values))[:10]
            extra = sorted(set(values) - indexes)[:10]
            raise SystemExit(
                f"map @{name} does not match @total indexes "
                f"(missing={missing}, extra={extra})"
            )

    raw_out.parent.mkdir(parents=True, exist_ok=True)
    with raw_out.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["sample", "total_ns", "encap_ns", "lwt_ns", "encap_ratio"])
        for sample in sorted(indexes):
            writer.writerow(
                [
                    sample,
                    maps["total"][sample],
                    maps["encap"][sample],
                    maps["lwt"][sample],
                    f"{maps['ratio_x100'][sample] / 100:.2f}",
                ]
            )


def percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    sorted_values = sorted(values)
    idx = math.ceil(pct * len(sorted_values))
    idx = min(max(idx, 1), len(sorted_values))
    return sorted_values[idx - 1]


def percentile_range_avg(values: list[int], lower_pct: float, upper_pct: float) -> float:
    if not values:
        return 0
    sorted_values = sorted(values)
    lower_idx = math.ceil(lower_pct * len(sorted_values))
    upper_idx = math.floor(upper_pct * len(sorted_values))
    lower_idx = min(max(lower_idx, 1), len(sorted_values))
    upper_idx = min(max(upper_idx, 1), len(sorted_values))
    if upper_idx < lower_idx:
        return 0
    kept = sorted_values[lower_idx - 1 : upper_idx]
    return sum(kept) / len(kept)


def load_samples(raw_paths: list[Path]) -> tuple[list[int], list[int], list[int], list[float]]:
    total: list[int] = []
    encap: list[int] = []
    lwt: list[int] = []
    ratio: list[float] = []
    for path in raw_paths:
        with path.open(newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                total.append(int(row["total_ns"]))
                encap.append(int(row["encap_ns"]))
                lwt.append(int(row["lwt_ns"]))
                ratio.append(float(row["encap_ratio"]))
    return total, encap, lwt, ratio


def metric_values(values: list[int]) -> list[str]:
    avg = sum(values) / len(values) if values else 0
    return [
        f"{avg:.0f}",
        f"{percentile_range_avg(values, 0.05, 0.95):.0f}",
        f"{percentile(values, 0.50):.0f}",
        f"{percentile(values, 0.99):.0f}",
    ]


def summarize_samples(args: argparse.Namespace) -> None:
    total, encap, lwt, ratio = load_samples(args.raw)
    measured = len(total)
    capture_pct = measured * 100.0 / args.sent if args.sent else 0
    ratio_avg = sum(ratio) / measured if measured else 0

    common = [
        args.sid_count,
        args.packet_len,
        str(args.sent),
        str(measured),
        f"{capture_pct:.2f}",
        *metric_values(total),
        *metric_values(encap),
        *metric_values(lwt),
        f"{ratio_avg:.2f}",
    ]
    if args.kind == "run":
        if args.run is None or args.raw_csv is None:
            raise SystemExit("--kind run requires --run and --raw-csv")
        row = [args.sid_count, args.packet_len, str(args.run), *common[2:], args.raw_csv]
    else:
        row = common
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(row)


def main() -> None:
    args = parse_args()
    if args.command == "extract":
        extract_raw(args.trace, args.raw_out)
    elif args.command == "summarize":
        summarize_samples(args)
    else:
        raise AssertionError(args.command)


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(1)

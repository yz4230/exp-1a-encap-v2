#!/usr/bin/env python3
"""Run the SRv6 encapsulation measurement matrix."""

from __future__ import annotations

import argparse
import csv
import os
import random
import signal
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from summarize_trace import RUN_COLUMNS, SUMMARY_COLUMNS


DEFAULT_SID_COUNTS = "1,2,4,8,16"
DEFAULT_PACKET_LENS = "64,128,256,512,1024,1400"
DEFAULT_COUNT = 5000
DEFAULT_RATE = 1000
DEFAULT_REPEATS = 1
DEFAULT_OUT_CSV = Path("results/summary.csv")
MIN_PACKET_LEN = 29


@dataclass(frozen=True, order=True)
class Job:
    sid_count: int
    packet_len: int
    run: int


def positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def non_negative_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a non-negative integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return parsed


def parse_int_list(value: str, *, name: str, minimum: int) -> list[int]:
    if not value:
        raise argparse.ArgumentTypeError(f"{name} must not be empty")

    parsed: list[int] = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            raise argparse.ArgumentTypeError(f"{name} contains an empty value")
        try:
            number = int(item)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                f"{name} contains a non-integer value: {item}"
            ) from exc
        if number < minimum:
            raise argparse.ArgumentTypeError(
                f"{name} values must be at least {minimum}: {number}"
            )
        parsed.append(number)
    return parsed


def default_runs_csv(out_csv: Path) -> Path:
    out_text = str(out_csv)
    if out_text.endswith(".csv"):
        return Path(f"{out_text[:-4]}_runs.csv")
    return Path(f"{out_text}_runs.csv")


def default_raw_dir(out_csv: Path) -> Path:
    out_text = str(out_csv)
    if out_text.endswith(".csv"):
        return Path(f"{out_text[:-4]}_raw")
    return Path(f"{out_text}_raw")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the SRv6 encapsulation measurement matrix."
    )
    parser.add_argument(
        "--sid-counts",
        default=DEFAULT_SID_COUNTS,
        help=f"Comma-separated SID counts (default: {DEFAULT_SID_COUNTS}).",
    )
    parser.add_argument(
        "--packet-lens",
        default=DEFAULT_PACKET_LENS,
        help=(
            "Comma-separated IPv4 total lengths "
            f"(default: {DEFAULT_PACKET_LENS})."
        ),
    )
    parser.add_argument(
        "--count",
        type=positive_int,
        default=DEFAULT_COUNT,
        help=f"Packets per run (default: {DEFAULT_COUNT}).",
    )
    parser.add_argument(
        "--rate",
        type=positive_int,
        default=DEFAULT_RATE,
        help=f"nping packets per second (default: {DEFAULT_RATE}).",
    )
    parser.add_argument(
        "--repeats",
        type=positive_int,
        default=DEFAULT_REPEATS,
        help=f"Repetitions per condition (default: {DEFAULT_REPEATS}).",
    )
    parser.add_argument(
        "--shuffle",
        action="store_true",
        help="Randomize job order across SID counts, packet lengths, and repeats.",
    )
    parser.add_argument(
        "--shuffle-seed",
        type=non_negative_int,
        help="Randomize job order with a reproducible seed.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_CSV,
        help=f"Output CSV (default: {DEFAULT_OUT_CSV}).",
    )
    parser.add_argument(
        "--runs-out",
        type=Path,
        help="Per-run CSV (default: OUT without .csv + _runs.csv).",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        help="Raw sample directory (default: OUT without .csv + _raw).",
    )
    return parser.parse_args()


def build_jobs(
    sid_counts: list[int],
    packet_lens: list[int],
    repeats: int,
    *,
    shuffle: bool,
    shuffle_seed: int | None,
) -> list[Job]:
    jobs = [
        Job(sid_count, packet_len, run)
        for sid_count in sid_counts
        for packet_len in packet_lens
        for run in range(1, repeats + 1)
    ]
    if shuffle or shuffle_seed is not None:
        rng = random.Random(shuffle_seed)
        rng.shuffle(jobs)
    return jobs


def format_duration(seconds: float) -> str:
    total_seconds = max(0, round(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def require_root() -> None:
    if os.geteuid() != 0:
        raise SystemExit(
            "error: run as root "
            "(for example: sudo uv run scripts/run_matrix.py)"
        )


def run_checked(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, text=True, **kwargs)


def namespace_ifindex(namespace: str, interface: str) -> str:
    result = run_checked(
        ["ip", "-n", namespace, "-o", "link", "show", interface],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    ifindex = result.stdout.split(":", maxsplit=1)[0].strip()
    if not ifindex:
        raise SystemExit(
            "error: ns2 veth interfaces are missing; "
            "run scripts/setup_testbed.sh --reset first"
        )
    return ifindex


def render_trace_template(trace_path: Path, trace_rendered: Path) -> None:
    try:
        in_if = namespace_ifindex("ns2", "veth12")
        out_if = namespace_ifindex("ns2", "veth23")
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.strip() if exc.stderr else ""
        if stderr:
            print(stderr, file=sys.stderr)
        raise SystemExit(
            "error: ns2 veth interfaces are missing; "
            "run scripts/setup_testbed.sh --reset first"
        ) from exc

    rendered = (
        trace_path.read_text()
        .replace("__IN_IF__", in_if)
        .replace("__OUT_IF__", out_if)
    )
    trace_rendered.write_text(rendered)


def bpftrace_max_map_keys(count: int) -> str:
    current = os.environ.get("BPFTRACE_MAX_MAP_KEYS", "0")
    try:
        max_map_keys = int(current)
    except ValueError:
        max_map_keys = 0
    required = count + 1024
    return str(max(max_map_keys, required))


def warm_route(payload_len: int) -> None:
    run_checked(
        [
            "ip",
            "netns",
            "exec",
            "ns1",
            "nping",
            "--udp",
            "--no-capture",
            "--count",
            "1",
            "--data-length",
            str(payload_len),
            "--dest-port",
            "12345",
            "198.51.100.100",
        ],
        stdout=subprocess.DEVNULL,
    )
    time.sleep(0.2)


def wait_for_trace_ready(
    trace_pid: subprocess.Popen[str],
    trace_out: Path,
) -> None:
    for _ in range(150):
        if trace_out.exists() and "ready" in trace_out.read_text().splitlines():
            return
        if trace_pid.poll() is not None:
            return
        time.sleep(0.1)


def print_trace_error(trace_err: Path, *, lines: int) -> None:
    if not trace_err.exists():
        return
    with trace_err.open() as f:
        for index, line in enumerate(f):
            if index >= lines:
                break
            print(line, end="", file=sys.stderr)


def start_trace(
    trace_rendered: Path,
    trace_out: Path,
    trace_err: Path,
    count: int,
) -> tuple[subprocess.Popen[str], TextIO, TextIO]:
    env = os.environ.copy()
    env["BPFTRACE_MAX_MAP_KEYS"] = bpftrace_max_map_keys(count)
    out_file = trace_out.open("w")
    err_file = trace_err.open("w")
    try:
        trace_pid = subprocess.Popen(
            ["bpftrace", "-q", "-B", "line", str(trace_rendered)],
            stdout=out_file,
            stderr=err_file,
            text=True,
            env=env,
        )
    except Exception:
        out_file.close()
        err_file.close()
        raise
    wait_for_trace_ready(trace_pid, trace_out)
    if trace_pid.poll() is not None:
        out_file.close()
        err_file.close()
        print("error: bpftrace exited before packet generation; stderr follows", file=sys.stderr)
        print_trace_error(trace_err, lines=160)
        raise SystemExit(1)
    return trace_pid, out_file, err_file


def stop_trace(trace_pid: subprocess.Popen[str]) -> None:
    if trace_pid.poll() is None:
        try:
            trace_pid.send_signal(signal.SIGINT)
        except ProcessLookupError:
            pass
    try:
        trace_pid.wait(timeout=10)
    except subprocess.TimeoutExpired:
        trace_pid.kill()
        trace_pid.wait()


def send_packets(payload_len: int, *, count: int, rate: int) -> None:
    run_checked(
        [
            "ip",
            "netns",
            "exec",
            "ns1",
            "nping",
            "--udp",
            "--no-capture",
            "--count",
            str(count),
            "--rate",
            str(rate),
            "--data-length",
            str(payload_len),
            "--dest-port",
            "12345",
            "198.51.100.100",
        ],
        stdout=subprocess.DEVNULL,
    )


def extract_raw(summarize: Path, trace_out: Path, raw_csv: Path, trace_err: Path) -> None:
    try:
        run_checked(
            [
                sys.executable,
                str(summarize),
                "extract",
                "--trace",
                str(trace_out),
                "--raw-out",
                str(raw_csv),
            ],
            stdout=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError as exc:
        print("error: failed to extract raw samples; bpftrace stderr follows", file=sys.stderr)
        print_trace_error(trace_err, lines=160)
        raise SystemExit(exc.returncode) from exc


def summarize_run(
    summarize: Path,
    job: Job,
    *,
    sent: int,
    raw_csv: Path,
) -> list[str]:
    result = run_checked(
        [
            sys.executable,
            str(summarize),
            "summarize",
            "--kind",
            "run",
            "--sid-count",
            str(job.sid_count),
            "--packet-len",
            str(job.packet_len),
            "--run",
            str(job.run),
            "--sent",
            str(sent),
            "--raw-csv",
            str(raw_csv),
            "--raw",
            str(raw_csv),
        ],
        stdout=subprocess.PIPE,
    )
    return next(csv.reader([result.stdout.strip()]))


def summarize_condition(
    summarize: Path,
    *,
    sid_count: int,
    packet_len: int,
    sent: int,
    raw_files: list[Path],
) -> list[str]:
    result = run_checked(
        [
            sys.executable,
            str(summarize),
            "summarize",
            "--sid-count",
            str(sid_count),
            "--packet-len",
            str(packet_len),
            "--sent",
            str(sent),
            "--raw",
            *[str(path) for path in raw_files],
        ],
        stdout=subprocess.PIPE,
    )
    return next(csv.reader([result.stdout.strip()]))


def run_job(
    job: Job,
    *,
    script_dir: Path,
    trace_rendered: Path,
    summarize: Path,
    raw_dir: Path,
    tmpdir: Path,
    count: int,
    rate: int,
) -> tuple[list[str], Path]:
    run_checked(
        [str(script_dir / "set_srv6_route.sh"), "--sid-count", str(job.sid_count)],
        stdout=subprocess.DEVNULL,
    )

    payload_len = job.packet_len - 28
    trace_out = tmpdir / f"trace_{job.sid_count}_{job.packet_len}_{job.run}.out"
    trace_err = tmpdir / f"trace_{job.sid_count}_{job.packet_len}_{job.run}.err"
    raw_csv = raw_dir / (
        f"sid_{job.sid_count}_packet_{job.packet_len}_run_{job.run}.csv"
    )

    warm_route(payload_len)
    trace_pid, out_file, err_file = start_trace(
        trace_rendered, trace_out, trace_err, count
    )
    try:
        send_packets(payload_len, count=count, rate=rate)
        time.sleep(1)
    finally:
        stop_trace(trace_pid)
        out_file.close()
        err_file.close()

    extract_raw(summarize, trace_out, raw_csv, trace_err)
    run_row = summarize_run(summarize, job, sent=count, raw_csv=raw_csv)
    return run_row, raw_csv


def write_header(path: Path, columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)


def append_row(path: Path, row: list[str]) -> None:
    with path.open("a", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(row)


def main() -> None:
    args = parse_args()
    try:
        sid_counts = parse_int_list(args.sid_counts, name="--sid-counts", minimum=1)
        packet_lens = parse_int_list(
            args.packet_lens, name="--packet-lens", minimum=MIN_PACKET_LEN
        )
    except argparse.ArgumentTypeError as exc:
        raise SystemExit(f"error: {exc}") from exc
    require_root()

    script_dir = Path(__file__).resolve().parent
    trace = script_dir / "trace_srv6.bt"
    summarize = script_dir / "summarize_trace.py"
    out_csv = args.out
    runs_csv = args.runs_out or default_runs_csv(out_csv)
    raw_dir = args.raw_dir or default_raw_dir(out_csv)
    jobs = build_jobs(
        sid_counts,
        packet_lens,
        args.repeats,
        shuffle=args.shuffle,
        shuffle_seed=args.shuffle_seed,
    )

    raw_dir.mkdir(parents=True, exist_ok=True)
    write_header(out_csv, SUMMARY_COLUMNS)
    write_header(runs_csv, RUN_COLUMNS)
    raw_by_condition: dict[tuple[int, int], list[Path]] = defaultdict(list)

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        trace_rendered = tmpdir / "trace_srv6.bt"
        render_trace_template(trace, trace_rendered)
        start_time = time.monotonic()
        total_jobs = len(jobs)

        for completed, job in enumerate(jobs, start=1):
            run_row, raw_csv = run_job(
                job,
                script_dir=script_dir,
                trace_rendered=trace_rendered,
                summarize=summarize,
                raw_dir=raw_dir,
                tmpdir=tmpdir,
                count=args.count,
                rate=args.rate,
            )
            append_row(runs_csv, run_row)
            raw_by_condition[(job.sid_count, job.packet_len)].append(raw_csv)

            measured = run_row[4]
            capture_pct = run_row[5]
            elapsed = time.monotonic() - start_time
            remaining_jobs = total_jobs - completed
            eta = (elapsed / completed) * remaining_jobs
            print(
                "sid_count="
                f"{job.sid_count} packet_len={job.packet_len} "
                f"run={job.run}/{args.repeats} measured={measured}/{args.count} "
                f"capture={capture_pct}% progress={completed}/{total_jobs} "
                f"elapsed={format_duration(elapsed)} eta={format_duration(eta)} "
                f"raw={raw_csv}"
            )
            if int(measured) == 0:
                print("warning: no trace samples captured; bpftrace stderr follows", file=sys.stderr)
                trace_err = tmpdir / f"trace_{job.sid_count}_{job.packet_len}_{job.run}.err"
                print_trace_error(trace_err, lines=120)

    for sid_count in sid_counts:
        for packet_len in packet_lens:
            raw_files = sorted(
                raw_by_condition[(sid_count, packet_len)],
                key=lambda path: int(path.stem.rsplit("_", maxsplit=1)[-1]),
            )
            summary_row = summarize_condition(
                summarize,
                sid_count=sid_count,
                packet_len=packet_len,
                sent=args.count * args.repeats,
                raw_files=raw_files,
            )
            append_row(out_csv, summary_row)

            measured = summary_row[3]
            capture_pct = summary_row[4]
            print(
                f"sid_count={sid_count} packet_len={packet_len} "
                f"measured={measured}/{args.count * args.repeats} "
                f"capture={capture_pct}%"
            )
            if int(measured) == 0:
                print(
                    "warning: no trace samples captured for "
                    f"sid_count={sid_count} packet_len={packet_len}",
                    file=sys.stderr,
                )

    print(f"wrote {out_csv}")
    print(f"wrote {runs_csv}")
    print(f"wrote raw samples under {raw_dir}")


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        sys.exit(1)
    except subprocess.CalledProcessError as exc:
        command = " ".join(str(part) for part in exc.cmd)
        print(
            f"error: command failed with exit {exc.returncode}: {command}",
            file=sys.stderr,
        )
        sys.exit(exc.returncode)
    except FileNotFoundError as exc:
        print(f"error: command not found: {exc.filename}", file=sys.stderr)
        sys.exit(1)

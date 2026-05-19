#!/usr/bin/env bash
set -euo pipefail

SID_COUNTS="1,2,4,8,16"
PACKET_LENS="64,128,256,512,1024,1400"
COUNT=5000
RATE=1000
REPEATS=1
SHUFFLE=0
SHUFFLE_SEED=""
OUT_CSV="results/summary.csv"
RUNS_CSV=""
RAW_DIR=""

usage() {
  cat <<'USAGE'
Usage: sudo scripts/run_matrix.sh [options]

Options:
  --sid-counts LIST    Comma-separated SID counts (default: 1,2,4,8,16)
  --packet-lens LIST   Comma-separated IPv4 total lengths (default: 64,128,256,512,1024,1400)
  --count N            Packets per condition (default: 5000)
  --rate N             nping packets per second (default: 1000)
  --repeats N          Repetitions per condition (default: 1)
  --shuffle            Randomize condition order (default: disabled)
  --shuffle-seed N     Randomize condition order with a reproducible seed
  --out PATH           Output CSV (default: results/summary.csv)
  --runs-out PATH      Per-run CSV (default: OUT without .csv + _runs.csv)
  --raw-dir PATH       Raw sample directory (default: OUT without .csv + _raw)
USAGE
}

if [[ ${EUID} -ne 0 ]]; then
  echo "error: run as root (for example: sudo $0)" >&2
  exit 1
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sid-counts)
      SID_COUNTS="${2:-}"
      shift 2
      ;;
    --packet-lens)
      PACKET_LENS="${2:-}"
      shift 2
      ;;
    --count)
      COUNT="${2:-}"
      shift 2
      ;;
    --rate)
      RATE="${2:-}"
      shift 2
      ;;
    --repeats)
      REPEATS="${2:-}"
      shift 2
      ;;
    --shuffle)
      SHUFFLE=1
      shift
      ;;
    --shuffle-seed)
      SHUFFLE=1
      SHUFFLE_SEED="${2:-}"
      shift 2
      ;;
    --out)
      OUT_CSV="${2:-}"
      shift 2
      ;;
    --runs-out)
      RUNS_CSV="${2:-}"
      shift 2
      ;;
    --raw-dir)
      RAW_DIR="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

for value in "${COUNT}" "${RATE}" "${REPEATS}"; do
  if ! [[ "${value}" =~ ^[0-9]+$ ]] || (( value < 1 )); then
    echo "error: --count, --rate, and --repeats must be positive integers" >&2
    exit 2
  fi
done
if [[ -n "${SHUFFLE_SEED}" ]] && ! [[ "${SHUFFLE_SEED}" =~ ^[0-9]+$ ]]; then
  echo "error: --shuffle-seed must be a non-negative integer" >&2
  exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TRACE="${SCRIPT_DIR}/trace_srv6.bt"
SUMMARIZE="${SCRIPT_DIR}/summarize_trace.py"

if [[ -z "${RUNS_CSV}" ]]; then
  RUNS_CSV="${OUT_CSV%.csv}_runs.csv"
fi
if [[ -z "${RAW_DIR}" ]]; then
  RAW_DIR="${OUT_CSV%.csv}_raw"
fi

mkdir -p "$(dirname -- "${OUT_CSV}")"
mkdir -p "$(dirname -- "${RUNS_CSV}")" "${RAW_DIR}"
printf 'sid_count,packet_len,sent,measured,capture_pct,total_avg_ns,total_p5_p95_avg_ns,total_p50_ns,total_p99_ns,encap_avg_ns,encap_p5_p95_avg_ns,encap_p50_ns,encap_p99_ns,lwt_avg_ns,lwt_p5_p95_avg_ns,lwt_p50_ns,lwt_p99_ns,encap_ratio_avg\n' >"${OUT_CSV}"
printf 'sid_count,packet_len,run,sent,measured,capture_pct,total_avg_ns,total_p5_p95_avg_ns,total_p50_ns,total_p99_ns,encap_avg_ns,encap_p5_p95_avg_ns,encap_p50_ns,encap_p99_ns,lwt_avg_ns,lwt_p5_p95_avg_ns,lwt_p50_ns,lwt_p99_ns,encap_ratio_avg,raw_csv\n' >"${RUNS_CSV}"

in_if="$(ip -n ns2 -o link show veth12 | awk -F': ' '{print $1}')"
out_if="$(ip -n ns2 -o link show veth23 | awk -F': ' '{print $1}')"
if [[ -z "${in_if}" || -z "${out_if}" ]]; then
  echo "error: ns2 veth interfaces are missing; run scripts/setup_testbed.sh --reset first" >&2
  exit 1
fi

tmpdir="$(mktemp -d)"
cleanup() {
  rm -rf "${tmpdir}"
}
trap cleanup EXIT

trace_rendered="${tmpdir}/trace_srv6.bt"
sed \
  -e "s/__IN_IF__/${in_if}/g" \
  -e "s/__OUT_IF__/${out_if}/g" \
  "${TRACE}" >"${trace_rendered}"

IFS=',' read -r -a sid_counts <<<"${SID_COUNTS}"
IFS=',' read -r -a packet_lens <<<"${PACKET_LENS}"

conditions="${tmpdir}/conditions.tsv"
for sid_count in "${sid_counts[@]}"; do
  if ! [[ "${sid_count}" =~ ^[0-9]+$ ]] || (( sid_count < 1 )); then
    echo "error: invalid SID count: ${sid_count}" >&2
    exit 2
  fi

  for packet_len in "${packet_lens[@]}"; do
    if ! [[ "${packet_len}" =~ ^[0-9]+$ ]] || (( packet_len < 29 )); then
      echo "error: invalid IPv4 total length: ${packet_len}" >&2
      exit 2
    fi
    printf '%s\t%s\n' "${sid_count}" "${packet_len}" >>"${conditions}"
  done
done

if (( SHUFFLE )); then
  shuffled_conditions="${tmpdir}/conditions_shuffled.tsv"
  if [[ -n "${SHUFFLE_SEED}" ]]; then
    awk -v seed="${SHUFFLE_SEED}" 'BEGIN { srand(seed) } { print rand() "\t" $0 }' "${conditions}" \
      | sort -n -k1,1 \
      | cut -f2- >"${shuffled_conditions}"
  else
    shuf "${conditions}" >"${shuffled_conditions}"
  fi
  conditions="${shuffled_conditions}"
fi

while IFS=$'\t' read -r sid_count packet_len; do
  "${SCRIPT_DIR}/set_srv6_route.sh" --sid-count "${sid_count}" >/dev/null

  payload_len=$((packet_len - 28))
  summary="${tmpdir}/summary_${sid_count}_${packet_len}.csv"
  raw_files=()

  for run in $(seq 1 "${REPEATS}"); do
    trace_out="${tmpdir}/trace_${sid_count}_${packet_len}_${run}.out"
    trace_err="${tmpdir}/trace_${sid_count}_${packet_len}_${run}.err"
    raw_csv="${RAW_DIR}/sid_${sid_count}_packet_${packet_len}_run_${run}.csv"
    run_summary="${tmpdir}/summary_${sid_count}_${packet_len}_${run}.csv"
    raw_files+=("${raw_csv}")

    ip netns exec ns1 nping --udp --no-capture --count 1 --data-length "${payload_len}" \
      --dest-port 12345 198.51.100.100 >/dev/null
    sleep 0.2

    max_map_keys="${BPFTRACE_MAX_MAP_KEYS:-0}"
    if ! [[ "${max_map_keys}" =~ ^[0-9]+$ ]]; then
      max_map_keys=0
    fi
    required_map_keys=$((COUNT + 1024))
    if (( max_map_keys < required_map_keys )); then
      max_map_keys="${required_map_keys}"
    fi
    BPFTRACE_MAX_MAP_KEYS="${max_map_keys}" bpftrace -q -B line "${trace_rendered}" >"${trace_out}" 2>"${trace_err}" &
    trace_pid=$!
    for _ in $(seq 1 150); do
      if grep -qx 'ready' "${trace_out}" 2>/dev/null; then
        break
      fi
      if ! kill -0 "${trace_pid}" 2>/dev/null; then
        break
      fi
      sleep 0.1
    done
    if ! kill -0 "${trace_pid}" 2>/dev/null; then
      echo "error: bpftrace exited before packet generation; stderr follows" >&2
      sed -n '1,160p' "${trace_err}" >&2
      exit 1
    fi

    ip netns exec ns1 nping --udp --no-capture --count "${COUNT}" --rate "${RATE}" \
      --data-length "${payload_len}" --dest-port 12345 198.51.100.100 >/dev/null

    sleep 1
    kill -INT "${trace_pid}" 2>/dev/null || true
    wait "${trace_pid}" 2>/dev/null || true

    if ! python3 "${SUMMARIZE}" extract --trace "${trace_out}" --raw-out "${raw_csv}"; then
      echo "error: failed to extract raw samples; bpftrace stderr follows" >&2
      sed -n '1,160p' "${trace_err}" >&2
      exit 1
    fi

    python3 "${SUMMARIZE}" summarize \
      --kind run \
      --sid-count "${sid_count}" \
      --packet-len "${packet_len}" \
      --run "${run}" \
      --sent "${COUNT}" \
      --raw-csv "${raw_csv}" \
      --raw "${raw_csv}" >"${run_summary}"
    cat "${run_summary}" >>"${RUNS_CSV}"

    measured="$(cut -d, -f5 "${run_summary}")"
    capture_pct="$(cut -d, -f6 "${run_summary}")"
    printf 'sid_count=%s packet_len=%s run=%s/%s measured=%s/%s capture=%s%% raw=%s\n' \
      "${sid_count}" "${packet_len}" "${run}" "${REPEATS}" "${measured}" "${COUNT}" "${capture_pct}" "${raw_csv}"

    if [[ "${measured}" -eq 0 ]]; then
      echo "warning: no trace samples captured; bpftrace stderr follows" >&2
      sed -n '1,120p' "${trace_err}" >&2
    fi
  done

  python3 "${SUMMARIZE}" summarize \
    --sid-count "${sid_count}" \
    --packet-len "${packet_len}" \
    --sent "$((COUNT * REPEATS))" \
    --raw "${raw_files[@]}" >"${summary}"

  cat "${summary}" >>"${OUT_CSV}"
  measured="$(cut -d, -f4 "${summary}")"
  capture_pct="$(cut -d, -f5 "${summary}")"
  printf 'sid_count=%s packet_len=%s measured=%s/%s capture=%s%%\n' \
    "${sid_count}" "${packet_len}" "${measured}" "$((COUNT * REPEATS))" "${capture_pct}"

  if [[ "${measured}" -eq 0 ]]; then
    echo "warning: no trace samples captured for sid_count=${sid_count} packet_len=${packet_len}" >&2
  fi
done <"${conditions}"

echo "wrote ${OUT_CSV}"
echo "wrote ${RUNS_CSV}"
echo "wrote raw samples under ${RAW_DIR}"

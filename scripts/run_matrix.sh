#!/usr/bin/env bash
set -euo pipefail

SID_COUNTS="1,2,4,8,16"
PACKET_LENS="64,128,256,512,1024,1400"
COUNT=5000
RATE=1000
OUT_CSV="results/summary.csv"

usage() {
  cat <<'USAGE'
Usage: sudo scripts/run_matrix.sh [options]

Options:
  --sid-counts LIST    Comma-separated SID counts (default: 1,2,4,8,16)
  --packet-lens LIST   Comma-separated IPv4 total lengths (default: 64,128,256,512,1024,1400)
  --count N            Packets per condition (default: 5000)
  --rate N             nping packets per second (default: 1000)
  --out PATH           Output CSV (default: results/summary.csv)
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
    --out)
      OUT_CSV="${2:-}"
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

for value in "${COUNT}" "${RATE}"; do
  if ! [[ "${value}" =~ ^[0-9]+$ ]] || (( value < 1 )); then
    echo "error: --count and --rate must be positive integers" >&2
    exit 2
  fi
done

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TRACE="${SCRIPT_DIR}/trace_srv6.bt"

mkdir -p "$(dirname -- "${OUT_CSV}")"
printf 'sid_count,packet_len,sent,measured,capture_pct,total_avg_ns,total_p5_p95_avg_ns,total_p50_ns,total_p99_ns,encap_avg_ns,encap_p5_p95_avg_ns,encap_p50_ns,encap_p99_ns,lwt_avg_ns,lwt_p5_p95_avg_ns,lwt_p50_ns,lwt_p99_ns,encap_ratio_avg\n' >"${OUT_CSV}"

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

for sid_count in "${sid_counts[@]}"; do
  if ! [[ "${sid_count}" =~ ^[0-9]+$ ]] || (( sid_count < 1 )); then
    echo "error: invalid SID count: ${sid_count}" >&2
    exit 2
  fi
  "${SCRIPT_DIR}/set_srv6_route.sh" --sid-count "${sid_count}" >/dev/null

  for packet_len in "${packet_lens[@]}"; do
    if ! [[ "${packet_len}" =~ ^[0-9]+$ ]] || (( packet_len < 29 )); then
      echo "error: invalid IPv4 total length: ${packet_len}" >&2
      exit 2
    fi

    payload_len=$((packet_len - 28))
    trace_out="${tmpdir}/trace_${sid_count}_${packet_len}.csv"
    trace_err="${tmpdir}/trace_${sid_count}_${packet_len}.err"
    summary="${tmpdir}/summary_${sid_count}_${packet_len}.csv"

    ip netns exec ns1 nping --udp --no-capture --count 1 --data-length "${payload_len}" \
      --dest-port 12345 198.51.100.100 >/dev/null
    sleep 0.2

    bpftrace -q -B line "${trace_rendered}" >"${trace_out}" 2>"${trace_err}" &
    trace_pid=$!
    for _ in $(seq 1 150); do
      if [[ -s "${trace_out}" ]]; then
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

    awk -F, -v sid="${sid_count}" -v plen="${packet_len}" -v sent="${COUNT}" '
      NR == 1 { next }
      NF == 4 && $1 ~ /^[0-9]+$/ {
        n++
        total[n] = $1 + 0
        encap[n] = $2 + 0
        lwt[n] = $3 + 0
        ratio_sum += $4 + 0
        total_sum += total[n]
        encap_sum += encap[n]
        lwt_sum += lwt[n]
      }
      function percentile(values, count, pct, sorted, i, idx) {
        if (count == 0) return 0
        delete sorted
        for (i = 1; i <= count; i++) sorted[i] = values[i]
        asort(sorted)
        idx = int((pct * count) + 0.999999)
        if (idx < 1) idx = 1
        if (idx > count) idx = count
        return sorted[idx]
      }
      function percentile_range_avg(values, count, lower_pct, upper_pct, sorted, i, lower_idx, upper_idx, sum, kept) {
        if (count == 0) return 0
        delete sorted
        for (i = 1; i <= count; i++) sorted[i] = values[i]
        asort(sorted)
        lower_idx = int((lower_pct * count) + 0.999999)
        upper_idx = int(upper_pct * count)
        if (lower_idx < 1) lower_idx = 1
        if (upper_idx > count) upper_idx = count
        if (upper_idx < lower_idx) return 0
        for (i = lower_idx; i <= upper_idx; i++) {
          sum += sorted[i]
          kept++
        }
        return kept ? sum / kept : 0
      }
      END {
        capture_pct = sent > 0 ? (n * 100.0 / sent) : 0
        printf "%s,%s,%d,%d,%.2f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.2f\n",
          sid, plen, sent, n, capture_pct,
          n ? total_sum / n : 0, percentile_range_avg(total, n, 0.05, 0.95), percentile(total, n, 0.50), percentile(total, n, 0.99),
          n ? encap_sum / n : 0, percentile_range_avg(encap, n, 0.05, 0.95), percentile(encap, n, 0.50), percentile(encap, n, 0.99),
          n ? lwt_sum / n : 0, percentile_range_avg(lwt, n, 0.05, 0.95), percentile(lwt, n, 0.50), percentile(lwt, n, 0.99),
          n ? ratio_sum / n : 0
      }
    ' "${trace_out}" >"${summary}"

    cat "${summary}" >>"${OUT_CSV}"
    measured="$(cut -d, -f4 "${summary}")"
    capture_pct="$(cut -d, -f5 "${summary}")"
    printf 'sid_count=%s packet_len=%s measured=%s/%s capture=%s%%\n' \
      "${sid_count}" "${packet_len}" "${measured}" "${COUNT}" "${capture_pct}"

    if [[ "${measured}" -eq 0 ]]; then
      echo "warning: no trace samples captured; bpftrace stderr follows" >&2
      sed -n '1,120p' "${trace_err}" >&2
    fi
  done
done

echo "wrote ${OUT_CSV}"

#!/usr/bin/env bash
set -euo pipefail

SID_COUNT=""
PACKET_LEN=""
TIMEOUT_SEC=5

usage() {
  cat <<'USAGE'
Usage: sudo scripts/verify_encap.sh --sid-count N --packet-len L

Send one IPv4 UDP packet from ns1 and verify that ns3 sees an outer IPv6
packet carrying a Segment Routing Header.
USAGE
}

if [[ ${EUID} -ne 0 ]]; then
  echo "error: run as root (for example: sudo $0 --sid-count 1 --packet-len 128)" >&2
  exit 1
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sid-count)
      SID_COUNT="${2:-}"
      shift 2
      ;;
    --packet-len)
      PACKET_LEN="${2:-}"
      shift 2
      ;;
    --timeout)
      TIMEOUT_SEC="${2:-}"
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

if ! [[ "${SID_COUNT}" =~ ^[0-9]+$ ]] || (( SID_COUNT < 1 )); then
  echo "error: --sid-count must be a positive integer" >&2
  exit 2
fi
if ! [[ "${PACKET_LEN}" =~ ^[0-9]+$ ]] || (( PACKET_LEN < 29 )); then
  echo "error: --packet-len must be an IPv4 total length of at least 29 bytes" >&2
  exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
"${SCRIPT_DIR}/set_srv6_route.sh" --sid-count "${SID_COUNT}" >/dev/null

payload_len=$((PACKET_LEN - 28))
capture_file="$(mktemp)"
err_file="$(mktemp)"
cleanup() {
  rm -f "${capture_file}" "${err_file}"
}
trap cleanup EXIT

timeout "${TIMEOUT_SEC}" ip netns exec ns3 \
  tcpdump -ni veth23 -c 1 -vv 'ip6 protochain 43' >"${capture_file}" 2>"${err_file}" &
tcpdump_pid=$!

sleep 0.3
ip netns exec ns1 nping --udp --no-capture --count 1 --data-length "${payload_len}" \
  --dest-port 12345 198.51.100.100 >/dev/null

if wait "${tcpdump_pid}"; then
  cat "${capture_file}"
  echo "verified SRH packet on ns3:veth23"
else
  cat "${err_file}" >&2 || true
  echo "error: no SRH packet captured on ns3:veth23" >&2
  exit 1
fi

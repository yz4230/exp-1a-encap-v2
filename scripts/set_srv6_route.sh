#!/usr/bin/env bash
set -euo pipefail

SID_COUNT=""

usage() {
  cat <<'USAGE'
Usage: sudo scripts/set_srv6_route.sh --sid-count N

Install the ns2 SRv6 route for 198.51.100.100/32 using N SIDs:
  fc00:3::1,fc00:3::2,...,fc00:3::N
USAGE
}

if [[ ${EUID} -ne 0 ]]; then
  echo "error: run as root (for example: sudo $0 --sid-count 1)" >&2
  exit 1
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sid-count)
      SID_COUNT="${2:-}"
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

sid_list=""
for ((i = 1; i <= SID_COUNT; i++)); do
  if [[ -n "${sid_list}" ]]; then
    sid_list+=","
  fi
  sid_list+="fc00:3::${i}"
done

ip -n ns2 -6 route replace fc00:3::/64 via fc00:23::3 dev veth23
ip -n ns2 route replace 198.51.100.100/32 \
  encap seg6 mode encap segs "${sid_list}" dev veth23

echo "installed SRv6 route with ${SID_COUNT} SID(s): ${sid_list}"

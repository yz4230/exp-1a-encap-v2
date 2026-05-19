#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: sudo scripts/setup_testbed.sh [--reset]

Create or recreate the SRv6 encapsulation testbed:
  ns1:veth12 10.0.12.1/24 -> ns2:veth12 10.0.12.2/24
  ns2:veth23 fc00:23::2/64 -> ns3:veth23 fc00:23::3/64
USAGE
}

if [[ ${EUID} -ne 0 ]]; then
  echo "error: run as root (for example: sudo $0)" >&2
  exit 1
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --reset)
      shift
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

for ns in ns1 ns2 ns3; do
  ip netns del "${ns}" 2>/dev/null || true
done

ip netns add ns1
ip netns add ns2
ip netns add ns3

ip link add veth12-ns1 type veth peer name veth12-ns2
ip link set veth12-ns1 netns ns1
ip link set veth12-ns2 netns ns2
ip -n ns1 link set veth12-ns1 name veth12
ip -n ns2 link set veth12-ns2 name veth12

ip link add veth23-ns2 type veth peer name veth23-ns3
ip link set veth23-ns2 netns ns2
ip link set veth23-ns3 netns ns3
ip -n ns2 link set veth23-ns2 name veth23
ip -n ns3 link set veth23-ns3 name veth23

for ns in ns1 ns2 ns3; do
  ip -n "${ns}" link set lo up
done

for endpoint in "ns1 veth12" "ns2 veth12" "ns2 veth23" "ns3 veth23"; do
  # shellcheck disable=SC2086
  set -- ${endpoint}
  ip -n "$1" link set "$2" mtu 9000
  ip -n "$1" link set "$2" up
  if command -v ethtool >/dev/null 2>&1; then
    ip netns exec "$1" ethtool -K "$2" gro off gso off tso off 2>/dev/null || true
  fi
done

ip -n ns1 addr add 10.0.12.1/24 dev veth12
ip -n ns2 addr add 10.0.12.2/24 dev veth12
ip -n ns2 addr add fc00:23::2/64 dev veth23
ip -n ns3 addr add fc00:23::3/64 dev veth23

ip -n ns1 route replace 198.51.100.100/32 via 10.0.12.2 dev veth12

ip netns exec ns2 sysctl -qw net.ipv4.ip_forward=1
ip netns exec ns2 sysctl -qw net.ipv6.conf.all.forwarding=1
ip netns exec ns2 sysctl -qw net.ipv6.conf.all.seg6_enabled=1
ip netns exec ns2 sysctl -qw net.ipv6.conf.default.seg6_enabled=1
ip netns exec ns2 sysctl -qw net.ipv6.conf.veth23.seg6_enabled=1

# Keep ns3 as a sink. It receives the outer IPv6/SRH packet but does not route it.
ip netns exec ns3 sysctl -qw net.ipv6.conf.all.forwarding=0

echo "testbed ready"

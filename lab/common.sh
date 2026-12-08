# shellcheck shell=bash
# Sourced by every node's start.sh.

wait_ifaces() {            # Containerlab adds data links after the container starts.
  local i n
  for i in "$@"; do
    n=0
    until ip link show "$i" >/dev/null 2>&1; do
      n=$((n + 1)); [ "$n" -gt 240 ] && { echo "timeout waiting for $i" >&2; exit 1; }
      sleep 0.5
    done
  done
}

no_default() {             # eth0 is management only: never a default route through it.
  ip route del default 2>/dev/null || true
}

ready() { touch /tmp/ready; echo "$(hostname) ready"; }

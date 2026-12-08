#!/bin/bash
# impair.sh <iface> <delay_ms> <jitter_ms> <loss_pct>     (runs on isp-a and isp-b)
# Same netem impairment on both directions of one ISP port: egress directly,
# ingress through an IFB device, because tc can only queue on egress.
#   impair.sh eth2 4 1 0      baseline for isp-a's port toward br1
#   impair.sh eth2 4 1 100    blackout
set -euo pipefail
dev="${1:?iface}" delay="${2:?delay_ms}" jitter="${3:?jitter_ms}" loss="${4:?loss_pct}"
ifb="ifb-$dev"
if ! ip link show "$ifb" >/dev/null 2>&1; then
  ip link add "$ifb" type ifb
  ip link set "$ifb" up
  tc qdisc add dev "$dev" handle ffff: ingress
  tc filter add dev "$dev" parent ffff: protocol all prio 1 matchall \
    action mirred egress redirect dev "$ifb"
fi
args=(delay "${delay}ms")
if [ "$jitter" != 0 ]; then args+=("${jitter}ms"); fi
if [ "$loss" != 0 ]; then args+=(loss "${loss}%"); fi
for d in "$dev" "$ifb"; do
  tc qdisc replace dev "$d" root netem "${args[@]}" limit 10000
done
echo "$dev: ${args[*]} (both directions)"

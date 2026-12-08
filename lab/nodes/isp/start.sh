#!/bin/bash
# isp-a / isp-b: a router with three /30s and a WAN emulator on every port.
# LAB_ADDRS   "eth1=198.51.100.1/30 eth2=198.51.100.5/30 eth3=198.51.100.9/30"
# LAB_DELAY   baseline one-way delay per port in ms     LAB_JITTER  baseline jitter in ms
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1 eth2 eth3
no_default
echo 1 > /proc/sys/net/ipv4/ip_forward
for pair in $LAB_ADDRS; do
  ip addr add "${pair#*=}" dev "${pair%%=*}"
  ip link set "${pair%%=*}" up
done
for i in eth1 eth2 eth3; do
  bash /lab/impair.sh "$i" "$LAB_DELAY" "$LAB_JITTER" 0
done
ready
exec sleep infinity

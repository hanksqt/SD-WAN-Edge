#!/bin/bash
# ctl: the SD-WAN controller. Serves build/ctl/intent.yaml (make push) over mutual TLS.
# LAB_CONTROLLER  1 to start the controller (phase 10+)
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1
no_default
ip addr add 10.0.20.10/24 dev eth1 && ip link set eth1 up
ip route add default via 10.0.20.1 dev eth1
ready
[ "${LAB_CONTROLLER:-1}" = 1 ] || exec sleep infinity
exec sdwan controller --intent /lab/ctl/intent.yaml \
  --ca /lab/pki/sdwan-ca.crt --cert /lab/pki/ctl.crt --key /lab/pki/ctl.key \
  --crl /lab/pki/sdwan-ca.crl --listen 0.0.0.0:8443

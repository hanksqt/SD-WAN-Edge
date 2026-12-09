#!/bin/bash
# hub, br1, br2: network, firewall, QoS, IPsec, then the agent.
# Everything site specific comes from /lab/conf (rendered by `sdwan render`).
# LAB_IFACES   data interfaces to wait for, e.g. "eth1 eth2 eth3"
# LAB_IPSEC    1 to start charon (phase 6+)     LAB_AGENT  1 to start the agent (phase 9+)
set -euo pipefail
. /lab/common.sh
# shellcheck disable=SC2086
wait_ifaces $LAB_IFACES
bash /lab/conf/network.sh
nft -f /lab/conf/nftables.nft
bash /lab/conf/qos.sh on

if [ "${LAB_IPSEC:-1}" = 1 ]; then
  cp -r /lab/pki/. /etc/swanctl/              # x509ca/ x509/ private/ x509crl/
  chmod 600 /etc/swanctl/private/*
  cp /lab/conf/swanctl.conf /etc/swanctl/swanctl.conf
  /usr/lib/ipsec/charon &
  until swanctl --stats >/dev/null 2>&1; do sleep 0.2; done
  swanctl --load-all --noprompt
fi
nft delete table inet sdwan_boot                # IKE may reach charon now (nftables.nft)

if [ "${LAB_AGENT:-1}" = 1 ]; then
  mkdir -p /var/lib/sdwan /var/log/sdwan
  sdwan agent --config /lab/conf/agent.json &     # logs go to docker logs
fi

ready
# Exit (and let Containerlab show the node as down) if charon or the agent dies.
if [ "$(jobs -p | wc -l)" -gt 0 ]; then wait -n; else exec sleep infinity; fi

#!/bin/bash
# dc-srv: the applications the branches use.
#   TCP 80 http.server (interactive)   TCP 5201 iperf3 (bulk)   UDP 5004 VoIP receiver
#   The receiver's results are on the management interface, TCP 9102.
# LAB_VOIP  1 to start the VoIP receiver (phase 8+)
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1
no_default
ip addr add 10.0.10.10/24 dev eth1 && ip link set eth1 up
ip route add default via 10.0.10.1 dev eth1
mkdir -p /srv/www && echo "dc-srv" > /srv/www/index.html
iperf3 -s -p 5201 -D
python3 -m http.server 80 --directory /srv/www >/var/log/http.log 2>&1 &
if [ "${LAB_VOIP:-1}" = 1 ]; then
  sdwan voip recv --port 5004 --metrics-port 9102 &
fi
ready
wait -n

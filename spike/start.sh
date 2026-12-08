#!/bin/bash
# Phase 3 spike node: addresses, two VTIs, strongSwan. SPIKE_ROLE is hub or br1.
set -euo pipefail
for i in eth1 eth2; do
  until ip link show "$i" >/dev/null 2>&1; do sleep 0.5; done
done
if [ "$SPIKE_ROLE" = hub ]; then
  me1=192.0.2.1 peer1=192.0.2.2 me2=192.0.2.5 peer2=192.0.2.6 host=1
else
  me1=192.0.2.2 peer1=192.0.2.1 me2=192.0.2.6 peer2=192.0.2.5 host=2
fi
ip route del default 2>/dev/null || true
ip addr add "$me1/30" dev eth1 && ip link set eth1 up
ip addr add "$me2/30" dev eth2 && ip link set eth2 up

vti() {   # vti <name> <local> <remote> <key>
  ip tunnel add "$1" mode vti local "$2" remote "$3" key "$4"
  ip addr add "10.255.$4.$host/30" dev "$1"
  ip link set "$1" mtu 1400 up
  echo 1 > "/proc/sys/net/ipv4/conf/$1/disable_policy"
  echo 0 > "/proc/sys/net/ipv4/conf/$1/rp_filter"
}
vti vti-mpls "$me1" "$peer1" 11
vti vti-inet "$me2" "$peer2" 12

cp -r /lab/pki/. /etc/swanctl/
chmod 600 /etc/swanctl/private/*
cp "/spike/$SPIKE_ROLE.conf" /etc/swanctl/swanctl.conf
/usr/lib/ipsec/charon &
until swanctl --stats >/dev/null 2>&1; do sleep 0.2; done
swanctl --load-all --noprompt
touch /tmp/ready
wait

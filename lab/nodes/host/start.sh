#!/bin/bash
# br1-host / br2-host: one PC on the data VLAN and one phone on the voice VLAN,
# both behind the same 802.1Q trunk.
# LAB_DATA  "10 10.1.10.10/24 10.1.10.1"   (vlan, address, gateway)
# LAB_VOICE "20 10.1.20.10/24 10.1.20.1"
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1
no_default
read -r dv da dg <<< "$LAB_DATA"
read -r vv va vg <<< "$LAB_VOICE"
ip link set eth1 up
ip link add link eth1 name "eth1.$dv" type vlan id "$dv"
ip link add link eth1 name "eth1.$vv" type vlan id "$vv"
ip addr add "$da" dev "eth1.$dv" && ip link set "eth1.$dv" up
ip addr add "$va" dev "eth1.$vv" && ip link set "eth1.$vv" up
ip route add default via "$dg" dev "eth1.$dv"
# Traffic sourced from the phone's address must leave on the voice VLAN (W29).
ip route add default via "$vg" dev "eth1.$vv" table 20
ip rule add from "${va%/*}" lookup 20 pref 100
ready
exec sleep infinity

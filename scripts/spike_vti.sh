#!/usr/bin/env bash
# Phase 3 risk check: route-based IPsec with VTI and strongSwan in containers on WSL.
# Deploys spike/spike.clab.yml, runs 7 checks, destroys it (KEEP=1 keeps it up).
# CLAB is the containerlab command: `containerlab` (clab_admins) or "sudo containerlab".
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE" || exit 2
read -ra clab <<< "${CLAB:-containerlab}"
H=clab-spike-hub B=clab-spike-br1
fails=0
check() { local d="$1"; shift; if "$@" >/dev/null 2>&1; then echo "PASS  $d"; else echo "FAIL  $d"; fails=$((fails + 1)); fi; }
count_pkts() {  # count_pkts <container> <iface> <pcap filter>: packets seen while br1 pings both VTIs
  docker exec "$1" timeout 6 tcpdump -nni "$2" -c 3 "$3" 2>/dev/null > /tmp/spike.cap &
  local pid=$!
  sleep 1
  docker exec "$B" ping -c 4 -i 0.3 -W 1 10.255.11.1 >/dev/null 2>&1
  docker exec "$B" ping -c 4 -i 0.3 -W 1 10.255.12.1 >/dev/null 2>&1
  wait "$pid"
  grep -c . /tmp/spike.cap
}

"${clab[@]}" deploy -t spike/spike.clab.yml --reconfigure >/dev/null || { echo "FAIL  deploy"; exit 2; }
for n in "$H" "$B"; do
  for _ in $(seq 60); do docker exec "$n" test -f /tmp/ready 2>/dev/null && break; sleep 1; done
done
sleep 5   # let br1 initiate both tunnels

check "hub has 2 ESTABLISHED IKE_SAs" sh -c "[ \$(docker exec $H swanctl --list-sas | grep -c ESTABLISHED) -eq 2 ]"
check "hub has 2 INSTALLED CHILD_SAs" sh -c "[ \$(docker exec $H swanctl --list-sas | grep -c INSTALLED) -eq 2 ]"
check "ping over vti-mpls" docker exec "$B" ping -c 3 -W 1 10.255.11.1
check "ping over vti-inet (ESP in UDP)" docker exec "$B" ping -c 3 -W 1 10.255.12.1
esp=$(count_pkts "$H" eth1 'ip proto 50')
nat=$(count_pkts "$H" eth2 'udp port 4500')
check "link 1 carries ESP (IP protocol 50)" test "$esp" -ge 1
check "link 2 carries UDP 4500" test "$nat" -ge 1
check "XFRM policies carry marks 0xb and 0xc" sh -c \
  "docker exec $H ip xfrm policy | grep -q 'mark 0xb/0xffffffff' && docker exec $H ip xfrm policy | grep -q 'mark 0xc/0xffffffff'"

if [ $fails -gt 0 ]; then
  echo "--- hub swanctl --list-sas";  docker exec "$H" swanctl --list-sas
  echo "--- hub charon log (tail)";   docker exec "$H" tail -n 40 /var/log/charon.log
fi
[ "${KEEP:-0}" = 1 ] || "${clab[@]}" destroy -t spike/spike.clab.yml --cleanup >/dev/null
exit $(( fails > 0 ))

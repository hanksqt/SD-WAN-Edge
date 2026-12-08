#!/usr/bin/env bash
# Checks the workstation (WSL2 or Linux) can run the lab. Prints PASS/FAIL per
# check and exits 1 if anything failed. Safe to run as often as you like.
set -uo pipefail

MODULES=(8021q ip_vti esp4 xfrm_user ifb sch_netem sch_htb sch_ingress cls_u32 cls_matchall act_mirred nft_ct)
fails=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; [ -n "${2:-}" ] && echo "      hint: $2"; fails=$((fails + 1)); }

# 1. Kernel
kver="$(uname -r)"
major="${kver%%.*}"; rest="${kver#*.}"; minor="${rest%%.*}"
if [ "$major" -gt 6 ] || { [ "$major" -eq 6 ] && [ "$minor" -ge 6 ]; }; then
  pass "kernel $kver"
elif grep -qi microsoft /proc/version; then
  fail "kernel $kver is older than 6.6" "run 'wsl --update' in PowerShell, then 'wsl --shutdown'"
else
  echo "WARN  kernel $kver is older than 6.6 (fine on real Linux if the modules below load)"
fi

# 2. Kernel modules (containers can't load modules themselves). Only the ones
# not loaded yet go to sudo, so after the first run this needs no password.
missing=()
for m in "${MODULES[@]}"; do [ -d "/sys/module/$m" ] || missing+=("$m"); done
if [ "${#missing[@]}" -eq 0 ] || sudo modprobe -a "${missing[@]}" 2>/dev/null; then
  pass "kernel modules: ${MODULES[*]}"
else
  fail "could not load: ${missing[*]}" "wsl --update (WSL 2.3.11+ ships loadable modules)"
fi

# 3. Docker without sudo
if docker info >/dev/null 2>&1; then pass "docker works without sudo"
else fail "docker info failed" "sudo usermod -aG docker \$USER, then 'wsl --shutdown' and reopen"; fi

# 4. Containerlab, without sudo (the Makefile runs $(CLAB), default `containerlab`)
if clab_v="$(containerlab version 2>/dev/null | awk '/version:/ {print $2; exit}')" && [ -n "$clab_v" ]; then
  if containerlab inspect --all >/dev/null 2>&1; then pass "containerlab $clab_v (no sudo needed)"
  else fail "containerlab $clab_v needs sudo" "sudo usermod -aG clab_admins \$USER and reopen WSL, or use make CLAB='sudo containerlab'"; fi
else
  fail "containerlab not found" "curl -sL https://containerlab.dev/setup | sudo -E bash -s \"all\""
fi

# 5. Python 3.13 through uv
if uv run --no-project --python 3.13 python -c 'import sys; assert sys.version_info >= (3, 13)' 2>/dev/null; then
  pass "python 3.13 (uv)"
else
  fail "python 3.13 not available through uv" "uv python install 3.13"
fi

# 6. OpenSSL 3
if openssl version 2>/dev/null | grep -q '^OpenSSL 3'; then pass "$(openssl version | cut -d' ' -f1,2)"
else fail "openssl 3.x not found" "sudo apt install openssl"; fi

# 7. Repo is on the Linux filesystem
case "$(pwd)" in
  /mnt/*) fail "repo is under $(pwd)" "clone it into ~/code instead of /mnt/c" ;;
  *) pass "repo path $(pwd)" ;;
esac

# 8. Clock (WSL drifts after sleep, and certificates care)
remote="$(curl -sI https://github.com 2>/dev/null | awk -F': ' 'tolower($1)=="date" {print $2}' | tr -d '\r')"
if [ -n "$remote" ]; then
  skew=$(( $(date +%s) - $(date -d "$remote" +%s) ))
  if [ "${skew#-}" -le 60 ]; then pass "clock skew ${skew}s"
  else fail "clock is off by ${skew}s" "'wsl --shutdown' and reopen, or 'sudo hwclock -s'"; fi
else
  echo "WARN  could not reach github.com to check the clock"
fi

exit $(( fails > 0 ))

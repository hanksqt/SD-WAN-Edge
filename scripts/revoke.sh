#!/usr/bin/env bash
# revoke.sh <device> [reason]    e.g. revoke.sh br2 keyCompromise
# Revokes a device certificate, re-issues the CRL, stages it for every edge, and
# if the lab is running, loads it into charon on each edge.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PKI_OUT="${PKI_OUT:-$HERE/pki/out}" SAN="DNS:unused.invalid"
CNF="$HERE/pki/openssl/ca.cnf"
NAME="${1:?usage: revoke.sh <device> [reason]}"; REASON="${2:-keyCompromise}"
openssl ca -config "$CNF" -name ca_sdwan -revoke "$PKI_OUT/certs/$NAME.crt" -crl_reason "$REASON" 2>/dev/null
openssl ca -config "$CNF" -name ca_sdwan -gencrl -out "$PKI_OUT/sdwan-ca.crl.pem" 2>/dev/null
for n in hub br1 br2; do
  if [[ -d "$HERE/build/pki/$n/x509crl" ]]; then
    cp "$PKI_OUT/sdwan-ca.crl.pem" "$HERE/build/pki/$n/x509crl/sdwan-ca.crl"
  fi
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "clab-sdwan-$n"; then
    # Flush charon's cache too: it holds the last CRL it checked against and uses that
    # one first while it's still valid, so a freshly loaded CRL would be ignored.
    docker exec "clab-sdwan-$n" sh -c 'cp /lab/pki/x509crl/sdwan-ca.crl /etc/swanctl/x509crl/ && swanctl --load-creds --noprompt && swanctl --flush-certs --type x509_crl'
  fi
done
# The controller re-reads its CRL when the file changes; no restart needed.
if [[ -d "$HERE/build/pki/ctl" ]]; then
  cp "$PKI_OUT/sdwan-ca.crl.pem" "$HERE/build/pki/ctl/sdwan-ca.crl"
fi
echo "revoked $NAME ($REASON)"

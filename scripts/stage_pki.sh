#!/usr/bin/env bash
# Copies only what each node needs into build/pki/<node>/ in the layout the
# node expects. Edges get swanctl's directory layout so start.sh can copy it
# straight into /etc/swanctl.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${PKI_OUT:-$HERE/pki/out}"
B="$HERE/build/pki"
rm -rf "$B"
for n in hub br1 br2; do
  mkdir -p "$B/$n/x509ca" "$B/$n/x509" "$B/$n/private" "$B/$n/x509crl"
  cp "$OUT/sdwan-ca.crt"          "$B/$n/x509ca/"
  cp "$OUT/certs/$n.crt"          "$B/$n/x509/"
  cp "$OUT/private/$n.key"        "$B/$n/private/"
  cp "$OUT/sdwan-ca.crl.pem"      "$B/$n/x509crl/sdwan-ca.crl"
done
mkdir -p "$B/ctl"
cp "$OUT/sdwan-ca.crt" "$OUT/certs/ctl.crt" "$OUT/private/ctl.key" "$B/ctl/"
cp "$OUT/sdwan-ca.crl.pem" "$B/ctl/sdwan-ca.crl"
chmod -R go-rwx "$B"
echo "staged: $(find "$B" -type f | wc -l) files"

#!/usr/bin/env bash
# Builds the SD-WAN lab PKI from nothing into $PKI_OUT:
#   SD-WAN Lab CA (self-signed, pathlen 0)
#   hub, br1, br2  edge router identities for IKEv2 (and mTLS to the controller)
#   ctl            controller server certificate
# Private keys land in $PKI_OUT/private, which is gitignored.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PKI_OUT="${PKI_OUT:-$HERE/pki/out}"
CNF="$HERE/pki/openssl/ca.cnf"
export SAN="DNS:placeholder.invalid"   # ca.cnf references $ENV::SAN

rm -rf "$PKI_OUT"
mkdir -p "$PKI_OUT/private" "$PKI_OUT/csr" "$PKI_OUT/certs" "$PKI_OUT/ca/newcerts"
chmod 700 "$PKI_OUT/private"
: > "$PKI_OUT/ca/index.txt"
echo 1000 > "$PKI_OUT/ca/serial"
echo 1000 > "$PKI_OUT/ca/crlnumber"

newkey() {                      # newkey <name>  -> private/<name>.key (EC P-256)
  openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 \
    -out "$PKI_OUT/private/$1.key" 2>/dev/null
  chmod 600 "$PKI_OUT/private/$1.key"
}

# ---- Root CA ----------------------------------------------------------------
newkey sdwan-ca
openssl req -new -config "$CNF" -key "$PKI_OUT/private/sdwan-ca.key" \
  -subj "/O=SD-WAN Lab/CN=SD-WAN Lab CA" -out "$PKI_OUT/csr/sdwan-ca.csr"
openssl ca -config "$CNF" -name ca_sdwan -batch -notext -preserveDN -selfsign \
  -keyfile "$PKI_OUT/private/sdwan-ca.key" -extensions ext_root \
  -startdate 20250101000000Z -enddate 20350101000000Z \
  -in "$PKI_OUT/csr/sdwan-ca.csr" -out "$PKI_OUT/sdwan-ca.crt" 2>/dev/null

# ---- Device identities ------------------------------------------------------
device() {                      # device <name> <SAN>
  newkey "$1"
  openssl req -new -config "$CNF" -key "$PKI_OUT/private/$1.key" \
    -subj "/O=SD-WAN Lab/CN=$1.sdwan.test" -out "$PKI_OUT/csr/$1.csr"
  SAN="$2" openssl ca -config "$CNF" -name ca_sdwan -batch -notext -preserveDN \
    -extensions ext_device -days 365 \
    -in "$PKI_OUT/csr/$1.csr" -out "$PKI_OUT/certs/$1.crt" 2>/dev/null
}

device hub "DNS:hub.sdwan.test"
device br1 "DNS:br1.sdwan.test"
device br2 "DNS:br2.sdwan.test"
device ctl "DNS:ctl.sdwan.test"

# ---- Empty CRL to start with (revoke.sh re-issues it) -----------------------
openssl ca -config "$CNF" -name ca_sdwan -gencrl -out "$PKI_OUT/sdwan-ca.crl.pem" 2>/dev/null

echo "PKI built in $PKI_OUT"

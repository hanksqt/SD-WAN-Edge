#!/usr/bin/env bash
# openssl assertions on the built and staged PKI. Prints PASS/FAIL, exits 1 on any FAIL.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${PKI_OUT:-$HERE/pki/out}"
B="$HERE/build/pki"
fails=0
check() {   # check "<description>" <command...>
  local d="$1"; shift
  if "$@" >/dev/null 2>&1; then echo "PASS  $d"; else echo "FAIL  $d"; fails=$((fails + 1)); fi
}

CA="$OUT/sdwan-ca.crt"
check "CA is CA:TRUE, pathlen:0" sh -c "openssl x509 -in '$CA' -noout -ext basicConstraints | grep -q 'CA:TRUE, pathlen:0'"
check "CA key usage is keyCertSign, cRLSign" sh -c "openssl x509 -in '$CA' -noout -ext keyUsage | grep -q 'Certificate Sign, CRL Sign'"
for n in hub br1 br2 ctl; do
  c="$OUT/certs/$n.crt"
  check "$n verifies against the CA" openssl verify -CAfile "$CA" "$c"
  check "$n SAN is DNS:$n.sdwan.test" sh -c "openssl x509 -in '$c' -noout -ext subjectAltName | grep -q 'DNS:$n.sdwan.test'"
  check "$n is an EC P-256 key" sh -c "openssl x509 -in '$c' -noout -text | grep -q 'NIST CURVE: P-256'"
  check "$n has serverAuth and clientAuth" sh -c "openssl x509 -in '$c' -noout -ext extendedKeyUsage | grep -q 'Server Authentication, TLS Web Client Authentication'"
  check "$n key matches its cert" sh -c "[ \"\$(openssl x509 -in '$c' -noout -pubkey)\" = \"\$(openssl pkey -in '$OUT/private/$n.key' -pubout)\" ]"
done
check "CRL is signed by the CA" openssl crl -in "$OUT/sdwan-ca.crl.pem" -CAfile "$CA" -noout
for n in hub br1 br2; do
  check "$n staged in swanctl layout" test -f "$B/$n/x509ca/sdwan-ca.crt" -a -f "$B/$n/x509/$n.crt" -a -f "$B/$n/private/$n.key" -a -f "$B/$n/x509crl/sdwan-ca.crl"
done
check "ctl staged" test -f "$B/ctl/ctl.crt" -a -f "$B/ctl/ctl.key" -a -f "$B/ctl/sdwan-ca.crt" -a -f "$B/ctl/sdwan-ca.crl"
check "no key is readable by group or others" sh -c "[ -z \"\$(find '$B' '$OUT/private' -type f -name '*.key' -perm /077)\" ]"
exit $(( fails > 0 ))

# Edge routers (hub, br1, br2): node image plus strongSwan 5.9.13 from Ubuntu 24.04.
#   strongswan-swanctl              swanctl and the vici plugin
#   strongswan-charon               /usr/lib/ipsec/charon (no systemd in a container)
#   libstrongswan-standard-plugins  gcm (AES-GCM), openssl (ECDSA, ECP groups), aesni
# connmark is in the standard plugins and loads by default; it isn't needed (W3).
FROM sdwanlab/node:latest
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      strongswan-swanctl strongswan-charon libstrongswan-standard-plugins \
 && rm -rf /var/lib/apt/lists/* \
 && sed -i 's/^\(\s*load\s*=\s*\)yes/\1no/' /etc/strongswan.d/charon/connmark.conf
CMD ["sleep", "infinity"]

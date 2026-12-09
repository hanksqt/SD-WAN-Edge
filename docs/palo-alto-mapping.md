# Palo Alto PAN-OS mapping

How each piece of this lab lines up with PAN-OS SD-WAN, for anyone who knows the firewall side better than strongSwan. I checked the SD-WAN object names against Palo Alto's current docs (links at the bottom); the IPsec rows are everyday PAN-OS.

| PAN-OS concept | In this lab |
|---|---|
| IKE Gateway | One swanctl connection (`local_addrs`, `remote_addrs`, identities) |
| IKE Crypto Profile | `proposals = aes256gcm16-prfsha384-ecp384` |
| IPSec Crypto Profile, including its DH group for PFS | `esp_proposals = aes256gcm16-ecp384` |
| Tunnel interface (tunnel.1) | A VTI (`vti-mpls`, `vti-inet`) |
| Proxy IDs | Traffic selectors, 0.0.0.0/0 both sides, like a route-based tunnel with no proxy IDs |
| Tunnel Monitor and its monitor profile | The SLA probes and the agent's down detection |
| SD-WAN Path Quality Profile (latency, jitter, packet loss) | `sla_classes` |
| SD-WAN Traffic Distribution Profile, Top Down Priority | `prefer` and `decide()` |
| SD-WAN Interface Profile and its Link Tags | `transports` (mpls, inet) |
| SD-WAN policy rule (App-ID based) | `app_classes.match` (ports and zones here, no App-ID) |
| Policy Based Forwarding | `ip rule fwmark` plus one routing table per class |
| QoS Profile and QoS policy | HTB classes matched on DSCP |
| Certificate Profile (CRL, OCSP) | `revocation = relaxed` with the CRL in `/etc/swanctl/x509crl` |
| Panorama with the SD-WAN plugin | `intent.yaml`, `sdwan render` and the controller |
| Interface Management Profile, Zone Protection | The nftables input chain |

The closest match is Top Down Priority. PAN-OS walks the Link Tags in order and takes the first link that meets the Path Quality Profile, which is what `decide()` does with `prefer`. Two differences worth knowing:

1. Failback. The lab waits for 30 s of clean probes before it moves voice back to a recovered link, so voice can't flap between two marginal ones. I didn't check how each PAN-OS release handles failback, so don't read this row as the same behaviour.
2. App-ID classifies by application. The lab only has ports and VLANs, which is why the edge rewrites DSCP at the LAN edge as a trust boundary.

## Sources

- [Define Path Selection for SD-WAN Traffic](https://docs.paloaltonetworks.com/sd-wan/administration/enable-sd-wan-without-auto-vpn/manage-sd-wan-link-failovers/define-path-selection-for-sd-wan-traffic)
- [Objects > SD-WAN Link Management > Traffic Distribution Profile](https://docs.paloaltonetworks.com/pan-os/11-0/pan-os-web-interface-help/objects/objects-sd-wan-link-management/objects-sd-wan-link-management-traffic-distribution-profile)
- [Network > Network Profiles > SD-WAN Interface Profile](https://docs.paloaltonetworks.com/pan-os/10-2/pan-os-web-interface-help/network/network-network-profiles/network-network-profiles-sd-wan-interface-profile)

# Cisco Catalyst SD-WAN mapping

How this lab lines up with Cisco Catalyst SD-WAN. Since 20.12 and IOS XE 17.12, Cisco calls vManage, vSmart and vBond the SD-WAN Manager, Controller and Validator, so I use the new names. Checked against Cisco's docs (links at the bottom).

| Catalyst SD-WAN concept | In this lab |
|---|---|
| SD-WAN Manager (vManage) | `intent.yaml`, `sdwan render`, `make push` |
| SD-WAN Controller (vSmart) | `ctl`, policy distribution only (no OMP routes) |
| SD-WAN Validator (vBond), PnP and ZTP | The PKI plus an offline render (no orchestration here) |
| WAN Edge (cEdge) | hub, br1, br2 |
| TLOC (system IP, color, encapsulation) | (site, transport, `encap`) |
| Colors (mpls, biz-internet, public-internet) | Transport names |
| BFD on every tunnel | The SLA probes |
| App-aware routing policy and SLA classes | `app_classes` and `sla_classes` |
| Centralized data policy | The nftables classify chain |
| OMP | Not built: prefixes come from the intent |
| Control connections over DTLS or TLS with device certificates | Mutual TLS to the controller with the device certificate |
| Data plane IPsec, keys distributed through OMP | IKEv2 between the edges |
| Hub and spoke topology policy | `peers_of()`: branches only peer with the hub |

## Where they differ

**Probe timing.** Catalyst SD-WAN's BFD defaults are a 1000 ms hello and a multiplier of 7 per color, so a dead tunnel takes about 7 s to declare. The lab probes every 200 ms and declares a path down after 5 lost probes, which measured 1.8 to 2.2 s. App-aware routing then averages loss and latency over a poll interval (Cisco's article gives 10 minutes, times a multiplier of 6), which is much slower than the lab's 5 s window. The lab is tuned for demos, Cisco for thousands of tunnels.

**Keys.** Cisco took IKE out of the SD-WAN data plane. Each edge generates its IPsec keys and advertises them through OMP to the controllers, which pass them to its peers. That scales better than a full mesh of IKE negotiations. The lab uses plain IKEv2 with certificates between each branch and the hub, which is what you'd see on tunnels to non-SD-WAN devices.

**Routing.** OMP carries prefixes, TLOCs and policy. The lab leaves routing out on purpose: every prefix comes from the intent, and the controller only hands out the app-route policy.

## Sources

- [Cisco SD-WAN Terminology](https://www.cisco.com/c/en/us/td/docs/routers/sdwan/terminology/sd-wan-terminologies.html)
- [Understand BFD protocol relationship with app-route](https://cisco.com/c/en/us/support/docs/routers/sd-wan/221604-understand-bfd-protocol-relationship-wit.html)
- [BFD feature template defaults (Network as Code)](https://netascode.cisco.com/docs/data_models/sdwan/edge_feature_templates/bfd/)
- [Traditional IPsec versus Cisco SD-WAN IPsec](https://community.cisco.com/t5/networking-blogs/traditional-ipsec-versus-cisco-sd-wan-ipsec/ba-p/4453224)

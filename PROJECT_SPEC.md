# PROJECT_SPEC.md: SD-WAN Edge

Repo name: `SD-WAN-Edge` (github.com/hanksqt/SD-WAN-Edge; Python package `sdwan`, Containerlab lab name `sdwan`)
Owner: Hank Shih (github.com/hanksqt)
Spec date: 2026-12-08
Target effort: about 110 hours, so 10 to 11 weeks at 10 to 12 hours a week (phase 11, Prometheus and Grafana, is optional and saves 6 hours)

## 0. How to use this document

This file is the single source of truth for the build. Claude Code should be able to build the whole repo from it with no other context. Work the phases in section 4 in order, and do not start a phase until the previous phase's acceptance check passes.

Rules for whoever builds this (you or Claude Code):

1. Every phase ends with a command that prints PASS or exits non-zero. A phase is done only when that command passes.
2. Where this spec shows a whole file, start from it as is: every one was written and checked while writing the spec, and section 0.1 says which ones actually ran. Where it describes a module instead, Claude Code writes it from the description.
3. Never commit a private key. Everything under `pki/out/` and `build/` is generated and gitignored. CI rebuilds the PKI on every run.
4. Keep the repo in the WSL filesystem (`~/code/SD-WAN-Edge`), never under `/mnt/c`.
5. Read section 2.12 (watch-outs) before phase 3 and again before phase 9. Most of the hours you could lose in this lab are listed there.
6. When this spec and reality disagree, trust reality, fix the code, and update the spec in the same commit.

### 0.1 What was actually tested while writing this spec

My workspace can't create network namespaces or load IPsec state, so nothing that needs the kernel's networking was run. Here is the honest split:

| Piece | Status | What was run |
|---|---|---|
| PKI scripts (`ca.cnf`, `build_pki.sh`, `stage_pki.sh`, `revoke.sh`, `check_pki.sh`) | Tested | Built the CA and 4 device certs, 28 openssl assertions pass, revoked br2 and confirmed `openssl verify -crl_check` rejects it (error 23) while br1 passes |
| Intent, lint and render | Tested | The intent in phase 4 lints clean, renders the 15 files, and the br1 outputs printed in phase 4 are those files. The rendered shell scripts pass shellcheck. Policy versions `cff62cd70e29` and `ba167990388b` computed from it |
| Path selection (`decide.py`) and probe statistics (`stats.py`) | Tested | Unit tests: initial choice, hard down, brownout with consecutive violations, reset on a good sample, preempt hold-down, preempt clock restart, best of the worst, nothing up |
| SLA probe wire format and per-tunnel bookkeeping (`probe.py`) | Tested | Loopback round trip, timeout, late and stray replies, garbage rejection |
| Agent decision round with a fake route runner | Simulated | Warm-up, first programming, blackout failover, fail closed when both paths die, a policy push following the preempt rule. The `/state`, decision log and metrics examples in phase 9 come from this run |
| Controller over mutual TLS (`controller.py`) | Tested | Own site 200 with ETag, 304 on a repeat, other site 403, br2 rejected after revocation with no restart, broken YAML and a lint error keep the last good policy |
| VoIP stream statistics and MOS | Tested | Loss, longest gap, duplicates, latency, jitter; MOS values checked |
| strongSwan option names and defaults | Checked against the docs | The `swanctl.conf(5)`, `strongswan.conf(5)` and `swanctl(8)` man pages from Ubuntu 24.04's strongSwan 5.9.13 packages, and strongSwan's route-based VPN page. Which plugin ships in which package was read from the `.deb` files |
| WSL kernel features (VTI, ESP, AES-GCM, IFB, netem, HTB, u32, VLAN, nftables) | Checked | Microsoft's WSL 6.6.107.1 kernel config, then the build workstation's running 6.18.58.1 kernel (`/proc/config.gz` and `modules.dep`): every module in W1 is there as a loadable module, nft `exthdr`, `rt` and `objref` are built in, still no XFRM interfaces and no ChaCha20-Poly1305 |
| Phase 13 lab CI: lab-ci.yml from section 5.4, with containerlab pinned, the slow group moved before break (B01 would break its resets) and a separate table of recorded values in the report. First run green: every base check, 14 of 14 core, 6 of 6 break, 11.5 minutes on a free runner. `make all` from a destroyed lab also passes on the workstation | Tested | lab-ci run 48205950961 (core and break); run 48208165442 (workflow_dispatch with slow: all 22 pass in 24 minutes, B06 dpd_s 158.33, L01 MOS 4.36). The scheduled nightly runs at 07:23 UTC |
| Phase 14 docs: README from 6.1, architecture, scenarios, decisions, vendor mappings checked against Cisco and Palo Alto docs, the S07 dashboard capture. Interview notes, resume bullets and the fresh clone test are Hank's | Written | `README.md`, `docs/` |
| Phase 12 scenarios: S13, S14, the whole break group (B01 to B05, B07) and the slow group (B06, L01) pass; B06 probe_s 2.13, dpd_s 170.72; L01 0.63% loss, longest gap 2.08 s, MOS 4.36 | Tested | `make scenarios ONLY=S13,S14`, `make break`, `make slow` |
| Phase 11 Prometheus and Grafana: 3 targets up, every panel answers, the voice path panel shows S07's switch and the return | Tested | `make obs`, `make scenarios ONLY=S07`, the dashboard at localhost:3000 |
| Phase 10 controller: B03 and B04 pass; the controller tests run over real mutual TLS with the phase 2 PKI, revocation included | Tested | `make scenarios GROUP=break ONLY=B03,B04`, `pytest -m openssl` |
| Phase 9 agent: S04 and S06 to S12 pass; failover 1.83 to 2.24 s, brownout 4.88 and 4.98 s, preempt 35.96 and 36.97 s | Tested | `make scenarios ONLY=S04,S06,S07,S08,S09,S10,S11,S12` on the build workstation |
| Phase 8 VoIP tool and runner: S01, S02, S03, S05 and S06's route checks, a 30 s stream at 0% loss, 8.2 ms, MOS 4.4 | Tested | `make scenarios ONLY=S01,S02,S03,S05` on the build workstation |
| Phase 5 and 6 base checks: underlay, ike, overlay | Tested | `sdwan lab check underlay`, `ike` and `overlay` all PASS on the build workstation, both transports, both branches |
| Topology, Makefile, workflows, scenarios file | Checked | YAML parses, the 10 links and 9 management IPs match the tables in section 2.3, every address in the intent appears in the tables, `make -n` runs every target |
| Phase 3 spike: VTI plus strongSwan in containers on WSL, plain ESP and ESP in UDP | Tested | `make spike` 7 of 7 PASS on the build workstation (WSL 6.18.58.1, Containerlab 0.77.0). See `docs/decisions.md` |
| Containerlab deploy of the full lab, nftables, tc, impairments, the agent on real tunnels, Prometheus and Grafana | Not tested | Expect to debug here. Phase 3 is a spike that proves the riskiest part (VTI plus strongSwan in containers on WSL) before you build on it |

Anything not tested is marked "(not tested)" where it appears.

## 1. Goal, problem statement, scope and non goals

### 1.1 Goal

Build an SD-WAN from open source parts and prove it in CI. A hub and two branches connect over two independent underlay transports (a private "MPLS" carrier and a broadband "internet" carrier). Each transport carries its own route-based IPsec tunnel (IKEv2, certificate auth, VTI). An agent on every edge router measures each tunnel with SLA probes, latency, jitter and loss, and steers each application class onto the path that meets its SLA. A central controller hands out the policy over mutual TLS. QoS on the WAN keeps voice clean under congestion. A failure injector breaks the underlay on purpose, and the lab proves the edges react the way the policy says.

### 1.2 Problem statement

Branch offices run on two or more WAN links because one isn't reliable enough. Classic routing only reacts when a link is completely dead (a blackout). Most real WAN pain is a brownout: the link stays up but drops 5% of packets or adds 80 ms of jitter, and voice calls fall apart while every routing protocol says the path is fine. SD-WAN solves this by measuring every path continuously and moving each application to a path that meets that application's needs, with encryption over every transport and policy set in one place.

Who has this problem: network teams running branch WANs (Cisco Catalyst SD-WAN, Palo Alto Prisma SD-WAN, Fortinet SD-WAN, VeloCloud), and NOC teams who get the "calls are choppy at the Kanata branch" ticket.

### 1.3 Scope

1. Five routers in containers: a hub, two branches, and two ISP routers that also emulate the WAN (delay, jitter, loss, blackout).
2. A one-tier PKI for device identities, reusing the OpenSSL pattern from the PKI lab.
3. Route-based IPsec: strongSwan IKEv2 with ECDSA certificates, AES-GCM, PFS on rekey, Linux VTI devices keyed by mark. ESP on the MPLS transport, ESP in UDP 4500 (NAT-T style) on the internet transport.
4. Intent as code: one `intent.yaml` describes sites, transports, classes, SLAs and QoS. `sdwan render` turns it into every edge's bootstrap config (zero-touch provisioning, done offline).
5. Branch LANs with two VLANs (data and voice), classification and DSCP re-marking at the trust boundary, policy routing per class.
6. An edge agent: SLA probes, sliding-window statistics, per-class path selection with hysteresis and preempt hold-down, route programming, Prometheus metrics, and a decision log.
7. A controller that serves per-site policy over mutual TLS, so a policy change reaches every edge without a redeploy, and edges keep their last policy when it's down.
8. WAN QoS: HTB shaping to the circuit rate with a policed priority queue for voice, matched on the outer header's DSCP.
9. A VoIP stream simulator with loss, jitter, one-way latency and a MOS estimate.
10. Observability: Prometheus and a Grafana dashboard (optional phase).
11. A scenario runner that proves blackout failover, brownout steering, preempt, flap dampening, QoS under congestion, fail-closed, certificate revocation, proposal mismatch, controller outage and hitless rekey.

### 1.4 Non goals

1. No dynamic routing protocol. Prefixes come from the intent file, not OSPF, BGP or an OMP-like protocol. Routing protocols are already covered by Routing-Lab-as-Code, and keeping them out makes every path decision the agent's.
2. No direct branch-to-branch tunnels. Branch-to-branch traffic goes through the hub (hub and spoke). Dynamic spoke-to-spoke (like DMVPN phase 3) is a stretch goal.
3. No real NAT device in the underlay. The internet transport forces UDP encapsulation instead (`encap = yes`), which puts the same packets on the wire as NAT-T. NAT traversal through a real NAT box with VTI is not tested anywhere, so it's left out.
4. No dual hub. One hub is a single point of failure, and that is written down as a known limit.
5. No IPv6.
6. No commercial images (no vEdge, ION or FortiGate VMs). Appendix B maps the lab to those products.

## 2. Architecture

### 2.1 Component overview

```
                              Windows 11 laptop
 +--------------------------------------------------------------------------+
 |  WSL2 Ubuntu 24.04 (kernel 6.6.x)                                         |
 |                                                                          |
 |  sdwan/intent.yaml --sdwan render--> build/<node>/{swanctl.conf,          |
 |                                       network.sh, nftables.nft, qos.sh,  |
 |                                       agent.json}                         |
 |  scripts/build_pki.sh -----------> pki/out/ --stage--> build/pki/<node>/  |
 |  make images ---------------------> sdwanlab/node, sdwanlab/edge          |
 |                                                                          |
 |  Docker Engine + Containerlab 0.83 --- deploys sdwan.clab.yml             |
 |                                                                          |
 |  .venv/bin/sdwan lab ...   (docker exec + HTTP to agents over mgmt:       |
 |                             wait, checks, impair, traffic, scenarios)     |
 |  Browser -> http://localhost:3000 (Grafana, optional)                     |
 +--------------------------------------------------------------------------+
```

Inside each edge router (hub, br1, br2):

```
   LAN (VLANs)            nftables                 policy routing              WAN
 eth1.10 data  --+   classify: mark + DSCP   ip rule fwmark -> table 110..140    eth2 (mpls)
 eth1.20 voice --+-> (trust boundary)     -> route <remote> dev vti-mpls|inet -> eth3 (inet)
                                                  |                 ^
                                                  v                 |
                                          VTI (key = SA mark)   HTB shaper on eth2/eth3
                                          strongSwan IKEv2      (matches outer DSCP)
                                                  ^
           sdwan agent: probes every tunnel, decides per class, rewrites the class tables,
           polls the controller (mTLS), serves /metrics and /state on :9101 (mgmt only)
```

The Python package `sdwan` has these parts:

| Module | Runs where | Job |
|---|---|---|
| `sdwan.intent` | laptop, CI | Load and lint `intent.yaml` |
| `sdwan.render` | laptop, CI | Render every edge's bootstrap files (golden-file tested) |
| `sdwan.agent` | hub, br1, br2 | Probes, statistics, decisions, route programming, metrics, policy polling |
| `sdwan.controller` | ctl | Serve per-site policy over mutual TLS, reload on intent change |
| `sdwan.voip` | branch hosts, dc-srv | VoIP-like stream sender and receiver with MOS |
| `sdwan.labctl` | laptop, CI | Wait, checks, impairments, traffic, scenario runner, reports |

### 2.2 Network topology

```
    +--------------------------------------------+  +--------------------------+
    | dc-srv  eth1 10.0.10.10/24                 |  | ctl  eth1 10.0.20.10/24  |
    | http :80, iperf3 :5201,                    |  | controller :8443         |
    | voip receiver :5004 (UDP)                  |  | (mutual TLS)             |
    +---------+----------------------------------+  +-----+--------------------+
         eth1 |                                      eth1 |
              |                                           |
         eth1 |                                      eth4 |
    +---------+-------------------------------------------+--------------------+
    | hub  eth1 10.0.10.1/24 (dc-srv)       eth4 10.0.20.1/24 (ctl)            |
    |      eth2 198.51.100.2/30 (mpls)      eth3 203.0.113.2/30 (inet)         |
    |      vti-br1-mpls 10.255.11.1/30 k11  vti-br1-inet 10.255.12.1/30 k12    |
    |      vti-br2-mpls 10.255.21.1/30 k21  vti-br2-inet 10.255.22.1/30 k22    |
    +------------------+--------------------------------------+----------------+
                  eth2 |                                 eth3 |
                       |                                      |
                  eth1 |                                 eth1 |
        +--------------+--------------+        +--------------+--------------+
        | isp-a  "MPLS" carrier       |        | isp-b  "internet" carrier   |
        | eth1 198.51.100.1/30 hub    |        | eth1 203.0.113.1/30  hub    |
        | eth2 198.51.100.5/30 br1    |        | eth2 203.0.113.5/30  br1    |
        | eth3 198.51.100.9/30 br2    |        | eth3 203.0.113.9/30  br2    |
        | netem 4 ms +/-1 ms/hop      |        | netem 10 ms +/-3 ms/hop     |
        +----+-------------------+----+        +----+-------------------+----+
        eth2 |              eth3 |             eth2 |              eth3 |
             |                   |                  |                   |
             |                   +---------+        |                   |
             |            +----------------|--------+                   |
             |            |                |                            |
        eth2 |       eth3 |           eth2 |                       eth3 |
   +---------+------------+--------+  +----+----------------------------+------+
   | br1  eth2 198.51.100.6/30     |  | br2  eth2 198.51.100.10/30             |
   |      eth3 203.0.113.6/30      |  |      eth3 203.0.113.10/30              |
   | vti-mpls 10.255.11.2/30 k11   |  | vti-mpls 10.255.21.2/30 k21            |
   | vti-inet 10.255.12.2/30 k12   |  | vti-inet 10.255.22.2/30 k22            |
   | eth1.10 10.1.10.1/24 VLAN 10  |  | eth1.10 10.2.10.1/24 VLAN 10           |
   | eth1.20 10.1.20.1/24 VLAN 20  |  | eth1.20 10.2.20.1/24 VLAN 20           |
   +---------+---------------------+  +-------------------+--------------------+
        eth1 |                                       eth1 |
             | 802.1Q trunk V10, V20                      | 802.1Q trunk V10, V20
        eth1 |                                       eth1 |
   +---------+---------------------+  +-------------------+--------------------+
   | br1-host                      |  | br2-host                               |
   | eth1.10 10.1.10.10/24 data    |  | eth1.10 10.2.10.10/24 data             |
   | eth1.20 10.1.20.10/24 voice   |  | eth1.20 10.2.20.10/24 voice            |
   +-------------------------------+  +----------------------------------------+

 Tunnels: each branch's vti-mpls rides eth2 through isp-a and vti-inet rides eth3 through
 isp-b. They end on the hub's matching vti-<site>-<transport>. Four IPsec tunnels in total.
 Out of band: every node also has eth0 on the Containerlab management network 172.20.24.0/24.
 Optional (phase 11): prometheus (172.20.24.100) and grafana (172.20.24.101) are started
 with `make obs` on that same network and live only there. Data-plane nodes delete the
 eth0 default route at boot, so lab traffic never touches eth0.
```

### 2.3 Nodes, interfaces, IPs, VLANs, ASNs and roles

There is no BGP or OSPF in this lab, on purpose. Every node routes statically or through the agent's policy tables, so the ASN column is "none" throughout.

| Node | Image | Interface | Peer | IP address | VLAN | ASN | Role |
|---|---|---|---|---|---|---|---|
| hub | sdwanlab/edge | eth1 | dc-srv:eth1 | 10.0.10.1/24 | untagged | none | DC server LAN gateway |
| hub | sdwanlab/edge | eth2 | isp-a:eth1 | 198.51.100.2/30 | untagged | none | WAN, mpls transport |
| hub | sdwanlab/edge | eth3 | isp-b:eth1 | 203.0.113.2/30 | untagged | none | WAN, inet transport |
| hub | sdwanlab/edge | eth4 | ctl:eth1 | 10.0.20.1/24 | untagged | none | DC management LAN gateway |
| hub | sdwanlab/edge | vti-br1-mpls | br1:vti-mpls (IPsec over eth2) | 10.255.11.1/30 | n/a | none | Tunnel to br1 over mpls, key 11 |
| hub | sdwanlab/edge | vti-br1-inet | br1:vti-inet (IPsec over eth3) | 10.255.12.1/30 | n/a | none | Tunnel to br1 over inet, key 12 |
| hub | sdwanlab/edge | vti-br2-mpls | br2:vti-mpls (IPsec over eth2) | 10.255.21.1/30 | n/a | none | Tunnel to br2 over mpls, key 21 |
| hub | sdwanlab/edge | vti-br2-inet | br2:vti-inet (IPsec over eth3) | 10.255.22.1/30 | n/a | none | Tunnel to br2 over inet, key 22 |
| br1 | sdwanlab/edge | eth1.10 | br1-host:eth1 (tagged 10) | 10.1.10.1/24 | 10 | none | Branch 1 data gateway |
| br1 | sdwanlab/edge | eth1.20 | br1-host:eth1 (tagged 20) | 10.1.20.1/24 | 20 | none | Branch 1 voice gateway |
| br1 | sdwanlab/edge | eth2 | isp-a:eth2 | 198.51.100.6/30 | untagged | none | WAN, mpls transport |
| br1 | sdwanlab/edge | eth3 | isp-b:eth2 | 203.0.113.6/30 | untagged | none | WAN, inet transport |
| br1 | sdwanlab/edge | vti-mpls | hub:vti-br1-mpls | 10.255.11.2/30 | n/a | none | Tunnel to hub over mpls, key 11 |
| br1 | sdwanlab/edge | vti-inet | hub:vti-br1-inet | 10.255.12.2/30 | n/a | none | Tunnel to hub over inet, key 12 |
| br2 | sdwanlab/edge | eth1.10 | br2-host:eth1 (tagged 10) | 10.2.10.1/24 | 10 | none | Branch 2 data gateway |
| br2 | sdwanlab/edge | eth1.20 | br2-host:eth1 (tagged 20) | 10.2.20.1/24 | 20 | none | Branch 2 voice gateway |
| br2 | sdwanlab/edge | eth2 | isp-a:eth3 | 198.51.100.10/30 | untagged | none | WAN, mpls transport |
| br2 | sdwanlab/edge | eth3 | isp-b:eth3 | 203.0.113.10/30 | untagged | none | WAN, inet transport |
| br2 | sdwanlab/edge | vti-mpls | hub:vti-br2-mpls | 10.255.21.2/30 | n/a | none | Tunnel to hub over mpls, key 21 |
| br2 | sdwanlab/edge | vti-inet | hub:vti-br2-inet | 10.255.22.2/30 | n/a | none | Tunnel to hub over inet, key 22 |
| isp-a | sdwanlab/node | eth1 | hub:eth2 | 198.51.100.1/30 | untagged | none | MPLS carrier PE toward hub |
| isp-a | sdwanlab/node | eth2 | br1:eth2 | 198.51.100.5/30 | untagged | none | MPLS carrier PE toward br1 |
| isp-a | sdwanlab/node | eth3 | br2:eth2 | 198.51.100.9/30 | untagged | none | MPLS carrier PE toward br2 |
| isp-b | sdwanlab/node | eth1 | hub:eth3 | 203.0.113.1/30 | untagged | none | Internet carrier toward hub |
| isp-b | sdwanlab/node | eth2 | br1:eth3 | 203.0.113.5/30 | untagged | none | Internet carrier toward br1 |
| isp-b | sdwanlab/node | eth3 | br2:eth3 | 203.0.113.9/30 | untagged | none | Internet carrier toward br2 |
| br1-host | sdwanlab/node | eth1.10 | br1:eth1 (tagged 10) | 10.1.10.10/24, gw 10.1.10.1 | 10 | none | Branch 1 PC (data) |
| br1-host | sdwanlab/node | eth1.20 | br1:eth1 (tagged 20) | 10.1.20.10/24, gw 10.1.20.1 | 20 | none | Branch 1 phone (voice) |
| br2-host | sdwanlab/node | eth1.10 | br2:eth1 (tagged 10) | 10.2.10.10/24, gw 10.2.10.1 | 10 | none | Branch 2 PC (data) |
| br2-host | sdwanlab/node | eth1.20 | br2:eth1 (tagged 20) | 10.2.20.10/24, gw 10.2.20.1 | 20 | none | Branch 2 phone (voice) |
| dc-srv | sdwanlab/node | eth1 | hub:eth1 | 10.0.10.10/24, gw 10.0.10.1 | untagged | none | App servers: http :80, iperf3 :5201, voip receiver :5004 |
| ctl | sdwanlab/node | eth1 | hub:eth4 | 10.0.20.10/24, gw 10.0.20.1 | untagged | none | SD-WAN controller :8443 (mTLS) |
| prometheus | prom/prometheus:v3.16.0 | eth0 only | mgmt | 172.20.24.100/24 | n/a | none | Optional. Scrapes agents out of band. Started by `make obs`, not part of the Containerlab topology |
| grafana | grafana/grafana:13.3.2 | eth0 only | mgmt | 172.20.24.101/24, host port 3000 | n/a | none | Optional dashboard. Started by `make obs` |

Link list (must match `sdwan.clab.yml` exactly):

| # | Endpoint A | Endpoint B | Carries |
|---|---|---|---|
| 1 | hub:eth1 | dc-srv:eth1 | DC server LAN 10.0.10.0/24 |
| 2 | hub:eth2 | isp-a:eth1 | mpls underlay 198.51.100.0/30 |
| 3 | hub:eth3 | isp-b:eth1 | inet underlay 203.0.113.0/30 |
| 4 | hub:eth4 | ctl:eth1 | DC management LAN 10.0.20.0/24 |
| 5 | br1:eth1 | br1-host:eth1 | 802.1Q trunk, VLAN 10 and 20 |
| 6 | br1:eth2 | isp-a:eth2 | mpls underlay 198.51.100.4/30 |
| 7 | br1:eth3 | isp-b:eth2 | inet underlay 203.0.113.4/30 |
| 8 | br2:eth1 | br2-host:eth1 | 802.1Q trunk, VLAN 10 and 20 |
| 9 | br2:eth2 | isp-a:eth3 | mpls underlay 198.51.100.8/30 |
| 10 | br2:eth3 | isp-b:eth3 | inet underlay 203.0.113.8/30 |

Management addresses (Containerlab `mgmt-ipv4`, network `sdwan-mgmt` 172.20.24.0/24):

| Node | Mgmt IP | Node | Mgmt IP |
|---|---|---|---|
| hub | 172.20.24.11 | dc-srv | 172.20.24.12 |
| ctl | 172.20.24.13 | br1 | 172.20.24.21 |
| br1-host | 172.20.24.22 | br2 | 172.20.24.31 |
| br2-host | 172.20.24.32 | isp-a | 172.20.24.41 |
| isp-b | 172.20.24.42 | prometheus (optional) | 172.20.24.100 |
| grafana (optional) | 172.20.24.101 | | |

172.20.24.0/24 avoids Containerlab's default (172.20.20.0/24), Routing-Lab-as-Code (172.20.21.0/24) and the PKI lab (172.20.23.0/24), so all three can run at once. 198.51.100.0/24 and 203.0.113.0/24 are TEST-NET-2 and TEST-NET-3 (RFC 5737), so the "public" underlay can never collide with a real network.

### 2.4 Numbering rules (what the renderer derives)

| Thing | Rule | br1 example |
|---|---|---|
| Site index | hub 0, br1 1, br2 2 (from intent) | 1 |
| Transport index | mpls 1, inet 2 | mpls 1 |
| VTI key (= IPsec SA mark) | site index x 10 + transport index | 11 (mpls), 12 (inet) |
| Tunnel /30 | 10.255.<key>.0/30, hub .1, branch .2 | 10.255.11.0/30 |
| Branch VTI name | `vti-<transport>` | vti-mpls |
| Hub VTI name | `vti-<site>-<transport>` (max 15 characters, Linux limit) | vti-br1-mpls |
| IKE connection name | branch: `hub-<transport>`, hub: `<site>-<transport>` | hub-mpls |
| Class mark | voice 0x100, interactive 0x200, bulk 0x300, default 0x400, mask 0xf00 | |
| Class routing table | voice 110, interactive 120, bulk 130, default 140 | |
| Site summary | 10.<index>.0.0/16 | 10.1.0.0/16 |

The VTI keys live in the low bits (11 to 22) and the class marks in bits 8 to 11 (0x100 to 0x400), so the two never overlap. All `ip rule fwmark` matches use the mask `0xf00`.

### 2.5 Transports and the WAN emulator

| Transport | Carrier | Baseline per ISP hop | Baseline RTT branch to hub | Encapsulation | Shaped rate branch / hub | Cost |
|---|---|---|---|---|---|---|
| mpls | isp-a | 4 ms delay, 1 ms jitter, 0% loss | about 16 ms | ESP (IP protocol 50) | 20 / 100 Mbit/s | high |
| inet | isp-b | 10 ms delay, 3 ms jitter, 0% loss | about 40 ms | ESP in UDP 4500 (`encap = yes`) | 50 / 200 Mbit/s | low |

Every ISP interface gets the baseline in both directions: netem on egress, and netem on an IFB device that receives the interface's ingress (tc can only shape egress, so ingress is redirected to an IFB). A packet from br1 to the hub crosses two ISP interfaces each way, so the RTT is four hop delays.

Impairments are applied on the ISP interface that faces one site, so `impair br1 mpls loss=10` hurts only br1's MPLS path, in both directions. Named profiles:

| Profile | netem settings | Used by |
|---|---|---|
| baseline | the per-carrier values above | default |
| blackout | loss 100% | S07, S14, B06 |
| brownout | +40 ms delay, 10 ms jitter, 10% loss | S08 |
| lossy | 10% loss only | S10 flaps |
| slow | +150 ms delay | S11 |

### 2.6 Traffic classes, DSCP, marks, tables and QoS

| Class | Matches on a branch LAN | DSCP set at ingress | Mark | Table | SLA class | Preferred order | WAN queue (HTB) |
|---|---|---|---|---|---|---|---|
| voice | anything from the voice VLAN, or UDP 5004 | EF (46) | 0x100 | 110 | realtime: RTT 150 ms, jitter 30 ms, loss 1% | mpls, inet | 1:10 priority, rate = ceil = 30% (policed) |
| interactive | TCP 80, 443 | AF21 (18) | 0x200 | 120 | business: RTT 300 ms, loss 3% | mpls, inet | 1:20, 30% guaranteed, may borrow to 100% |
| bulk | TCP 5201 (iperf3) | CS1 (8) | 0x300 | 130 | best-effort: no limits | inet, mpls | 1:30, 10% guaranteed, may borrow |
| default | everything else | CS0 (0) | 0x400 | 140 | best-effort | inet, mpls | 1:40 (HTB default), 30% guaranteed |

SLA probes are sent by the agent itself with DSCP CS6 (48) and ride the priority queue 1:10, like BFD does on commercial SD-WAN. Trade-off: probes then don't feel congestion in the lower queues. That's deliberate, since the path decision should be about the path, not about your own bulk transfer.

On the hub, traffic arriving from the DC LAN is classified by source port (it's the return direction: TCP source 80/443 is interactive, source 5201 is bulk). Traffic arriving from a tunnel (branch-to-branch transit) is classified by the DSCP the branch already set.

QoS lives on the WAN interfaces (eth2, eth3) and matches the outer IP header's DSCP. That works because strongSwan copies the inner DSCP to the outer header by default (`copy_dscp = out`). You can't match on the firewall mark there, see watch-out W34.

### 2.7 Path selection (the agent's algorithm)

Every tunnel gets one probe every 200 ms. The agent keeps the last 25 results (5 seconds) per tunnel. Each result is an RTT, or "lost" if no reply came within 1 s.

Statistics per tunnel (tested, `stats.py`):

1. `loss_pct` = lost / sent, over the window.
2. `rtt_ms` = mean RTT of the answered probes.
3. `jitter_ms` = mean absolute difference between consecutive RTTs (a simple IPDV).
4. `up` = false once the last 5 probes in a row are lost. That is the blackout detector. A probe only counts as lost when its 1 s timeout expires, and the fifth is sent 0.8 s after the first, so a blackout is detected 1.8 to 2.2 s after it starts (measured in phase 9), not 1 s.

Decision per (peer site, class), every 1 s (tested, `decide.py`). Between those rounds, every 100 ms, a down-only round evaluates just the classes whose current path is down, so leaving a dead path doesn't wait for the next full round. Classes on a path that is up aren't evaluated there, so SLA violations still count once per full round:

1. A path that is down is never used.
2. A path is compliant if it's up and meets every threshold of the class's SLA.
3. Keep the current path while it's up and compliant. Stickiness stops traffic from bouncing around.
4. Preempt back to a more preferred path only after it has been compliant for 30 s without a break (hold-down).
5. Leave the current path at once if it's down. Leave after 3 non-compliant evaluations in a row if it's only violating the SLA.
6. When leaving, take the first compliant path in preference order. If none are compliant, take the up path with the lowest loss, then the lowest RTT ("best of the worst"). If nothing is up, return no path, and traffic hits the blackhole route (fail closed).

Expected timings, which the scenarios assert:

| Event | Detection | Expected switch time | Asserted limit |
|---|---|---|---|
| Blackout | the fifth lost probe times out 1.8 to 2.2 s in, and the next down-only round (100 ms) acts on it | 1.8 to 2.3 s (measured 1.83 to 2.24) | 3 s |
| Brownout, 10% loss | 1% threshold is crossed after 1 lost probe in the window, then 3 evaluations | 4 to 8 s | 15 s |
| Recovery | Losses age out of the 5 s window (up to 6 s, counting the last lost probe's timeout), then 30 s of continuous compliance (hold-down), then up to 1 s to the next round | 35 to 37 s after the fault clears (measured 35.96 and 36.97) | between 28 and 45 s |

### 2.8 IPsec design

| Setting | Value | Why |
|---|---|---|
| IKE version | IKEv2 | |
| IKE proposal | `aes256gcm16-prfsha384-ecp384` | AEAD cipher, PRF SHA-384, DH group 20 (ECP-384) |
| ESP proposal | `aes256gcm16-ecp384` | The `ecp384` group here is the PFS group. It is only used on CHILD_SA rekeys, see W15 |
| Authentication | ECDSA P-256 certificates from the SD-WAN Lab CA, `auth = pubkey` | |
| Identities | `hub.sdwan.test`, `br1.sdwan.test`, `br2.sdwan.test` (must equal the cert's SAN dNSName) | |
| Mode | Tunnel, traffic selectors 0.0.0.0/0 both sides, route-based via VTI | |
| Marks | `mark_in = mark_out = <VTI key>` | Ties each CHILD_SA to one VTI |
| Who initiates | Branches only: `start_action = trap\|start`, `keyingtries = 0`, `dpd_action = restart`. Hub: responder only, `start_action = none` | Both sides initiating causes duplicate SAs |
| DPD | `dpd_delay = 5s` | |
| Rekey | IKE 4 h, CHILD 1 h (`rekey_time`) | |
| MOBIKE | `mobike = no` | W8 |
| Uniqueness | `unique = never` | W9 |
| DSCP | `copy_dscp = out` (the default, set explicitly) | W34 |
| Replay window | `replay_window = 1024` | W22 |
| UDP encapsulation | `encap = yes` on inet only | Puts NAT-T style ESP-in-UDP 4500 on the wire without a NAT box |
| Revocation | `revocation = relaxed` with the CRL loaded from `/etc/swanctl/x509crl` | Soft-fail when no CRL is present, hard reject when the CRL lists the cert |
| strongswan.conf | `charon.install_routes = no`, `install_virtual_ip = no`, connmark plugin disabled | W2, W3 |

ESP overhead with AES-GCM-256 in tunnel mode: new outer IP header 20, ESP header 8, IV 8, padding 0 to 3, pad length plus next header 2, ICV 16. That's 54 to 57 bytes, plus 8 for UDP encapsulation on inet. The VTI MTU is set to 1400, which leaves room for both, and TCP MSS is clamped to the route MTU (1360).

### 2.9 Security model

1. **WAN hardening.** The edge's WAN interfaces accept only IKE (UDP 500, 4500), ESP and ICMP. Probes are only accepted on tunnel interfaces. Metrics (TCP 9101) only on eth0 (management).
2. **Fail closed.** Every edge has `blackhole 10.0.0.0/8` in the main table and no default route. If no tunnel is usable, overlay traffic is dropped at the edge instead of leaking onto the underlay in clear text. The forward chain also drops LAN-to-WAN traffic outright.
3. **Device identity.** Every edge has its own certificate. Revoking one (B01) cuts that site off without touching the others or re-keying anyone.
4. **Controller access.** Mutual TLS. The controller only answers `/v1/policy/<site>` to a client whose certificate SAN is `<site>.sdwan.test`, checks the CRL, and the edge checks the controller's certificate and hostname (tested in the prototype).
5. **Controller loss is not an outage.** Edges cache the last policy on disk and keep forwarding and steering without the controller (B03).
6. **DSCP trust boundary.** Branch edges rewrite DSCP on LAN ingress, so a host can't mark its own traffic EF and jump the queue.

### 2.10 Packet walk and failover timeline

Voice from br1-host to dc-srv, normal state:

1. br1-host sends UDP to 10.0.10.10:5004 from 10.1.20.10. A source rule on the host (`from 10.1.20.10 lookup 20`) sends it out of eth1.20, the voice VLAN (W29).
2. br1 receives it on eth1.20. nftables `classify` sets mark 0x100 and DSCP EF.
3. `ip rule fwmark 0x100/0xf00 lookup 110`. Table 110 has `10.0.0.0/16 dev vti-mpls`, which the agent put there.
4. vti-mpls looks up the XFRM policy with its key (11) as the mark (the packet's own mark stays the class mark on kernel 6.18, see phase 7 in `docs/decisions.md`). The policy with mark 11 matches, and the CHILD_SA encrypts. The outer header gets DSCP EF copied from the inner header.
5. The ESP packet leaves eth2. HTB matches outer DSCP EF into class 1:10.
6. isp-a forwards it (4 ms in, 4 ms out).
7. hub eth2 receives ESP. The SA with mark 11 decrypts. The inner packet appears on vti-br1-mpls, passes `ip rule to 10.0.0.0/16 lookup main` and goes out eth1 to dc-srv.

Blackout on br1 mpls at t = 0:

| Time | What happens |
|---|---|
| 0.0 s | isp-a starts dropping everything on eth2 (both directions) |
| 0.2 to 1.0 s | Five probes on vti-mpls go out and get no reply |
| 1.8 to 2.2 s | The fifth probe's 1 s timeout expires and the agent marks `hub/mpls` down (phase 9 measured this; the first draft said 1 s) |
| within 0.1 s more | The next down-only round switches voice and interactive to inet with reason `path_down`. The agent runs `ip route replace 10.0.0.0/16 dev vti-inet table 110` (and 120) |
| 1.83 to 2.24 s (measured) | Voice packets now leave as ESP-in-UDP on eth3. The receiver on dc-srv counts a gap of about 2 s |
| about 170 s | IKE notices much later through DPD retransmits (W18; B06 measured 170.7 s). The agent doesn't wait for IKE |
| restore + 36 to 37 s | Probes come back. Once the lost probes age out of the window and mpls has been compliant for 30 s, voice preempts back with reason `preempt_preferred` |

### 2.11 Traffic flows and ports

| # | From | To | Protocol / port | Path | Purpose |
|---|---|---|---|---|---|
| 1 | br1, br2 (eth2) | hub 198.51.100.2 | UDP 500, then ESP (IP 50) | isp-a | IKEv2 and ESP on mpls |
| 2 | br1, br2 (eth3) | hub 203.0.113.2 | UDP 500, then UDP 4500 (IKE and ESP in UDP) | isp-b | IKEv2 and ESP on inet |
| 3 | every edge | its tunnel peer's /30 address | UDP 4790, DSCP CS6 | inside each tunnel | SLA probes, 5 per second per tunnel |
| 4 | br1-host, br2-host (VLAN 20) | dc-srv 10.0.10.10 | UDP 5004 | voice class | VoIP-like stream |
| 5 | br1-host, br2-host (VLAN 10) | dc-srv 10.0.10.10 | TCP 80 | interactive class | HTTP (python http.server) |
| 6 | br1-host, br2-host (VLAN 10) | dc-srv 10.0.10.10 | TCP 5201 | bulk class | iperf3 |
| 7 | br1-host | br2-host 10.2.10.10 | ICMP, UDP | through the hub | branch to branch |
| 8 | br1, br2 agents | ctl 10.0.20.10 | TCP 8443 (mutual TLS) | default class, through a tunnel | policy polling every 10 s |
| 9 | hub agent | ctl 10.0.20.10 | TCP 8443 (mutual TLS) | hub eth4, direct | policy polling |
| 10 | laptop, prometheus | every edge eth0 172.20.24.x | TCP 9101 | management network | `/metrics`, `/state`, `/healthz` |
| 11 | laptop | dc-srv eth0 172.20.24.12 | TCP 9102 | management network | VoIP receiver results `/streams` |
| 12 | laptop | grafana | TCP 3000 (`localhost:3000`) | Docker port mapping | dashboard (optional) |

### 2.12 Watch-outs (read before phase 3 and again before phase 9)

These are the details that decide whether this lab takes 100 hours or 200. Each one says what goes wrong, why, and what the spec does about it. Items marked (inferred) come from reading kernel or strongSwan behaviour, not from a run.

**Platform**

1. **W1. Kernel modules load on the host, never in a container.** The WSL 6.6 kernel builds everything this lab needs as modules (`ip_vti`, `esp4`, `xfrm_user`, `ifb`, `sch_netem`, `sch_htb`, `sch_ingress`, `cls_u32`, `cls_matchall`, `act_mirred`, `8021q`, `nft_ct`). Containers can't run `modprobe`. `scripts/preflight.sh` loads the ones that aren't loaded yet with `sudo modprobe -a ...` in WSL (so once they're in, it needs no password), and lab-ci does the same on the runner. After `wsl --shutdown` they're gone, so run `make preflight` after every WSL restart.
2. **W2. Disable charon's route installation (`charon.install_routes = no`).** With 0.0.0.0/0 traffic selectors, charon would put a route for everything into table 220, and every packet on the edge (IKE included) would chase the tunnel. Routing belongs to VTI plus policy routing here. Also set `install_virtual_ip = no`.
3. **W3. Keep the connmark plugin off, and leave bypass-lan off.** Ubuntu's `libstrongswan-standard-plugins` loads `connmark` by default and it links against the iptables library. It's built for transport mode with unique marks and isn't needed here, so the edge image sets its `load = no`. `bypass-lan` already ships with `load = no`. Keep it that way: it installs pass policies for directly connected subnets, which include each VTI's /30, and a pass policy on the VTI's output lookup makes the VTI drop the probe (inferred from `ip_vti.c`, which drops when the lookup returns no SA).
4. **W4. Use VTI, not XFRM interfaces, and AES-GCM, not ChaCha20.** The WSL kernel config has `CONFIG_NET_IPVTI=m` but no `CONFIG_XFRM_INTERFACE`, and no `chacha20poly1305`. Real Linux SD-WAN projects often use XFRM interfaces (`if_id`); here it's the older VTI with marks. Don't switch proposals to `chacha20poly1305`.
5. **W5. Never `docker restart` a lab node.** Containerlab's veth links live in the container's network namespace and won't come back. Use `make redeploy`.
6. **W6. Management subnet collisions and the optional monitoring containers.** This lab uses 172.20.24.0/24 (network `sdwan-mgmt`). `make obs` starts Prometheus and Grafana on that Docker network, so `make destroy` runs `make obs-down` first, otherwise Containerlab can't remove the network.
7. **W7. Docker Hub pulls.** Only `ubuntu:24.04`, `prom/prometheus` and `grafana/grafana` come from Docker Hub. Everything else is built locally. If you hit the anonymous pull limit, `docker login` with a free account.

**IPsec and VTI**

8. **W8. `mobike = no`.** MOBIKE lets an IKE_SA move to another address pair. With two transports between the same two routers, a MOBIKE update could move the mpls tunnel onto the inet path, and your path selection stops meaning anything. Each tunnel is pinned to one transport.
9. **W9. `unique = never`.** Both tunnels from br1 to the hub use the same identity pair (`br1.sdwan.test` to `hub.sdwan.test`). With the default `unique = no`, an IKE_SA that arrives with an INITIAL_CONTACT notify (for example after br1 restarts) makes the hub delete every other IKE_SA for that identity, so bringing up the inet tunnel can kill the mpls one. `never` ignores INITIAL_CONTACT.
10. **W10. Marks are what tie a CHILD_SA to its VTI.** `mark_in = mark_out = <VTI key>` and `ip tunnel add ... key <same number>`. If you forget the mark, an SA with 0.0.0.0/0 selectors matches every packet the edge sends, including SSH to the management address and the other tunnel's traffic. Symptom: the second tunnel never carries traffic, or the whole box goes dark.
11. **W11. VTI keys and class marks must not share bits.** When the VTI encrypts, the kernel looks up the route for the outer ESP packet using the VTI key as the flow mark (inferred from `ip_vti.c` and `xfrm_lookup`). Keys are 11 to 22 (bits 0 to 4), class marks are 0x100 to 0x400 (bits 8 to 10), and every `ip rule fwmark` uses the mask 0xf00, so the outer packet never matches a class rule and falls through to `main` and the underlay route. `sdwan lint` rejects a key that overlaps 0xf00. (Checked in phase 7: the outer packet's skb mark, as nftables sees it in postrouting, is the inner class mark and not the key, see W34. The masks keep the two apart either way.)
12. **W12. `disable_policy = 1` on every VTI.** After decryption the inner packet re-enters the stack on the VTI. Without this sysctl, the kernel's forward and input policy checks can drop it, because the packet doesn't match a policy on that path. strongSwan's route-based VPN guide sets it for the same reason.
13. **W13. VTI receive matching ignores the key.** The receive side finds the VTI by outer source and destination address only. Two VTIs between the same pair of underlay addresses collide, so every tunnel here has its own address pair (one per transport). Also, loading `ip_vti` creates a fallback device `ip_vti0` in every namespace. Ignore it, never configure it.
14. **W14. VTI with ESP in UDP (inet transport).** The kernel passes UDP-encapsulated ESP through the same handlers VTI registers. Phase 3's spike proved it works on the WSL 6.18 kernel (`TUNNEL-in-UDP`, pings cross, UDP 4500 on the wire). Fallback if it doesn't: set `encap: esp` for inet too. You lose the S04 contrast (both transports then show ESP), and nothing else changes.
15. **W15. The PFS group in `esp_proposals` is only used on rekey.** The first CHILD_SA is keyed from the IKE_SA_INIT exchange. `ecp384` in `aes256gcm16-ecp384` only matters when the CHILD_SA rekeys, an hour later. A PFS mismatch between peers shows up as a failed rekey, not a failed tunnel. B05 forces a rekey so you find out in minutes.
16. **W16. Only branches initiate.** Branches use `start_action = trap|start`, `keyingtries = 0` (retry forever) and `dpd_action = restart`. The hub uses `start_action = none` and `dpd_action = clear`: it only responds. If both sides initiate you get duplicate SAs and rekey collisions.
17. **W17. `close_action` is not a keepalive.** strongSwan's docs say it gives no guarantee and only acts on explicit close messages. Trap policies (`trap|start`) are what reliably re-create a failed CHILD_SA.
18. **W18. DPD is slow on purpose, probes are fast.** With `dpd_delay = 5s` and charon's default retransmission settings (`retransmit_timeout 4.0`, `retransmit_base 1.8`, `retransmit_tries 5`), a dead peer is declared after about 4 x (1 + 1.8 + 1.8² + 1.8³ + 1.8⁴ + 1.8⁵) ≈ 165 s. The agent's probes declare the path down after 1 s. That gap is the whole argument for SD-WAN probes over IKE liveness, and B06 measures it.
19. **W19. Revoking a certificate doesn't kill its tunnels.** strongSwan checks revocation when it authenticates a peer. IKEv2 rekeys don't re-authenticate (`reauth_time` defaults to 0), so a revoked branch keeps its SAs until they're torn down. B01 runs `swanctl --terminate --ike br2-mpls` and `br2-inet` on the hub after loading the new CRL, then checks that br2 can't come back. Two more traps, both found in phase 12: charon looks a local CRL up by the CA's key ID, so the CRL must carry an authorityKeyIdentifier (`crl_ext` in `ca.cnf`) or it's never used and every status is "not available"; and charon caches the last CRL it checked against and uses it first while it's still valid, so `revoke.sh` runs `swanctl --flush-certs --type x509_crl` after `--load-creds`.
20. **W20. `revocation = relaxed` is soft-fail.** It only fails if a cert is known to be revoked. No CRL loaded means accepted. There's no CRL fetching here (no curl plugin, no CRL distribution point), so the CRL must be in `/etc/swanctl/x509crl/` and loaded with `swanctl --load-creds --noprompt`. `revoke.sh` does both.
21. **W21. The IKE identity must match a SAN in the certificate.** `id = br1.sdwan.test` works because the cert has `DNS:br1.sdwan.test`. If they differ, the peer gets AUTHENTICATION_FAILED and charon logs that the identity isn't confirmed by the certificate. The certificate must also chain to a CA in `x509ca/`.
22. **W22. netem jitter reorders packets, and reordering trips IPsec anti-replay.** netem delays each packet independently, so jitter larger than the gap between packets reorders them. ESP drops packets that fall behind its replay window (default 32 packets). At 50 Mbit/s with 10 ms of jitter, about 40 full-size packets are in flight per 10 ms, so the default window drops real traffic and it looks like loss you didn't configure. `replay_window = 1024` (the man page says values above 32 need the netlink backend, which is what charon uses on Linux).
23. **W23. `swanctl --list-sas` can block.** Without `--noblock` it waits for IKE_SAs that are busy (for example during DPD retransmits), and the agent's IKE poller hangs. Check the exact flag with `swanctl --list-sas --help` in phase 6.

**Routing and the data plane**

24. **W24. Reverse path filtering must be 0 everywhere.** Ubuntu sets `rp_filter = 2` and containers inherit IPv4 defaults from the host namespace. A packet from 10.0.10.10 arriving on br1's VTI gets a reverse lookup with no mark, which hits `blackhole 10.0.0.0/8` in main, and even loose mode rejects a blackhole route. The effective value is the maximum of `all` and the interface, so set `all`, `default` and every interface to 0. Containerlab `sysctls` sets `all` and `default` at creation (before the data links exist), and `network.sh` sets each interface.
25. **W25. `sysctl` dotted names break on `eth1.10`.** `sysctl net.ipv4.conf.eth1.10.rp_filter` is parsed as nonsense. `network.sh` writes `/proc/sys/net/ipv4/conf/eth1.10/rp_filter` directly. Privileged containers (Containerlab's default for `linux` nodes) can write there.
26. **W26. Interface names are at most 15 characters.** `vti-br1-mpls` is 12. A site called `branch-ottawa` would give `vti-branch-ottawa-mpls` and `ip` would refuse it. `sdwan lint` checks this.
27. **W27. Traffic the edge itself sends would hit the blackhole before netfilter sees it.** For a local socket, the first route lookup happens in `connect()` or `sendto()`. With no mark it goes to main, finds `blackhole 10.0.0.0/8` and the call fails with EINVAL, so a netfilter rule that sets a mark later never runs. The fix is the rule `ip rule add iif lo to 10.0.0.0/8 lookup 140 pref 950`: `iif lo` matches locally generated traffic, so the agent's controller polling and your pings use the default class table. Probes still use the connected /30 because table 140 has no route for 10.255.x and the lookup falls through to main.
28. **W28. Delete Docker's default route on every data-plane node.** Docker gives eth0 a default route to the management bridge, which NATs to the internet. With it, a routing mistake leaks lab traffic out of eth0 and things "work" for the wrong reason. Every `start.sh` deletes it, and every edge has `blackhole 10.0.0.0/8`, so with no usable tunnel overlay traffic is dropped, not leaked (S14).
29. **W29. A host with two VLAN interfaces needs source routing.** br1-host has 10.1.10.10 (data) and 10.1.20.10 (voice) and one default route via the data gateway. Without help, a packet sent from 10.1.20.10 to dc-srv leaves through eth1.10 and arrives at br1 on the data VLAN, so the zone rule never classifies it as voice. The host adds `ip rule add from 10.1.20.10 lookup 20` and `ip route add default via 10.1.20.1 dev eth1.20 table 20`.
30. **W30. Paths can be asymmetric.** br1's agent picks the path for br1 to hub traffic, and the hub's agent picks the path for the return traffic. With the same policy and the same impairment they usually agree, but during a brownout one side may switch a few seconds before the other. That's fine here because each edge keeps its own conntrack state for both directions. It would break a stateful firewall sitting on one transport only. Commercial SD-WAN has the same issue and usually lives with it.
31. **W31. MTU and MSS.** AES-GCM-256 tunnel mode adds 54 to 57 bytes, plus 8 for UDP encapsulation. VTI MTU is 1400 and TCP MSS is clamped to the route MTU on SYNs into the VTI (`tcp option maxseg size set rt mtu`, giving 1360). Don't drop ICMP: the input chain accepts it so path MTU discovery keeps working.
32. **W32. `ip route del` of a route that isn't there fails with "No such process".** The agent treats that as success when it removes a class route (fail closed). Any other error is a real failure: the agent undoes its state change and retries next round.

**Classification and QoS**

33. **W33. Classify in prerouting at priority mangle, first match wins.** The mark must be set before the routing decision, so the classify chain hooks prerouting at priority mangle (-150). Each class has its own chain ending in `accept`, which ends evaluation for that hook, so the first rule that jumps wins. The rule order in the rendered file is the class order in the intent.
34. **W34. QoS can't use the class mark, so it matches the outer DSCP.** By the time the ESP packet reaches the WAN interface, the VTI has used its key as the flow mark. Checked on kernel 6.18 in phase 7: the outer packet still carries the inner class mark (0x100 for voice on eth2, 0x400 for default on eth3). The design still doesn't bet on it: an SA with `set_mark_out` would overwrite it, and DSCP is what the ISP sees anyway. strongSwan copies the inner DSCP to the outer header (`copy_dscp = out`, the default, set explicitly), so the HTB filters on eth2 and eth3 match `ip tos` with mask 0xfc. TOS byte values: EF 0xb8, CS6 0xc0, AF21 0x48, CS1 0x20, CS0 0x00.
35. **W35. A veth has no line rate, so without shaping nothing ever queues.** QoS only matters at a bottleneck. HTB shapes each WAN to its circuit rate (br1 mpls 20 Mbit/s), and that creates the bottleneck S13 needs. `qos.sh fifo` keeps the same rate with one FIFO queue, which is the fair "no QoS" comparison. `qos.sh off` removes everything.
36. **W36. Police the priority queue.** Voice gets `rate = ceil = 30%`, so it can never take more than 30% of the link. An unpoliced priority queue can starve everything else if something gets marked EF by mistake. Same idea as Cisco LLQ's `priority` command with a built-in policer.
37. **W37. Probes ride the priority queue.** They're CS6 and land in 1:10, so a path decision reflects the path, not your own bulk transfer clogging the default queue. The trade-off: probes don't notice congestion in the lower queues. Commercial SD-WAN does the same with BFD.
38. **W38. HTB may log "quantum of class ... is big".** Harmless at these rates.
39. **W39. iperf3 uses TCP 5201 for both its control and data connections.** Both land in bulk. Good, that's what you want.

**Impairment**

40. **W40. tc can only queue on egress, so ingress goes through IFB.** `impair.sh` applies netem on the ISP port's egress, and on an IFB device that receives the port's ingress (`matchall` plus `mirred egress redirect`). Impairing only egress would hurt one direction, and the agent at the far end would see half the loss you configured.
41. **W41. A probe reply that arrives after its timeout counts as lost, not as a long RTT.** The probe keeps its own send times and ignores the echoed timestamp, so a spoofed or stale reply can't fake a good RTT.

**Agent behaviour**

42. **W42. Hysteresis is what makes this usable.** Without it, a 10% loss link that flaps every 2 seconds would bounce voice back and forth forever. Three non-compliant evaluations to leave, 30 s of continuous compliance to come back, and a 3 s warm-up after start (so an empty window doesn't blackhole everything at boot).
43. **W43. A policy change follows the same preempt rule (seen in a simulation of the agent).** If the controller changes voice to prefer inet, voice moves on the next decision round only if inet has already been compliant for 30 s. If inet just recovered, it waits for the hold-down. B04 expects 0 to 11 s (wherever the 10 s poll cycle happens to be, plus the 1 s round) because inet has been healthy the whole time. Measured: 2.6 and 8.1 s for the policy, 3.1 and 8.1 s for the steer.
44. **W44. The controller is not in the forwarding path.** Edges cache the last good policy on disk and keep steering if the controller is down (B03). The controller lints every intent file before serving it and keeps the last good policy if the new file is broken (checked with broken YAML and with a duplicate mark).
45. **W45. One-way latency is only real because every container shares one kernel clock.** The VoIP receiver subtracts the sender's timestamp from its own. On two real machines you'd need PTP or tight NTP. WSL's clock drifting after sleep doesn't matter for latency here (same clock on both sides), but it does matter for certificate validity, so preflight checks it.
46. **W46. At boot, charon answers before it has any connections (found in phase 12).** Between charon starting and `swanctl --load-all`, every IKE_SA_INIT gets NO_PROPOSAL_CHOSEN. That's a hard failure, and a branch whose trap policy got it can't try again until the kernel's acquire state expires (`xfrm_acq_expires`, 165 s). One deploy left br1's inet tunnel down for 165 s and the next four scenario resets timed out. Lowering `xfrm_acq_expires` doesn't stick (charon's kernel-netlink plugin writes its own value) and would also shorten the life of allocated SPIs. So `nftables.nft` has a small `sdwan_boot` table that drops IKE, and `start.sh` deletes it right after loading the connections. A dropped packet only costs a 4 s retransmit. Three redeploys after the change: no NO_PROPOSAL_CHOSEN, up to two retransmits.

### 2.13 Scenario matrix

Every scenario lives in `verify/scenarios.yaml` (phase 8) and runs in CI. Break scenarios run in the order shown (B01 last, because it's destructive).

| ID | Group | Scenario | Pass condition |
|---|---|---|---|
| S01 | core | Underlay works per transport, and transports don't mix | both transports reachable hop by hop, no default routes, voice source routed |
| S02 | core | Four IKEv2 tunnels with certificates, ESTABLISHED and INSTALLED | 4 IKE_SAs ESTABLISHED and 4 CHILD_SAs INSTALLED on the hub, AES-GCM-256, PRF SHA-384, ECP-384 |
| S03 | core | Overlay reachability, including branch to branch through the hub | branch to DC, branch to branch, HTTP through the tunnels |
| S04 | core | mpls carries plain ESP, inet carries ESP in UDP 4500 | ESP (IP 50) on isp-a, UDP 4500 and no ESP on isp-b |
| S05 | core | The trust boundary marks voice EF and the outer header carries it | outer header `tos 0xb8` on isp-a, voice loss under 0.5%, MOS at least 4.3 |
| S06 | core | Each class uses its preferred transport | voice and interactive on mpls, bulk and default on inet, on both ends |
| S07 | core | Blackout on mpls moves voice to inet in under 3 s | voice on inet within 3 s, longest voice gap under 3 s |
| S08 | core | Brownout (10% loss) on mpls moves voice to inet in under 15 s | voice on inet within 15 s, reason `sla_violation` |
| S09 | core | Voice returns to mpls only after the 30 s hold-down | voice back on mpls no sooner than 28 s and within 45 s, reason `preempt_preferred` |
| S10 | core | A flapping link causes at most 2 switches | at most 2 voice switches while mpls flaps every 2 s for 32 s |
| S11 | core | Both paths out of SLA picks the best of the worst instead of dropping | voice moves to the lossless (but slow) path, reason `sla_violation:no_compliant_path`, still forwarding |
| S12 | core | Branch to branch follows both edges' decisions through the hub | hub moves br2-bound voice to inet, br1 keeps mpls, branch to branch still works |
| S13 | core | QoS keeps voice clean on a congested link | voice under 1% loss and 10 ms jitter with HTB; FIFO numbers recorded for comparison |
| S14 | core | No usable tunnel means drop, never clear text | overlay traffic dropped at br1, nothing but ESP and IKE on the WAN, leak counter 0 |
| B02 | break | IKE proposal mismatch fails with NO_PROPOSAL_CHOSEN, the other tunnel keeps working | NO_PROPOSAL_CHOSEN on br2 mpls, br2 voice moves to inet |
| B03 | break | Controller down or broken intent, edges keep forwarding and steering | edges keep steering with the controller paused; a broken intent never reaches them |
| B04 | break | A central policy change reaches the edges without a redeploy | policy `ba167990388b` on br1 within 20 s, voice on inet within 20 s |
| B05 | break | A forced CHILD_SA rekey (with PFS) loses no voice packets | zero voice loss across a forced CHILD_SA rekey, child now shows ECP_384 |
| B07 | break | A PFS-only mismatch passes the first CHILD_SA and fails at rekey | first CHILD_SA comes up, the rekey fails with NO_PROPOSAL_CHOSEN |
| B01 | break | Revoking br2 cuts br2 off (IKE and controller) and nobody else | br2 gets AUTHENTICATION_FAILED, controller rejects br2, br1 unaffected |
| B06 | slow | Probes see a dead path in about 2 s, IKE DPD takes minutes | probes move voice within 3 s, IKE notices after at least 100 s (expected about 165 s) |
| L01 | slow | Ten minutes of voice through random brownouts keeps MOS up | MOS at least 4.0, no voice gap over 3 s through 10 minutes of random impairments |

## 3. Repo structure and tech stack

### 3.1 Repo structure

```
SD-WAN-Edge/
├── README.md
├── CLAUDE.md                        # local only, gitignored
├── PROJECT_SPEC.md                  # this file
├── LICENSE                          # MIT
├── Makefile
├── pyproject.toml
├── .gitignore                       # pki/out/, build/, reports/*, .venv/, __pycache__/, *.egg-info/, CLAUDE.md, clab-*/
├── .dockerignore                    # pki/out, build, .venv, reports, .git, clab-*
├── sdwan.clab.yml                   # Containerlab topology (phase 5)
├── .github/workflows/
│   ├── ci.yml                       # lint, unit tests, golden render, PKI checks
│   └── lab-ci.yml                   # build, deploy, scenarios, report, destroy
├── images/
│   ├── node/Dockerfile              # ubuntu:24.04 + iproute2, nftables, tcpdump, iperf3, python3 + sdwan
│   └── edge/Dockerfile              # node + strongSwan 5.9.13 (swanctl, charon, standard plugins)
├── intents/
│   ├── intent.yaml                  # the real intent (section 4, phase 4)
│   └── demos/
│       ├── voice-prefers-inet.yaml  # B04
│       └── broken.yaml              # B03 and the controller's lint guard
├── lab/
│   ├── common.sh                    # wait_ifaces, ready
│   ├── strongswan.conf              # bind-mounted to /etc/strongswan.conf on edges
│   ├── impair.sh                    # netem both directions on one ISP port
│   ├── nodes/
│   │   ├── edge/start.sh            # hub, br1, br2
│   │   ├── isp/start.sh             # isp-a, isp-b
│   │   ├── host/start.sh            # br1-host, br2-host
│   │   ├── dcsrv/start.sh
│   │   └── ctl/start.sh
│   ├── prometheus/prometheus.yml    # optional (phase 11)
│   └── grafana/                     # optional (phase 11)
│       ├── provisioning/datasources/prometheus.yml
│       ├── provisioning/dashboards/sdwan.yml
│       └── dashboards/sdwan.json
├── pki/
│   ├── openssl/ca.cnf               # tested
│   └── out/                         # GENERATED, gitignored
├── build/                           # GENERATED, gitignored
│   ├── hub/ br1/ br2/               # rendered: swanctl.conf network.sh nftables.nft qos.sh agent.json
│   ├── pki/<node>/                  # staged certs and keys
│   └── ctl/intent.yaml              # what the controller serves (make push)
├── scripts/
│   ├── preflight.sh
│   ├── build_pki.sh                 # tested
│   ├── stage_pki.sh                 # tested
│   ├── revoke.sh                    # tested
│   ├── check_pki.sh                 # openssl assertions
│   └── spike_vti.sh                 # phase 3 risk check
├── spike/                           # phase 3 risk check: two edges, two tunnels
│   ├── spike.clab.yml  start.sh
│   └── hub.conf  br1.conf
├── sdwan/
│   ├── __init__.py  __main__.py  cli.py
│   ├── intent.py                    # load, lint, derive (keys, /30s, names, policy)
│   ├── render.py                    # per-site files from templates
│   ├── templates/                   # swanctl.conf.j2 network.sh.j2 nftables.nft.j2 qos.sh.j2
│   ├── mos.py                       # tested
│   ├── voip.py                      # sender, receiver, StreamStats
│   ├── controller.py                # tested
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── stats.py                 # tested
│   │   ├── decide.py                # tested
│   │   ├── probe.py                 # tested (wire format, tracker)
│   │   ├── routes.py  ike.py  policy.py  metrics.py  main.py
│   └── labctl/
│       ├── __init__.py  docker.py  lab.py  impair.py  checks.py
│       ├── scenarios.py  runner.py  report.py  cli.py
├── verify/
│   └── scenarios.yaml               # section 4, phase 8
├── tests/
│   ├── conftest.py                  # PKI fixture (runs build_pki.sh into a tmp dir)
│   ├── golden/hub/ golden/br1/ golden/br2/   # rendered files, regenerated only by `make golden`
│   ├── fixtures/list-sas-hub.txt  list-sas-br1.txt   # real `swanctl --list-sas --noblock` output, phase 6
│   └── test_*.py
├── docs/
│   ├── architecture.md  decisions.md  scenarios.md
│   ├── palo-alto-mapping.md         # appendix B, expanded
│   ├── cisco-sdwan-mapping.md       # appendix B, expanded
│   └── interview-notes.md           # appendix A, in your own words
└── reports/                         # GENERATED (.gitkeep committed)
```

### 3.2 Tech stack with versions

Versions marked "seen" were the current release or package on 2026-12-08. Record what you actually got in the README.

| Component | Version | Where it runs | Notes |
|---|---|---|---|
| Windows 11 | current | laptop | |
| WSL | 2.3.11 or newer | laptop | First release with the 6.6 kernel and loadable modules |
| WSL kernel | 6.6 or newer (config checked: 6.6.107.1; build workstation runs 6.18.58.1) | laptop | Has VTI, ESP, AES-GCM, IFB, netem, HTB, u32, matchall, mirred, 802.1Q, nf_tables. No XFRM interfaces, no ChaCha20-Poly1305 |
| Ubuntu (WSL distro) | 24.04 LTS or newer (build workstation: 26.04) | laptop | Only the host tools come from it |
| Ubuntu (base image) | 24.04 LTS (`ubuntu:24.04`) | every node | Every package version in this table is from noble |
| Docker Engine | installed by the Containerlab quick setup script (build workstation: Ubuntu's `docker.io` 29.1.3) | WSL | Use Engine inside WSL, not Docker Desktop |
| Containerlab | 0.83.0 (seen; build workstation had 0.77.0, and lab-ci pins 0.77.0) | WSL, CI | `linux` nodes are privileged by default. Runs without sudo for members of `clab_admins`; the Makefile calls `$(CLAB)` (default `containerlab`) and lab-ci sets `CLAB="sudo containerlab"` |
| strongSwan | 5.9.13 (`5.9.13-2ubuntu4.24.04.5`, seen) | hub, br1, br2 | Packages `strongswan-swanctl` (swanctl, vici), `strongswan-charon` (`/usr/lib/ipsec/charon`), `libstrongswan-standard-plugins` (gcm, openssl for ECDSA and ECP, aesni, connmark) |
| iproute2 | 6.1.0 (`6.1.0-1ubuntu6.4`, seen) | every node | `ip tunnel ... mode vti`, `ip rule`, `tc` |
| nftables | 1.0.9 (`1.0.9-1ubuntu0.2`, seen) | edges | `ip dscp set`, named counters, `tcp option maxseg size set rt mtu` |
| tcpdump | 4.99.4 (seen) | every node | S04, S05, S14 |
| iperf3 | 3.16 (`3.16-1build2`, seen) | hosts, dc-srv | Bulk traffic |
| Python in images | 3.12.3 (Ubuntu 24.04) | every node | The `sdwan` package must run on 3.12 |
| Python on laptop and CI | 3.13 (3.12 also tested in CI) | laptop, CI | Install 3.13 on WSL with `uv` |
| PyYAML | `>=6.0` | everywhere | |
| Jinja2 | `>=3.1` (3.1.6 seen) | laptop, CI, controller image | Templates for render |
| pytest | `>=9.0` | laptop, CI | |
| pytest-cov | `>=6` | laptop, CI | |
| ruff | `>=0.17` | laptop, CI | Lint and format |
| shellcheck | preinstalled on GitHub runners | CI | `sudo apt install shellcheck` on WSL |
| Prometheus (optional) | `prom/prometheus:v3.16.0` (released 2026-11-04) | management network | |
| Grafana (optional) | `grafana/grafana:13.3.2` (released 2026-11-24) | management network, `localhost:3000` | |
| GitHub Actions | `actions/checkout@v5`, `actions/setup-python@v6`, `actions/upload-artifact@v7` | CI | Same versions as your other repos |

Licences: strongSwan GPLv2+, iproute2 GPLv2, nftables GPLv2, iperf3 BSD-3-Clause, Containerlab BSD-3-Clause, Prometheus Apache 2.0, Grafana AGPLv3, PyYAML MIT, Jinja2 BSD-3-Clause. Everything is free and open source.

No commercial images, no licences, no cloud account. Every scenario runs on your laptop and on a free GitHub runner.

### 3.3 Python package layout rules

1. Pure logic has no I/O and is unit tested without Docker or a network: `intent.py`, `render.py`, `agent/stats.py`, `agent/decide.py`, `agent/probe.py` (the `ProbeTracker` part), `agent/policy.py` (validation and the store), `agent/metrics.py` (`render_metrics`), `agent/ike.py` (the parser), `voip.py` (`StreamStats`), `labctl/scenarios.py`, `labctl/runner.py` (with a fake lab).
2. I/O lives at the edges behind injected callables: the route runner (`agent/routes.py`), `swanctl` (`agent/ike.py`), sockets (`run_prober`, `run_responder`, `voip.send`), Docker (`labctl/docker.py`). Same pattern as the auditor's injected connection layer.
3. Everything that runs inside a container (`agent`, `controller`, `voip`) must work on Python 3.12. Don't use 3.13-only syntax anywhere in `sdwan/`.
4. Only two third-party dependencies: PyYAML and Jinja2. The agent needs neither at run time (it reads `agent.json`).
5. One entry point, `sdwan`, with argparse subcommands.

CLI surface (implement exactly these):

```
sdwan lint        [--intent intents/intent.yaml]
sdwan render      [--intent F] [-o build]
sdwan policy      [--intent F] [--site br1]
sdwan agent       --config /lab/conf/agent.json
sdwan controller  --intent F --ca F --cert F --key F [--crl F] [--listen 0.0.0.0:8443]
sdwan voip send   --dst IP --stream N [--port 5004] [--src IP] [--pps 50] [--size 172] [--duration 30]
sdwan voip recv   [--port 5004] [--metrics-port 9102]
sdwan probe once  --src IP --dst IP [--port 4790] [--tunnel 0] [--count 5]
sdwan lab wait        [--timeout 300]
sdwan lab check       underlay|ike|overlay|classes
sdwan lab state       SITE
sdwan lab impair      SITE TRANSPORT baseline|blackout|brownout|lossy|slow
sdwan lab qos         on|fifo|off [--sites hub,br1,br2]
sdwan lab push-intent FILE
sdwan lab scenarios   [--group core|break|slow|all] [--only S01,S07] [--report reports/scenarios.md]
```

Every `lab` subcommand also takes `--intent` (default `intents/intent.yaml`): labctl reads the intent to know which ISP port faces which site and what the baselines are.

Exit codes everywhere: 0 success, 1 checks failed, 2 runtime error (Docker missing, lab not up), 3 bad input file.

## 4. Build phases

Each phase lists goal, tasks, files, commands and a pass/fail acceptance check. Hours assume you're learning as you go.

| Phase | Name | Hours | Scenarios it unlocks |
|---|---|---|---|
| 0 | Workstation setup and preflight | 2 | |
| 1 | Repo skeleton, tooling, fast CI | 3 | |
| 2 | PKI | 3 | |
| 3 | Images and the VTI spike | 8 | |
| 4 | Intent and render | 12 | |
| 5 | Underlay, ISPs, hosts, WAN emulation | 6 | S01 |
| 6 | Overlay IPsec and bootstrap routes | 8 | S02, S03, S04 (with pings) |
| 7 | Classification and QoS | 8 | S05, S06 |
| 8 | VoIP tool and the scenario runner | 10 | runner for everything after |
| 9 | Edge agent | 16 | S04, S07 to S12 |
| 10 | Controller | 8 | B03, B04 |
| 11 | Prometheus and Grafana (optional) | 6 | |
| 12 | QoS, security and IKE scenarios | 8 | S13, S14, B01, B02, B05, B06, B07 |
| 13 | Full suite, lab CI, report | 6 | L01 |
| 14 | Docs, demo and polish | 6 | |
| | **Total** | **110** | |

Feature flags while you build. The final topology (phase 5) starts everything. Until the phase that delivers a feature, set its flag to `"0"` in `sdwan.clab.yml`, so a node doesn't die trying to run code that doesn't exist yet:

| Flag | Nodes | Set to "1" in phase |
|---|---|---|
| `LAB_IPSEC` | hub, br1, br2 | 6 |
| `LAB_VOIP` | dc-srv | 8 |
| `LAB_AGENT` | hub, br1, br2 | 9 |
| `LAB_CONTROLLER` | ctl | 10 |

### Phase 0: Workstation setup and preflight (2 h)

Goal: WSL2, Docker Engine, Containerlab, Python 3.13 and every kernel module ready.

Tasks:

1. In PowerShell (admin): `wsl --update`, then `wsl --install -d Ubuntu-24.04` if you don't have it. `wsl --version` must show WSL 2.3.11 or newer and a 6.6 or newer kernel.
2. In Ubuntu: `sudo apt update && sudo apt install -y curl git make shellcheck openssl`.
3. Docker Engine and Containerlab with the official quick setup script: `curl -sL https://containerlab.dev/setup | sudo -E bash -s "all"`. Then `sudo usermod -aG docker,clab_admins $USER` (`clab_admins` lets you run `containerlab` without sudo), close the terminal, run `wsl --shutdown` in PowerShell, reopen.
4. Python 3.13 through uv: `curl -LsSf https://astral.sh/uv/install.sh | sh`, then `uv python install 3.13`.
5. `mkdir -p ~/code && cd ~/code`, create the repo there (never under `/mnt/c`).
6. Write `scripts/preflight.sh` (below) and run it.

`scripts/preflight.sh`:

```bash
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
```

Commands: `make preflight` (or `bash scripts/preflight.sh` before the Makefile exists).

Acceptance check: 8 PASS lines, exit code 0. Run it again after every `wsl --shutdown`: the modules don't survive a restart.

### Phase 1: Repo skeleton, tooling, fast CI (3 h)

Goal: an empty but runnable package, lint, tests and the `ci` workflow green.

Tasks:

1. Create the tree from section 3.1 with empty modules and `.gitkeep` in `reports/`.
2. `pyproject.toml`:

```toml
[build-system]
requires = ["setuptools>=77"]
build-backend = "setuptools.build_meta"

[project]
name = "sdwan"
version = "0.1.0"
description = "SD-WAN edge lab: route-based IPsec over two transports, SLA probes, app-aware path selection, central policy."
readme = "README.md"
requires-python = ">=3.12"
authors = [{ name = "Hank Shih" }]
# SPDX string (PEP 639). The old `{ text = "MIT" }` table warns on setuptools 77+ and
# stops building after 2027-02-18.
license = "MIT"
dependencies = ["PyYAML>=6.0", "Jinja2>=3.1"]

[project.optional-dependencies]
dev = ["pytest>=9.0", "pytest-cov>=6", "ruff>=0.17"]

[project.scripts]
sdwan = "sdwan.cli:main"

[tool.setuptools.packages.find]
include = ["sdwan*"]

[tool.setuptools.package-data]
sdwan = ["templates/*.j2"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q -m 'not live and not slow'"
markers = [
  "live: needs the running lab",
  "slow: takes minutes",
  "openssl: shells out to the openssl binary",
]

[tool.ruff]
line-length = 110
target-version = "py312"
```

3. `sdwan/cli.py` with every subcommand from section 3.3. For now each one prints "not implemented" and exits 2.
4. `Makefile` (full target list, you'll grow into it):

```make
# SD-WAN Edge
# `make all` is the whole story: PKI, images, render, deploy, prove every core
# and break scenario, report, destroy. Every target is safe to run on its own.

# containerlab runs without sudo for members of clab_admins. CI sets CLAB="sudo containerlab".
CLAB    ?= containerlab
TOPO    ?= sdwan.clab.yml
INTENT  ?= intents/intent.yaml
VENV    ?= .venv
SDWAN   ?= $(VENV)/bin/sdwan
PY      ?= $(VENV)/bin/python
GROUP   ?= core
ONLY    ?=
NODE    ?= br1
MGMT    ?= sdwan-mgmt

.PHONY: help preflight venv lint test golden pki pki-check render push images spike deploy \
        redeploy wait check scenarios break slow report all destroy status clean revoke \
        shell logs charon obs obs-down qos-on qos-fifo

help:
	@echo "make preflight   check WSL2, Docker, Containerlab, kernel modules, clock"
	@echo "make venv        .venv with Python 3.13 and sdwan[dev]"
	@echo "make lint test   ruff, shellcheck, unit tests (no Docker)"
	@echo "make pki         build the PKI into pki/out and stage it per node"
	@echo "make render      lint the intent and render build/<site>/"
	@echo "make images      build sdwanlab/node and sdwanlab/edge"
	@echo "make spike       phase 3 risk check (two edges, VTI, strongSwan)"
	@echo "make deploy      stand up the lab"
	@echo "make scenarios   run scenarios (GROUP=core|break|slow|all ONLY=S07,S08)"
	@echo "make obs         start Prometheus and Grafana (optional, localhost:3000)"
	@echo "make all         pki, images, render, deploy, core and break scenarios, report, destroy"
	@echo "make destroy     tear everything down"

preflight:
	bash scripts/preflight.sh

# --clear: uv refuses to overwrite an existing venv without it.
venv:
	uv venv --clear --python 3.13 $(VENV)
	uv pip install --python $(PY) -e ".[dev]"

# $(wildcard) so the scripts of later phases are linted once they exist.
lint:
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .
	shellcheck -e SC1091 $(wildcard scripts/*.sh spike/*.sh lab/*.sh lab/nodes/*/start.sh)

test:
	$(PY) -m pytest

golden:
	$(SDWAN) render --intent $(INTENT) -o tests/golden

pki:
	bash scripts/build_pki.sh
	bash scripts/stage_pki.sh

pki-check:
	bash scripts/check_pki.sh

render:
	$(SDWAN) lint --intent $(INTENT)
	$(SDWAN) render --intent $(INTENT) -o build
	shellcheck build/*/network.sh build/*/qos.sh
	@mkdir -p build/ctl
	@[ -f build/ctl/intent.yaml ] || cp $(INTENT) build/ctl/intent.yaml

# Publish an intent to the controller. Without FILE it publishes $(INTENT).
push:
	$(SDWAN) lint --intent $(or $(FILE),$(INTENT))
	@mkdir -p build/ctl
	cp $(or $(FILE),$(INTENT)) build/ctl/intent.yaml.tmp
	mv build/ctl/intent.yaml.tmp build/ctl/intent.yaml

images:
	docker build -t sdwanlab/node:latest -f images/node/Dockerfile .
	docker build -t sdwanlab/edge:latest -f images/edge/Dockerfile images/edge

spike:
	CLAB="$(CLAB)" bash scripts/spike_vti.sh

deploy:
	$(CLAB) deploy -t $(TOPO)

redeploy:
	$(CLAB) deploy -t $(TOPO) --reconfigure

wait:
	$(SDWAN) lab wait --timeout 300

check:
	$(SDWAN) lab check underlay
	$(SDWAN) lab check ike
	$(SDWAN) lab check overlay
	$(SDWAN) lab check classes

scenarios:
	@mkdir -p reports
	$(SDWAN) lab scenarios --group $(GROUP) $(if $(ONLY),--only $(ONLY)) \
	  --report reports/scenarios-$(GROUP).md

break:
	$(MAKE) scenarios GROUP=break

slow:
	$(MAKE) scenarios GROUP=slow

report:
	@mkdir -p reports
	for n in hub br1 br2; do \
	  docker exec clab-sdwan-$$n cat /var/log/sdwan/decisions.jsonl > reports/decisions-$$n.jsonl || true; \
	done

all: pki images render deploy wait check
	$(MAKE) scenarios GROUP=core
	$(MAKE) break
	$(MAKE) report
	$(MAKE) destroy

revoke:
	bash scripts/revoke.sh $(NAME)

qos-on:
	$(SDWAN) lab qos on

qos-fifo:
	$(SDWAN) lab qos fifo

shell:
	docker exec -it clab-sdwan-$(NODE) bash

logs:
	docker logs --tail 100 clab-sdwan-$(NODE)

charon:
	docker exec clab-sdwan-$(NODE) tail -n 100 /var/log/charon.log

obs:
	docker run -d --rm --name sdwan-prometheus --network $(MGMT) --ip 172.20.24.100 \
	  -v $(CURDIR)/lab/prometheus/prometheus.yml:/etc/prometheus/prometheus.yml:ro \
	  prom/prometheus:v3.16.0
	docker run -d --rm --name sdwan-grafana --network $(MGMT) --ip 172.20.24.101 -p 3000:3000 \
	  -e GF_AUTH_ANONYMOUS_ENABLED=true -e GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer \
	  -e GF_ANALYTICS_REPORTING_ENABLED=false -e GF_ANALYTICS_CHECK_FOR_UPDATES=false \
	  -v $(CURDIR)/lab/grafana/provisioning:/etc/grafana/provisioning:ro \
	  -v $(CURDIR)/lab/grafana/dashboards:/var/lib/grafana/dashboards:ro \
	  grafana/grafana:13.3.2

obs-down:
	-docker rm -f sdwan-prometheus sdwan-grafana

status:
	$(CLAB) inspect -t $(TOPO)

destroy: obs-down
	$(CLAB) destroy -t $(TOPO) --cleanup

clean: destroy
	rm -rf pki/out build reports/*.md reports/*.json reports/*.jsonl
```

5. `.gitignore`:

```
.venv/
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
.coverage
*.egg-info/
pki/out/
build/
reports/*
!reports/.gitkeep
CLAUDE.md
clab-*/
```

6. `.dockerignore`:

```
.git
.venv
pki/out
build
reports
**/__pycache__
clab-*
```

7. `.github/workflows/ci.yml` (section 5.3, only the steps that can pass in phase 1, see the note there), `CLAUDE.md` (section 7, local only: gitignored, never committed), a stub `README.md`, `LICENSE` (MIT).
8. `tests/test_cli.py`: `sdwan <cmd> --help` exits 0 for every subcommand and sub-subcommand.

Files: `pyproject.toml`, `Makefile`, `.gitignore`, `.dockerignore`, `sdwan/__init__.py`, `sdwan/__main__.py`, `sdwan/cli.py`, `tests/test_cli.py`, `.github/workflows/ci.yml`, `README.md`, `LICENSE`. `CLAUDE.md` stays local.

Commands: `make venv && make lint && make test`

Acceptance check: `make lint && make test` exits 0 with at least 15 passing tests (one `--help` per command), and the `ci` workflow is green on GitHub.

### Phase 2: PKI (3 h)

Goal: one CA and four device identities, built from nothing, staged per node, revocable. This is the PKI lab's pattern, smaller. All four files below were run end to end while writing this spec.

Design:

| Item | Value |
|---|---|
| CA | `O=SD-WAN Lab, CN=SD-WAN Lab CA`, self-signed, EC P-256, `CA:TRUE, pathlen:0`, keyUsage `keyCertSign, cRLSign`, valid 2025-01-01 to 2035-01-01, serial 1000 |
| Devices | `CN=<name>.sdwan.test`, SAN `DNS:<name>.sdwan.test`, EC P-256, keyUsage `digitalSignature` (critical), EKU `serverAuth, clientAuth`, 365 days |
| Serials | hub 1001, br1 1002, br2 1003, ctl 1004 (issued in that order) |
| CRL | PEM, `nextUpdate` 7 days out, starts empty, `revoke.sh` re-issues it |
| Signature | ecdsa-with-SHA256 |

The same device certificate is used for IKEv2 and for mutual TLS to the controller. That's one identity per device, like a real SD-WAN edge's chassis certificate.

`pki/openssl/ca.cnf` (tested):

```ini
# OpenSSL config for the SD-WAN lab CA. One self-signed root signs every device
# certificate directly (one tier keeps IKE simple: peers only need the root).
# Paths are relative to $ENV::PKI_OUT, so nothing here is machine specific.

[ default ]
out = $ENV::PKI_OUT

[ ca_sdwan ]
dir               = $out/ca
database          = $dir/index.txt
serial            = $dir/serial
crlnumber         = $dir/crlnumber
new_certs_dir     = $dir/newcerts
certificate       = $out/sdwan-ca.crt
private_key       = $out/private/sdwan-ca.key
default_md        = sha256
default_days      = 365
default_crl_days  = 7
crl_extensions    = crl_ext
policy            = policy_any
unique_subject    = no
copy_extensions   = none

# strongSwan finds a local CRL by the CA's subject key ID, so a CRL without this
# extension is never matched and every peer's status is "not available" (phase 12).
[ crl_ext ]
authorityKeyIdentifier = keyid:always

[ policy_any ]
commonName        = supplied
organizationName  = optional

[ req ]
distinguished_name = req_dn
prompt             = no

[ req_dn ]
CN = placeholder

[ ext_root ]
basicConstraints       = critical, CA:true, pathlen:0
keyUsage               = critical, keyCertSign, cRLSign
subjectKeyIdentifier   = hash

# Edge routers and the controller. serverAuth + clientAuth because the same
# identity is used for IKE and for mutual TLS to the controller.
[ ext_device ]
basicConstraints       = critical, CA:false
keyUsage               = critical, digitalSignature
extendedKeyUsage       = serverAuth, clientAuth
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always
subjectAltName         = $ENV::SAN
```

`scripts/build_pki.sh` (tested):

```bash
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
```

`scripts/stage_pki.sh` (tested). Edges get swanctl's directory layout, so `start.sh` copies it straight into `/etc/swanctl`:

```bash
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
```

`scripts/revoke.sh` (tested):

```bash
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
```

`scripts/check_pki.sh` (tested, 28 assertions):

```bash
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
```

Also write `tests/test_pki_build.py` (marker `openssl`): run `build_pki.sh` and `stage_pki.sh` into a tmp dir (`PKI_OUT` and a copy of the repo layout), run `revoke.sh br2`, then assert `openssl verify -crl_check` fails for br2 with `error 23` (certificate revoked) and passes for br1. The `conftest.py` fixture that builds the PKI is reused by the controller tests in phase 10.

Commands: `make pki pki-check`

Acceptance check: 28 PASS lines and exit 0, `pytest -m openssl` passes, and `git status` shows nothing under `pki/out/` or `build/`.

### Phase 3: Images and the VTI spike (8 h)

Goal: both images build, and before you write a single template you've proved the riskiest part: route-based IPsec with VTI and strongSwan inside containers on the WSL kernel, both plain ESP and ESP in UDP.

`images/node/Dockerfile` (build context is the repo root):

```dockerfile
# Every lab node starts from this: tools plus the sdwan package (agent, controller,
# voip). Build context is the repo root so the package can be installed.
FROM ubuntu:24.04
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      iproute2 iputils-ping nftables tcpdump curl ca-certificates procps netcat-openbsd \
      iperf3 python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md /src/
COPY sdwan /src/sdwan
RUN python3 -m venv /opt/sdwan \
 && /opt/sdwan/bin/pip install --no-cache-dir /src \
 && ln -s /opt/sdwan/bin/sdwan /usr/local/bin/sdwan
CMD ["sleep", "infinity"]
```

`images/edge/Dockerfile`:

```dockerfile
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
```

`lab/strongswan.conf` (bind-mounted over `/etc/strongswan.conf` on every edge):

```
# strongSwan settings for every SD-WAN edge (bind-mounted to /etc/strongswan.conf).
charon {
  load_modular = yes
  plugins {
    include strongswan.d/charon/*.conf
  }
  # Route-based VPN: VTI and policy routing own the routing. Without these, the
  # 0.0.0.0/0 traffic selectors make charon route everything into table 220.
  install_routes = no
  install_virtual_ip = no
  filelog {
    charon {
      path = /var/log/charon.log
      time_format = %b %e %T
      ike_name = yes
      default = 1
      flush_line = yes
    }
  }
}
include strongswan.d/*.conf
```

The spike: two edges, two direct links, one tunnel per link, with exactly the IPsec settings the real lab uses. Addresses are spike-only (192.0.2.0/24 is TEST-NET-1).

| Node | eth1 | eth2 | vti-mpls (key 11) | vti-inet (key 12) |
|---|---|---|---|---|
| hub | 192.0.2.1/30 | 192.0.2.5/30 | 10.255.11.1/30 | 10.255.12.1/30 |
| br1 | 192.0.2.2/30 | 192.0.2.6/30 | 10.255.11.2/30 | 10.255.12.2/30 |

`spike/spike.clab.yml`:

```yaml
name: spike

# Phase 3 risk check: two edges, two direct links, one VTI tunnel per link.
# Link 1 carries plain ESP, link 2 carries ESP in UDP 4500. Own management range.
# Containerlab resolves relative bind paths from this file's directory (spike/).
mgmt:
  network: spike-mgmt
  ipv4-subnet: 172.20.25.0/24

topology:
  nodes:
    hub:
      kind: linux
      image: sdwanlab/edge:latest
      binds:
        - .:/spike:ro
        - ../build/pki/hub:/lab/pki:ro
        - ../lab/strongswan.conf:/etc/strongswan.conf:ro
      env:
        SPIKE_ROLE: hub
      sysctls:
        net.ipv4.ip_forward: 1
        net.ipv4.conf.all.rp_filter: 0
        net.ipv4.conf.default.rp_filter: 0
      cmd: bash /spike/start.sh

    br1:
      kind: linux
      image: sdwanlab/edge:latest
      binds:
        - .:/spike:ro
        - ../build/pki/br1:/lab/pki:ro
        - ../lab/strongswan.conf:/etc/strongswan.conf:ro
      env:
        SPIKE_ROLE: br1
      sysctls:
        net.ipv4.ip_forward: 1
        net.ipv4.conf.all.rp_filter: 0
        net.ipv4.conf.default.rp_filter: 0
      cmd: bash /spike/start.sh

  links:
    - endpoints: ["hub:eth1", "br1:eth1"]
    - endpoints: ["hub:eth2", "br1:eth2"]
```

`spike/start.sh`:

```bash
#!/bin/bash
# Phase 3 spike node: addresses, two VTIs, strongSwan. SPIKE_ROLE is hub or br1.
set -euo pipefail
for i in eth1 eth2; do
  until ip link show "$i" >/dev/null 2>&1; do sleep 0.5; done
done
if [ "$SPIKE_ROLE" = hub ]; then
  me1=192.0.2.1 peer1=192.0.2.2 me2=192.0.2.5 peer2=192.0.2.6 host=1
else
  me1=192.0.2.2 peer1=192.0.2.1 me2=192.0.2.6 peer2=192.0.2.5 host=2
fi
ip route del default 2>/dev/null || true
ip addr add "$me1/30" dev eth1 && ip link set eth1 up
ip addr add "$me2/30" dev eth2 && ip link set eth2 up

vti() {   # vti <name> <local> <remote> <key>
  ip tunnel add "$1" mode vti local "$2" remote "$3" key "$4"
  ip addr add "10.255.$4.$host/30" dev "$1"
  ip link set "$1" mtu 1400 up
  echo 1 > "/proc/sys/net/ipv4/conf/$1/disable_policy"
  echo 0 > "/proc/sys/net/ipv4/conf/$1/rp_filter"
}
vti vti-mpls "$me1" "$peer1" 11
vti vti-inet "$me2" "$peer2" 12

cp -r /lab/pki/. /etc/swanctl/
chmod 600 /etc/swanctl/private/*
cp "/spike/$SPIKE_ROLE.conf" /etc/swanctl/swanctl.conf
/usr/lib/ipsec/charon &
until swanctl --stats >/dev/null 2>&1; do sleep 0.2; done
swanctl --load-all --noprompt
touch /tmp/ready
wait
```

`spike/br1.conf` (the initiator). This is also the reference for what `sdwan render` must produce for br1 in phase 4, with the addresses swapped:

```
# Phase 3 spike, br1. Same settings as the rendered file, spike addresses.
connections {
  hub-mpls {
    version = 2
    local_addrs = 192.0.2.2
    remote_addrs = 192.0.2.1
    proposals = aes256gcm16-prfsha384-ecp384
    # mpls: plain ESP, IP protocol 50
    encap = no
    # MOBIKE could move this SA onto the other transport. Each tunnel is pinned to one.
    mobike = no
    # Both tunnels to the same peer share one identity. Never let one replace the other.
    unique = never
    dpd_delay = 5s
    rekey_time = 4h
    keyingtries = 0
    local {
      auth = pubkey
      certs = br1.crt
      id = br1.sdwan.test
    }
    remote {
      auth = pubkey
      id = hub.sdwan.test
      revocation = relaxed
    }
    children {
      hub-mpls {
        local_ts = 0.0.0.0/0
        remote_ts = 0.0.0.0/0
        esp_proposals = aes256gcm16-ecp384
        mark_in = 11
        mark_out = 11
        rekey_time = 1h
        replay_window = 1024
        copy_dscp = out
        start_action = trap|start
        dpd_action = restart
      }
    }
  }
  hub-inet {
    version = 2
    local_addrs = 192.0.2.6
    remote_addrs = 192.0.2.5
    proposals = aes256gcm16-prfsha384-ecp384
    # inet: ESP in UDP 4500 (fakes NAT detection)
    encap = yes
    # MOBIKE could move this SA onto the other transport. Each tunnel is pinned to one.
    mobike = no
    # Both tunnels to the same peer share one identity. Never let one replace the other.
    unique = never
    dpd_delay = 5s
    rekey_time = 4h
    keyingtries = 0
    local {
      auth = pubkey
      certs = br1.crt
      id = br1.sdwan.test
    }
    remote {
      auth = pubkey
      id = hub.sdwan.test
      revocation = relaxed
    }
    children {
      hub-inet {
        local_ts = 0.0.0.0/0
        remote_ts = 0.0.0.0/0
        esp_proposals = aes256gcm16-ecp384
        mark_in = 12
        mark_out = 12
        rekey_time = 1h
        replay_window = 1024
        copy_dscp = out
        start_action = trap|start
        dpd_action = restart
      }
    }
  }
}
```

`spike/hub.conf` (the responder):

```
# Phase 3 spike, hub. Same settings as the rendered file, spike addresses.
connections {
  br1-mpls {
    version = 2
    local_addrs = 192.0.2.1
    remote_addrs = 192.0.2.2
    proposals = aes256gcm16-prfsha384-ecp384
    # mpls: plain ESP, IP protocol 50
    encap = no
    # MOBIKE could move this SA onto the other transport. Each tunnel is pinned to one.
    mobike = no
    # Both tunnels to the same peer share one identity. Never let one replace the other.
    unique = never
    dpd_delay = 5s
    rekey_time = 4h
    local {
      auth = pubkey
      certs = hub.crt
      id = hub.sdwan.test
    }
    remote {
      auth = pubkey
      id = br1.sdwan.test
      revocation = relaxed
    }
    children {
      br1-mpls {
        local_ts = 0.0.0.0/0
        remote_ts = 0.0.0.0/0
        esp_proposals = aes256gcm16-ecp384
        mark_in = 11
        mark_out = 11
        rekey_time = 1h
        replay_window = 1024
        copy_dscp = out
        start_action = none
        dpd_action = clear
      }
    }
  }
  br1-inet {
    version = 2
    local_addrs = 192.0.2.5
    remote_addrs = 192.0.2.6
    proposals = aes256gcm16-prfsha384-ecp384
    # inet: ESP in UDP 4500 (fakes NAT detection)
    encap = yes
    # MOBIKE could move this SA onto the other transport. Each tunnel is pinned to one.
    mobike = no
    # Both tunnels to the same peer share one identity. Never let one replace the other.
    unique = never
    dpd_delay = 5s
    rekey_time = 4h
    local {
      auth = pubkey
      certs = hub.crt
      id = hub.sdwan.test
    }
    remote {
      auth = pubkey
      id = br1.sdwan.test
      revocation = relaxed
    }
    children {
      br1-inet {
        local_ts = 0.0.0.0/0
        remote_ts = 0.0.0.0/0
        esp_proposals = aes256gcm16-ecp384
        mark_in = 12
        mark_out = 12
        rekey_time = 1h
        replay_window = 1024
        copy_dscp = out
        start_action = none
        dpd_action = clear
      }
    }
  }
}
```

`scripts/spike_vti.sh`:

```bash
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
```

Tasks:

1. Write both Dockerfiles, `lab/strongswan.conf` and the spike files. Containerlab resolves relative bind paths from the topology file's directory, so the spike binds `.`, `../build/pki/<node>` and `../lab/strongswan.conf`. Use the PKI from phase 2 (`make pki` first: the spike binds `build/pki/hub` and `build/pki/br1`).
2. `make images`, then the image checks below.
3. `make spike`. If a check fails, `KEEP=1 make spike` leaves it up: `docker exec -it clab-spike-br1 bash`, then `swanctl --list-sas`, `ip xfrm state`, `ip xfrm policy`, `ip -s link show vti-mpls`, `tail -f /var/log/charon.log`.
4. If only "link 2 carries UDP 4500" or "ping over vti-inet" fails, that's W14. Note it, switch inet to `encap: esp` in the intent later, and move on.
5. Write down in `docs/decisions.md` what you saw: the `swanctl --list-sas` output (you'll reuse it as a test fixture), and whether ESP in UDP worked.

Image checks (put them in `make images-check` if you like):

1. `docker run --rm sdwanlab/edge dpkg-query -W -f='${Version}' strongswan-swanctl` prints `5.9.13-2ubuntu4.24.04.5` (`swanctl --version` needs a running charon)
2. `docker run --rm sdwanlab/edge test -x /usr/lib/ipsec/charon`
3. `docker run --rm sdwanlab/edge grep -q 'load = no' /etc/strongswan.d/charon/connmark.conf`
4. `docker run --rm sdwanlab/edge ls /usr/lib/ipsec/plugins/libstrongswan-gcm.so /usr/lib/ipsec/plugins/libstrongswan-openssl.so`
5. `docker run --rm sdwanlab/node sdwan --help` exits 0
6. `docker run --rm sdwanlab/node python3 --version` prints 3.12
7. `docker run --rm sdwanlab/node nft --version` prints 1.0.9
8. `docker run --rm sdwanlab/node iperf3 --version` prints 3.16

Files: `images/node/Dockerfile`, `images/edge/Dockerfile`, `lab/strongswan.conf`, `spike/*`, `scripts/spike_vti.sh`.

Commands: `make pki images && make spike`

Acceptance check: 8 image checks pass and `make spike` prints 7 PASS lines (6 if you fell back on W14, with the reason written in `docs/decisions.md`).

### Phase 4: Intent and render (12 h)

Goal: one YAML file describes the whole SD-WAN, `sdwan lint` catches every mistake listed below, and `sdwan render` produces every edge's bootstrap files exactly as shown here (golden tested).

`intents/intent.yaml`:

```yaml
# The whole SD-WAN in one file.
#   `sdwan render` turns it into every edge's bootstrap config (offline ZTP).
#   The controller serves the policy part (sla_classes and app_classes) to the
#   edge agents at run time, so a change here reaches every edge without a redeploy.
version: 1

transports:
  mpls:
    index: 1                      # VTI key = site index * 10 + transport index
    underlay: 198.51.100.0/24     # TEST-NET-2, RFC 5737
    encap: esp                    # plain ESP, IP protocol 50
    cost: high
    isp: {node: isp-a, ports: {hub: eth1, br1: eth2, br2: eth3}}
    baseline: {delay_ms: 4, jitter_ms: 1}      # per ISP hop, each direction
  inet:
    index: 2
    underlay: 203.0.113.0/24      # TEST-NET-3, RFC 5737
    encap: udp                    # ESP in UDP 4500 (strongSwan encap = yes)
    cost: low
    isp: {node: isp-b, ports: {hub: eth1, br1: eth2, br2: eth3}}
    baseline: {delay_ms: 10, jitter_ms: 3}

sites:
  hub:
    index: 0
    role: hub
    identity: hub.sdwan.test
    summary: 10.0.0.0/16
    lans:
      - {name: eth1, address: 10.0.10.1/24, zone: servers}
      - {name: eth4, address: 10.0.20.1/24, zone: mgmt}
    wan:
      mpls: {interface: eth2, address: 198.51.100.2/30, gateway: 198.51.100.1, shape_mbps: 100}
      inet: {interface: eth3, address: 203.0.113.2/30, gateway: 203.0.113.1, shape_mbps: 200}
  br1:
    index: 1
    role: branch
    identity: br1.sdwan.test
    summary: 10.1.0.0/16
    trunk: eth1
    lans:
      - {name: eth1.10, vlan: 10, address: 10.1.10.1/24, zone: data}
      - {name: eth1.20, vlan: 20, address: 10.1.20.1/24, zone: voice}
    wan:
      mpls: {interface: eth2, address: 198.51.100.6/30, gateway: 198.51.100.5, shape_mbps: 20}
      inet: {interface: eth3, address: 203.0.113.6/30, gateway: 203.0.113.5, shape_mbps: 50}
  br2:
    index: 2
    role: branch
    identity: br2.sdwan.test
    summary: 10.2.0.0/16
    trunk: eth1
    lans:
      - {name: eth1.10, vlan: 10, address: 10.2.10.1/24, zone: data}
      - {name: eth1.20, vlan: 20, address: 10.2.20.1/24, zone: voice}
    wan:
      mpls: {interface: eth2, address: 198.51.100.10/30, gateway: 198.51.100.9, shape_mbps: 20}
      inet: {interface: eth3, address: 203.0.113.10/30, gateway: 203.0.113.9, shape_mbps: 50}

overlay:
  tunnel_net: 10.255.0.0/16       # one /30 per tunnel: 10.255.<key>.0/30, hub .1, branch .2
  mtu: 1400
  fail_closed: 10.0.0.0/8         # blackholed on every edge: overlay space never leaves in clear text
  probe: {port: 4790, interval_ms: 200, timeout_ms: 1000, window: 25, down_after: 5}
  decision: {interval_ms: 1000, violation_evals: 3, preempt_hold_s: 30, warmup_s: 3}

ike:
  proposals: aes256gcm16-prfsha384-ecp384
  esp_proposals: aes256gcm16-ecp384      # the ecp384 here is the PFS group, used on rekey only
  dpd_delay: 5s
  ike_rekey: 4h
  child_rekey: 1h
  replay_window: 1024

sla_classes:
  realtime: {max_rtt_ms: 150, max_jitter_ms: 30, max_loss_pct: 1}
  business: {max_rtt_ms: 300, max_loss_pct: 3}
  best-effort: {}

# Order matters: the first class whose match fits a packet wins. `default` must be last.
app_classes:
  voice:
    mark: 0x100
    table: 110
    dscp: ef
    sla: realtime
    prefer: [mpls, inet]
    match: {zones: [voice], udp_ports: [5004]}
  interactive:
    mark: 0x200
    table: 120
    dscp: af21
    sla: business
    prefer: [mpls, inet]
    match: {tcp_ports: [80, 443]}
  bulk:
    mark: 0x300
    table: 130
    dscp: cs1
    sla: best-effort
    prefer: [inet, mpls]
    match: {tcp_ports: [5201]}
  default:
    mark: 0x400
    table: 140
    dscp: cs0
    sla: best-effort
    prefer: [inet, mpls]
    match: {}

# WAN egress queues, in percent of each WAN's shape_mbps. Matched on the OUTER
# header's DSCP (strongSwan copies inner to outer, copy_dscp = out).
qos:
  voice:       {classid: 10, prio: 0, rate_pct: 30, ceil_pct: 30, dscp: [ef, cs6], leaf: pfifo}
  interactive: {classid: 20, prio: 1, rate_pct: 30, ceil_pct: 100, dscp: [af21], leaf: fq_codel}
  bulk:        {classid: 30, prio: 2, rate_pct: 10, ceil_pct: 100, dscp: [cs1], leaf: fq_codel}
  default:     {classid: 40, prio: 1, rate_pct: 30, ceil_pct: 100, dscp: [], leaf: fq_codel}

controller:
  name: ctl.sdwan.test
  address: 10.0.20.10
  port: 8443
  poll_s: 10
```

What `sdwan.intent` derives (one place only, everything else asks it):

1. `hub` = the site with `role: hub`. `branches` = the others, sorted by index.
2. Tunnel between the hub and branch `b` over transport `t`: `key = b.index * 10 + t.index`, /30 = `tunnel_net` + `key * 256`, hub `.1`, branch `.2`. So br1 mpls is key 11, 10.255.11.0/30.
3. VTI name: branch `vti-<t>`, hub `vti-<b>-<t>`. IKE connection and child name: branch `hub-<t>`, hub `<b>-<t>`.
4. Peers: the hub's peers are the branches, each reaching that branch's summary. A branch has one peer, the hub, reaching the hub's summary and every other branch's summary (hub and spoke).
5. Hosts: the lab host on every LAN is the LAN's network address plus 10 (`Intent.host(site, zone)`): br1-host 10.1.10.10 and 10.1.20.10, dc-srv 10.0.10.10, ctl 10.0.20.10. labctl takes every address from here, and node names and management IPs from `sdwan.clab.yml`.
6. Policy (what the controller serves): `{"classes": {<class>: {"sla": <sla class thresholds>, "prefer": [...]}}}` for every app class. Version = the first 12 hex characters of `sha256(json.dumps(body, sort_keys=True, separators=(",", ":")))`. With the intent above that's **`cff62cd70e29`**, and with `intents/demos/voice-prefers-inet.yaml` it's **`ba167990388b`**. Comments and render-only fields don't change the version. `policy_for(site)` adds `"site"`.

Lint rules (`sdwan lint` exits 3 and prints every problem, not just the first):

1. `version` is 1.
2. Transport indexes unique, 1 to 9. Underlays are valid networks. `encap` is `esp` or `udp`. Every transport's `isp.ports` names every site.
3. Exactly one hub, and its index is 0. Site indexes unique, 0 to 9. Roles are `hub` or `branch`.
4. Summaries are valid and don't overlap. Every LAN address is inside its site's summary.
5. Every site has a WAN for every transport. WAN address inside the transport's underlay, gateway on the same subnet, `shape_mbps` a positive integer.
6. `tunnel_net` is /16 or larger. `fail_closed` covers every summary and `tunnel_net`.
7. Probe and decision parameters are integers.
8. No VTI key overlaps the class mark bits (0xf00). No interface name, derived VTI names included, is longer than 15 characters.
9. SLA classes only use `max_rtt_ms`, `max_jitter_ms`, `max_loss_pct`, all numbers at or above 0.
10. The last app class is `default`, and its match is empty. Marks are unique and each is one of 0x100 to 0xf00 in steps of 0x100. Tables are unique, 1 to 252 (253 to 255 are the kernel's default, main and local). DSCP names are known. `sla` names an SLA class. `prefer` lists every transport exactly once. Match keys are only `zones`, `udp_ports`, `tcp_ports`, and zones exist.
11. QoS has one queue per app class, unique class IDs, `rate_pct` adds up to 100 or less, `ceil_pct` at least `rate_pct`, leaf is `pfifo` or `fq_codel`, DSCP names known.
12. The controller's address is on one of the hub's LANs.
13. YAML that doesn't parse is a lint error, not a crash. So is a duplicate key (PyYAML would silently keep the last one).
14. Shape and safety checks run before the rules above, and if they fail the value rules don't run: every required key is there, no unknown keys, the right types, and every name that ends up in a file path, interface name, nft chain or shell script matches a strict pattern (sites, transports, zones and SLA classes `[a-z][a-z0-9-]*`, app classes `[a-z][a-z0-9_]*`, interfaces `[A-Za-z0-9][A-Za-z0-9_.-]*`). Also: ports 1 to 65535, VLANs 1 to 4094 and only with a trunk, MTU 576 to 9000, probe and decision values positive (`warmup_s` may be 0) and `down_after` no larger than `window`, QoS class IDs 2 to 99 (1:1 is the root class) and `prio` 0 to 7, `tunnel_net` overlaps no summary, only the last app class may have an empty match, and DSCP values are unique across app classes (the hub classifies transit traffic by DSCP).

Render rules:

1. One Jinja2 template per file (`swanctl.conf.j2`, `network.sh.j2`, `nftables.nft.j2`, `qos.sh.j2`), `StrictUndefined`, `trim_blocks` and `lstrip_blocks` on. `agent.json` is `json.dumps(..., indent=2, sort_keys=True)`.
2. Branches classify by destination port (they hold the clients). The hub classifies LAN traffic by source port (it holds the servers, so it sees replies), and transit traffic from the tunnels by the DSCP the branch already set.
3. Zone rules only appear on sites that have a LAN in that zone.
4. Bootstrap routes put every class on the first transport in its `prefer` list.
5. QoS TOS values are `DSCP << 2` in hex (EF 46 gives 0xb8).
6. Every generated file starts with the "GENERATED by `sdwan render` ... Do not edit by hand." line.

The golden outputs. `tests/golden/<site>/` holds all 15 files; these are br1's, rendered while writing this spec. br1's `swanctl.conf` is `spike/br1.conf` from phase 3 with the header line from rule 6 and these addresses: 192.0.2.2 becomes 198.51.100.6, 192.0.2.1 becomes 198.51.100.2, 192.0.2.6 becomes 203.0.113.6, 192.0.2.5 becomes 203.0.113.2.

`build/br1/network.sh`:

```bash
#!/bin/bash
# GENERATED by `sdwan render` from intent.yaml for br1. Do not edit by hand.
# Interfaces, underlay, VTIs, fail-closed blackhole, policy routing and the
# bootstrap class routes. The agent rewrites the class tables once it has probes.
set -euo pipefail

# Write /proc/sys directly: sysctl's dotted names break on interface names with
# dots in them (eth1.10).
setsys() { echo "$2" > "/proc/sys/$1"; }

# ---- Kernel ------------------------------------------------------------------
setsys net/ipv4/ip_forward 1
# Strict or loose reverse path filtering drops overlay traffic here: the reverse
# lookup for a remote site's source lands on the blackhole route. Effective value
# is max(all, interface), so all, default and every interface must be 0.
setsys net/ipv4/conf/all/rp_filter 0
setsys net/ipv4/conf/default/rp_filter 0

# ---- Management: eth0 is out of band only --------------------------------------
ip route del default 2>/dev/null || true
grep -q 'ctl.sdwan.test' /etc/hosts || echo '10.0.20.10 ctl.sdwan.test' >> /etc/hosts

# ---- LAN -----------------------------------------------------------------------
ip link set eth1 up
ip link add link eth1 name eth1.10 type vlan id 10
ip addr add 10.1.10.1/24 dev eth1.10
ip link set eth1.10 up
setsys net/ipv4/conf/eth1.10/rp_filter 0
ip link add link eth1 name eth1.20 type vlan id 20
ip addr add 10.1.20.1/24 dev eth1.20
ip link set eth1.20 up
setsys net/ipv4/conf/eth1.20/rp_filter 0

# ---- WAN underlay (one interface per transport, no default route) ---------------
ip addr add 198.51.100.6/30 dev eth2
ip link set eth2 up
setsys net/ipv4/conf/eth2/rp_filter 0
ip route add 198.51.100.0/24 via 198.51.100.5 dev eth2
ip addr add 203.0.113.6/30 dev eth3
ip link set eth3 up
setsys net/ipv4/conf/eth3/rp_filter 0
ip route add 203.0.113.0/24 via 203.0.113.5 dev eth3

# ---- Overlay: one VTI per tunnel. The key is the SA mark in swanctl.conf --------
ip tunnel add vti-mpls mode vti local 198.51.100.6 remote 198.51.100.2 key 11
ip addr add 10.255.11.2/30 dev vti-mpls
ip link set vti-mpls mtu 1400 up
# Decrypted packets arrive on the VTI with no policy of their own; skip the check.
setsys net/ipv4/conf/vti-mpls/disable_policy 1
setsys net/ipv4/conf/vti-mpls/rp_filter 0
ip tunnel add vti-inet mode vti local 203.0.113.6 remote 203.0.113.2 key 12
ip addr add 10.255.12.2/30 dev vti-inet
ip link set vti-inet mtu 1400 up
# Decrypted packets arrive on the VTI with no policy of their own; skip the check.
setsys net/ipv4/conf/vti-inet/disable_policy 1
setsys net/ipv4/conf/vti-inet/rp_filter 0

# ---- Fail closed: overlay space is never routed in clear text -------------------
ip route add blackhole 10.0.0.0/8

# ---- Policy routing --------------------------------------------------------------
# 900  traffic for this site's own prefixes uses main (connected routes)
# 950  locally generated overlay traffic (agent, pings) uses the default class
# 1000+ one rule per class mark; the agent owns the class tables
ip rule add to 10.1.0.0/16 lookup main pref 900
ip rule add iif lo to 10.0.0.0/8 lookup 140 pref 950
ip rule add fwmark 0x100/0xf00 lookup 110 pref 1000
ip rule add fwmark 0x200/0xf00 lookup 120 pref 1001
ip rule add fwmark 0x300/0xf00 lookup 130 pref 1002
ip rule add fwmark 0x400/0xf00 lookup 140 pref 1003

# ---- Bootstrap class routes: each class on its preferred transport -------------
ip route replace 10.0.0.0/16 dev vti-mpls table 110
ip route replace 10.2.0.0/16 dev vti-mpls table 110
ip route replace 10.0.0.0/16 dev vti-mpls table 120
ip route replace 10.2.0.0/16 dev vti-mpls table 120
ip route replace 10.0.0.0/16 dev vti-inet table 130
ip route replace 10.2.0.0/16 dev vti-inet table 130
ip route replace 10.0.0.0/16 dev vti-inet table 140
ip route replace 10.2.0.0/16 dev vti-inet table 140
```

`build/br1/nftables.nft`:

```
#!/usr/sbin/nft -f
# GENERATED by `sdwan render` from intent.yaml for br1. Do not edit by hand.
flush ruleset

# Between charon starting and `swanctl --load-all`, charon answers every peer with
# NO_PROPOSAL_CHOSEN. A branch whose trap policy gets that answer can't try again
# until the kernel's acquire state expires (xfrm_acq_expires, 165 s). A dropped
# packet only costs a retransmit (4 s), so IKE is dropped until start.sh deletes
# this table, right after the connections are loaded.
table inet sdwan_boot {
  chain input {
    type filter hook input priority filter - 10; policy accept;
    udp dport {{ ike_ports }} drop
  }
}

table inet sdwan {
  # Packets that tried to leave a LAN straight onto a WAN in clear text.
  counter leak {}

  # ---- Classification and trust boundary -------------------------------------
  # Runs before the routing decision, so the mark picks the class table.
  # DSCP is rewritten here: hosts can't mark their own traffic EF.
  chain classify {
    type filter hook prerouting priority mangle; policy accept;
    iifname { "eth1.20" } jump c_voice
    iifname { "eth1.10", "eth1.20" } udp dport { 5004 } jump c_voice
    iifname { "eth1.10", "eth1.20" } tcp dport { 80, 443 } jump c_interactive
    iifname { "eth1.10", "eth1.20" } tcp dport { 5201 } jump c_bulk
    iifname { "eth1.10", "eth1.20" } jump c_default
  }

  chain c_voice {
    meta mark set 0x100 ip dscp set ef accept
  }

  chain c_interactive {
    meta mark set 0x200 ip dscp set af21 accept
  }

  chain c_bulk {
    meta mark set 0x300 ip dscp set cs1 accept
  }

  chain c_default {
    meta mark set 0x400 ip dscp set cs0 accept
  }

  # ---- The router itself -------------------------------------------------------
  chain input {
    type filter hook input priority filter; policy drop;
    ct state established,related accept
    ct state invalid drop
    iif "lo" accept
    meta l4proto icmp accept
    iifname { "eth2", "eth3" } udp dport { 500, 4500 } accept
    iifname { "eth2", "eth3" } meta l4proto esp accept
    iifname "vti-*" udp dport 4790 accept
    iifname "eth0" tcp dport 9101 accept
    iifname { "eth1.10", "eth1.20" } accept
    counter comment "input dropped"
  }

  # ---- Through traffic -----------------------------------------------------------
  chain forward {
    type filter hook forward priority filter; policy drop;
    iifname { "eth1.10", "eth1.20" } oifname { "eth2", "eth3" } counter name leak drop
    ct state established,related accept
    ct state invalid drop
    iifname { "eth1.10", "eth1.20" } oifname "vti-*" accept
    iifname "vti-*" oifname { "eth1.10", "eth1.20" } accept
    iifname { "eth1.10", "eth1.20" } oifname { "eth1.10", "eth1.20" } accept
    counter comment "forward dropped"
  }

  # ---- TCP MSS clamp into the tunnels ---------------------------------------------
  chain mss {
    type filter hook forward priority mangle; policy accept;
    oifname "vti-*" tcp flags syn tcp option maxseg size set rt mtu
  }
}
```

`build/br1/qos.sh`:

```bash
#!/bin/bash
# GENERATED by `sdwan render` from intent.yaml for br1. Do not edit by hand.
# WAN egress QoS. Usage: qos.sh on | fifo | off
#   on    HTB shaped to the circuit rate, policed priority queue for voice
#   fifo  same shaped rate, one FIFO queue (the "no QoS" baseline for S13)
#   off   no qdisc at all (veth line rate, nothing ever queues)
# Filters match the OUTER header's DSCP: VTI rewrites the skb mark, so the class
# mark set by nftables can't be trusted out here.
set -euo pipefail
MODE="${1:-on}"
case "$MODE" in on|fifo|off) ;; *) echo "usage: $0 on|fifo|off" >&2; exit 2 ;; esac

shape() {   # shape <iface> <rate_kbit>
  local dev="$1" rate="$2"
  tc qdisc del dev "$dev" root 2>/dev/null || true
  [ "$MODE" = off ] && return 0
  tc qdisc add dev "$dev" root handle 1: htb default 40
  tc class add dev "$dev" parent 1: classid 1:1 htb rate "${rate}kbit" ceil "${rate}kbit"
  if [ "$MODE" = fifo ]; then
    tc class add dev "$dev" parent 1:1 classid 1:40 htb rate "${rate}kbit" ceil "${rate}kbit"
    tc qdisc add dev "$dev" parent 1:40 handle 40: pfifo limit 100
    return 0
  fi
  # voice: 30% guaranteed, 30% max, prio 0
  tc class add dev "$dev" parent 1:1 classid 1:10 htb \
    rate "$((rate * 30 / 100))kbit" ceil "$((rate * 30 / 100))kbit" prio 0
  tc qdisc add dev "$dev" parent 1:10 handle 10: pfifo limit 50
  tc filter add dev "$dev" parent 1: protocol ip prio 1 u32 match ip tos 0xb8 0xfc flowid 1:10
  tc filter add dev "$dev" parent 1: protocol ip prio 1 u32 match ip tos 0xc0 0xfc flowid 1:10
  # interactive: 30% guaranteed, 100% max, prio 1
  tc class add dev "$dev" parent 1:1 classid 1:20 htb \
    rate "$((rate * 30 / 100))kbit" ceil "$((rate * 100 / 100))kbit" prio 1
  tc qdisc add dev "$dev" parent 1:20 handle 20: fq_codel
  tc filter add dev "$dev" parent 1: protocol ip prio 1 u32 match ip tos 0x48 0xfc flowid 1:20
  # bulk: 10% guaranteed, 100% max, prio 2
  tc class add dev "$dev" parent 1:1 classid 1:30 htb \
    rate "$((rate * 10 / 100))kbit" ceil "$((rate * 100 / 100))kbit" prio 2
  tc qdisc add dev "$dev" parent 1:30 handle 30: fq_codel
  tc filter add dev "$dev" parent 1: protocol ip prio 1 u32 match ip tos 0x20 0xfc flowid 1:30
  # default: 30% guaranteed, 100% max, prio 1
  tc class add dev "$dev" parent 1:1 classid 1:40 htb \
    rate "$((rate * 30 / 100))kbit" ceil "$((rate * 100 / 100))kbit" prio 1
  tc qdisc add dev "$dev" parent 1:40 handle 40: fq_codel
}

shape eth2 20000   # mpls, 20 Mbit/s
shape eth3 50000   # inet, 50 Mbit/s
```

`build/br1/agent.json`:

```json
{
  "classes": {
    "bulk": {
      "mark": 768,
      "table": 130
    },
    "default": {
      "mark": 1024,
      "table": 140
    },
    "interactive": {
      "mark": 512,
      "table": 120
    },
    "voice": {
      "mark": 256,
      "table": 110
    }
  },
  "controller": {
    "ca": "/etc/swanctl/x509ca/sdwan-ca.crt",
    "cache": "/var/lib/sdwan/policy.json",
    "cert": "/etc/swanctl/x509/br1.crt",
    "key": "/etc/swanctl/private/br1.key",
    "poll_s": 10,
    "url": "https://ctl.sdwan.test:8443/v1/policy/br1"
  },
  "decision": {
    "interval_ms": 1000,
    "preempt_hold_s": 30,
    "violation_evals": 3,
    "warmup_s": 3
  },
  "decision_log": "/var/log/sdwan/decisions.jsonl",
  "metrics": {
    "host": "0.0.0.0",
    "port": 9101
  },
  "peers": {
    "hub": {
      "prefixes": [
        "10.0.0.0/16",
        "10.2.0.0/16"
      ],
      "tunnels": {
        "inet": {
          "dev": "vti-inet",
          "ike": "hub-inet",
          "key": 12,
          "local": "10.255.12.2",
          "remote": "10.255.12.1"
        },
        "mpls": {
          "dev": "vti-mpls",
          "ike": "hub-mpls",
          "key": 11,
          "local": "10.255.11.2",
          "remote": "10.255.11.1"
        }
      }
    }
  },
  "policy": {
    "classes": {
      "bulk": {
        "prefer": [
          "inet",
          "mpls"
        ],
        "sla": {}
      },
      "default": {
        "prefer": [
          "inet",
          "mpls"
        ],
        "sla": {}
      },
      "interactive": {
        "prefer": [
          "mpls",
          "inet"
        ],
        "sla": {
          "max_loss_pct": 3,
          "max_rtt_ms": 300
        }
      },
      "voice": {
        "prefer": [
          "mpls",
          "inet"
        ],
        "sla": {
          "max_jitter_ms": 30,
          "max_loss_pct": 1,
          "max_rtt_ms": 150
        }
      }
    },
    "site": "br1",
    "version": "cff62cd70e29"
  },
  "probe": {
    "down_after": 5,
    "interval_ms": 200,
    "port": 4790,
    "timeout_ms": 1000,
    "tos": 192,
    "window": 25
  },
  "role": "branch",
  "site": "br1"
}
```

Where the hub differs (all from the rendered golden files):

1. `swanctl.conf` has four connections, `br1-mpls`, `br1-inet`, `br2-mpls`, `br2-inet`, each like `spike/hub.conf`'s blocks: `start_action = none`, `dpd_action = clear`, no `keyingtries`, `local_addrs` 198.51.100.2 or 203.0.113.2, `remote_addrs` the branch's WAN address, marks 11, 12, 21, 22.
2. `network.sh` has no trunk and no VLANs, LANs `eth1 10.0.10.1/24` and `eth4 10.0.20.1/24`, underlay routes via 198.51.100.1 and 203.0.113.1, four VTIs (`vti-br1-mpls local 198.51.100.2 remote 198.51.100.6 key 11`, and so on), rule `to 10.0.0.0/16 lookup main pref 900`, and bootstrap routes for `10.1.0.0/16` and `10.2.0.0/16` per class table.
3. `nftables.nft` classify chain:

```
  chain classify {
    type filter hook prerouting priority mangle; policy accept;
    iifname { "eth1", "eth4" } udp sport { 5004 } jump c_voice
    iifname { "eth1", "eth4" } tcp sport { 80, 443 } jump c_interactive
    iifname { "eth1", "eth4" } tcp sport { 5201 } jump c_bulk
    iifname { "eth1", "eth4" } jump c_default
    iifname "vti-*" ip dscp ef jump c_voice
    iifname "vti-*" ip dscp af21 jump c_interactive
    iifname "vti-*" ip dscp cs1 jump c_bulk
    iifname "vti-*" jump c_default
  }
```

and the forward chain has one more rule, `iifname "vti-*" oifname "vti-*" accept` (branch to branch).

4. `qos.sh` shapes eth2 at 100000 kbit and eth3 at 200000 kbit.
5. `agent.json` has two peers, `br1` (prefixes `10.1.0.0/16`, tunnels `vti-br1-mpls` key 11 local 10.255.11.1 remote 10.255.11.2, and `vti-br1-inet` key 12) and `br2` (`10.2.0.0/16`, keys 21 and 22).

br2's files are br1's with: `10.1.` becomes `10.2.` (and br1's `10.2.0.0/16` peer prefix becomes `10.1.0.0/16`), 198.51.100.6 and .5 become .10 and .9, 203.0.113.6 and .5 become .10 and .9, keys 11 and 12 become 21 and 22 (and the /30s to 10.255.21.x and 10.255.22.x), `br1` becomes `br2`.

Tests to write (`tests/test_intent.py`, `tests/test_render.py`):

1. The default intent loads with no lint errors: 3 sites, 4 tunnels, keys 11, 12, 21, 22, the /30s above.
2. One test per lint rule, each with a minimal broken copy of the intent, asserting the exact error text. At least 20.
3. Policy version `cff62cd70e29` for the default, `ba167990388b` for the demo, and unchanged when only a comment changes.
4. Golden: `render_site(intent, site)[name] == tests/golden/<site>/<name>` for every site and file (15 tests).
5. Semantic checks that survive a golden regeneration: branches have `keyingtries = 0` and `start_action = trap|start`, the hub has `start_action = none`, inet connections have `encap = yes`, `mark_in` equals the VTI key everywhere, no `ip route add default` anywhere, `blackhole 10.0.0.0/8` on every edge, voice's bootstrap route uses the mpls VTI.
6. `sdwan lint --intent intents/demos/broken.yaml` exits 3 with `app_classes: marks must be unique`.

Files: `sdwan/intent.py`, `sdwan/render.py`, `sdwan/templates/*.j2`, `intents/intent.yaml`, `intents/demos/voice-prefers-inet.yaml` (the intent with voice's `prefer: [inet, mpls]`), `intents/demos/broken.yaml` (the intent with interactive's `mark: 0x100`), `tests/test_intent.py`, `tests/test_render.py`, `tests/golden/**`.

Commands: `make render && make golden && git diff --stat tests/golden && make test`

Acceptance check: `make render` exits 0 (lint, render, shellcheck on the rendered scripts), `make test` passes with at least 40 tests, and `git diff tests/golden` is empty after a second `make golden`.

### Phase 5: Underlay, ISPs, hosts, WAN emulation (6 h)

Goal: the full topology from 2.2 is up, both transports work hop by hop with their baseline delay, VLANs and source routing on the hosts work, and nothing has a default route. No IPsec yet (`LAB_IPSEC: "0"`), so overlay traffic is dropped at the edges: fail closed from day one.

`sdwan.clab.yml`:

```yaml
name: sdwan

# Own management range and bridge, so this lab can run next to Containerlab's
# default (172.20.20.0/24), Routing-Lab-as-Code (172.20.21.0/24) and the PKI lab
# (172.20.23.0/24). Every node's binds are listed in full on purpose: don't rely
# on kind-level binds merging with node-level binds.
mgmt:
  network: sdwan-mgmt
  ipv4-subnet: 172.20.24.0/24

topology:
  nodes:
    # ---- edges -----------------------------------------------------------------
    hub:
      kind: linux
      image: sdwanlab/edge:latest
      mgmt-ipv4: 172.20.24.11
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/edge:/lab/node:ro
        - lab/strongswan.conf:/etc/strongswan.conf:ro
        - build/hub:/lab/conf:ro
        - build/pki/hub:/lab/pki:ro
      env:
        LAB_IFACES: eth1 eth2 eth3 eth4
        LAB_IPSEC: "1"
        LAB_AGENT: "1"
      sysctls:
        net.ipv4.ip_forward: 1
        net.ipv4.conf.all.rp_filter: 0
        net.ipv4.conf.default.rp_filter: 0
      cmd: bash /lab/node/start.sh

    br1:
      kind: linux
      image: sdwanlab/edge:latest
      mgmt-ipv4: 172.20.24.21
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/edge:/lab/node:ro
        - lab/strongswan.conf:/etc/strongswan.conf:ro
        - build/br1:/lab/conf:ro
        - build/pki/br1:/lab/pki:ro
      env:
        LAB_IFACES: eth1 eth2 eth3
        LAB_IPSEC: "1"
        LAB_AGENT: "1"
      sysctls:
        net.ipv4.ip_forward: 1
        net.ipv4.conf.all.rp_filter: 0
        net.ipv4.conf.default.rp_filter: 0
      cmd: bash /lab/node/start.sh

    br2:
      kind: linux
      image: sdwanlab/edge:latest
      mgmt-ipv4: 172.20.24.31
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/edge:/lab/node:ro
        - lab/strongswan.conf:/etc/strongswan.conf:ro
        - build/br2:/lab/conf:ro
        - build/pki/br2:/lab/pki:ro
      env:
        LAB_IFACES: eth1 eth2 eth3
        LAB_IPSEC: "1"
        LAB_AGENT: "1"
      sysctls:
        net.ipv4.ip_forward: 1
        net.ipv4.conf.all.rp_filter: 0
        net.ipv4.conf.default.rp_filter: 0
      cmd: bash /lab/node/start.sh

    # ---- underlay carriers and WAN emulators ---------------------------------------
    isp-a:
      kind: linux
      image: sdwanlab/node:latest
      mgmt-ipv4: 172.20.24.41
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/impair.sh:/lab/impair.sh:ro
        - lab/nodes/isp:/lab/node:ro
      env:
        LAB_ADDRS: eth1=198.51.100.1/30 eth2=198.51.100.5/30 eth3=198.51.100.9/30
        LAB_DELAY: "4"
        LAB_JITTER: "1"
      cmd: bash /lab/node/start.sh

    isp-b:
      kind: linux
      image: sdwanlab/node:latest
      mgmt-ipv4: 172.20.24.42
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/impair.sh:/lab/impair.sh:ro
        - lab/nodes/isp:/lab/node:ro
      env:
        LAB_ADDRS: eth1=203.0.113.1/30 eth2=203.0.113.5/30 eth3=203.0.113.9/30
        LAB_DELAY: "10"
        LAB_JITTER: "3"
      cmd: bash /lab/node/start.sh

    # ---- branch LANs -------------------------------------------------------------------
    br1-host:
      kind: linux
      image: sdwanlab/node:latest
      mgmt-ipv4: 172.20.24.22
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/host:/lab/node:ro
      env:
        LAB_DATA: 10 10.1.10.10/24 10.1.10.1
        LAB_VOICE: 20 10.1.20.10/24 10.1.20.1
      cmd: bash /lab/node/start.sh

    br2-host:
      kind: linux
      image: sdwanlab/node:latest
      mgmt-ipv4: 172.20.24.32
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/host:/lab/node:ro
      env:
        LAB_DATA: 10 10.2.10.10/24 10.2.10.1
        LAB_VOICE: 20 10.2.20.10/24 10.2.20.1
      cmd: bash /lab/node/start.sh

    # ---- data centre -------------------------------------------------------------------
    dc-srv:
      kind: linux
      image: sdwanlab/node:latest
      mgmt-ipv4: 172.20.24.12
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/dcsrv:/lab/node:ro
      env:
        LAB_VOIP: "1"
      cmd: bash /lab/node/start.sh

    ctl:
      kind: linux
      image: sdwanlab/node:latest
      mgmt-ipv4: 172.20.24.13
      binds:
        - lab/common.sh:/lab/common.sh:ro
        - lab/nodes/ctl:/lab/node:ro
        - build/pki/ctl:/lab/pki:ro
        - build/ctl:/lab/ctl:ro
      env:
        LAB_CONTROLLER: "1"
      cmd: bash /lab/node/start.sh

  links:
    - endpoints: ["hub:eth1", "dc-srv:eth1"]
    - endpoints: ["hub:eth2", "isp-a:eth1"]
    - endpoints: ["hub:eth3", "isp-b:eth1"]
    - endpoints: ["hub:eth4", "ctl:eth1"]
    - endpoints: ["br1:eth1", "br1-host:eth1"]
    - endpoints: ["br1:eth2", "isp-a:eth2"]
    - endpoints: ["br1:eth3", "isp-b:eth2"]
    - endpoints: ["br2:eth1", "br2-host:eth1"]
    - endpoints: ["br2:eth2", "isp-a:eth3"]
    - endpoints: ["br2:eth3", "isp-b:eth3"]
```

`lab/common.sh`:

```bash
# shellcheck shell=bash
# Sourced by every node's start.sh.

wait_ifaces() {            # Containerlab adds data links after the container starts.
  local i n
  for i in "$@"; do
    n=0
    until ip link show "$i" >/dev/null 2>&1; do
      n=$((n + 1)); [ "$n" -gt 240 ] && { echo "timeout waiting for $i" >&2; exit 1; }
      sleep 0.5
    done
  done
}

no_default() {             # eth0 is management only: never a default route through it.
  ip route del default 2>/dev/null || true
}

ready() { touch /tmp/ready; echo "$(hostname) ready"; }
```

`lab/impair.sh`:

```bash
#!/bin/bash
# impair.sh <iface> <delay_ms> <jitter_ms> <loss_pct>     (runs on isp-a and isp-b)
# Same netem impairment on both directions of one ISP port: egress directly,
# ingress through an IFB device, because tc can only queue on egress.
#   impair.sh eth2 4 1 0      baseline for isp-a's port toward br1
#   impair.sh eth2 4 1 100    blackout
set -euo pipefail
dev="${1:?iface}" delay="${2:?delay_ms}" jitter="${3:?jitter_ms}" loss="${4:?loss_pct}"
ifb="ifb-$dev"
if ! ip link show "$ifb" >/dev/null 2>&1; then
  ip link add "$ifb" type ifb
  ip link set "$ifb" up
  tc qdisc add dev "$dev" handle ffff: ingress
  tc filter add dev "$dev" parent ffff: protocol all prio 1 matchall \
    action mirred egress redirect dev "$ifb"
fi
args=(delay "${delay}ms")
if [ "$jitter" != 0 ]; then args+=("${jitter}ms"); fi
if [ "$loss" != 0 ]; then args+=(loss "${loss}%"); fi
for d in "$dev" "$ifb"; do
  tc qdisc replace dev "$d" root netem "${args[@]}" limit 10000
done
echo "$dev: ${args[*]} (both directions)"
```

`lab/nodes/isp/start.sh`:

```bash
#!/bin/bash
# isp-a / isp-b: a router with three /30s and a WAN emulator on every port.
# LAB_ADDRS   "eth1=198.51.100.1/30 eth2=198.51.100.5/30 eth3=198.51.100.9/30"
# LAB_DELAY   baseline one-way delay per port in ms     LAB_JITTER  baseline jitter in ms
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1 eth2 eth3
no_default
echo 1 > /proc/sys/net/ipv4/ip_forward
for pair in $LAB_ADDRS; do
  ip addr add "${pair#*=}" dev "${pair%%=*}"
  ip link set "${pair%%=*}" up
done
for i in eth1 eth2 eth3; do
  bash /lab/impair.sh "$i" "$LAB_DELAY" "$LAB_JITTER" 0
done
ready
exec sleep infinity
```

`lab/nodes/host/start.sh`:

```bash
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
```

`lab/nodes/dcsrv/start.sh`:

```bash
#!/bin/bash
# dc-srv: the applications the branches use.
#   TCP 80 http.server (interactive)   TCP 5201 iperf3 (bulk)   UDP 5004 VoIP receiver
#   The receiver's results are on the management interface, TCP 9102.
# LAB_VOIP  1 to start the VoIP receiver (phase 8+)
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1
no_default
ip addr add 10.0.10.10/24 dev eth1 && ip link set eth1 up
ip route add default via 10.0.10.1 dev eth1
mkdir -p /srv/www && echo "dc-srv" > /srv/www/index.html
iperf3 -s -p 5201 -D
python3 -m http.server 80 --directory /srv/www >/var/log/http.log 2>&1 &
if [ "${LAB_VOIP:-1}" = 1 ]; then
  sdwan voip recv --port 5004 --metrics-port 9102 &
fi
ready
wait -n
```

`lab/nodes/ctl/start.sh`:

```bash
#!/bin/bash
# ctl: the SD-WAN controller. Serves build/ctl/intent.yaml (make push) over mutual TLS.
# LAB_CONTROLLER  1 to start the controller (phase 10+)
set -euo pipefail
. /lab/common.sh
wait_ifaces eth1
no_default
ip addr add 10.0.20.10/24 dev eth1 && ip link set eth1 up
ip route add default via 10.0.20.1 dev eth1
ready
[ "${LAB_CONTROLLER:-1}" = 1 ] || exec sleep infinity
exec sdwan controller --intent /lab/ctl/intent.yaml \
  --ca /lab/pki/sdwan-ca.crt --cert /lab/pki/ctl.crt --key /lab/pki/ctl.key \
  --crl /lab/pki/sdwan-ca.crl --listen 0.0.0.0:8443
```

`lab/nodes/edge/start.sh` (final form; the flags decide what starts):

```bash
#!/bin/bash
# hub, br1, br2: network, firewall, QoS, IPsec, then the agent.
# Everything site specific comes from /lab/conf (rendered by `sdwan render`).
# LAB_IFACES   data interfaces to wait for, e.g. "eth1 eth2 eth3"
# LAB_IPSEC    1 to start charon (phase 6+)     LAB_AGENT  1 to start the agent (phase 9+)
set -euo pipefail
. /lab/common.sh
# shellcheck disable=SC2086
wait_ifaces $LAB_IFACES
bash /lab/conf/network.sh
nft -f /lab/conf/nftables.nft
bash /lab/conf/qos.sh on

if [ "${LAB_IPSEC:-1}" = 1 ]; then
  cp -r /lab/pki/. /etc/swanctl/              # x509ca/ x509/ private/ x509crl/
  chmod 600 /etc/swanctl/private/*
  cp /lab/conf/swanctl.conf /etc/swanctl/swanctl.conf
  /usr/lib/ipsec/charon &
  until swanctl --stats >/dev/null 2>&1; do sleep 0.2; done
  swanctl --load-all --noprompt
fi
nft delete table inet sdwan_boot                # IKE may reach charon now (nftables.nft)

if [ "${LAB_AGENT:-1}" = 1 ]; then
  mkdir -p /var/lib/sdwan /var/log/sdwan
  sdwan agent --config /lab/conf/agent.json &     # logs go to docker logs
fi

ready
# Exit (and let Containerlab show the node as down) if charon or the agent dies.
if [ "$(jobs -p | wc -l)" -gt 0 ]; then wait -n; else exec sleep infinity; fi
```

Tasks:

1. Write the topology and every start script. Set `LAB_IPSEC`, `LAB_AGENT`, `LAB_VOIP` and `LAB_CONTROLLER` to `"0"` for now. dc-srv and ctl read their flag too, so they don't die running code that isn't built yet.
2. Implement `sdwan/labctl/docker.py`: `node_exec(node, cmd, timeout=30) -> (rc, stdout, stderr)` runs `docker exec clab-sdwan-<node> bash -lc <cmd>`, and `node_exec_bg(node, cmd)` runs it with `docker exec -d`.
3. Implement `sdwan lab wait`: polls `test -f /tmp/ready` on all 9 nodes until all are ready or the timeout passes (exit 1, naming the nodes that aren't ready).
4. Implement `sdwan lab check underlay`, printing PASS/FAIL per check:
   1. Every node is ready.
   2. No edge or ISP has a default route, and no node has one via eth0. The hosts, dc-srv and ctl do have a default route, via their LAN gateway, which is what start.sh gives them.
   3. br1 and br2 reach the hub's mpls address (198.51.100.2), average RTT 12 to 24 ms (baseline 16).
   4. br1 and br2 reach the hub's inet address (203.0.113.2), average RTT 30 to 50 ms (baseline 40). The bounds are baseline minus 25%, and plus 25% or 8 ms, whichever is more; the baseline is 4 x the intent's per-port `delay_ms`.
   5. `ip route get` for each hub WAN address on each branch names that transport's WAN interface (`dev eth2` for mpls, `dev eth3` for inet): transports don't mix.
   6. br1-host reaches 10.1.10.1 and 10.1.20.1; br2-host likewise.
   7. `ip route get 10.0.10.10 from 10.1.20.10` on br1-host says `dev eth1.20` (W29), and the same on br2-host.
   8. `tc qdisc show` on every ISP port and its `ifb-` twin shows netem with that transport's baseline (12 qdiscs).
   9. Fail closed: while each host pings 10.0.10.10, tcpdump on its ISP ports sees no packet to or from 10.0.0.0/8. In phase 5 the ping is blackholed at the edge; from phase 6 it rides a tunnel. Either way nothing crosses a WAN in clear text, so the check holds in every phase (`make check` runs it).
5. Why the RTT numbers: a branch to hub packet crosses two ISP ports, and each port delays both directions, so the RTT is 4 x the per-port delay: 4 x 4 = 16 ms on mpls, 4 x 10 = 40 ms on inet, plus jitter.

Commands: `make render deploy wait && .venv/bin/sdwan lab check underlay`

Acceptance check: all 9 underlay checks PASS. `make status` shows 9 running nodes with the management IPs in section 2.3.

### Phase 6: Overlay IPsec and bootstrap routes (8 h)

Goal: four IKEv2 tunnels with certificates, each on its own transport, carrying overlay traffic on the bootstrap routes. S01 to S04 pass by hand.

Tasks:

1. Set `LAB_IPSEC: "1"` on hub, br1, br2. `make redeploy wait`.
2. Implement `sdwan lab check ike`:
   1. hub: `br1-mpls`, `br1-inet`, `br2-mpls`, `br2-inet` all `ESTABLISHED`, each with its child `INSTALLED`.
   2. br1 and br2: `hub-mpls` and `hub-inet` `ESTABLISHED` and `INSTALLED`.
   3. IKE algorithm line is `AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384`.
   4. `ip xfrm policy` on every edge shows exactly its VTI keys as marks (hub 0xb, 0xc, 0x15, 0x16, that is 11, 12, 21, 22) and no unmarked 0.0.0.0/0 `dir` policy. charon's per-socket bypass policies (`socket in`, `socket out`, no mark) are expected and ignored.
3. Implement `sdwan lab check overlay`:
   1. Every branch pings the hub end of both its VTIs (br1: 10.255.11.1 and 10.255.12.1).
   2. Every branch host pings dc-srv 10.0.10.10 and the other branch hosts (br1-host to br2-host 10.2.10.10).
   3. Every branch host gets `dc-srv` from `curl http://10.0.10.10/`.
   4. While br1 pings 10.255.11.1, `tcpdump -nni eth2 'ip proto 50'` on isp-a sees packets and `udp port 4500` sees none. While br1 pings 10.255.12.1, isp-b eth2 sees `udp port 4500` and no `ip proto 50` (S04, needs W14 to hold). Same for br2 on eth3.
   5. The leak counter (`nft list counter inet sdwan leak`) is 0 on every edge.
4. Capture `swanctl --list-sas --noblock` from the hub and from br1 into `tests/fixtures/list-sas-hub.txt` and `list-sas-br1.txt`. Write `sdwan/agent/ike.py`'s parser against them (tests: 4 established on the hub, children installed, an `INSTALLED` child under a `REKEYING` IKE_SA still counts). The inet child shows its mode as `TUNNEL-in-UDP` (checked on 5.9.13), the mpls child as `TUNNEL`.
5. Things to look at while it's up, because interviews ask: `ip xfrm state` (SPIs, the `aead rfc4106(gcm(aes))` algorithm, `encap type espinudp sport 4500 dport 4500` on inet, `mark 0xb/0xffffffff`), `ip -s tunnel show`, `swanctl --list-conns`, `swanctl --list-certs`.

What `swanctl --list-sas --noblock` prints on br1 (from `tests/fixtures/list-sas-br1.txt`; the plugin warnings go to stderr). The `in`/`out` lines show the mark next to the SPI, and they end in `0s ago` only once packets have flowed:

```
hub-mpls: #1, ESTABLISHED, IKEv2, aa2c8cd75eb82201_i* 5065ae894d12def3_r
  local  'br1.sdwan.test' @ 198.51.100.6[500]
  remote 'hub.sdwan.test' @ 198.51.100.2[500]
  AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384
  established 18s ago, rekeying in 13559s
  hub-mpls: #3, reqid 1, INSTALLED, TUNNEL, ESP:AES_GCM_16-256
    installed 18s ago, rekeying in 3298s, expires in 3942s
    in  ca86ca7f (0x0000000b),    459 bytes,     5 packets,     0s ago
    out c224a42c (0x0000000b),    341 bytes,     5 packets,     0s ago
    local  0.0.0.0/0
    remote 0.0.0.0/0
```

Note the first CHILD_SA shows no DH group (W15). After B05's forced rekey it shows `ESP:AES_GCM_16-256/ECP_384`.

Files: `sdwan/labctl/checks.py`, `sdwan/agent/ike.py`, `tests/test_ike.py`, `tests/fixtures/list-sas-*.txt`.

Commands: `make redeploy wait && .venv/bin/sdwan lab check ike && .venv/bin/sdwan lab check overlay`

Acceptance check: both checks print only PASS, and `make test` passes with the parser tests.

### Phase 7: Classification and QoS (8 h)

Goal: the trust boundary marks and re-marks DSCP, the class tables steer each class to its preferred transport, and the WAN queues match on the outer DSCP. S05 and S06 pass by hand.

Tasks:

1. The rendered `nftables.nft` and `qos.sh` have been loading since phase 5. Now prove them. Before changing the template, check syntax inside the image: `docker run --rm --cap-add NET_ADMIN -v $PWD/build/br1:/c sdwanlab/node nft -c -f /c/nftables.nft` (the check talks to the kernel, so it needs NET_ADMIN).
2. Implement `sdwan lab check classes`:
   1. On br1, `ip route get 10.0.10.10 from 10.1.10.10 iif eth1.10 mark 0x100` says `dev vti-mpls`, `mark 0x200` says `vti-mpls`, `mark 0x300` says `vti-inet`, `mark 0x400` says `vti-inet`. Same on br2, and on the hub toward each branch host from `10.0.10.10 iif eth1` (16 lookups). The `from ... iif` matters: without it `ip route get` asks about the edge's own traffic, rule 950 (W27) catches it first and every mark answers `vti-inet`.
   2. `ip rule` on every edge shows rules 900, 950, 1000, 1001, 1002, 1003 exactly as rendered, and no other rule from 900 up apart from the kernel's `main` and `default` lookups.
   3. `tc -s class show` on both WANs of every edge shows classes 1:1, 1:10, 1:20, 1:30, 1:40 with the rendered rates and ceilings. On br1 eth2 that's rates 20000, 6000, 6000, 2000 and 6000 kbit (20 Mbit/s and 30%, 30%, 10%, 30%; tc prints them as `20Mbit`, `6Mbit`, `2Mbit`).
   4. From each branch host, `ping -Q 0 -I <voice address> 10.0.10.10` (the edge re-marks it EF by zone; phase 8's voice stream works too). On that branch's isp-a port, tcpdump counts ESP packets with `ip[1] & 0xfc == 0xb8` (S05: EF set at the trust boundary, copied to the outer header).
   5. Trust boundary: from each branch host's data address, `ping -Q 0xb8 10.0.10.10` (the host claims EF). On the isp-b port the outer header is `tos 0x00` and none is `0xb8`: it was re-marked CS0 as default class traffic and went to inet.
   6. During step 4, the voice queue 1:10 on the branch's mpls WAN counts the packets (its counter goes up by at least 3).
3. Things to understand here, not just make pass: why the mark mask is 0xf00 (W11), why QoS can't use the mark (W34), and what `ip route get ... mark` is actually asking the kernel.

Files: `sdwan/labctl/checks.py` (classes), `tests/test_checks.py`.

Commands: `.venv/bin/sdwan lab check classes`

Acceptance check: every classes check PASS, including the outer `tos 0xb8` on isp-a and the re-marked `tos 0x0` for the host that tried to claim EF.

### Phase 8: VoIP tool and the scenario runner (10 h)

Goal: a voice stream you can measure end to end, impairments you can apply by name, and a runner that turns `verify/scenarios.yaml` into PASS/FAIL with recorded timings. Every phase after this adds scenarios instead of hand-run checks.

**The VoIP tool (`sdwan/voip.py`)**

1. Packet: `magic b'VOIP' | stream u32 | seq u32 | t_send_ns u64` (20 bytes, network order, `struct` format `!4sIIQ`), padded with zeros to 172 bytes (G.711 with 20 ms frames: 160 bytes of audio plus a 12 byte RTP header). 50 packets per second.
2. `send(dst, port, src, stream, pps=50, size=172, duration_s=30, tos=0)`: paced against `time.monotonic()` (target = start + seq / pps, sleep the difference), stamps `time.time_ns()`. A `sendto` error (blackholed) is ignored: the receiver counts it as lost. TOS stays 0 because the branch edge marks DSCP (that's the trust boundary).
3. `StreamStats` per stream: first seq seen, highest seq, a bitmap of received seqs, duplicates, mean one-way latency, RFC 3550 interarrival jitter (`J += (|D| - J) / 16`, where D is the change in transit time between consecutive arrivals), longest run of missing seqs times 20 ms (the outage), and MOS from `sdwan/mos.py`.
4. Receiver: UDP 5004 on all addresses, results over HTTP on the management interface, port 9102: `GET /streams`, `GET /streams/<id>`, `DELETE /streams` and `DELETE /streams/<id>`. It tracks at most a day of seqs per stream (a 540 KB bitmap) and 1024 streams, so a stray or forged packet can't make it allocate without bound. 5004 and 5201 are `VOIP_PORT` and `IPERF_PORT` in `intent.py`, and a test checks the voice and bulk classes match them.
5. One-way latency is valid only because sender and receiver share a kernel clock (W45).

`sdwan/mos.py` (tested). A simplified E-model, the common approximation of ITU-T G.107 for G.711. Good for comparing before and after, not a certified score:

```python
"""Simplified E-model (a common approximation of ITU-T G.107 for G.711).
Not the full G.107 computation: good enough to compare before/after."""


def mos(one_way_latency_ms: float, jitter_ms: float, loss_pct: float) -> float:
    effective = one_way_latency_ms + 2 * jitter_ms + 10.0
    r = 93.2 - effective / 40 if effective < 160 else 93.2 - (effective - 120) / 10
    r -= 2.5 * loss_pct
    r = max(0.0, min(100.0, r))
    return round(1 + 0.035 * r + 0.000007 * r * (r - 60) * (100 - r), 2)
```

Checked values: `mos(8, 1, 0) = 4.4` (the lab's mpls baseline), `mos(8, 1, 2) = 4.28`, `mos(8, 1, 5) = 4.03`, `mos(8, 1, 10) = 3.49`.

Tests (`tests/test_voip.py`): pack and unpack, a stream with seqs 0 to 49 and 60 to 99 plus a duplicate gives expected 100, lost 10, duplicates 1, longest gap 200 ms; constant transit gives jitter 0; reordering doesn't count as loss; a packet older than the first seen is ignored.

**Impairment profiles (`sdwan/labctl/impair.py`)**

`sdwan lab impair <site> <transport> <profile>` runs `bash /lab/impair.sh <port> <delay> <jitter> <loss>` on the transport's ISP node, on the port that faces the site (`transports.<t>.isp.ports.<site>` in the intent). Profiles are relative to the transport's baseline:

| Profile | Rule | mpls (isp-a) arguments | inet (isp-b) arguments |
|---|---|---|---|
| baseline | baseline values | `4 1 0` | `10 3 0` |
| blackout | baseline, loss 100% | `4 1 100` | `10 3 100` |
| brownout | delay + 40, jitter 10, loss 10% | `44 10 10` | `50 10 10` |
| lossy | baseline, loss 10% | `4 1 10` | `10 3 10` |
| slow | delay + 150 | `154 1 0` | `160 3 0` |

So `sdwan lab impair br1 mpls brownout` runs `docker exec clab-sdwan-isp-a bash /lab/impair.sh eth2 44 10 10`. Because the port is impaired in both directions, 10% loss per direction is about 19% round-trip probe loss (1 minus 0.9 squared).

**The lab driver (`sdwan/labctl/lab.py`)**

A `Lab` class that every step goes through, so tests can swap in a `FakeLab`:

1. `exec(node, cmd, timeout)` and `exec_bg(node, cmd)` (from `docker.py`).
2. `state(site)`: GET `http://<mgmt ip>:9101/state` (management IPs from section 2.3).
3. `voip_reset(stream)`, `voip_stats(stream)`: DELETE and GET on `http://172.20.24.12:9102/streams/<id>`.
4. `impair(site, transport, profile)`, `clear(site=None, transport=None)` (baseline on one or all ports).
5. `qos(mode, sites)`: `bash /lab/conf/qos.sh <mode>` on each edge.
6. `push_intent(path)`: same as `make push FILE=path` (lint, then atomic copy to `build/ctl/intent.yaml`). `sdwan lab push-intent` does the same without needing the lab up.
7. `docker(cmd, node)`: `docker pause` or `docker unpause clab-sdwan-<node>`.
8. `log_offset(node, file)` and `log_since(node, file, offset)`: byte offset bookkeeping, so `wait_log` only sees lines written after its scenario started.

**Scenario file and step vocabulary**

`verify/scenarios.yaml` is section 2.13's matrix as data, with the timings from section 2.7. Every step type:

| Step | Arguments | Passes when |
|---|---|---|
| `exec` | `node, cmd`, optional `expect_rc` (default 0), `expect_out` (regex), `expect_not` (regex), `expect_count: {regex, min}` | command result matches. Regexes use `re.search` without MULTILINE, so `^$` means empty output |
| `wait_ike` | `node, conns, state` (`ESTABLISHED` or `not ESTABLISHED`), `timeout`, optional `record`, `since`, `min` | every conn reaches the state in time |
| `capture` | `node, iface, filter, seconds`, `min` and/or `max`, optional `while: {node, cmd}` | `timeout <seconds> tcpdump -nni <iface> <filter>` packet count is in range |
| `voip_start` | `from` (br1 or br2), `stream, seconds` | always; resets the stream, starts the sender in the background on `<from>-host` from the voice address to dc-srv |
| `voip_check` | `stream`, optional `max_loss_pct, max_gap_ms, max_jitter_ms, min_mos, record` | waits until the sender's last packet plus 1.5 s, then all bounds hold. The stream must be started earlier in the same scenario |
| `route_get` | `node, dst, mark, expect_dev` | `ip route get <dst> from <host> iif <LAN> mark <mark>` names that device. `node` is an edge, asked as forwarded traffic from its first LAN's host (phase 7: without `iif`, rule 950 answers for the edge's own traffic) |
| `state` | `site, peer, expect: {class: transport}` | `/state` shows each class on that transport |
| `wait_class` | `site, peer, class, path` (a transport or `null`), `timeout`, optional `record, since, min, reason` | `/state` shows that path (and the reason contains `reason`) within the timeout, and no sooner than `min` |
| `hold_class` | `site, peer, class, path, seconds` | the class stays on that path the whole time |
| `impair` | `site, transport, profile` | always; sets a mark named `impair` |
| `clear` | optional `site, transport` | always; back to baseline, sets a mark named `clear` |
| `flap` | `site, transport, profile, on_s, off_s, cycles` | always; alternates the profile (`on_s` seconds) and baseline (`off_s` seconds). Not `on` and `off`: YAML 1.1 reads those unquoted keys as booleans |
| `chaos` | `site, profiles, every, hold, seconds, seed` | always; every `every` s applies a random profile to one random transport for `hold` s (seeded, so runs repeat) |
| `switches_mark` / `switches_check` | `site, peer, class`, `max` | the class's `switches` counter grew by at most `max` |
| `qos` | `mode, sites` | always |
| `iperf` | `from, seconds` | always; `iperf3 -c 10.0.10.10 -p 5201 -t <seconds>` in the background from the data address, then waits up to 3 s for its control and data connections. The server runs one test at a time and turns a second client away, so without the check a load that never started goes unnoticed (it did in S13's FIFO half) |
| `counter` | `node, name, max` | the nftables named counter's packets are at most `max` |
| `wait_log` | `node, file, regex, timeout` | a line written after the scenario started matches |
| `wait_policy` | `site`, `version` and/or `controller_ok`, `timeout`, optional `record` | `/state` policy matches |
| `push_intent` | a path | always; sets a mark named `push_intent`. Publishes the file as it is, without linting: B03 pushes a broken intent on purpose so the controller's own lint gets tested (W44). `make push` and `sdwan lab push-intent` lint first |
| `docker` | `cmd` (`pause` or `unpause`), `node` | always |
| `host` | a shell command, run on the laptop from the repo root | exit 0 |
| `sleep` | seconds | always |

Runner rules:

1. Before each scenario: clear every impairment, `qos on` on every edge, push `intents/intent.yaml` if something else is pushed, unpause ctl, and wait (up to 45 s) until every class on every edge is on its preferred path. The wait only happens when the topology runs the agents (`LAB_AGENT: "1"` on every edge), so phase 8 can run the scenarios that don't need them. `keep_state_from: S08` skips this and continues from the end of S08 (S08 must have passed, just before it in the same run).
2. `wait_*` steps poll every 100 ms. `record: name` stores the measured seconds, measured from the mark named in `since` (default: the most recent `impair`, `clear` or `push_intent` mark).
3. A failed step fails the scenario and skips its remaining steps. `cleanup` always runs.
4. Scenarios run in file order. `destructive: true` scenarios must be last in their group; the runner refuses otherwise.
5. Output: `reports/scenarios-<group>.md` (table: id, title, PASS/FAIL, duration, recorded values, first failing step) and `reports/scenarios-<group>.json`.
6. `--only S01,B02` picks scenarios by id from any group, in file order.
7. After the run, even an interrupted one, clear every impairment, unpause ctl and republish the default intent if another was pushed.
8. Loading checks names too: every node against the topology, every site, peer, class and transport against the intent, and the file's `defaults` against the intent's addresses (the runner takes addresses from the intent; `defaults` documents the commands). Any problem exits 3 before the lab is touched.

`verify/scenarios.yaml` (complete; the core group runs from phase 9, break and slow from phases 10 and 12):

```yaml
# Every scenario the lab must prove. `sdwan lab scenarios` runs them in file order.
# Step vocabulary and timing rules: PROJECT_SPEC.md phase 8.
# Every scenario starts from the baseline: all impairments cleared, QoS on, the
# default intent pushed, and every class back on its preferred path.

defaults:
  dc_srv: 10.0.10.10
  voice_src: {br1: 10.1.20.10, br2: 10.2.20.10}
  data_src: {br1: 10.1.10.10, br2: 10.2.10.10}

scenarios:
  # ---------------------------------------------------------------- core ----
  - id: S01
    title: Underlay works per transport, and transports don't mix
    group: core
    steps:
      - exec: {node: br1, cmd: "ping -c 3 -W 1 198.51.100.2", expect_rc: 0}
      - exec: {node: br1, cmd: "ping -c 3 -W 1 203.0.113.2", expect_rc: 0}
      - exec: {node: br1, cmd: "ip route get 203.0.113.2", expect_out: "dev eth3"}
      - exec: {node: br1, cmd: "ip route show default", expect_out: "^$"}
      - exec: {node: br1-host, cmd: "ip route get 10.0.10.10 from 10.1.20.10", expect_out: "dev eth1.20"}

  - id: S02
    title: Four IKEv2 tunnels with certificates, ESTABLISHED and INSTALLED
    group: core
    steps:
      - wait_ike: {node: hub, conns: [br1-mpls, br1-inet, br2-mpls, br2-inet], state: ESTABLISHED, timeout: 30}
      - exec: {node: hub, cmd: "swanctl --list-sas --noblock", expect_count: {regex: "INSTALLED, TUNNEL", min: 4}}
      - exec: {node: br1, cmd: "swanctl --list-sas --noblock", expect_out: "AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384"}

  - id: S03
    title: Overlay reachability, including branch to branch through the hub
    group: core
    steps:
      - exec: {node: br1-host, cmd: "ping -c 3 -W 1 10.0.10.10", expect_rc: 0}
      - exec: {node: br1-host, cmd: "ping -c 3 -W 1 10.2.10.10", expect_rc: 0}
      - exec: {node: br2-host, cmd: "ping -c 3 -W 1 -I 10.2.20.10 10.1.20.10", expect_rc: 0}
      - exec: {node: br1-host, cmd: "curl -s -m 3 http://10.0.10.10/", expect_out: "dc-srv"}

  - id: S04
    title: mpls carries plain ESP, inet carries ESP in UDP 4500
    group: core
    steps:
      - capture: {node: isp-a, iface: eth2, filter: "ip proto 50", seconds: 3, min: 5}
      - capture: {node: isp-a, iface: eth2, filter: "udp port 4500", seconds: 3, max: 0}
      - capture: {node: isp-b, iface: eth2, filter: "udp port 4500", seconds: 3, min: 5}
      - capture: {node: isp-b, iface: eth2, filter: "ip proto 50", seconds: 3, max: 0}

  - id: S05
    title: The trust boundary marks voice EF and the outer header carries it
    group: core
    steps:
      - voip_start: {from: br1, stream: 5, seconds: 10}
      - capture: {node: isp-a, iface: eth2, filter: "ip proto 50 and ip[1] & 0xfc == 0xb8", seconds: 3, min: 50}
      - voip_check: {stream: 5, max_loss_pct: 0.5, min_mos: 4.3}

  - id: S06
    title: Each class uses its preferred transport
    group: core
    steps:
      - route_get: {node: br1, dst: 10.0.10.10, mark: "0x100", expect_dev: vti-mpls}
      - route_get: {node: br1, dst: 10.0.10.10, mark: "0x200", expect_dev: vti-mpls}
      - route_get: {node: br1, dst: 10.0.10.10, mark: "0x300", expect_dev: vti-inet}
      - route_get: {node: br1, dst: 10.0.10.10, mark: "0x400", expect_dev: vti-inet}
      - state: {site: br1, peer: hub, expect: {voice: mpls, interactive: mpls, bulk: inet, default: inet}}
      - state: {site: hub, peer: br1, expect: {voice: mpls, interactive: mpls, bulk: inet, default: inet}}

  - id: S07
    title: Blackout on mpls moves voice to inet in under 3 s
    group: core
    steps:
      - voip_start: {from: br1, stream: 7, seconds: 20}
      - sleep: 3
      - impair: {site: br1, transport: mpls, profile: blackout}
      - wait_class: {site: br1, peer: hub, class: voice, path: inet, timeout: 3, record: failover_s}
      - wait_class: {site: hub, peer: br1, class: voice, path: inet, timeout: 3}
      - voip_check: {stream: 7, max_gap_ms: 3000}

  - id: S08
    title: Brownout (10% loss) on mpls moves voice to inet in under 15 s
    group: core
    steps:
      - impair: {site: br1, transport: mpls, profile: brownout}
      - wait_class: {site: br1, peer: hub, class: voice, path: inet, timeout: 15, record: brownout_s,
                     reason: sla_violation}

  - id: S09
    title: Voice returns to mpls only after the 30 s hold-down
    group: core
    keep_state_from: S08          # starts with voice on inet, brownout active
    steps:
      - clear: {site: br1, transport: mpls}
      - hold_class: {site: br1, peer: hub, class: voice, path: inet, seconds: 25}
      - wait_class: {site: br1, peer: hub, class: voice, path: mpls, timeout: 25, record: preempt_s,
                     since: clear, min: 28, reason: preempt_preferred}

  - id: S10
    title: A flapping link causes at most 2 switches
    group: core
    steps:
      - switches_mark: {site: br1, peer: hub, class: voice}
      - flap: {site: br1, transport: mpls, profile: lossy, on_s: 2, off_s: 2, cycles: 8}
      - switches_check: {site: br1, peer: hub, class: voice, max: 2}

  - id: S11
    title: Both paths out of SLA picks the best of the worst instead of dropping
    group: core
    steps:
      - impair: {site: br1, transport: inet, profile: slow}
      - impair: {site: br1, transport: mpls, profile: lossy}
      - wait_class: {site: br1, peer: hub, class: voice, path: inet, timeout: 15,
                     reason: "sla_violation:no_compliant_path"}
      - exec: {node: br1-host, cmd: "ping -c 3 -W 2 -I 10.1.20.10 10.0.10.10", expect_rc: 0}

  - id: S12
    title: Branch to branch follows both edges' decisions through the hub
    group: core
    steps:
      - impair: {site: br2, transport: mpls, profile: blackout}
      - wait_class: {site: hub, peer: br2, class: voice, path: inet, timeout: 3}
      - exec: {node: br1-host, cmd: "ping -c 3 -W 1 -I 10.1.20.10 10.2.20.10", expect_rc: 0}
      - state: {site: br1, peer: hub, expect: {voice: mpls}}

  - id: S13
    title: QoS keeps voice clean on a congested link
    group: core
    steps:
      - impair: {site: br1, transport: inet, profile: blackout}     # everything lands on mpls (20 Mbit/s)
      - wait_class: {site: br1, peer: hub, class: bulk, path: mpls, timeout: 3}
      - qos: {mode: "on", sites: [br1]}
      - iperf: {from: br1, seconds: 16}                              # covers the 15 s stream
      - voip_start: {from: br1, stream: 131, seconds: 15}
      - sleep: 3
      - voip_check: {stream: 131, max_loss_pct: 1.0, max_jitter_ms: 10, record: qos_on}
      - exec: {node: br1-host, cmd: "while pgrep -x iperf3 >/dev/null; do sleep 0.2; done"}  # the server takes one test at a time
      - qos: {mode: fifo, sites: [br1]}
      - iperf: {from: br1, seconds: 16}
      - voip_start: {from: br1, stream: 132, seconds: 15}
      - sleep: 3
      - voip_check: {stream: 132, record: qos_fifo}          # recorded for the report, no bound

  - id: S14
    title: No usable tunnel means drop, never clear text
    group: core
    steps:
      - impair: {site: br1, transport: mpls, profile: blackout}
      - impair: {site: br1, transport: inet, profile: blackout}
      - wait_class: {site: br1, peer: hub, class: default, path: null, timeout: 3}
      - exec: {node: br1-host, cmd: "ping -c 3 -W 1 10.0.10.10", expect_rc: 1}
      - capture: {node: isp-a, iface: eth2, seconds: 3, max: 0,
                  filter: "ip and not (ip proto 50 or udp port 500 or udp port 4500)",
                  while: {node: br1-host, cmd: "ping -c 3 -W 1 10.0.10.10"}}
      - counter: {node: br1, name: leak, max: 0}

  # --------------------------------------------------------------- break ----
  - id: B02
    title: IKE proposal mismatch fails with NO_PROPOSAL_CHOSEN, the other tunnel keeps working
    group: break
    steps:
      - exec: {node: br2, cmd: "sed -i '0,/proposals = aes256gcm16-prfsha384-ecp384/s//proposals = aes128gcm16-prfsha256-ecp256/' /etc/swanctl/swanctl.conf && swanctl --load-conns && swanctl --terminate --ike hub-mpls"}
      - wait_log: {node: br2, file: /var/log/charon.log, regex: NO_PROPOSAL_CHOSEN, timeout: 20}
      - wait_class: {site: br2, peer: hub, class: voice, path: inet, timeout: 5}
      - exec: {node: br2-host, cmd: "ping -c 3 -W 1 10.0.10.10", expect_rc: 0}
    cleanup:
      - exec: {node: br2, cmd: "cp /lab/conf/swanctl.conf /etc/swanctl/swanctl.conf && swanctl --load-conns"}
      - wait_ike: {node: hub, conns: [br2-mpls], state: ESTABLISHED, timeout: 30}

  - id: B03
    title: Controller down or broken intent, edges keep forwarding and steering
    group: break
    steps:
      - docker: {cmd: pause, node: ctl}
      - wait_policy: {site: br1, controller_ok: false, timeout: 20}
      - impair: {site: br1, transport: mpls, profile: blackout}
      - wait_class: {site: br1, peer: hub, class: voice, path: inet, timeout: 3}
      - docker: {cmd: unpause, node: ctl}
      - wait_policy: {site: br1, controller_ok: true, timeout: 20}
      - push_intent: intents/demos/broken.yaml
      - sleep: 15
      - wait_policy: {site: br1, version: cff62cd70e29, timeout: 1}
    cleanup:
      - docker: {cmd: unpause, node: ctl}
      - push_intent: intents/intent.yaml

  - id: B04
    title: A central policy change reaches the edges without a redeploy
    group: break
    steps:
      - push_intent: intents/demos/voice-prefers-inet.yaml
      - wait_policy: {site: br1, version: ba167990388b, timeout: 20, record: policy_s}
      - wait_class: {site: br1, peer: hub, class: voice, path: inet, timeout: 20, since: push_intent,
                     record: steer_s, reason: preempt_preferred}
    cleanup:
      - push_intent: intents/intent.yaml
      - wait_class: {site: br1, peer: hub, class: voice, path: mpls, timeout: 25}

  - id: B05
    title: A forced CHILD_SA rekey (with PFS) loses no voice packets
    group: break
    steps:
      - voip_start: {from: br1, stream: 55, seconds: 12}
      - sleep: 3
      - exec: {node: br1, cmd: "swanctl --rekey --child hub-mpls"}
      - sleep: 3
      - exec: {node: br1, cmd: "swanctl --list-sas --noblock", expect_out: "ESP:AES_GCM_16-256/ECP_384"}
      - voip_check: {stream: 55, max_loss_pct: 0}

  - id: B07
    title: A PFS-only mismatch passes the first CHILD_SA and fails at rekey
    group: break
    steps:
      - exec: {node: br2, cmd: "sed -i '0,/esp_proposals = aes256gcm16-ecp384/s//esp_proposals = aes256gcm16/' /etc/swanctl/swanctl.conf && swanctl --load-conns && swanctl --terminate --ike hub-mpls"}
      - wait_ike: {node: br2, conns: [hub-mpls], state: ESTABLISHED, timeout: 30}
      - exec: {node: br2, cmd: "swanctl --rekey --child hub-mpls"}
      - wait_log: {node: br2, file: /var/log/charon.log, regex: NO_PROPOSAL_CHOSEN, timeout: 20}
    cleanup:
      - exec: {node: br2, cmd: "cp /lab/conf/swanctl.conf /etc/swanctl/swanctl.conf && swanctl --load-conns && swanctl --terminate --ike hub-mpls"}
      - wait_ike: {node: hub, conns: [br2-mpls], state: ESTABLISHED, timeout: 30}

  - id: B01
    title: Revoking br2 cuts br2 off (IKE and controller) and nobody else
    group: break
    destructive: true             # the CA database keeps the revocation: `make pki redeploy` to undo
    steps:
      - host: bash scripts/revoke.sh br2
      - exec: {node: hub, cmd: "swanctl --terminate --ike br2-mpls; swanctl --terminate --ike br2-inet"}
      - wait_log: {node: br2, file: /var/log/charon.log, regex: AUTHENTICATION_FAILED, timeout: 30}
      - sleep: 10
      - exec: {node: hub, cmd: "swanctl --list-sas --noblock", expect_not: "br2-(mpls|inet): #\\d+, ESTABLISHED"}
      - wait_policy: {site: br2, controller_ok: false, timeout: 20}
      - exec: {node: br1-host, cmd: "ping -c 3 -W 1 10.0.10.10", expect_rc: 0}
      - exec: {node: br2-host, cmd: "ping -c 3 -W 1 10.0.10.10", expect_rc: 1}

  # ---------------------------------------------------------------- slow ----
  - id: B06
    title: Probes see a dead path in about 2 s, IKE DPD takes minutes
    group: slow
    steps:
      - impair: {site: br1, transport: mpls, profile: blackout}
      - wait_class: {site: br1, peer: hub, class: voice, path: inet, timeout: 3, record: probe_s}
      - wait_ike: {node: br1, conns: [hub-mpls], state: not ESTABLISHED, timeout: 240, record: dpd_s,
                   since: impair, min: 100}

  - id: L01
    title: Ten minutes of voice through random brownouts keeps MOS up
    group: slow
    steps:
      - voip_start: {from: br1, stream: 1001, seconds: 600}
      - chaos: {site: br1, profiles: [brownout, lossy, blackout], every: 60, hold: 20, seconds: 600, seed: 7}
      - voip_check: {stream: 1001, min_mos: 4.0, max_gap_ms: 3000, record: voice}
```

Tasks:

1. `sdwan/voip.py`, `tests/test_voip.py`. Set `LAB_VOIP: "1"` on dc-srv.
2. `sdwan/labctl/{lab,impair,scenarios,runner,report,cli}.py`. Validate the scenario file on load (unknown step, unknown argument, missing required argument, duplicate id: exit 3).
3. `tests/test_runner.py` with a `FakeLab` that scripts `/state` responses over a fake clock: wait_class passes, times out, records the right seconds, respects `min` and `since`; cleanup runs after a failure; `keep_state_from` skips the reset; a destructive scenario that isn't last is refused. At least 25 tests.

Commands: `make redeploy wait && make scenarios ONLY=S01,S02,S03,S05,S06`

Acceptance check: those five pass (S06's `state` steps need the agent, so until phase 9 run S06 with only its `route_get` steps: `--only S06` then fails at step 5, the first `state`), a 30 s voice stream from br1 shows loss 0%, latency 7 to 10 ms, MOS at least 4.3, and `make test` passes with the runner and VoIP tests.

### Phase 9: Edge agent (16 h)

Goal: every edge measures every tunnel and moves each class to the path that meets its SLA, with hysteresis. S04 and S06 to S12 pass.

Set `LAB_AGENT: "1"` on hub, br1 and br2.

**Probe statistics** `sdwan/agent/stats.py` (tested):

```python
"""Sliding-window path statistics from SLA probes."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import asdict, dataclass
from itertools import pairwise


@dataclass(frozen=True)
class PathStats:
    up: bool
    rtt_ms: float | None  # mean RTT of answered probes in the window
    jitter_ms: float | None  # mean absolute difference between consecutive RTTs
    loss_pct: float  # unanswered / sent, over the window
    samples: int

    def as_dict(self) -> dict:
        return asdict(self)


class ProbeWindow:
    """Keeps the last `size` probe results. A result is an RTT in ms, or None if
    the probe timed out. `down_after` consecutive timeouts mark the path down.
    Thread safe: the prober thread adds, the decision thread reads."""

    def __init__(self, size: int = 25, down_after: int = 5) -> None:
        self.size = size
        self.down_after = down_after
        self._results: deque[float | None] = deque(maxlen=size)
        self._lock = threading.Lock()

    def add(self, rtt_ms: float | None) -> None:
        with self._lock:
            self._results.append(rtt_ms)

    def stats(self) -> PathStats:
        with self._lock:
            res = list(self._results)
        if not res:
            return PathStats(up=False, rtt_ms=None, jitter_ms=None, loss_pct=100.0, samples=0)
        tail = res[-self.down_after :]
        up = not (len(tail) == self.down_after and all(r is None for r in tail))
        answered = [r for r in res if r is not None]
        loss = 100.0 * (len(res) - len(answered)) / len(res)
        rtt = sum(answered) / len(answered) if answered else None
        diffs = [abs(b - a) for a, b in pairwise(answered)]
        jitter = sum(diffs) / len(diffs) if diffs else (0.0 if answered else None)
        return PathStats(up=up, rtt_ms=rtt, jitter_ms=jitter, loss_pct=loss, samples=len(res))
```

**Path selection** `sdwan/agent/decide.py` (tested: initial choice, hard down, brownout needing three violations in a row, one good sample resetting the count, preempt hold-down, preempt clock restarting on a violation, best of the worst, nothing up):

```python
"""Per-class path selection with hysteresis.

Rules, in order:
  1. A path that is down is never used.
  2. A path is compliant if it is up and meets every SLA threshold the class sets.
  3. Keep the current path while it is up and compliant (stickiness), except:
     preempt back to a MORE preferred path once that path has been compliant
     for `preempt_hold_s` seconds without a break.
  4. Leave the current path immediately if it is down, or after it has been
     non-compliant for `violation_evals` consecutive evaluations.
  5. When leaving: first compliant path in preference order; if none is
     compliant, the up path with the lowest loss, then lowest RTT
     ("best of the worst"); if nothing is up, None (traffic is blackholed).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .stats import PathStats


@dataclass(frozen=True)
class Sla:
    max_rtt_ms: float | None = None
    max_jitter_ms: float | None = None
    max_loss_pct: float | None = None

    def met_by(self, s: PathStats) -> bool:
        if not s.up:
            return False
        if self.max_loss_pct is not None and s.loss_pct > self.max_loss_pct:
            return False
        if self.max_rtt_ms is not None and (s.rtt_ms is None or s.rtt_ms > self.max_rtt_ms):
            return False
        return not (
            self.max_jitter_ms is not None and (s.jitter_ms is None or s.jitter_ms > self.max_jitter_ms)
        )


@dataclass
class ClassState:
    current: str | None = None
    violations: int = 0
    compliant_since: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    path: str | None
    changed: bool
    reason: str


def decide(
    prefs: list[str],
    sla: Sla,
    stats: dict[str, PathStats],
    st: ClassState,
    now: float,
    violation_evals: int = 3,
    preempt_hold_s: float = 30.0,
) -> Decision:
    # Track how long each path has been continuously compliant.
    for p in prefs:
        if sla.met_by(stats[p]):
            st.compliant_since.setdefault(p, now)
        else:
            st.compliant_since.pop(p, None)

    cur = st.current
    if cur is not None and stats[cur].up:
        if sla.met_by(stats[cur]):
            st.violations = 0
            # Preempt back to a more preferred path after the hold-down.
            for p in prefs[: prefs.index(cur)]:
                since = st.compliant_since.get(p)
                if since is not None and now - since >= preempt_hold_s:
                    return _switch(st, p, "preempt_preferred")
            return Decision(cur, False, "sla_met")
        st.violations += 1
        if st.violations < violation_evals:
            return Decision(cur, False, f"sla_violation_{st.violations}_of_{violation_evals}")
        reason = "sla_violation"
    else:
        reason = "path_down" if cur is not None else "initial"

    for p in prefs:
        if sla.met_by(stats[p]):
            return _switch(st, p, reason)
    up = [p for p in prefs if stats[p].up]
    if up:
        best = min(up, key=lambda p: (stats[p].loss_pct, stats[p].rtt_ms or 1e9))
        return _switch(st, best, reason + ":no_compliant_path")
    return _switch(st, None, reason + ":no_path_up")


def _switch(st: ClassState, path: str | None, reason: str) -> Decision:
    changed = path != st.current
    st.current = path
    st.violations = 0
    return Decision(path, changed, reason)
```

**Probes** `sdwan/agent/probe.py` (wire format, `send_probe`, `responder` and `ProbeTracker` tested; `run_prober` and `run_responder` need real sockets on real VTIs, not tested):

```python
"""SLA probes: wire format, per-tunnel bookkeeping, and the socket loops.

Packet (20 bytes, network order):  magic b'SDWP' | ver u8 | kind u8 (1=req, 2=resp)
                                   | tunnel u16 | seq u32 | t_send_ns u64
The responder echoes the packet back with kind=2. Probes and replies carry DSCP
CS6 (TOS 0xC0), so they ride the priority queue like BFD does on real SD-WAN.
RTT is measured against the sender's own send time, not the echoed timestamp.
"""

from __future__ import annotations

import select
import socket
import struct
import threading
import time
from collections.abc import Callable

from .stats import ProbeWindow

FMT = "!4sBBHIQ"
SIZE = struct.calcsize(FMT)
MAGIC = b"SDWP"
REQ, RESP = 1, 2
TOS_CS6 = 0xC0


def pack(kind: int, tunnel: int, seq: int, t_ns: int) -> bytes:
    return struct.pack(FMT, MAGIC, 1, kind, tunnel, seq, t_ns)


def unpack(data: bytes) -> tuple[int, int, int, int] | None:
    if len(data) != SIZE:
        return None
    magic, ver, kind, tunnel, seq, t_ns = struct.unpack(FMT, data)
    if magic != MAGIC or ver != 1 or kind not in (REQ, RESP):
        return None
    return kind, tunnel, seq, t_ns


def responder(sock: socket.socket, budget: int | None = None, stop: threading.Event | None = None) -> None:
    """Echo probe requests. budget=None runs until `stop` is set."""
    n = 0
    sock.settimeout(0.5)
    while budget is None or n < budget:
        if stop is not None and stop.is_set():
            return
        try:
            data, addr = sock.recvfrom(64)
        except TimeoutError:
            continue
        n += 1
        msg = unpack(data)
        if msg and msg[0] == REQ:
            sock.sendto(pack(RESP, msg[1], msg[2], msg[3]), addr)


def send_probe(
    sock: socket.socket, dst: tuple[str, int], tunnel: int, seq: int, timeout: float = 1.0
) -> float | None:
    """Blocking one-shot probe. Used by tests and `sdwan probe once`; the agent
    uses ProbeTracker and run_prober instead."""
    sock.settimeout(timeout)
    sock.sendto(pack(REQ, tunnel, seq, time.monotonic_ns()), dst)
    deadline = time.monotonic() + timeout
    while True:
        try:
            data, _ = sock.recvfrom(64)
        except TimeoutError:
            return None
        msg = unpack(data)
        if msg and msg[0] == RESP and msg[1] == tunnel and msg[2] == seq:
            return (time.monotonic_ns() - msg[3]) / 1e6
        if time.monotonic() > deadline:  # late or stray replies are ignored
            return None


class ProbeTracker:
    """Pure bookkeeping for one tunnel: which probes are in flight, which were
    answered and which timed out. Every resolved probe goes into the window."""

    def __init__(self, tunnel: int, window: ProbeWindow, timeout_ns: int) -> None:
        self.tunnel = tunnel
        self.window = window
        self.timeout_ns = timeout_ns
        self.seq = 0
        self.inflight: dict[int, int] = {}
        self.sent = self.answered = self.lost = self.late = 0

    def next_probe(self, now_ns: int) -> bytes:
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        self.inflight[self.seq] = now_ns
        self.sent += 1
        return pack(REQ, self.tunnel, self.seq, now_ns)

    def on_reply(self, data: bytes, now_ns: int) -> float | None:
        msg = unpack(data)
        if not msg or msg[0] != RESP or msg[1] != self.tunnel:
            return None
        t_send = self.inflight.pop(msg[2], None)
        if t_send is None:  # already timed out, or a duplicate
            self.late += 1
            return None
        rtt = (now_ns - t_send) / 1e6
        self.window.add(rtt)
        self.answered += 1
        return rtt

    def expire(self, now_ns: int) -> int:
        dead = sorted(s for s, t in self.inflight.items() if now_ns - t >= self.timeout_ns)
        for s in dead:
            del self.inflight[s]
            self.window.add(None)
            self.lost += 1
        return len(dead)


def run_prober(
    tracker: ProbeTracker,
    local_ip: str,
    remote_ip: str,
    port: int,
    interval_ms: int,
    tos: int,
    stop: threading.Event,
    clock: Callable[[], int] = time.monotonic_ns,
) -> None:
    """Send one probe every interval from local_ip (the VTI address) to the peer's
    VTI address. The connected /30 on the VTI is what pins the probe to the tunnel."""
    interval_ns = interval_ms * 1_000_000
    while not stop.is_set():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
            sock.bind((local_ip, 0))
            break
        except OSError:  # VTI address not there yet
            stop.wait(1.0)
    else:
        return
    next_send = clock()
    try:
        while not stop.is_set():
            now = clock()
            if now >= next_send:
                try:
                    sock.sendto(tracker.next_probe(now), (remote_ip, port))
                except OSError:  # e.g. VTI down: it times out and counts as lost
                    pass
                next_send += interval_ns
            tracker.expire(now)
            wait = max(0.0, (next_send - clock()) / 1e9)
            ready, _, _ = select.select([sock], [], [], wait)
            if ready:
                data, _ = sock.recvfrom(64)
                tracker.on_reply(data, clock())
    finally:
        sock.close()


def run_responder(port: int, tos: int, stop: threading.Event) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, tos)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    try:
        responder(sock, None, stop)
    finally:
        sock.close()
```

**The rest of the agent** (write these from the description):

1. `routes.py`: `RouteProgrammer(run)` with `apply(table, prefixes, dev)`. `dev` set: `ip route replace <prefix> dev <dev> table <table>` per prefix. `dev=None`: `ip route del <prefix> table <table>`, treating "No such process" as success (W32). Any other non-zero exit raises `RouteError`. `run` is injected (`subprocess.run` with `capture_output`, `text`, `timeout=5`, `check=False` in production).
2. `ike.py`: `parse_list_sas(text) -> {conn: {"ike": state, "children": {child: state}}}` from `swanctl --list-sas --noblock` (regexes written against your phase 6 fixtures). ESTABLISHED wins if a connection has two IKE_SAs during a reauth, INSTALLED wins for children during a rekey.
3. `policy.py`: `validate_policy(p, classes, transports)` (classes are exactly the agent's classes, `prefer` lists every transport once, SLA keys known and numbers at or above 0, version a non-empty string). `PolicyStore(bootstrap, classes, transports, cache_path)` holds the current policy and its source (`bootstrap`, `cache`, `controller`), loads a valid cache at start, `offer()` installs a valid policy and writes the cache atomically (temp file plus `os.replace`). `client_context(ca, cert, key)` (TLS 1.2 minimum, hostname check on) and `fetch(url, ctx, etag)` returning `(status, body, etag)`.
4. `metrics.py`: `render_metrics(snapshot)` in Prometheus text format, and a `ThreadingHTTPServer` with `/metrics`, `/state`, `/healthz`.
5. `main.py`: the `Agent` class and `sdwan agent --config`.

Agent loop:

1. One `ProbeTracker` and `ProbeWindow(window=25, down_after=5)` per (peer, transport). One prober thread per tunnel sends from the local VTI address to the peer's VTI address, UDP 4790, TOS 0xC0, every 200 ms, timeout 1000 ms. One responder thread on 0.0.0.0:4790 with TOS 0xC0.
2. Every 1000 ms, `tick(now)` with a monotonic clock, and every 100 ms in between, `tick(now, down_only=True)`, which only evaluates classes whose current path is down (section 2.7). Without it a blackout switch takes 1.8 to 3.2 s and S07's 3 s limit fails on some runs:
   1. During the first `warmup_s` (3 s) do nothing. The bootstrap routes from `network.sh` carry traffic.
   2. For each peer, take each tunnel's `PathStats`. For each class, call `decide(prefer, Sla(**sla), stats, state, now, violation_evals=3, preempt_hold_s=30)` with the current policy.
   3. If the decision changed the path, call `RouteProgrammer.apply(class table, peer prefixes, VTI or None)`. If that raises, put the class state back to the old path so the next round retries.
   4. Count a switch only when moving from one path to another (not the first decision), and append one JSON line per change to `/var/log/sdwan/decisions.jsonl`.
3. A policy poller thread (phase 10), an IKE poller thread (every 5 s), and the metrics server on 0.0.0.0:9101 (nftables only lets eth0 reach it).
4. At boot the probers start before the tunnels finish coming up, so the first window holds a few losses and the first decision (3 s in) often puts voice and interactive on inet with `initial:no_compliant_path`. The preempt rule brings them back about 35 s later. That's safe (nothing is dropped), and the runner's reset waits up to 45 s for it.
4. SIGTERM stops everything. An exception in one round is logged and the loop carries on.

What `/state` returns on br1 just after an mpls blackout (from a simulation of the agent with these exact modules, timestamps and RTTs illustrative):

```json
{
  "site": "br1",
  "time": 1796723412.25,
  "transports": [
    "inet",
    "mpls"
  ],
  "paths": {
    "hub": {
      "mpls": {
        "up": false,
        "rtt_ms": 16.1,
        "jitter_ms": 1.19,
        "loss_pct": 20.0,
        "samples": 25
      },
      "inet": {
        "up": true,
        "rtt_ms": 39.52,
        "jitter_ms": 3.24,
        "loss_pct": 0.0,
        "samples": 25
      }
    }
  },
  "classes": {
    "hub": {
      "voice": {
        "path": "inet",
        "reason": "path_down",
        "switches": 1
      },
      "interactive": {
        "path": "inet",
        "reason": "path_down",
        "switches": 1
      },
      "bulk": {
        "path": "inet",
        "reason": "sla_met",
        "switches": 0
      },
      "default": {
        "path": "inet",
        "reason": "sla_met",
        "switches": 0
      }
    }
  },
  "ike": {
    "hub-mpls": {
      "ike": "ESTABLISHED",
      "children": {
        "hub-mpls": "INSTALLED"
      }
    },
    "hub-inet": {
      "ike": "ESTABLISHED",
      "children": {
        "hub-inet": "INSTALLED"
      }
    }
  },
  "policy": {
    "version": "cff62cd70e29",
    "source": "bootstrap",
    "controller_ok": true
  }
}
```

One decision log line, same moment:

```json
{"ts": 1796723412.25, "site": "br1", "peer": "hub", "class": "voice", "from": "mpls", "to": "inet", "reason": "path_down", "policy": "cff62cd70e29", "stats": {"mpls": {"up": false, "rtt_ms": 16.1, "jitter_ms": 1.19, "loss_pct": 20.0, "samples": 25}, "inet": {"up": true, "rtt_ms": 39.52, "jitter_ms": 3.24, "loss_pct": 0.0, "samples": 25}}}
```

Metric names (`curl 172.20.24.21:9101/metrics`), first lines from the same simulation:

```
# HELP sdwan_path_up 1 if the tunnel answers probes
# TYPE sdwan_path_up gauge
sdwan_path_up{site="br1",peer="hub",transport="mpls"} 0
sdwan_path_up{site="br1",peer="hub",transport="inet"} 1
# TYPE sdwan_path_rtt_ms gauge
sdwan_path_rtt_ms{site="br1",peer="hub",transport="mpls"} 16.097
sdwan_path_rtt_ms{site="br1",peer="hub",transport="inet"} 39.525
# TYPE sdwan_path_jitter_ms gauge
sdwan_path_jitter_ms{site="br1",peer="hub",transport="mpls"} 1.195
sdwan_path_jitter_ms{site="br1",peer="hub",transport="inet"} 3.240
# TYPE sdwan_path_loss_pct gauge
sdwan_path_loss_pct{site="br1",peer="hub",transport="mpls"} 20.000
sdwan_path_loss_pct{site="br1",peer="hub",transport="inet"} 0.000
# HELP sdwan_class_path 1 for the transport each class uses toward each peer
# TYPE sdwan_class_path gauge
sdwan_class_path{site="br1",peer="hub",class="voice",transport="inet"} 1
sdwan_class_path{site="br1",peer="hub",class="voice",transport="mpls"} 0
sdwan_class_path{site="br1",peer="hub",class="interactive",transport="inet"} 1
sdwan_class_path{site="br1",peer="hub",class="interactive",transport="mpls"} 0
sdwan_class_path{site="br1",peer="hub",class="bulk",transport="inet"} 1
sdwan_class_path{site="br1",peer="hub",class="bulk",transport="mpls"} 0
sdwan_class_path{site="br1",peer="hub",class="default",transport="inet"} 1
sdwan_class_path{site="br1",peer="hub",class="default",transport="mpls"} 0
# TYPE sdwan_path_switches_total counter
sdwan_path_switches_total{site="br1",peer="hub",class="voice"} 1
sdwan_path_switches_total{site="br1",peer="hub",class="interactive"} 1
sdwan_path_switches_total{site="br1",peer="hub",class="bulk"} 0
sdwan_path_switches_total{site="br1",peer="hub",class="default"} 0
# TYPE sdwan_ike_sa_up gauge
sdwan_ike_sa_up{site="br1",conn="hub-mpls"} 1
sdwan_ike_sa_up{site="br1",conn="hub-inet"} 1
# TYPE sdwan_policy_info gauge
sdwan_policy_info{site="br1",version="cff62cd70e29",source="bootstrap"} 1
# TYPE sdwan_controller_reachable gauge
sdwan_controller_reachable{site="br1"} 1
```

Tests (`tests/test_agent.py` and friends), at least 40 for this phase:

1. Tracker: reply, timeout, late reply after timeout, wrong tunnel, duplicate, seq wrap at 2³².
2. Routes: replace and delete commands exactly as above, "No such process" ignored on delete, any other error raises.
3. Agent with a fake runner and windows you fill by hand: no changes during warm-up; first round programs voice and interactive on mpls, bulk and default on inet; five lost mpls probes move voice and interactive to inet with `path_down` and `ip route replace 10.0.0.0/16 dev vti-inet table 110`; both down deletes every class route (`ip route del 10.0.0.0/16 table 140` and so on); a `RouteError` is retried next round.
4. Policy store: a bad policy is rejected and counted, a good one is cached, the cache is used at the next start, a corrupt cache is ignored.
5. IKE parser against the phase 6 fixtures. Metrics text contains every metric name above.

Commands: `make redeploy wait && make scenarios ONLY=S04,S06,S07,S08,S09,S10,S11,S12`

Acceptance check: all eight pass. The report records S07 `failover_s` under 3, S08 `brownout_s` under 15, S09 `preempt_s` between 28 and 45. Put the real numbers in the README.

### Phase 10: Controller (8 h)

Goal: one place to change policy, served over mutual TLS, that the edges don't depend on. B03 and B04 pass.

`sdwan/controller.py` (tested on the laptop with the real PKI from phase 2: own site 200 with ETag `"cff62cd70e29"`, the same request with `If-None-Match` gives 304, br1 asking for br2's policy gives 403, br2 is rejected at the TLS handshake after `revoke.sh br2` with no restart, br1 still works, broken YAML and a lint error both leave the last good policy in place, and the demo intent changes the ETag to `"ba167990388b"`):

```python
"""The SD-WAN controller: serves each site its app-route policy over mutual TLS.

GET /v1/policy/<site>
  200  policy JSON, ETag = policy version
  304  If-None-Match matched (nothing changed)
  403  client certificate SAN is not <site>.sdwan.test
  404  unknown site
The client must present a device certificate from the SD-WAN CA that the CRL
doesn't list. The intent file and the CRL are re-read when they change on disk,
so a policy push or a revocation needs no restart.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .intent import IntentError, load

log = logging.getLogger("sdwan.controller")


def server_context(ca: str, cert: str, key: str, crl: str | None) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    ctx.load_verify_locations(cafile=ca)
    ctx.verify_mode = ssl.CERT_REQUIRED
    if crl:
        ctx.load_verify_locations(cafile=crl)  # PEM CRL goes in the same store
        ctx.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
    return ctx


def _mtime(path: str | None) -> float | None:
    try:
        return os.stat(path).st_mtime_ns if path else None
    except OSError:
        return None


class Reloading:
    """Holds the TLS context and the policies, rebuilding them when files change."""

    def __init__(self, intent_path: str, ca: str, cert: str, key: str, crl: str | None):
        self.intent_path, self.ca, self.cert, self.key, self.crl = intent_path, ca, cert, key, crl
        self._lock = threading.Lock()
        self._crl_mtime = self._intent_mtime = None
        self._ctx: ssl.SSLContext | None = None
        self._policies: dict[str, dict] = {}

    def context(self) -> ssl.SSLContext:
        with self._lock:
            m = _mtime(self.crl)
            if self._ctx is None or m != self._crl_mtime:
                self._ctx = server_context(self.ca, self.cert, self.key, self.crl)
                self._crl_mtime = m
                log.info("TLS context loaded (CRL mtime %s)", m)
            return self._ctx

    def policies(self) -> dict[str, dict]:
        with self._lock:
            m = _mtime(self.intent_path)
            if m != self._intent_mtime:
                try:
                    it = load(self.intent_path)
                    self._policies = {s: it.policy_for(s) for s in it.sites}
                    log.info("intent loaded, policy %s", it.policy()["version"])
                except (OSError, IntentError, ValueError) as exc:
                    # Keep serving the last good policy. A typo must not reach the edges.
                    log.error("intent rejected, keeping the previous policy: %s", exc)
                self._intent_mtime = m
            return self._policies


def peer_dns_names(sock: ssl.SSLSocket) -> set[str]:
    cert = sock.getpeercert() or {}
    return {v for k, v in cert.get("subjectAltName", ()) if k == "DNS"}


class Handler(BaseHTTPRequestHandler):
    server: ControllerServer

    def setup(self) -> None:
        self.request.do_handshake()  # TLS happens here, in the worker thread
        super().setup()

    def do_GET(self):
        parts = self.path.strip("/").split("/")  # v1/policy/<site>
        if len(parts) != 3 or parts[:2] != ["v1", "policy"]:
            return self._send(404, {"error": "not found"})
        site = parts[2]
        if f"{site}.sdwan.test" not in peer_dns_names(self.connection):
            return self._send(403, {"error": "certificate does not match site"})
        policy = self.server.state.policies().get(site)
        if policy is None:
            return self._send(404, {"error": "unknown site"})
        etag = f'"{policy["version"]}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return None
        return self._send(200, policy, etag)

    def _send(self, code: int, body: dict, etag: str | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        log.info("%s %s", self.client_address[0], fmt % args)


class ControllerServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, state: Reloading):
        self.state = state
        super().__init__(addr, Handler)

    def get_request(self) -> tuple[socket.socket, tuple]:
        sock, addr = self.socket.accept()
        # Wrap each connection with the current context, so a new CRL applies
        # to the next handshake. The handshake itself runs in Handler.setup().
        tls = self.state.context().wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        return tls, addr

    def handle_error(self, request, client_address) -> None:
        log.warning("TLS or request error from %s", client_address[0])


def serve(addr: tuple[str, int], state: Reloading) -> ControllerServer:
    return ControllerServer(addr, state)


def main(intent: str, ca: str, cert: str, key: str, crl: str | None, host: str, port: int) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    state = Reloading(intent, ca, cert, key, crl)
    state.context()
    state.policies()
    httpd = serve((host, port), state)
    log.info("controller listening on %s:%d", host, port)
    httpd.serve_forever()
    return 0
```

Agent side (`poll_controller` in `main.py`):

1. Every `poll_s` (10 s): build `client_context` from the edge's own IKE certificate and key (`/etc/swanctl/x509/<site>.crt`, `/etc/swanctl/private/<site>.key`), CA `/etc/swanctl/x509ca/sdwan-ca.crt`, and GET `https://ctl.sdwan.test:8443/v1/policy/<site>` with `If-None-Match` set to the last ETag.
2. 200: `PolicyStore.offer(body)`, remember the ETag. 304: nothing changed. Any status: `controller_ok = True`.
3. Connection error, TLS error, timeout (3 s): `controller_ok = False`, keep the current policy, log a warning. Reachability is logged when it changes (including a failure before the first success, which is normal at boot: the first poll runs before the tunnel is up), not on every poll.
4. The hostname check stays on: `network.sh` puts `10.0.20.10 ctl.sdwan.test` in `/etc/hosts`, and the controller's certificate has `DNS:ctl.sdwan.test`.
5. Branch agents reach ctl through a tunnel (rule 950, default class). The hub reaches it directly on eth4.

Tasks:

1. `sdwan/controller.py`, `lab/nodes/ctl/start.sh` (phase 5), `LAB_CONTROLLER: "1"`. `make render` copies the intent to `build/ctl/intent.yaml` the first time; after that only `make push` changes what the controller serves.
2. `tests/test_controller.py` (marker `openssl`, uses the PKI fixture): every behaviour listed above.
3. `poll_controller` and its tests with a fake `fetch`.

Commands: `make redeploy wait && make scenarios GROUP=break ONLY=B03,B04`

Acceptance check: B03 and B04 pass, B04 records `policy_s` under 20 and `steer_s` under 20 (expected 0 to 11 s: up to one 10 s poll plus one 1 s round, because inet has been compliant all along, see W43).

### Phase 11: Prometheus and Grafana (optional, 6 h)

Goal: a live dashboard you can screen-share while a scenario runs. Skip it and nothing else breaks.

`lab/prometheus/prometheus.yml`:

```yaml
# Optional (phase 11). Scrapes the edge agents over the management network only.
global:
  scrape_interval: 2s
  evaluation_interval: 2s

scrape_configs:
  - job_name: sdwan-edges
    # The agents label their own series with site. Keep theirs instead of renaming
    # it to exported_site; the target label below is the same value and also tags up{}.
    honor_labels: true
    static_configs:
      - targets: ["172.20.24.11:9101"]
        labels: {site: hub}
      - targets: ["172.20.24.21:9101"]
        labels: {site: br1}
      - targets: ["172.20.24.31:9101"]
        labels: {site: br2}
```

`lab/grafana/provisioning/datasources/prometheus.yml`:

```yaml
apiVersion: 1
datasources:
  - name: Prometheus
    uid: prometheus
    type: prometheus
    access: proxy
    url: http://172.20.24.100:9090
    isDefault: true
```

`lab/grafana/provisioning/dashboards/sdwan.yml`:

```yaml
apiVersion: 1
providers:
  - name: sdwan
    folder: SD-WAN
    type: file
    options:
      path: /var/lib/grafana/dashboards
```

`lab/grafana/dashboards/sdwan.json`: the classic JSON model (Grafana 13 still provisions it and migrates the schema on load) with the datasource uid `prometheus`. I wrote it as JSON rather than exporting from the UI, then checked it in the browser. `tests/test_obs.py` checks the Prometheus targets against `sdwan.clab.yml`, the datasource against the Makefile, and every query against the metric families the agent renders. Panels and queries:

| Panel | Type | Query |
|---|---|---|
| Path RTT | time series | `sdwan_path_rtt_ms` (legend `{{site}} to {{peer}} {{transport}}`) |
| Path loss | time series | `sdwan_path_loss_pct` |
| Path jitter | time series | `sdwan_path_jitter_ms` |
| Paths up | state timeline | `sdwan_path_up` |
| Voice path | state timeline | `sdwan_class_path{class="voice"}`, legend `{{site}} to {{peer}} {{transport}}`, one row per path; value mapping 1 = "voice" (green), 0 = "standby" (transparent). A value mapping can't print a label, and mapping transports to numbers would hard-code their names in the dashboard |
| Switches in the last 5 minutes | stat | `sum by (site, class) (increase(sdwan_path_switches_total[5m]))` |
| IKE SAs up | stat | `sum(sdwan_ike_sa_up)` (expect 8: four on the hub, two on each branch) |
| Controller reachable | stat | `min(sdwan_controller_reachable)` |
| Policy version | table | `sdwan_policy_info` (show the `version` and `source` labels) |

Commands: `make obs`, open `http://localhost:3000`, run `make scenarios ONLY=S07`.

Acceptance check: Prometheus' targets page (`docker exec sdwan-prometheus wget -qO- localhost:9090/api/v1/targets`) shows 3 targets up, and the voice path panel shows br1 switching to inet during S07 and back after.

Measured: 3 targets up, `sum(sdwan_ike_sa_up)` 8, every panel query answers through Grafana's `/api/ds/query`. During S07, br1's voice row moved from mpls to inet 10 s after the run started and back to mpls at 62 s (the cleanup, then the 30 s hold-down).

### Phase 12: QoS, security and IKE scenarios (8 h)

Goal: the scenarios that show why each design choice exists. Most of the work is understanding what each one proves; the runner already does the rest.

| Scenario | What it proves | What to look at when it fails |
|---|---|---|
| S13 QoS under congestion | With inet down, everything shares br1's 20 Mbit/s mpls link. With the HTB tree, voice stays under 1% loss and 10 ms jitter while iperf3 fills the link. With one FIFO at the same rate, it doesn't (recorded, no bound, so you see the difference in the report). Measured: latency 8.1 ms with HTB, 56.2 ms with the FIFO (its 100 packet queue sits nearly full behind one TCP flow); loss stayed 0% and jitter under 2 ms in both, so the queueing delay is the difference | `tc -s class show dev eth2` on br1: is voice counted in 1:10? Did iperf3 land in 1:30? |
| S14 Fail closed | Both transports down: overlay traffic is dropped at br1, nothing but ESP and IKE leaves on the WAN, the leak counter stays 0 | `ip route get 10.0.10.10 mark 0x400` on br1 should say `blackhole` |
| B01 Revocation | `revoke.sh br2` loads the new CRL everywhere. Existing SAs survive revocation (W19), so the hub terminates br2's IKE_SAs. br2 retries and gets AUTHENTICATION_FAILED. The controller rejects br2 at the TLS handshake. br1 never notices | hub's `/var/log/charon.log` around br2's attempt: the certificate status and the reason |
| B02 IKE proposal mismatch | br2's mpls IKE proposal changed to AES-128/SHA-256/ECP-256: NO_PROPOSAL_CHOSEN, and the agent moves br2's voice to inet | both charon logs show the offered and configured proposals |
| B05 Rekey with PFS | A forced CHILD_SA rekey creates the new SA before deleting the old one (make before break), so voice loses nothing. After the rekey the child shows `ECP_384` (W15) | the voice stream's `lost` and `longest_gap_ms`, and `swanctl --list-sas` before and after |
| B06 DPD vs probes | Probes move voice in about 2 s, IKE notices the dead peer after about 165 s (W18). Slow group. Measured: `probe_s` 2.13, `dpd_s` 170.72 | `record: probe_s` and `dpd_s` in the report |
| B07 PFS-only mismatch | br2 drops the PFS group from its ESP proposal. The first CHILD_SA still comes up (no DH in IKE_AUTH), and the failure only appears at rekey as NO_PROPOSAL_CHOSEN. That's the bug that pages someone an hour after a "successful" change | br2's charon log at the rekey |

Notes:

1. B02 and B07 edit `/etc/swanctl/swanctl.conf` inside br2 with `sed '0,/old/s//new/'` (GNU sed: first match only, which is the `hub-mpls` connection because it's first in the file) and always restore it from `/lab/conf/swanctl.conf` in cleanup.
2. B01 is destructive (the CA database keeps the revocation). It runs last in the break group. To undo: `make pki redeploy`.
3. The B07 expectation (first CHILD_SA fine, rekey fails) is what IKEv2 says should happen, since the first CHILD_SA's keys come from the IKE_SA. Not tested here. If strongSwan behaves differently, record what you saw and change the scenario.

Commands: `make scenarios ONLY=S13,S14 && make break && make slow`

Acceptance check: S13, S14, B01, B02, B05, B07 and B06 pass. `reports/scenarios-core.md` shows S13's `qos_on` and `qos_fifo` numbers side by side.

### Phase 13: Full suite, lab CI, report (6 h)

Goal: every push proves the whole lab on a free GitHub runner, and a nightly run does the slow scenarios.

Tasks:

1. `.github/workflows/lab-ci.yml` (section 5.4).
2. `make report` copies each edge's decision log to `reports/decisions-<site>.jsonl`. Add the logs to the uploaded artifact.
3. L01 (slow group): 10 minutes of voice while `chaos` applies a random brownout, lossy or blackout profile to one transport at a time, every 60 s for 20 s. Expected MOS at least 4.0 and no gap over 3 s.
4. Make the job summary readable: the scenario tables, then the recorded timings.

Commands: `make all`, then push and watch both workflows.

Acceptance check: `ci` and `lab-ci` green on `main`, and one green nightly with B06 and L01.

### Phase 14: Docs, demo and polish (6 h)

Goal: someone who has never seen the repo understands it in two minutes, and you can demo it in five.

Tasks:

1. `README.md` from section 6.1, with the real numbers from your CI runs.
2. `docs/architecture.md` (the diagrams and the packet walk), `docs/decisions.md` (why VTI, why hub and spoke, why probes in the priority queue, why no routing protocol, what you'd do differently), `docs/scenarios.md` (section 2.7 plus results), `docs/palo-alto-mapping.md` and `docs/cisco-sdwan-mapping.md` (appendix B, checked against current vendor docs), `docs/interview-notes.md` (appendix A in your own words, from memory).
3. Record a short GIF or screen capture of S07 on the Grafana dashboard (if you did phase 11) for the README.
4. Resume bullets from section 6.3 with your real numbers.

Acceptance check: a friend (or a fresh clone in a new WSL distro) gets from `git clone` to a passing `make all` with only the README.

## 5. Test plan and GitHub Actions CI

### 5.1 Test layers

| Layer | What | Where | Runs in | Target |
|---|---|---|---|---|
| Unit | Intent load and every lint rule, derived numbers, policy version | `tests/test_intent.py` | `ci` unit | 30+ |
| Unit | Render: 15 golden files plus semantic checks | `tests/test_render.py` | `ci` unit | 25+ |
| Unit | Probe stats, decisions, probe tracker, MOS | `tests/test_stats.py`, `test_decide.py`, `test_probe.py`, `test_mos.py` | `ci` unit | 35+ |
| Unit | Agent tick with a fake runner, routes, policy store, IKE parser, metrics | `tests/test_agent.py`, `test_routes.py`, `test_policy.py`, `test_ike.py`, `test_metrics.py` | `ci` unit | 40+ |
| Unit | VoIP stream stats | `tests/test_voip.py` | `ci` unit | 10+ |
| Unit | Scenario schema, runner engine with a fake lab, report | `tests/test_scenarios.py`, `test_runner.py` | `ci` unit | 30+ |
| Unit | CLI help and exit codes | `tests/test_cli.py` | `ci` unit | 15+ |
| Integration | PKI build, stage, revoke with real OpenSSL; controller over real mutual TLS | `scripts/check_pki.sh`, `tests/test_pki_build.py`, `tests/test_controller.py` (marker `openssl`) | `ci` scripts | 28 assertions plus 10+ tests |
| Lab | Base checks, S01 to S14, break group | `sdwan lab ...` | `lab-ci` | every push |
| Lab, slow | B06, L01 | `make slow` | `lab-ci` nightly | nightly |

Total unit target: 185+ tests. Coverage target for `sdwan/` excluding the socket loops (`run_prober`, `run_responder`, `voip.send`, `receive_forever`), `labctl/docker.py` and `agent/main.py`'s `run_forever`: 85%.

Test conventions:

1. No test touches Docker or the network unless it's marked `live`. Inject runners, fetchers and clocks. The loopback probe test is the one exception (it binds 127.0.0.1).
2. PKI for tests comes from `build_pki.sh` run into a tmp dir by a session fixture in `tests/conftest.py`. No certificate or key is ever committed.
3. Golden files are regenerated only with `make golden`, and the diff gets reviewed in the same commit as the template change.

### 5.2 Running tests locally

```
make test                       # unit tests, under a minute
pytest -m openssl               # PKI and controller tests
make pki pki-check              # the 28 openssl assertions
make spike                      # phase 3 risk check, about 2 minutes
make all                        # everything, about 20 to 25 minutes on a laptop (estimate)
```

### 5.3 `.github/workflows/ci.yml`

This is the finished file. The workflow grows with the phases, because a step that calls code that doesn't exist yet can't be green: phase 1 commits `unit` with Install, Lint and Unit tests, and `scripts` with Install and a shellcheck step without the render line. Phase 2 adds the PKI steps and `pytest -m openssl`, phase 4 adds the render line, the golden diff and the demo intents, phase 8 adds the scenario file check. `nullglob` drops globs that match nothing yet (`spike/` before phase 3).

```yaml
name: ci

on:
  push:
    branches: ["**"]
  pull_request:
  workflow_dispatch:

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  # Pure logic: intent, render, decisions, probes, policy, VoIP stats, runner.
  # No Docker and no lab, so it finishes in about a minute on every push.
  unit:
    name: unit (python ${{ matrix.python-version }})
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    strategy:
      fail-fast: false
      matrix:
        python-version: ["3.12", "3.13"]
    steps:
      - uses: actions/checkout@v5

      - uses: actions/setup-python@v6
        with:
          python-version: ${{ matrix.python-version }}
          cache: pip

      - name: Install
        run: pip install -e ".[dev]"

      - name: Lint
        run: |
          ruff check .
          ruff format --check .

      - name: Unit tests
        run: pytest --cov=sdwan --cov-report=term-missing

      - name: The intent renders to the committed golden files
        run: |
          sdwan render -o /tmp/render
          diff -ru tests/golden /tmp/render

      - name: Demo intents behave
        run: |
          sdwan lint --intent intents/demos/voice-prefers-inet.yaml
          if sdwan lint --intent intents/demos/broken.yaml; then exit 1; fi

      - name: Scenario file is valid
        run: python -c "from sdwan.labctl.scenarios import load; load('verify/scenarios.yaml')"

  # Shell scripts and the PKI: shellcheck, then build, stage, revoke for real.
  scripts:
    name: scripts and PKI
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v5

      - uses: actions/setup-python@v6
        with:
          python-version: "3.13"
          cache: pip

      - name: Install
        run: pip install -e ".[dev]"

      - name: shellcheck (repo scripts and rendered scripts)
        run: |
          sdwan render -o build
          shopt -s nullglob
          shellcheck -e SC1091 scripts/*.sh spike/*.sh lab/*.sh lab/nodes/*/start.sh build/*/*.sh

      - name: Build, stage and check the PKI
        run: |
          bash scripts/build_pki.sh
          bash scripts/stage_pki.sh
          bash scripts/check_pki.sh

      - name: PKI and controller tests
        run: pytest -m openssl
```

### 5.4 `.github/workflows/lab-ci.yml`

```yaml
name: lab-ci

on:
  push:
    branches: ["**"]
  pull_request:
  schedule:
    # Nightly: B06 (DPD, about 3 minutes) and L01 (10 minute soak).
    - cron: "23 7 * * *"
  workflow_dispatch:
    inputs:
      slow:
        description: Run the slow group (about 15 extra minutes)
        type: boolean
        default: false

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  # The real thing: PKI, images, render, deploy, every core and break scenario,
  # decision logs, destroy.
  lab:
    name: lab (build, deploy, prove, destroy)
    runs-on: ubuntu-24.04
    timeout-minutes: 60
    env:
      CLAB: sudo containerlab   # the runner user isn't in clab_admins; the Makefile reads this
    steps:
      - uses: actions/checkout@v5

      - uses: actions/setup-python@v6
        with:
          python-version: "3.13"
          cache: pip

      - name: Install sdwan
        run: pip install -e .

      - name: Kernel modules the lab needs
        run: |
          mods="8021q ip_vti esp4 xfrm_user ifb sch_netem sch_htb sch_ingress cls_u32 cls_matchall act_mirred nft_ct"
          # shellcheck disable=SC2086
          if ! sudo modprobe -a $mods; then   # some live in linux-modules-extra on cloud kernels
            sudo apt-get update -q
            sudo apt-get install -y -q "linux-modules-extra-$(uname -r)"
            sudo modprobe -a $mods
          fi

      - name: Install containerlab (the version the lab is built on)
        run: bash -c "$(curl -sL https://get.containerlab.dev)" -- -v 0.77.0

      - name: Versions
        run: |
          containerlab version
          docker --version
          uname -r

      - name: PKI
        run: make pki pki-check

      - name: Images
        run: make images

      - name: Render
        run: make render SDWAN=sdwan

      - name: Deploy
        run: make deploy

      - name: Wait for every node, then the base checks
        run: |
          sdwan lab wait --timeout 300
          sdwan lab check underlay
          sdwan lab check ike
          sdwan lab check overlay
          sdwan lab check classes

      - name: Core scenarios
        run: make scenarios GROUP=core SDWAN=sdwan

      # Before break: B01 (last in break) revokes br2 for good, and every later
      # scenario's reset would wait for br2's paths.
      - name: Slow scenarios (nightly or on request)
        if: github.event_name == 'schedule' || inputs.slow
        run: make scenarios GROUP=slow SDWAN=sdwan

      - name: Break scenarios
        run: make scenarios GROUP=break SDWAN=sdwan

      # Runs even when something above failed, so a red build still explains itself.
      - name: Decision logs
        if: always()
        run: make report || true

      - name: Job summary
        if: always()
        run: |
          {
            echo "# SD-WAN Edge lab"
            for f in reports/scenarios-*.md; do
              if [ -f "$f" ]; then cat "$f"; echo; fi
            done
          } | tee -a "$GITHUB_STEP_SUMMARY"   # in the log too, so `gh run view --log` has the numbers

      - name: Diagnostics on failure
        if: failure()
        run: |
          make status || true
          for n in hub br1 br2 isp-a isp-b br1-host br2-host dc-srv ctl; do
            echo "### $n"; docker logs --tail 60 "clab-sdwan-$n" 2>&1 || true
          done
          for n in hub br1 br2; do
            echo "### $n swanctl";  docker exec "clab-sdwan-$n" swanctl --list-sas --noblock || true
            echo "### $n charon";   docker exec "clab-sdwan-$n" tail -n 60 /var/log/charon.log || true
            echo "### $n state";    sdwan lab state "$n" || true
            echo "### $n rules";    docker exec "clab-sdwan-$n" sh -c 'ip rule; ip route show table all | grep -v "table local"' || true
          done
          docker exec clab-sdwan-isp-a tc qdisc show || true
          docker exec clab-sdwan-isp-b tc qdisc show || true

      - name: Upload reports
        if: always()
        uses: actions/upload-artifact@v7
        with:
          name: lab-reports
          path: reports/
          if-no-files-found: ignore

      - name: Destroy
        if: always()
        run: make destroy
```

Pass criteria for CI as a whole: both workflows green on `main`, and `lab-ci` green on the most recent nightly run.

A free GitHub runner (4 vCPU, 16 GB on public repos) should run all of this. Core plus break is about 15 minutes of scenarios (estimate: S09, S10, S13 and the cleanups dominate).

## 6. README outline, demo scenarios and resume bullets

### 6.1 README outline

Same voice as Routing-Lab-as-Code and the PKI lab: plain, first person, short paragraphs, say why decisions were made.

1. **Title and badges**: `ci`, `lab-ci`, Python 3.13, MIT.
2. **Opening paragraph**: a hub and two branches over two carriers, an IPsec tunnel on each, and an agent on every edge that measures each tunnel and moves voice off a path the moment it stops meeting its SLA. Then the line about it proving itself: every push stands the lab up, breaks the WAN on purpose, checks the edges reacted the way the policy says, and tears it down.
3. **The problem**: two short paragraphs. Brownouts, not blackouts: a link that drops 10% of packets is still "up" to every routing protocol. Then why SD-WAN measures instead.
4. **Lab**: Mermaid version of the diagram in 2.2, the short version of the table in 2.3, and the class table from 2.6.
5. **How it works**: one short paragraph each for intent as code, route-based IPsec (VTI and marks), classification and the trust boundary, probes and path selection with hysteresis, WAN QoS, the controller.
6. **Run it**: the exact commands from phase 0 and `make all`. Nothing else.
7. **Scenarios**: the matrix from section 2.13 with the last CI result.
8. **Numbers**: S07 failover, S08 brownout, S09 preempt, B04 policy push, B06 probes vs DPD, S13 voice with and without QoS. Real numbers from your runs.
9. **Why open source and not vendor images**: Catalyst SD-WAN and Prisma SD-WAN images need licences and far more than a free runner. Link the mapping docs.
10. **Things that surprised me**: only what you actually hit. Likely candidates: `unique = never`, rp_filter and the blackhole, local traffic and `iif lo`, PFS only on rekey, revocation not killing tunnels, netem jitter and anti-replay.
11. **Repo layout**: short tree.
12. **Related projects**: Routing-Lab-as-Code (the routing this lab deliberately leaves out), PKI-and-TLS-Inspection (same PKI pattern), Network-Config-Compliance-Auditor, Palo Alto policy auditor, one line each.

### 6.2 Demo scenarios (five minutes, for interviews or a screen share)

With the lab running (and `make obs` if you did phase 11):

1. **The brownout nobody's routing protocol sees.** Start a voice stream, then break mpls by 10%:

```
docker exec -d clab-sdwan-br1-host sdwan voip send --src 10.1.20.10 --dst 10.0.10.10 --stream 900 --duration 60
.venv/bin/sdwan lab impair br1 mpls brownout
watch -n 0.5 "curl -s 172.20.24.21:9101/state | python3 -m json.tool | grep -A3 '\"voice\"'"
```

Point out that the IPsec tunnel on mpls is still ESTABLISHED (`docker exec clab-sdwan-br1 swanctl --list-sas --noblock`) while voice has already moved.

2. **Show the decision.** `docker exec clab-sdwan-br1 tail -n 3 /var/log/sdwan/decisions.jsonl`: from, to, reason, and the stats that caused it.
3. **Show it's encrypted, and how.** `docker exec clab-sdwan-isp-a timeout 3 tcpdump -nni eth2 -v 'ip proto 50'` (ESP with `tos 0xb8` for voice) versus `docker exec clab-sdwan-isp-b timeout 3 tcpdump -nni eth2 'udp port 4500'`.
4. **Change policy centrally.** `make push FILE=intents/demos/voice-prefers-inet.yaml`, then watch voice move in about 11 s with reason `preempt_preferred`. Push it back.
5. **Kill a branch's identity.** Talk through B01 from the report rather than running it live (it's destructive).

### 6.3 Resume bullets

Use these after the build, and replace every `[ ]` with your real number.

1. Built an SD-WAN lab in Containerlab: a hub and two branches with IKEv2 certificate tunnels (strongSwan, route-based VTI) over two emulated carriers, and a Python agent on each edge that probes every tunnel and steers voice, web and bulk traffic to the path that meets its SLA. CI rebuilds it and proves [ ] scenarios on every push.
2. Wrote the path selection with hysteresis and a preempt hold-down, so voice moved off a dead link in [ ] s and off a 10% loss link in [ ] s without flapping, and DSCP-based HTB queues kept voice under [ ]% loss on a saturated link.
3. Turned one YAML intent file into each edge's IPsec, policy routing, nftables and QoS config (golden tested), with a controller that pushes policy over mutual TLS and edges that keep forwarding when it's down.

## 7. CLAUDE.md (put this file at the repo root, gitignored: it stays local and is never committed)

```markdown
# CLAUDE.md

SD-WAN edge lab. PROJECT_SPEC.md is the source of truth: build phase by phase and
don't start a phase until the previous phase's acceptance check passes. Read the
watch-outs (section 2.12) before phases 3 and 9.

## Commands
make preflight             # after every WSL restart (kernel modules)
make venv                  # Python 3.13 venv with sdwan[dev]
make lint test             # ruff, shellcheck, unit tests (no Docker)
make pki pki-check         # build and verify the PKI
make images spike          # images, then the VTI risk check
make render deploy wait    # render build/<site>/, stand the lab up
make check                 # underlay, ike, overlay, classes
make scenarios GROUP=core  # or break, slow; ONLY=S07,S08
make push FILE=intents/demos/voice-prefers-inet.yaml
make destroy
# containerlab runs without sudo (clab_admins). Not in the group: make deploy CLAB="sudo containerlab"

## Rules
1. Never commit anything under pki/out/ or build/. No private keys in the repo, ever.
2. Every number (keys, /30s, marks, tables, names) comes from sdwan/intent.py. Don't
   hard-code one anywhere else.
3. Edge config only changes through intents/*.yaml and the templates. If you change a
   template, run `make golden` and commit the golden diff with it.
4. Pure logic stays I/O free and unit tested. subprocess, sockets and Docker live at
   the edges behind injected callables.
5. Everything under sdwan/ must run on Python 3.12 (the node images).
6. VTI keys and class marks must never share bits (mask 0xf00).
7. Don't `docker restart` lab nodes: links are lost. Use `make redeploy`.
8. Don't touch the host's own firewall, routes or sysctls beyond `modprobe`. All
   networking lives inside the lab.
9. Keep the repo in the WSL filesystem, not /mnt/c.
10. README and docs: plain first-person voice like Routing-Lab-as-Code, short
   paragraphs, no em dashes.
11. When reality disagrees with the spec, fix the code and update PROJECT_SPEC.md in
   the same commit.
```

## Appendix A: What you should be able to explain afterwards

These are my short answers. Rewrite every one in your own words in `docs/interview-notes.md`, from memory.

1. **What does SD-WAN solve that routing doesn't?** Routing protocols and BFD detect a dead link. They don't notice a link that's up but dropping 10% of packets or adding 80 ms of jitter, which is what actually breaks calls. SD-WAN measures every path all the time and moves each application to a path that meets that application's needs, with encryption over every transport and policy set in one place.
2. **Overlay vs underlay?** The underlay is the carriers' networks that carry your packets (here 198.51.100.0/24 and 203.0.113.0/24). The overlay is the tunnels you build on top (10.255.x.x) and the site prefixes routed through them. The underlay never sees your 10.x addresses.
3. **Why route-based IPsec (VTI) instead of policy-based?** With policy-based IPsec, the traffic selectors decide what gets encrypted, so steering means rewriting selectors. With a VTI, the tunnel is an interface and normal routing decides what goes in, so steering is just a route change. Two VTIs to the same peer give you two paths to choose between.
4. **Walk through IKEv2.** IKE_SA_INIT agrees on algorithms, does the Diffie-Hellman exchange and swaps nonces (and NAT detection hashes). IKE_AUTH proves identities (here with certificates) and creates the first CHILD_SA. CREATE_CHILD_SA rekeys or adds child SAs, with a new DH exchange if PFS is configured. INFORMATIONAL carries deletes and liveness checks (DPD).
5. **What does PFS change, and why didn't the first tunnel use it?** PFS runs a fresh DH exchange for each CHILD_SA rekey, so stealing one set of keys doesn't expose the next. The first CHILD_SA's keys come from the IKE_SA's DH exchange, so the PFS group only matters at rekey. That's why a PFS mismatch shows up an hour after the change (B07).
6. **ESP vs ESP in UDP, and what NAT-T is?** ESP is IP protocol 50 with no ports, so a NAT can't track it. NAT-T wraps ESP in UDP 4500 when IKE detects a NAT. Here the inet transport fakes NAT detection (`encap = yes`) to get the same packets on the wire.
7. **How much overhead, and why clamp MSS?** AES-GCM-256 tunnel mode adds a new IP header, the ESP header, an 8 byte IV, padding and a 16 byte ICV: 54 to 57 bytes, plus 8 for UDP. VTI MTU 1400 leaves room. Clamping TCP MSS to the route MTU stops TCP from sending segments that would need fragmenting, which matters when someone filters ICMP and breaks path MTU discovery.
8. **Why probes instead of IKE DPD?** DPD only acts after silence and then retransmits with backoff: about 165 s with charon's defaults. The probes go five times a second and mark a path down after one second of silence (B06 measures both).
9. **How are loss, latency and jitter measured here?** A sliding window of the last 25 probes (5 s). Loss is unanswered over sent, latency is the mean RTT of the answered ones, jitter is the mean absolute difference between consecutive RTTs. The VoIP receiver uses RFC 3550's smoothed interarrival jitter instead.
10. **Why hysteresis?** Without it, a flapping link would bounce traffic back and forth on every sample. Leaving a path needs three bad evaluations in a row, coming back needs 30 s of continuous good ones. S10 shows a link flapping every 2 s causing one switch.
11. **How is app-aware routing built here?** nftables classifies at the LAN edge and sets a mark. `ip rule fwmark <mark>/0xf00` picks a routing table per class. The agent rewrites each table's routes to point at the VTI it chose. Cisco and Palo Alto call the same idea policy-based routing or SD-WAN policy.
12. **What's a trust boundary, and why EF?** The first device you control re-marks DSCP, so a host can't mark its own traffic EF and jump the queue. EF (46) is the low-latency class for voice (RFC 3246), AF21 (18) for transactional data, CS1 (8) for bulk or scavenger.
13. **Why does QoS match on the outer header?** The WAN interface only sees ESP packets. strongSwan copies the inner DSCP to the outer header, so the queues can still tell voice from bulk without decrypting anything.
14. **Shaping vs policing, and why shape below line rate?** Shaping queues the excess and sends it later, policing drops it. You shape to the circuit's real rate so the queue builds on your router, where your priorities apply, instead of in the carrier's box, where they don't. The voice queue is policed (rate = ceil) so it can't starve the rest.
15. **Fail closed vs fail open?** If no tunnel works, traffic for the overlay must be dropped, not sent in clear text out of whatever interface has a route. Here that's a blackhole route for 10.0.0.0/8 and a forward rule that drops LAN to WAN (S14).
16. **What happens when the controller dies?** Nothing breaks. The data plane doesn't depend on it: edges keep their last policy and keep steering (B03). Only policy changes wait. Same design as Catalyst SD-WAN's controllers.
17. **Why didn't revoking br2's certificate drop its tunnels?** Revocation is checked when a peer authenticates. IKEv2 rekeys don't re-authenticate, so existing SAs live on until you tear them down. Operationally: revoke, then terminate the sessions.
18. **What's rp_filter and why did it break the overlay?** Reverse path filtering drops a packet if the route back to its source doesn't point the right way. Overlay sources are reached by policy routes, and the reverse lookup ignores the mark, lands on the blackhole and fails. It's set to 0 here and the firewall does the source checking.
19. **Hub and spoke vs full mesh?** Hub and spoke keeps the number of tunnels linear and policy simple, but branch to branch traffic takes two trips across the WAN and the hub is a single point of failure. Full mesh (or on-demand spoke to spoke like DMVPN phase 3) fixes the latency at the cost of more tunnels and probes.
20. **How would you troubleshoot "calls are choppy at the Kanata branch"?** Is it one site or all of them? Check the path the voice class is on and that path's loss, jitter and RTT history. Check whether the agent switched, and if not, whether the SLA thresholds are right. Check the WAN queues for drops in the voice class, and whether voice is even marked EF at the trust boundary. Then the underlay: the carrier's own stats for that circuit.
21. **What's MOS?** Mean Opinion Score, 1 to 5, an estimate of call quality. The E-model turns delay, jitter and loss into an R factor and maps it to MOS. The lab uses a simplified version: about 4.4 on a clean path, under 3.6 at 10% loss.
22. **How does this map to Palo Alto and Cisco?** Appendix B.

## Appendix B: Vendor mappings

From memory. Check every row against current vendor docs before putting it in the README; your Zero One experience is the better source for the Palo Alto side.

Palo Alto PAN-OS:

| PAN-OS concept | Lab equivalent |
|---|---|
| IKE Gateway | One swanctl connection (`local_addrs`, `remote_addrs`, identities) |
| IKE Crypto Profile | `proposals = aes256gcm16-prfsha384-ecp384` |
| IPSec Crypto Profile (including its DH group for PFS) | `esp_proposals = aes256gcm16-ecp384` |
| Tunnel interface (tunnel.1) | VTI (`vti-mpls`) |
| Proxy IDs | Traffic selectors (0.0.0.0/0 here, like a route-based tunnel with no proxy IDs) |
| Tunnel Monitor and monitor profile | SLA probes and the agent's down detection |
| SD-WAN Path Quality Profile (latency, jitter, packet loss) | `sla_classes` |
| SD-WAN Traffic Distribution Profile (for example Top Down Priority) | `prefer` and `decide()` |
| SD-WAN Interface Profile and link tags | `transports` (mpls, inet) |
| SD-WAN policy rule (App-ID based) | `app_classes.match` (ports and zones here) |
| Policy Based Forwarding | `ip rule fwmark` plus class tables |
| QoS Profile and QoS policy | HTB classes matched on DSCP |
| Certificate Profile (CRL, OCSP) | `revocation = relaxed` with the CRL in `/etc/swanctl/x509crl` |
| Panorama with the SD-WAN plugin | `intent.yaml`, `sdwan render` and the controller |
| Interface Management Profile, zone protection | The nftables input chain |

Cisco Catalyst SD-WAN:

| Catalyst SD-WAN concept | Lab equivalent |
|---|---|
| SD-WAN Manager (vManage) | `intent.yaml`, `sdwan render`, `make push` |
| SD-WAN Controller (vSmart) | `ctl`, policy distribution only (no OMP routes) |
| SD-WAN Validator (vBond), PnP and ZTP | The PKI plus offline render (no orchestration here) |
| WAN Edge (cEdge) | hub, br1, br2 |
| TLOC (system IP, color, encapsulation) | (site, transport, `encap`) |
| Colors (mpls, biz-internet, public-internet) | Transport names |
| BFD on every tunnel | SLA probes (Cisco's BFD defaults, from memory: hello 1 s, multiplier 7) |
| App-aware routing policy and SLA classes | `app_classes` and `sla_classes` |
| Centralized data policy | The nftables classify chain |
| OMP | Not implemented: prefixes come from the intent |
| Control connections over DTLS or TLS with device certificates | Mutual TLS to the controller with the device certificate |
| Data plane IPsec with keys distributed through the controllers | IKEv2 between edges (Cisco uses IKE only for third-party tunnels, from memory) |
| Hub and spoke topology policy | `peers_of()`: branches only peer with the hub |

## Appendix C: Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `modprobe: FATAL: Module ip_vti not found` on WSL | Old WSL without loadable modules | `wsl --update` in PowerShell, then `wsl --shutdown` |
| `ip tunnel add ... mode vti` fails with "Operation not supported" in a node | `ip_vti` not loaded on the host (containers can't load it) | `make preflight` |
| Containerlab is very slow or can't create links | Repo under `/mnt/c` | Move it to `~/code/` |
| A node lost its interfaces | `docker restart` on a Containerlab node | `make redeploy` |
| IKE never starts, charon log says no config found for the address pair | `local_addrs` or `remote_addrs` wrong, or the underlay route missing | `ip route get <peer WAN IP>` on the edge, compare with `swanctl --list-conns` |
| AUTHENTICATION_FAILED | ID doesn't match the SAN (W21), CA missing from `x509ca`, cert revoked (B01), or the clock is off so the cert isn't valid yet | `swanctl --list-certs`, `openssl x509 -noout -dates`, `make preflight` for the clock |
| NO_PROPOSAL_CHOSEN | Proposals differ between peers (B02), or only the PFS group differs and a rekey just happened (B07) | Compare `proposals` and `esp_proposals` on both sides |
| ESTABLISHED, but nothing passes the VTI and its TX errors climb | No SA matches the VTI key (mark mismatch, W10), or a pass policy from bypass-lan (W3) | `ip xfrm policy` marks against `ip tunnel show` keys |
| Packets leave one side encrypted but never appear on the far VTI | `disable_policy` not set on the VTI (W12), or rp_filter (W24) | `cat /proc/sys/net/ipv4/conf/vti-mpls/{disable_policy,rp_filter}`, `cat /proc/net/xfrm_stat` |
| SSH or docker exec to an edge hangs, or everything goes into one tunnel | An unmarked 0.0.0.0/0 policy (W10) or `install_routes` left on (W2) | `ip xfrm policy`, `ip route show table 220` must be empty |
| The inet tunnel drops when the mpls one comes up | `unique` not set to `never` (W9) | Check every connection in `swanctl.conf` |
| `XfrmInStateSeqError` climbing in `/proc/net/xfrm_stat` | Reordering beyond the replay window (W22) | `replay_window = 1024`, or less jitter |
| The agent can't reach the controller: connect fails with "Invalid argument" | The `iif lo` rule is missing, so the socket hits the blackhole (W27) | `ip rule` must show pref 950 |
| The agent can't reach the controller: certificate verify failed | `ctl.sdwan.test` missing from `/etc/hosts`, or the wrong CA | `grep ctl /etc/hosts`, `openssl s_client -connect ctl.sdwan.test:8443` |
| Probes all lost although pings over the VTI work | Input chain drops UDP 4790 on the VTI, or the responder isn't running | `nft list chain inet sdwan input`, `ss -lunp` on the peer |
| A brownout never triggers a switch | Only one direction impaired (no IFB), or the wrong ISP port | `tc qdisc show` on the ISP node: netem on `eth2` and `ifb-eth2` |
| Voice isn't counted in 1:10 | DSCP not copied to the outer header, the u32 mask is wrong, or the HTB tree is on the wrong interface | `tcpdump -v` on the ISP port for `tos 0xb8`, `tc -s filter show dev eth2` |
| `nft -f` fails on `ct state` | `nft_ct` not loaded on the host | `make preflight` |
| VLAN subinterfaces missing on hosts | `8021q` not loaded on the host | `make preflight` |
| `containerlab destroy` complains the network is in use | Prometheus or Grafana still attached | `make obs-down` (`make destroy` does it first) |
| Docker networking acts strangely on WSL | Docker Desktop and Docker Engine both installed | Use Docker Engine inside WSL only (inferred recommendation) |

## Appendix D: Sources

Tooling, kernel behaviour and standards this spec relies on:

1. strongSwan route-based VPNs (VTI, marks, `install_routes`, `disable_policy`): https://docs.strongswan.org/docs/latest/features/routeBasedVpn.html
2. strongSwan `swanctl.conf` and `strongswan.conf` option reference: https://docs.strongswan.org/docs/latest/swanctl/swanctlConf.html and https://docs.strongswan.org/docs/latest/config/strongswanConf.html (the exact text used for every option and default here came from the 5.9.13 man pages in Ubuntu 24.04's `strongswan-swanctl` and `strongswan-charon` packages)
3. strongSwan IKEv2 retransmission settings: https://docs.strongswan.org/docs/latest/config/retransmission.html
4. Ubuntu 24.04 package versions (strongSwan 5.9.13-2ubuntu4.24.04.5, iproute2 6.1.0, nftables 1.0.9, iperf3 3.16): https://packages.ubuntu.com/noble/
5. WSL kernel config checked for this spec (6.6.107.1): https://github.com/microsoft/WSL2-Linux-Kernel/blob/linux-msft-wsl-6.6.y/arch/x86/configs/config-wsl
6. WSL 2.3.11 moves to kernel 6.6 with loadable modules: https://www.phoronix.com/news/Microsoft-WSL-2.3.11
7. Containerlab on Windows (WSL) and node properties (`mgmt-ipv4`, `binds`, `env`, `sysctls`, `cmd`): https://containerlab.dev/windows/ and https://containerlab.dev/manual/nodes/
8. Linux IP sysctls (`rp_filter` uses the max of all and the interface, `disable_policy`): https://docs.kernel.org/networking/ip-sysctl.html
9. New network namespaces inherit IPv4 settings from the host (`devconf_inherit_init_net`): https://docs.kernel.org/admin-guide/sysctl/net.html
10. tc-netem, tc-htb and IFB: https://man7.org/linux/man-pages/man8/tc-netem.8.html, https://man7.org/linux/man-pages/man8/tc-htb.8.html, https://wiki.linuxfoundation.org/networking/ifb
11. nftables MSS clamping and named counters: https://wiki.nftables.org/wiki-nftables/index.php/Mangling_packet_headers and https://wiki.nftables.org/wiki-nftables/index.php/Counters
12. Prometheus 3.16.0 (2026-11-04): https://github.com/prometheus/prometheus/releases and the exposition format: https://prometheus.io/docs/instrumenting/exposition_formats/
13. Grafana 13.3 and provisioning: https://grafana.com/docs/grafana/latest/whatsnew/whats-new-in-v13/whats-new-in-v13-3/ and https://grafana.com/docs/grafana/latest/administration/provisioning/ (13.3.2 release date from https://braindetox.kr/en/posts/grafana_security_release_2026_11.html; check the tag on Docker Hub before pinning)
14. Cisco 350-401 ENCOR v1.2 exam topics (SD-WAN architecture, QoS, IPsec, GRE): https://learningcontent.cisco.com/documents/marketing/exam-topics/350-401-ENCORE-v1.2.pdf
15. Cisco Catalyst SD-WAN documentation, for checking appendix B: https://www.cisco.com/c/en/us/support/routers/sd-wan/series.html
16. Palo Alto Networks SD-WAN documentation, for checking appendix B: https://docs.paloaltonetworks.com/sd-wan
17. RFC 7296 (IKEv2), RFC 4303 (ESP), RFC 3948 (UDP encapsulation of ESP), RFC 4106 (AES-GCM in ESP), RFC 3550 (RTP, interarrival jitter), RFC 2474 (DSCP field), RFC 3246 (EF), RFC 4594 (DiffServ service classes), RFC 5737 (TEST-NET addresses), RFC 2606 (`.test`)
18. ITU-T G.107, the E-model: https://www.itu.int/rec/T-REC-G.107

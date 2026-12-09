# SD-WAN Edge

[![ci](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/ci.yml/badge.svg)](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/ci.yml)
[![lab-ci](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/lab-ci.yml/badge.svg)](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/lab-ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![MIT](https://img.shields.io/badge/license-MIT-green)

A hub and two branches over two carriers, an IPsec tunnel on each, and an agent on every edge that measures each tunnel and moves voice off a path the moment it stops meeting its SLA.

It proves itself on every push. GitHub Actions stands the whole lab up, breaks the WAN on purpose, checks the edges reacted the way the policy says, and tears it down.

## The problem

Branch offices run on two WAN links because one isn't reliable enough. Classic routing only reacts when a link is completely dead. Most real WAN pain is a brownout: the link stays up but drops 10% of packets or adds 80 ms of jitter, and every routing protocol still says the path is fine while voice calls fall apart.

SD-WAN measures instead. Every edge probes every path several times a second, keeps loss, latency and jitter per path, and moves each application to a path that meets that application's needs. Voice cares about jitter and loss, a file transfer only cares that the link is up. This lab builds that from Linux parts so you can see every piece.

## The lab

```mermaid
flowchart TB
    dcsrv["dc-srv<br/>10.0.10.10<br/>http, iperf3, voip receiver"]
    ctl["ctl<br/>10.0.20.10<br/>policy controller, mutual TLS"]
    hub["hub edge"]
    ispa["isp-a<br/>'MPLS'<br/>4 ms per hop"]
    ispb["isp-b<br/>'internet'<br/>10 ms per hop"]
    br1["br1 edge"]
    br2["br2 edge"]
    h1["br1-host<br/>VLAN 10 data, VLAN 20 voice"]
    h2["br2-host<br/>VLAN 10 data, VLAN 20 voice"]
    dcsrv --- hub
    ctl --- hub
    hub ---|mpls| ispa
    hub ---|inet| ispb
    ispa --- br1
    ispa --- br2
    ispb --- br1
    ispb --- br2
    br1 ---|802.1Q trunk| h1
    br2 ---|802.1Q trunk| h2
```

Four IKEv2 tunnels: each branch has one to the hub over mpls (plain ESP) and one over inet (ESP in UDP 4500). Branch to branch goes through the hub. Every node is a container; the carriers are Linux boxes with netem, so I can black out or brown out any link.

| Node | What it is |
|---|---|
| hub, br1, br2 | Edges: strongSwan, VTIs, nftables, HTB, and the `sdwan agent` |
| isp-a, isp-b | The two carriers, with netem for delay, jitter, loss and blackouts |
| br1-host, br2-host | Branch hosts on a data VLAN and a voice VLAN |
| dc-srv | The data center: HTTP, iperf3 and the VoIP receiver |
| ctl | The controller, serving each site its policy over mutual TLS |

Traffic is split into four classes, and each one has its own SLA and preferred order:

| Class | Matches | DSCP | SLA | Prefers |
|---|---|---|---|---|
| voice | the voice VLAN, or UDP 5004 | EF | RTT 150 ms, jitter 30 ms, loss 1% | mpls, inet |
| interactive | TCP 80, 443 | AF21 | RTT 300 ms, loss 3% | mpls, inet |
| bulk | TCP 5201 | CS1 | none | inet, mpls |
| default | everything else | CS0 | none | inet, mpls |

[docs/architecture.md](docs/architecture.md) has the full topology, what's inside an edge, and one voice packet's trip through it.

## How it works

**Intent as code.** One YAML file, [intents/intent.yaml](intents/intent.yaml), describes the sites, transports, classes and SLAs. `sdwan render` turns it into each edge's swanctl.conf, network.sh, nftables.nft, qos.sh and agent config. The rendered files are golden tested, so a template change shows up as a diff in review.

**Route-based IPsec.** Each tunnel is a VTI with a key, and the key is the mark on its IPsec SA. Sending a packet to `vti-mpls` or `vti-inet` is how you pick the tunnel. Traffic selectors are 0.0.0.0/0, so IPsec never decides where traffic goes; routing does.

**Classification and the trust boundary.** nftables on the LAN side sets a firewall mark and rewrites DSCP for every packet. A host can't mark its own traffic EF and jump the queue. One `ip rule` per class sends each mark to its own routing table.

**Probes and path selection.** The agent sends a probe down every tunnel every 200 ms and keeps the last 5 seconds. Once a second it checks each class against its SLA. A dead path is left within about 2 s. A path that's only out of SLA has to fail three rounds in a row first, and the agent only moves back to a preferred path after 30 s of clean probes. That hysteresis is what keeps voice from bouncing between two bad links. If nothing meets the SLA, it takes the best of the worst; if nothing is up, traffic hits a blackhole instead of leaking out in clear text.

**WAN QoS.** HTB on each WAN interface, matched on the outer DSCP that strongSwan copies from the inner packet. Voice gets a policed priority queue, so a saturating file transfer doesn't touch it.

**The controller.** It serves each site its policy over mutual TLS, using the same device certificate the edge uses for IKE. Edges poll it every 10 s, cache the last good policy, and keep forwarding and steering if it's gone. Publishing a new intent changes what voice prefers within about 10 s, without touching an edge.

## Run it

On Windows 11 with WSL2 (kernel 6.6 or newer), in Ubuntu:

```
sudo apt update && sudo apt install -y curl git make shellcheck openssl
curl -sL https://containerlab.dev/setup | sudo -E bash -s "all"
sudo usermod -aG docker,clab_admins $USER      # then `wsl --shutdown` and reopen
curl -LsSf https://astral.sh/uv/install.sh | sh && uv python install 3.13

mkdir -p ~/code && cd ~/code                    # never under /mnt/c
git clone https://github.com/hanksqt/SD-WAN-Edge.git && cd SD-WAN-Edge
make preflight     # kernel modules (asks for sudo once), Docker, Containerlab, Python
make venv
make all           # PKI, images, render, deploy, checks, core and break scenarios, destroy
```

lab-ci does the same thing on a free GitHub runner in about 12 minutes. `make preflight` has to run again after every `wsl --shutdown`, because kernel modules don't survive it.

## Scenarios

Every scenario lives in [verify/scenarios.yaml](verify/scenarios.yaml). lab-ci runs core and break on every push and the slow group every night. [docs/scenarios.md](docs/scenarios.md) explains the algorithm behind them and what each one proves.

The last lab-ci run ([48205950961](https://github.com/hanksqt/SD-WAN-Edge/actions/runs/48205950961)) passed all 20 core and break scenarios. The slow group's numbers are from my workstation until the first nightly lands.

| ID | Scenario | Last result |
|---|---|---|
| S01 | Underlay works per transport, and transports don't mix | PASS |
| S02 | Four IKEv2 tunnels with certificates, ESTABLISHED and INSTALLED | PASS |
| S03 | Overlay reachability, including branch to branch through the hub | PASS |
| S04 | mpls carries plain ESP, inet carries ESP in UDP 4500 | PASS |
| S05 | The trust boundary marks voice EF and the outer header carries it | PASS |
| S06 | Each class uses its preferred transport | PASS |
| S07 | Blackout on mpls moves voice to inet in under 3 s | PASS |
| S08 | Brownout (10% loss) on mpls moves voice to inet in under 15 s | PASS |
| S09 | Voice returns to mpls only after the 30 s hold-down | PASS |
| S10 | A flapping link causes at most 2 switches | PASS |
| S11 | Both paths out of SLA picks the best of the worst instead of dropping | PASS |
| S12 | Branch to branch follows both edges' decisions through the hub | PASS |
| S13 | QoS keeps voice clean on a congested link | PASS |
| S14 | No usable tunnel means drop, never clear text | PASS |
| B02 | IKE proposal mismatch fails with NO_PROPOSAL_CHOSEN, the other tunnel keeps working | PASS |
| B03 | Controller down or broken intent, edges keep forwarding and steering | PASS |
| B04 | A central policy change reaches the edges without a redeploy | PASS |
| B05 | A forced CHILD_SA rekey (with PFS) loses no voice packets | PASS |
| B07 | A PFS-only mismatch passes the first CHILD_SA and fails at rekey | PASS |
| B01 | Revoking br2 cuts br2 off (IKE and controller) and nobody else | PASS |
| B06 | Probes see a dead path in about 2 s, IKE DPD takes minutes | PASS (workstation) |
| L01 | Ten minutes of voice through random brownouts keeps MOS up | PASS (workstation) |

Here's S07 on the optional Grafana dashboard (`make obs`). br1's mpls goes red, voice jumps to inet, and comes back once mpls has been clean for 30 s:

![S07 on the Grafana dashboard](docs/img/s07-dashboard.jpg)

## Numbers

Ranges are across every run on my workstation (WSL2, kernel 6.18) since the last fix that touched them. lab-ci holds the same limits on every push.

| What | Measured | Limit |
|---|---|---|
| mpls blackout, voice moves to inet (S07) | 1.8 to 2.2 s | 3 s |
| 10% loss on mpls, voice moves to inet (S08) | 4.0 to 5.0 s | 15 s |
| Fault clears, voice back on mpls (S09) | 36 to 37 s | 28 to 45 s |
| mpls flapping every 2 s for 32 s, voice switches (S10) | 1 | 2 |
| New policy published, voice moves (B04) | 3 to 10 s | 20 s |
| Dead path: agent probes vs IKE DPD (B06) | 2.1 s vs 171 s | |
| Voice on a full 20 Mbit/s link, HTB vs one FIFO (S13) | 8 ms vs 45 to 56 ms one way, 0% loss in both | under 1% loss with HTB |
| 10 minutes of voice through random faults (L01) | 0.63% loss, longest gap 2.1 s, MOS 4.36 | MOS 4.0, gap 3 s |

The FIFO in S13 didn't drop voice. One TCP flow keeps its 100 packet queue nearly full but rarely overflows it, so what you lose without QoS here is latency, not packets.

## Why not vendor images

Catalyst SD-WAN and Prisma SD-WAN images need licences, a controller stack and far more memory than a free GitHub runner has. Building it from strongSwan, nftables, tc and a small Python agent means every behaviour is visible and the whole thing runs in CI. The mapping docs show how each piece lines up with the real products: [Palo Alto](docs/palo-alto-mapping.md) and [Cisco Catalyst SD-WAN](docs/cisco-sdwan-mapping.md).

## Things that surprised me

**A probe isn't lost when it's sent.** I expected 5 lost probes at 200 ms to mean 1 s to detect a blackout. It's 1.8 to 2.2 s, because each probe only counts as lost when its 1 s timeout runs out. With a 1 s decision round on top, failover could hit 3.2 s. A down-only round every 100 ms fixed it.

**strongSwan ignored my CRL.** Revoking br2 didn't stop it reconnecting. The CRL had no authority key identifier, and charon looks local CRLs up by the CA's key ID. `openssl verify` matches by issuer name, so my PKI tests had passed since phase 2. Then charon kept using a cached older CRL until I flushed it.

**Revoking a certificate doesn't kill its tunnels.** IKE checks revocation when a peer authenticates, and rekeys don't re-authenticate. The hub has to terminate br2's SAs before revocation means anything.

**PFS only shows up on rekey.** The first CHILD_SA's keys come from the IKE_SA, so a PFS mismatch passes the first connection and fails an hour later at the first rekey. B07 shows it in under 2 seconds by forcing the rekey.

**charon answers before it's ready.** At boot a branch could reach the hub's charon before it had loaded any connections and get NO_PROPOSAL_CHOSEN. The branch's trap policy then waited 165 s (the kernel's `xfrm_acq_expires`) before trying again. Edges now drop IKE until their connections are loaded, so the race costs a 4 s retransmit.

**Local traffic and `iif lo`.** `ip route get ... mark 0x100` said vti-inet for every class, because without `iif` it asks about the edge's own traffic, and a rule for locally generated traffic answers first. Asking as forwarded traffic gives the real answer.

**One iperf3 server, one test.** My FIFO baseline looked great because the second iperf run was turned away as "server busy" and nothing noticed. The runner now checks iperf actually connected.

All of it, with what I measured, is in [docs/decisions.md](docs/decisions.md).

## Repo layout

```
intents/              the intent, plus demo and broken intents for the controller
sdwan/                the Python package: intent, render, agent, controller, voip, labctl
sdwan/templates/      swanctl.conf, network.sh, nftables.nft, qos.sh
lab/                  node start scripts, impairments, Prometheus and Grafana
images/               the node and edge images
scripts/              PKI build, stage, check and revoke; preflight
verify/scenarios.yaml every scenario the runner knows
tests/                unit tests and golden render output
docs/                 architecture, decisions, scenarios, vendor mappings
sdwan.clab.yml        the Containerlab topology
```

## Related projects

- [Routing-Lab-as-Code](https://github.com/hanksqt/Routing-Lab-as-Code): OSPF and BGP in Containerlab, the routing this lab deliberately leaves out.
- [PKI-and-TLS-Inspection](https://github.com/hanksqt/PKI-and-TLS-Inspection): the same PKI pattern, with CRL and OCSP, behind a decrypting firewall.
- [Network-Config-Compliance-Auditor](https://github.com/hanksqt/Network-Config-Compliance-Auditor): audits device configs against YAML baselines, the other half of intent as code.

## License

MIT

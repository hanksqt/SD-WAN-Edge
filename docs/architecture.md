# Architecture

This is the lab in diagrams, then one voice packet's trip from br1-host to dc-srv, then what happens when the mpls link dies under it. The numbers in the timeline are measured, not estimated.

## The topology

A hub and two branches, two carriers, four IPsec tunnels. isp-a plays the MPLS carrier (4 ms per hop, little jitter) and isp-b plays the internet (10 ms per hop, more jitter). Both are plain Linux containers with netem, so I can break either one on purpose.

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

## Inside an edge

Every edge (hub, br1, br2) runs the same pieces. nftables classifies LAN traffic and sets a firewall mark and DSCP. Policy routing sends each mark to its own table, and each table has one route per remote site pointing at a VTI. The VTI's key is the mark it uses to look up its IPsec policy, which ties it to one SA. HTB on the WAN interfaces queues by the outer DSCP, which strongSwan copies from the inner packet.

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

The agent is the only thing that changes routes after boot. Everything else is rendered once from `intents/intent.yaml` by `sdwan render`.

| Module | Runs where | Job |
|---|---|---|
| `sdwan.intent` | laptop, CI | Load and lint `intent.yaml` |
| `sdwan.render` | laptop, CI | Render every edge's bootstrap files (golden tested) |
| `sdwan.agent` | hub, br1, br2 | Probes, statistics, decisions, routes, metrics, policy polling |
| `sdwan.controller` | ctl | Per-site policy over mutual TLS, reloads when the intent changes |
| `sdwan.voip` | branch hosts, dc-srv | VoIP-like stream sender and receiver with MOS |
| `sdwan.labctl` | laptop, CI | Wait, checks, impairments, traffic, the scenario runner, reports |

## A voice packet, normal state

1. br1-host sends UDP to 10.0.10.10:5004 from 10.1.20.10. A source rule on the host sends it out of eth1.20, the voice VLAN.
2. br1 receives it on eth1.20. The nftables `classify` chain sets mark 0x100 and DSCP EF. Hosts can't pick their own DSCP: the edge rewrites it on the way in.
3. `ip rule fwmark 0x100/0xf00 lookup 110`. Table 110 has `10.0.0.0/16 dev vti-mpls`, which the agent put there.
4. vti-mpls looks up the XFRM policy with its key (11) as the mark. That policy matches and the CHILD_SA encrypts. The outer header gets EF copied from the inner one.
5. The ESP packet leaves eth2 and HTB puts it in the priority class 1:10.
6. isp-a forwards it, 4 ms in and 4 ms out.
7. The hub's SA with mark 11 decrypts it. The inner packet comes out of vti-br1-mpls, matches `ip rule to 10.0.0.0/16 lookup main` and goes out eth1 to dc-srv.

One way that's about 8 ms, which is what the VoIP receiver measures.

## When mpls dies

br1's mpls carrier drops everything at t = 0 (scenario S07):

| Time | What happens |
|---|---|
| 0 s | isp-a drops everything on br1's link, both directions |
| 0.2 to 1.0 s | The next five probes on vti-mpls go out and get no reply |
| 1.8 to 2.2 s | The fifth probe's 1 s timeout expires, and the agent marks hub/mpls down |
| within 0.1 s more | A down-only round (every 100 ms) moves voice and interactive to inet with reason `path_down` and rewrites tables 110 and 120 |
| measured 1.83 to 2.24 s | Voice leaves as ESP in UDP on eth3. The receiver sees a gap of about 2 s |
| about 170 s | IKE finally notices through DPD (B06 measured 170.7 s). The agent never waited for it |
| fault clears + 36 to 37 s | The lost probes age out of the 5 s window, mpls stays compliant for the 30 s hold-down, and voice moves back with reason `preempt_preferred` |

A brownout (10% loss, scenario S08) is slower on purpose. The path is still up, so the agent needs three full rounds in a row over the SLA before it moves: 4.0 to 5.0 s measured. That's the hysteresis that keeps voice from bouncing between two bad paths.

## Fail closed

Every edge has `blackhole 10.0.0.0/8` and no default route. If both tunnels die, the agent removes the class routes, overlay traffic falls through to the blackhole, and nothing leaves on the WAN in clear text. S14 checks that with a packet capture on the carrier and the `leak` counter in nftables.

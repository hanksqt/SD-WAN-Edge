# Decisions

What I decided while building the lab, and what I saw that made me decide it. The first five are the design choices. After them comes a log, one entry per build phase.

## Why VTI and not XFRM interfaces

Most Linux SD-WAN work today uses XFRM interfaces (`if_id`), which are the cleaner design. The WSL kernel I build on has `CONFIG_NET_IPVTI=m` but no `CONFIG_XFRM_INTERFACE`, so I used the older VTI with marks. It works the same way from the agent's point of view: one interface per tunnel, and a route to it picks the tunnel. The catch is that a VTI finds its IPsec policy by using its key as a mark, so keys and class marks share one 32-bit field. They live in separate bits (mask 0xf00), and QoS matches the outer DSCP rather than trusting the mark to survive encryption. On kernel 6.18 it does survive (phase 7), but the DSCP match doesn't depend on that.

## Why hub and spoke

Four tunnels instead of six, one policy direction, and every branch's traffic goes through one place I can watch. The cost is real: br1 to br2 crosses the WAN twice, and the hub is a single point of failure. A real network would add on-demand spoke to spoke tunnels, like DMVPN phase 3. For a lab about path selection, hub and spoke keeps the number of things that can go wrong small enough to reason about.

## Why the probes ride the priority queue

Probes are marked CS6 and land in the voice queue, the same way commercial SD-WAN treats BFD. The trade-off is that a probe never waits behind my own iperf transfer, so it can't see congestion in the lower queues. I wanted that. The question the agent answers is "is this path healthy", not "is my own bulk traffic filling the link". QoS handles the second one.

## Why no routing protocol

Prefixes come from the intent file, not OSPF, BGP or anything like OMP. My Routing-Lab-as-Code project already covers routing protocols, and leaving them out here means every path decision is the agent's and nothing else's. When voice moves, there's exactly one process that moved it and one log line that says why. The price is that adding a site means editing the intent and re-rendering, which is fine for three sites and wouldn't be for three hundred.

## What I'd do differently

I'd measure timing before writing the timing table. The spec said a blackout is detected in 1 s, and it's 1.8 to 2.2 s, because a probe isn't lost until its timeout expires. I only found out because S07 came within 0.7 s of its limit. The fix (a down-only round every 100 ms) was small, but the wrong number had already gone into three tables.

I'd test the security pieces against the real consumer earlier. The PKI tests used `openssl verify` and passed for ten phases while strongSwan quietly ignored the CRL, because it looks CRLs up by key ID and `openssl` doesn't. The controller tests had the same blind spot from the other side. A revocation test that goes through charon would have caught it in phase 6.

And I'd use XFRM interfaces on a kernel that has them.

## Phase 3: the VTI spike (2026-12-08)

I ran `make spike` on my workstation: WSL kernel 6.18.58.1, Docker 29.1.3, Containerlab 0.77.0, and strongSwan 5.9.13 (`5.9.13-2ubuntu4.24.04.5`) inside the edge image. All 7 checks passed on the second run.

ESP in UDP works over VTI (W14). The inet tunnel came up as `TUNNEL-in-UDP`, pings crossed it, and tcpdump saw UDP 4500 on link 2 and IP protocol 50 on link 1. So inet keeps `encap: yes` and S04 keeps its contrast. No fallback needed.

The first run failed before any check ran. Containerlab resolves a relative bind path from the topology file's directory, not from where you run it, so `spike:/spike` in `spike/spike.clab.yml` pointed at `spike/spike`. The binds are now `.:/spike`, `../build/pki/<node>` and `../lab/strongswan.conf`. The real `sdwan.clab.yml` sits at the repo root, so its paths are fine as written. I also made `spike_vti.sh` stop with exit 2 when the deploy fails, instead of waiting two minutes for nodes that don't exist.

Containerlab writes a lab directory (`clab-<name>/`) next to the topology file. Version 0.77 puts a CA private key in it (`.tls/ca/ca.key`, mode 664). It goes away on `destroy --cleanup`, but `KEEP=1` leaves it there, so `clab-*/` is in `.gitignore` and `.dockerignore`.

Other things I saw:

1. `swanctl` prints about a dozen `plugin 'ldap': failed to load` lines on every call. They go to stderr. Stdout is clean, so the IKE parser in phase 9 reads stdout only.
2. charon logs `failed to create XFRM interface 'xfrmi-test-...'` at start. That's charon probing for XFRM interfaces, which this kernel doesn't have (W4). Harmless.
3. Table 220 stays empty, so `install_routes = no` works (W2). Rules are the defaults plus charon's `220: from all lookup 220`.
4. charon's loaded plugins: `charon aesni aes rc2 sha2 sha1 md5 mgf1 random nonce x509 revocation constraints pubkey pkcs1 pkcs7 pkcs12 pgp dnskey sshkey pem openssl pkcs8 fips-prf gmp agent xcbc hmac kdf gcm drbg attr kernel-netlink resolve socket-default vici updown counters`. No `connmark`, no `bypass-lan` (W3).
5. `swanctl --list-sas --noblock` (`-n`, "don't wait for IKE_SAs in use") exists in 5.9.13 (W23).
6. `swanctl --list-sas` shows the mark next to each SPI, `(0x0000000b)` for mpls and `(0x0000000c)` for inet. That's how the IKE parser maps a CHILD_SA to its VTI.
7. Ubuntu's `docker.io` builds with the legacy builder (no buildx). Both images build fine with it.

Image checks, all 8 pass: strongswan-swanctl `5.9.13-2ubuntu4.24.04.5`, charon at `/usr/lib/ipsec/charon`, connmark `load = no`, gcm and openssl plugins present, `sdwan --help` works, Python 3.12.3, nftables 1.0.9, iperf 3.16.

### `swanctl --list-sas --noblock` on the hub (stdout)

```
br1-inet: #2, ESTABLISHED, IKEv2, a5858184acca8e4c_i 05a0fc0720833120_r*
  local  'hub.sdwan.test' @ 192.0.2.5[4500]
  remote 'br1.sdwan.test' @ 192.0.2.6[4500]
  AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384
  established 30s ago, rekeying in 14082s
  br1-inet: #1, reqid 1, INSTALLED, TUNNEL-in-UDP, ESP:AES_GCM_16-256
    installed 30s ago, rekeying in 3224s, expires in 3930s
    in  cd74ef66 (0x0000000c),    924 bytes,    11 packets,    14s ago
    out cc494845 (0x0000000c),    924 bytes,    11 packets,    14s ago
    local  0.0.0.0/0
    remote 0.0.0.0/0
br1-mpls: #1, ESTABLISHED, IKEv2, cc5d879bc09a9868_i 85d3828bf86217ed_r*
  local  'hub.sdwan.test' @ 192.0.2.1[500]
  remote 'br1.sdwan.test' @ 192.0.2.2[500]
  AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384
  established 30s ago, rekeying in 12994s
  br1-mpls: #2, reqid 2, INSTALLED, TUNNEL, ESP:AES_GCM_16-256
    installed 30s ago, rekeying in 3332s, expires in 3930s
    in  c76dc522 (0x0000000b),    924 bytes,    11 packets,    15s ago
    out c8841caf (0x0000000b),    924 bytes,    11 packets,    15s ago
    local  0.0.0.0/0
    remote 0.0.0.0/0
```

### `swanctl --list-sas --noblock` on br1 (stdout)

```
hub-inet: #2, ESTABLISHED, IKEv2, a5858184acca8e4c_i* 05a0fc0720833120_r
  local  'br1.sdwan.test' @ 192.0.2.6[4500]
  remote 'hub.sdwan.test' @ 192.0.2.5[4500]
  AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384
  established 31s ago, rekeying in 14312s
  hub-inet: #3, reqid 2, INSTALLED, TUNNEL-in-UDP, ESP:AES_GCM_16-256
    installed 31s ago, rekeying in 3262s, expires in 3929s
    in  cc494845 (0x0000000c),    924 bytes,    11 packets,    15s ago
    out cd74ef66 (0x0000000c),    924 bytes,    11 packets,    15s ago
    local  0.0.0.0/0
    remote 0.0.0.0/0
hub-mpls: #1, ESTABLISHED, IKEv2, cc5d879bc09a9868_i* 85d3828bf86217ed_r
  local  'br1.sdwan.test' @ 192.0.2.2[500]
  remote 'hub.sdwan.test' @ 192.0.2.1[500]
  AES_GCM_16-256/PRF_HMAC_SHA2_384/ECP_384
  established 31s ago, rekeying in 13152s
  hub-mpls: #4, reqid 1, INSTALLED, TUNNEL, ESP:AES_GCM_16-256
    installed 31s ago, rekeying in 3284s, expires in 3929s
    in  c8841caf (0x0000000b),    924 bytes,    11 packets,    16s ago
    out c76dc522 (0x0000000b),    924 bytes,    11 packets,    16s ago
    local  0.0.0.0/0
    remote 0.0.0.0/0
```

## Phase 5: underlay (2026-12-08)

All 9 underlay checks passed on the first deploy except one, and that one was the check, not the lab. Measured RTTs: mpls 17.9 ms from br1 and 17.7 ms from br2 (baseline 16), inet 42.2 and 44.1 ms (baseline 40).

The fail-closed capture counted 1 packet on every port. tcpdump prints a bare newline on stdout when it exits, and `wc -l` counted it. Captures now count non-empty lines (`grep -c .`). To be sure the capture isn't blind, I counted ICMP on isp-a eth2 while br1 pinged the hub: 6 packets, 3 each way.

Three spec checks didn't fit the lab, so I changed them. The hosts, dc-srv and ctl need a default route through their LAN gateway, so "no default route anywhere" became "none on edges and ISPs, and none via eth0 anywhere". "br1-host can't reach dc-srv" is only true before the tunnels exist, but `make check` runs the underlay group in every phase, so it became "nothing to or from 10.0.0.0/8 crosses a WAN in clear text while the hosts ping dc-srv". That holds before and after phase 6, and it's the property that actually matters. And dc-srv and ctl now read `LAB_VOIP` and `LAB_CONTROLLER`: without that, dc-srv exits as soon as the not-yet-built VoIP receiver fails.

## Phase 6: overlay IPsec (2026-12-08)

All four tunnels came up ESTABLISHED and INSTALLED on the first deploy with `LAB_IPSEC: "1"`, and `sdwan lab check ike` and `overlay` passed on the first run. br1-host reaches dc-srv in about 41 ms (ICMP is default class, so it rides inet) and br2-host in about 81 ms (inet on both legs, through the hub). curl over TCP 80 is interactive class, so it rides mpls.

What I saw while it was up:

1. The inet CHILD_SA shows its mode as `TUNNEL-in-UDP`, the mpls one as `TUNNEL`. `ip xfrm state` shows `encap type espinudp sport 4500 dport 4500` on inet and `aead rfc4106(gcm(aes)) ... 128` on both.
2. `ip xfrm policy` has 6 marked policies per tunnel pair on a branch (out, fwd, in for keys 11 and 12) plus 8 unmarked `socket in`/`socket out` policies. Those are charon's per-socket bypass policies for its own IKE sockets, so the "no unmarked 0.0.0.0/0 policy" check only looks at `dir` policies.
3. `ip xfrm state` prints `replay-window 0` on every SA, which looks like W22 failed. It didn't: the inbound SAs carry an `anti-replay esn context` with `replay_window 1024`, and the outbound SAs have none, because only the receiver checks for replays.
4. The SA byte counter lines in `swanctl --list-sas` end in `, 0s ago` only after traffic has flowed. Before that they stop at `0 packets`. The parser doesn't depend on either.

## Phase 7: classification and QoS (2026-12-08)

The rendered nftables and qos.sh had been loading since phase 5, and `nft -c` inside the node image passes for all three sites. `sdwan lab check classes` passed on the first run against the live lab, so nothing in the templates changed.

The spec's route check was wrong, not the lab. `ip route get 10.0.10.10 mark 0x100` on br1 answers `vti-inet` for every mark, because without `iif` it asks about br1's own traffic and rule 950 (`iif lo`, W27) sends that to table 140 before the class rules. Asking as forwarded traffic (`from 10.1.10.10 iif eth1.10 mark 0x100`) gives `vti-mpls` for voice and interactive and `vti-inet` for bulk and default, which is what the intent says.

Why the mask is 0xf00 (W11): VTI keys are 11 to 22 and class marks 0x100 to 0x400. Every class rule matches `fwmark X/0xf00`, so a packet carrying only a key never hits a class table, and a packet with a class mark can't be mistaken for a tunnel. `sdwan lint` rejects a key with bits in 0xf00.

Why QoS matches the outer DSCP and not the mark (W34): the spec guessed the mark might not survive encryption. I checked with a throwaway nft counter table in br1's postrouting: outer ESP leaving eth2 carried mark 0x100 for a voice ping, and UDP 4500 leaving eth3 carried 0x400 for a default ping. So on kernel 6.18 the inner class mark does survive, and it's not the VTI key. I kept the DSCP match anyway. A `set_mark_out` on an SA would overwrite the mark, and the outer DSCP is what the ISP sees.

What `ip route get ... mark` asks: "if a packet with this mark arrived on this interface from this source, which table and device would the policy rules pick". It's a dry run of the rule walk, not of nftables, so it shows the routing half of classification. The capture and the tc counters show the other half: the mark and DSCP the edge really set.

## Phase 8: VoIP tool and the scenario runner (2026-12-08)

A 30 s stream from br1-host's voice address to dc-srv: 1500 of 1500 packets, 0% loss, 8.24 ms one-way latency, 0.99 ms jitter, MOS 4.4. The latency is the mpls baseline (4 ms per ISP hop, two hops) plus a little, and voice rides mpls, so that's what it should be. S01, S02, S03 and S05 passed on the first live run, and S06's four route checks passed (its `state` steps wait for the agent in phase 9).

The scenario file in the spec had a bug that only a validator could find. S10's flap step was `{on: 2, off: 2}`, and YAML 1.1 reads unquoted `on` and `off` as true and false, so the step had keys True and False and no durations. I renamed them `on_s` and `off_s`. The loader now says why when it sees a boolean key.

S06's route checks had the same problem as phase 7's: `ip route get 10.0.10.10 mark 0x100` on br1 answers `vti-inet` whatever the mark, because rule 950 catches the edge's own traffic first. `route_get` now asks as forwarded traffic from the site's first LAN host.

The runner's reset waits for every class to be on its preferred path, which needs the agents. Until phase 9 there are none, so the wait only happens when the topology sets `LAB_AGENT: "1"` on every edge. Without that, a scenario that reads `/state` fails on its own step, which is the honest answer.

I capped the VoIP receiver at a day of seqs per stream and 1024 streams. Without that, one forged packet with seq 4 billion would make it allocate a 512 MB bitmap.

## Phase 9: the edge agent (2026-12-08)

All eight phase 9 scenarios (S04, S06 to S12) passed on the first live run. S07's failover was 2.34 s against a 3 s limit, which made me check the spec's timing table, and it was wrong.

The table said a blackout is "5 lost probes = 1.0 s, plus up to 1 s to the next evaluation". But a probe only counts as lost when its 1 s timeout runs out. The fifth probe goes out 0.8 s after the first, so the window flips to down 1.8 to 2.2 s after the blackout starts. Add up to a second waiting for the next decision round and the switch lands anywhere from 1.8 to 3.2 s. S07 would have failed now and then.

I didn't want to loosen the limit, so the agent now runs a down-only round every 100 ms between the 1 s rounds. It only evaluates classes whose current path is down, which is the one case with no hysteresis, the same way real SD-WAN reroutes the moment BFD goes down. Classes on a path that's up aren't touched, so a brownout still needs three full rounds. Three S07 runs after the change: 1.83, 2.03 and 2.24 s.

Recovery (S09) took 36 to 37 s, a bit more than the spec's 30 to 36. The losses take up to 6 s to leave the window (5 s of window plus the last lost probe's timeout), then the 30 s hold-down, then up to a second to the next round.

At boot the first decision often puts voice and interactive on inet with `initial:no_compliant_path`. The probers start before IKE has finished, so the first window has a few losses and nothing meets voice's 1% loss SLA. About 35 s later the preempt rule moves them back to mpls. I left it: nothing is dropped, and the runner's reset waits up to 45 s for every class to be on its preferred path. Waiting for the tunnels before probing would hide a real problem if a tunnel never came up.

## Phase 10: the controller (2026-12-08)

The controller code from the spec worked as written. The tests run it over real mutual TLS with the phase 2 PKI, using the agent's own client: 200 with the ETag, 304, 403 for another site's policy, no client certificate refused, br2 refused after `revoke.sh br2` while br1 still works (no restart), and broken YAML and a lint error both leave the last good policy. ctl.sdwan.test resolves to 127.0.0.1 inside the test, so the hostname check stays on.

B03 couldn't pass as the spec wrote it. Its step 7 pushes `intents/demos/broken.yaml` to show the controller keeps the last good policy, but the `push_intent` step was defined as "the same as `make push`", which lints first and refuses that file. The scenario never reached the controller. Now the runner's `push_intent` copies the file as it is, and `make push` and `sdwan lab push-intent` still lint. The controller's log shows it working: `intent rejected, keeping the previous policy: app_classes: marks must be unique`.

B04's times depend on where the edge's 10 s poll is when the intent lands: 2.6 and 8.1 s in two runs. The spec said "about 11 s", which is the worst case, not the typical one.

At boot every branch's first policy poll fails with "No route to host", because it runs before the tunnel is up. The next one, 10 s later, succeeds. The agent now logs reachability when it changes, so that first failure shows up in `docker logs` once instead of never.

## Phase 11: Prometheus and Grafana (2026-12-08)

The spec says to build the dashboard in the Grafana UI and export it. I wrote the JSON directly instead (classic model, which Grafana 13 still provisions), then opened it in a browser to check every panel. A test now checks it against the code: the Prometheus targets match the management addresses in `sdwan.clab.yml`, the datasource matches the Makefile, and every query names a metric the agent really exports.

The voice path panel changed. The spec's query, `sdwan_class_path{class="voice"} == 1` with a value mapping that shows the transport label, can't work: a value mapping maps numbers to fixed text and has no way to print a label. Mapping mpls to 1 and inet to 2 in the query would work, but it puts transport names in the dashboard, and rule 2 says names come from the intent. So the panel has one row per path, green when that path carries voice. During S07 you watch br1's green bar jump from the mpls row to the inet row and come back about 50 s later.

The agents already put `site` on every series, and Prometheus' target labels would have renamed it to `exported_site`. `honor_labels: true` keeps the agent's. The target label is the same value and still tags `up{}`, which the agent can't label.

## Phase 12: QoS, security and IKE scenarios (2026-12-08)

The scenarios were written in phase 8. Running them for real turned up four problems, and none of them was in the scenarios themselves.

**S13's FIFO half never had any load.** The first run passed, with FIFO voice at 0% loss and 12 ms. That looked too good. Under FIFO a ping to the hub went from 16 ms to 64 ms while iperf3 ran, so the FIFO did hurt, but only when iperf was running. The iperf3 server takes one test at a time. The second iperf started while the first (20 s) still had a few seconds left, got "server is busy" and quit, and the `iperf` step never knew because it runs in the background. Now the step waits up to 3 s for iperf's control and data connections and fails if they don't show up, and S13 waits for the first iperf to end before starting the second. With real load the FIFO shows what it costs: 56 ms against 8 ms with HTB. Loss stayed 0% and jitter under 2 ms in both, because one TCP flow keeps the 100 packet queue nearly full but rarely overflows it. The difference is the queueing delay.

**Revocation didn't revoke (B01), two bugs deep.** After `revoke.sh br2` the hub still let br2 back in, logging "certificate status is not available". The CRL was loaded, but it had no authorityKeyIdentifier, and strongSwan looks up a local CRL by the CA's key ID, so it never found it. `openssl verify -crl_check` and Python's ssl module match CRLs by issuer name, which is why the phase 2 and phase 10 tests passed. I added `crl_extensions` to `ca.cnf` and a test that checks the CRL's key ID matches the CA's. Then the hub found a CRL, the old one: charon had cached it from earlier checks and uses a cached CRL first while it's still valid, even after `--load-creds` brings in a newer one. `revoke.sh` now runs `swanctl --flush-certs --type x509_crl` too. After both fixes the hub logs "certificate was revoked ... key compromise" for both br2 tunnels within a second.

**A boot race cost 165 s.** After one redeploy, bulk and default sat on mpls for three minutes and four scenario resets timed out. br1 had asked for its inet tunnel while the hub's charon was running but hadn't loaded its connections yet, and charon answers that with NO_PROPOSAL_CHOSEN. The branch's trap policy then can't retry until the kernel's acquire state expires: `xfrm_acq_expires`, 165 s. My first fix set that sysctl lower in the edge's own namespace. It read back as 165, because charon's kernel-netlink plugin writes its own value at startup, and that setting also controls how long allocated SPIs live, so lowering it in charon could break IKE_AUTH on a lossy link. Instead each edge now boots with a tiny nftables table that drops IKE, and start.sh deletes it right after `swanctl --load-all`. A dropped packet just gets retransmitted 4 s later. Three redeploys after that: no NO_PROPOSAL_CHOSEN, and one or two retransmits where the race would have happened.

**B07 behaves the way IKEv2 says it should.** The spec wasn't sure. With PFS dropped from br2's ESP proposal, the first CHILD_SA comes up because IKE_AUTH carries no key exchange, and the hub ignores DH groups there. The forced rekey's CREATE_CHILD_SA then gets NO_PROP. The scenario takes under 2 s because nothing has to time out.

The slow group passed on its first run. B06 measured `probe_s` 2.13 s against DPD's 170.72 s, so the agent sees a dead path about 80 times sooner than IKE does. I changed its title from "about 1 s" to "about 2 s" for the reason in phase 9. L01 ran ten minutes of voice through random brownouts, loss and blackouts: 0.63% lost, longest gap 2.08 s (the blackout failovers), MOS 4.36. Its check didn't record those numbers, so I read them from the receiver; it records them now.

## Phase 13: lab CI (2026-12-08)

`make report`, the decision logs and L01 were already in place from phases 8 and 12, so this phase is mostly the workflow.

I took lab-ci.yml from the spec with four changes. Containerlab is pinned to 0.77.0, the version I build on, instead of whatever the install script fetches that day. If the runner's cloud kernel is missing a module, the step installs linux-modules-extra and tries again. The failure diagnostics read routes with `ip route show table all` and agent state with `sdwan lab state`, rather than hard-coding table numbers and the metrics port in YAML.

The fourth change is a real bug. The spec ran the nightly slow group after the break group, but B01, the last break scenario, revokes br2 for good. Every slow scenario starts with a reset that waits for all classes on their preferred paths, br2's included, so B06 and L01 would have timed out every night. The slow group now runs between core and break.

The job summary used to put every recorded value in one table cell. The report now has the pass/fail table first, then a separate "Recorded" table with one value per row.

## Phase 14: docs (2026-12-08)

`make all` from a destroyed lab passed on my workstation, and lab-ci's first run on GitHub passed every base check, 14 of 14 core and 6 of 6 break in 11.5 minutes. Nothing in the workflow needed a second try.

Writing the docs turned up three things the spec still had wrong, all fixed in it: the failover timeline in 2.10 (still the old 1 s detection), the packet walk saying the VTI overwrites the packet's mark (phase 7 measured that it doesn't), and B06's title. I checked the vendor mapping rows that were marked "from memory": Cisco's BFD defaults are a 1000 ms hello and a multiplier of 7, and Catalyst SD-WAN distributes IPsec keys through OMP instead of running IKE between edges.

The job summary only went to the GitHub summary page, so the recorded timings weren't in the log. The step now tees it into the log too.

What's left is mine to do by hand: the interview notes in my own words, the resume bullets, and the fresh clone test in a new WSL distro.

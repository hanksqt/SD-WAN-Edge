# Scenarios

How the agent picks a path, then every scenario that tests it and what the last runs measured.

## How the agent picks a path

Every tunnel gets one probe every 200 ms. The agent keeps the last 25 results per tunnel, which is 5 seconds. A result is an RTT, or "lost" if no reply came within 1 s.

From that window it works out, per tunnel:

1. **loss**: lost probes over probes sent.
2. **rtt**: the mean RTT of the answered probes.
3. **jitter**: the mean difference between consecutive RTTs.
4. **up**: false once the last 5 probes in a row are lost. That's the blackout detector. A probe only counts as lost when its timeout expires, so a blackout is seen 1.8 to 2.2 s after it starts.

Then, for every peer and every class, once a second:

1. A path that's down is never used.
2. A path is compliant if it's up and meets every threshold in the class's SLA.
3. Keep the current path while it's up and compliant. That stickiness stops traffic bouncing around.
4. Move back to a more preferred path only after it's been compliant for 30 s without a break (the hold-down).
5. Leave the current path at once if it's down. If it's only out of SLA, leave after 3 rounds in a row.
6. When leaving, take the first compliant path in preference order. If none is compliant, take the up path with the lowest loss, then the lowest RTT ("best of the worst"). If nothing is up, return no path, and traffic hits the blackhole route instead of leaking out in clear text.

Between those rounds, every 100 ms, a down-only round looks at just the classes whose current path is down. That's the one case with no hysteresis, so there's no reason to wait for the next full round. Real SD-WAN does the same when BFD declares a tunnel down.

What that means in time:

| Event | Why it takes this long | Measured |
|---|---|---|
| Blackout | the fifth lost probe times out, then the next 100 ms round acts | 1.83 to 2.24 s |
| Brownout (10% loss) | the first lost probes take a second or two to time out and show in the window, then 3 full rounds over the SLA | 3.85 to 4.98 s |
| Recovery | the losses age out of the window, 30 s of clean probes, then the next round | 35.95 to 36.98 s |
| Policy push | up to one 10 s controller poll, then the next round | 2.6 to 10.2 s |

The probes are marked CS6 and ride the voice queue, like BFD. That way my own bulk transfer filling the link can't make a healthy path look bad.

## The scenarios

Core and break run on every push in lab-ci. The slow group runs every night. Break runs in the order shown, B01 last, because revoking br2 can't be undone without rebuilding the PKI.

| ID | Scenario | Pass condition | Last result | Recorded |
|---|---|---|---|---|
| S01 | Underlay per transport, transports don't mix | both transports reachable, no default routes, voice source routed | PASS | |
| S02 | Four IKEv2 tunnels with certificates | 4 IKE_SAs and 4 CHILD_SAs on the hub, AES-GCM-256, SHA-384, ECP-384 | PASS | |
| S03 | Overlay reachability, branch to branch through the hub | branch to DC, branch to branch, HTTP through the tunnels | PASS | |
| S04 | mpls is plain ESP, inet is ESP in UDP 4500 | ESP on isp-a, UDP 4500 and no ESP on isp-b | PASS | |
| S05 | Voice marked EF, outer header carries it | `tos 0xb8` on isp-a, voice loss under 0.5%, MOS 4.3 or better | PASS | |
| S06 | Each class on its preferred transport | voice and interactive on mpls, bulk and default on inet, both ends | PASS | |
| S07 | Blackout on mpls | voice on inet within 3 s | PASS | 1.83 to 2.24 s |
| S08 | 10% loss on mpls | voice on inet within 15 s, reason `sla_violation` | PASS | 3.85 to 4.98 s |
| S09 | Voice returns only after the hold-down | back on mpls after 28 s and within 45 s | PASS | 35.95 to 36.98 s |
| S10 | Flapping link | at most 2 voice switches in 32 s | PASS | 1 switch |
| S11 | Both paths out of SLA | best of the worst, still forwarding | PASS | |
| S12 | Branch to branch follows both edges | hub moves br2 voice to inet, br1 stays on mpls | PASS | |
| S13 | QoS on a congested link | voice under 1% loss and 10 ms jitter with HTB; FIFO recorded | PASS | HTB 8.1 ms, FIFO 45 to 56 ms, 0% loss both |
| S14 | No usable tunnel means drop | nothing but ESP and IKE on the WAN, leak counter 0 | PASS | |
| B02 | IKE proposal mismatch | NO_PROPOSAL_CHOSEN, br2 voice moves to inet | PASS | |
| B03 | Controller down or broken intent | edges keep steering, a broken intent never reaches them | PASS | |
| B04 | Central policy change | new policy within 20 s, voice on inet within 20 s | PASS | policy 2.6 to 9.2 s, steer 3.1 to 10.2 s |
| B05 | Rekey with PFS | no voice lost, child shows ECP_384 | PASS | |
| B07 | PFS-only mismatch | first CHILD_SA up, rekey gets NO_PROPOSAL_CHOSEN | PASS | |
| B01 | Revocation | br2 refused by IKE and the controller, br1 unaffected | PASS | |
| B06 | Probes vs DPD | probes within 3 s, DPD after at least 100 s | PASS | probes 2.13 to 2.18 s, DPD 158.33 to 170.72 s |
| L01 | Ten minutes of chaos | MOS 4.0 or better, no gap over 3 s | PASS | 0.63 to 0.68% loss, gap 2.08 to 2.1 s, MOS 4.36 |

Last result is lab-ci run [48208165442](https://github.com/hanksqt/SD-WAN-Edge/actions/runs/48208165442), all 22. Recorded ranges cover that run and my workstation runs.

## What each break scenario proves

**B02, proposal mismatch.** br2's mpls IKE proposal is changed to one the hub doesn't accept. The tunnel fails with NO_PROPOSAL_CHOSEN, the agent sees mpls go down and moves br2's voice to inet. The other tunnel never notices.

**B03, controller down or broken.** The controller is paused, then mpls is blacked out: br1 still moves voice to inet, from its cached policy. Then a broken intent is published: the controller refuses it and keeps serving the last good one.

**B04, central policy change.** A demo intent that prefers inet for voice is published. br1 picks it up on its next poll and moves voice with reason `preempt_preferred`, no redeploy.

**B05, rekey with PFS.** A forced CHILD_SA rekey makes the new SA before it deletes the old one, so a voice stream across it loses nothing, and the new child shows ECP_384.

**B07, PFS-only mismatch.** br2 drops the PFS group from its ESP proposal. The first CHILD_SA still comes up, because IKE_AUTH carries no key exchange. The forced rekey then fails with NO_PROPOSAL_CHOSEN. In real life that rekey is an hour after the change that caused it.

**B01, revocation.** `revoke.sh br2` loads the new CRL on every edge and the controller. Existing SAs survive revocation, so the hub terminates br2's. br2 comes back and is refused ("certificate was revoked"), the controller refuses br2 at the TLS handshake, and br1 never notices.

**B06, probes vs DPD.** mpls is blacked out and never restored. Probes move voice in about 2 s; IKE's dead peer detection takes about 170 s to notice. That gap is the reason SD-WAN probes paths instead of trusting IKE.

**L01, ten minutes of chaos.** Voice runs for ten minutes while a random brownout, loss or blackout hits one transport every 60 s for 20 s. Pass means MOS stays at 4.0 or better and no gap is over 3 s.

# SD-WAN Edge

[![ci](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/ci.yml/badge.svg)](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![MIT](https://img.shields.io/badge/license-MIT-green)

A hub and two branches over two carriers, an IPsec tunnel on each, and an agent on every edge that measures each tunnel and moves voice off a path the moment it stops meeting its SLA.

Work in progress. I'm building it phase by phase from [PROJECT_SPEC.md](PROJECT_SPEC.md), and this README gets written properly at the end with real numbers from the CI runs.

## Numbers so far

Measured on my workstation (WSL2, kernel 6.18) with the scenario runner. The full write-up comes at the end.

| What | Measured | Limit |
|---|---|---|
| mpls blackout, voice moves to inet (S07) | 1.8 to 2.2 s | 3 s |
| 10% loss on mpls, voice moves to inet (S08) | 4.9 to 5.0 s | 15 s |
| Fault clears, voice back on mpls (S09) | 36 to 37 s | 28 to 45 s |
| 30 s voice stream over mpls | 0% loss, 8.2 ms one way, MOS 4.4 | MOS 4.3 |

## Run it

```
make preflight     # WSL2, Docker, Containerlab, kernel modules, clock
make venv          # .venv with Python 3.13 and sdwan[dev]
make lint test     # ruff, shellcheck, unit tests
```

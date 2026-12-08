# SD-WAN Edge

[![ci](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/ci.yml/badge.svg)](https://github.com/hanksqt/SD-WAN-Edge/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![MIT](https://img.shields.io/badge/license-MIT-green)

A hub and two branches over two carriers, an IPsec tunnel on each, and an agent on every edge that measures each tunnel and moves voice off a path the moment it stops meeting its SLA.

Work in progress. I'm building it phase by phase from [PROJECT_SPEC.md](PROJECT_SPEC.md), and this README gets written properly at the end with real numbers from the CI runs.

## Run it

```
make preflight     # WSL2, Docker, Containerlab, kernel modules, clock
make venv          # .venv with Python 3.13 and sdwan[dev]
make lint test     # ruff, shellcheck, unit tests
```

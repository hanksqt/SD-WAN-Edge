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

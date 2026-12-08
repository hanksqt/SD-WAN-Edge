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

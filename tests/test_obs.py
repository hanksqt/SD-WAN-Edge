"""The optional monitoring files (phase 11) stay in step with the topology and the agent."""

from __future__ import annotations

import json
import re

import yaml
from fakelab import INTENT, REPO, TOPOLOGY

from sdwan.agent.metrics import render_metrics
from sdwan.intent import METRICS_PORT

OBS = REPO / "lab"
PROM = yaml.safe_load((OBS / "prometheus" / "prometheus.yml").read_text())
DASH = json.loads((OBS / "grafana" / "dashboards" / "sdwan.json").read_text())
DS = yaml.safe_load((OBS / "grafana" / "provisioning" / "datasources" / "prometheus.yml").read_text())
NODES = TOPOLOGY["topology"]["nodes"]


def test_prometheus_scrapes_every_edge_agent_on_its_mgmt_address():
    (job,) = PROM["scrape_configs"]
    got = {sc["labels"]["site"]: sc["targets"] for sc in job["static_configs"]}
    assert got == {s: [f"{NODES[s]['mgmt-ipv4']}:{METRICS_PORT}"] for s in INTENT.sites}


def test_grafana_points_at_the_prometheus_container():
    makefile = (REPO / "Makefile").read_text()
    ip = re.search(r"--name sdwan-prometheus .*--ip (\S+)", makefile).group(1)
    (ds,) = DS["datasources"]
    assert (ds["uid"], ds["url"]) == ("prometheus", f"http://{ip}:9090")


def test_every_panel_queries_a_metric_the_agent_exports():
    empty = {"site": "br1", "paths": {}, "classes": {}, "transports": [], "ike": {}}
    text = render_metrics(
        {**empty, "policy": {"version": "v", "source": "bootstrap", "controller_ok": False}}
    )
    exported = set(re.findall(r"^# TYPE (\S+)", text, re.MULTILINE))  # every family, even with no samples
    assert len(exported) == 9
    titles = []
    for p in DASH["panels"]:
        titles.append(p["title"])
        assert p["datasource"]["uid"] == "prometheus"
        for t in p["targets"]:
            assert t["datasource"]["uid"] == "prometheus"
            assert set(re.findall(r"sdwan_[a-z_]+", t["expr"])) <= exported, t["expr"]
    assert len(titles) == len(set(titles)) == 9

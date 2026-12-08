"""The controller over real mutual TLS, with the phase 2 PKI (PROJECT_SPEC.md phase 10).

The agent's own client (`policy.client_context` and `fetch`) talks to a controller on
127.0.0.1. ctl.sdwan.test resolves there for the test, so the hostname check stays on.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import ssl
import threading
from types import SimpleNamespace

import pytest
from conftest import REPO

from sdwan.agent.policy import client_context, fetch
from sdwan.controller import Reloading, serve

pytestmark = pytest.mark.openssl
UNREACHABLE = (OSError, http.client.HTTPException)


@pytest.fixture
def ctl(pki, tmp_path, monkeypatch):
    lab = pki.clone(tmp_path / "lab")  # the revocation test changes the CA database
    intent = tmp_path / "intent.yaml"
    shutil.copy(REPO / "intents" / "intent.yaml", intent)
    s = lab.staged / "ctl"
    state = Reloading(
        str(intent), str(s / "sdwan-ca.crt"), str(s / "ctl.crt"), str(s / "ctl.key"), str(s / "sdwan-ca.crl")
    )
    state.context()
    state.policies()  # what controller.main does before it serves
    server = serve(("127.0.0.1", 0), state)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    real = socket.getaddrinfo
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **kw: real("127.0.0.1" if host == "ctl.sdwan.test" else host, *a, **kw),
    )
    base = f"https://ctl.sdwan.test:{server.server_address[1]}"

    def get(client, path, etag=None):
        ctx = client_context(str(lab.ca), str(lab.cert(client)), str(lab.key(client)))
        return fetch(f"{base}{path}", ctx, etag)

    def publish(source):
        """Replace the served intent, moving its mtime on so the change is always seen."""
        before = os.stat(intent).st_mtime_ns
        shutil.copy(source, intent) if not isinstance(source, str) else intent.write_text(source)
        os.utime(intent, ns=(before + 10**9, before + 10**9))

    yield SimpleNamespace(lab=lab, get=get, publish=publish, base=base)
    server.shutdown()
    server.server_close()


def test_own_site_gets_its_policy_with_an_etag(ctl):
    status, body, etag = ctl.get("br1", "/v1/policy/br1")
    assert (status, etag) == (200, '"cff62cd70e29"')
    p = json.loads(body)
    assert (p["site"], p["version"], p["classes"]["voice"]["prefer"]) == (
        "br1",
        "cff62cd70e29",
        ["mpls", "inet"],
    )


def test_if_none_match_gives_304(ctl):
    assert ctl.get("hub", "/v1/policy/hub", '"cff62cd70e29"')[:1] == (304,)
    assert ctl.get("hub", "/v1/policy/hub", '"0123456789ab"')[0] == 200


def test_another_sites_policy_is_403(ctl):
    status, body, _ = ctl.get("br1", "/v1/policy/br2")
    assert (status, json.loads(body)) == (403, {"error": "certificate does not match site"})


def test_unknown_path_is_404(ctl):
    assert ctl.get("br1", "/v1/policies/br1")[0] == 404


def test_no_client_certificate_is_refused(ctl):
    ctx = ssl.create_default_context(cafile=str(ctl.lab.ca))
    with pytest.raises(UNREACHABLE):
        fetch(f"{ctl.base}/v1/policy/br1", ctx)


def test_a_revoked_branch_is_refused_without_a_restart(ctl):
    assert ctl.get("br2", "/v1/policy/br2")[0] == 200
    ctl.lab.run("revoke.sh", "br2")
    with pytest.raises(UNREACHABLE):
        ctl.get("br2", "/v1/policy/br2")
    assert ctl.get("br1", "/v1/policy/br1")[0] == 200


@pytest.mark.parametrize(
    "bad",
    ["transports: [\n  not closed", REPO / "intents" / "demos" / "broken.yaml"],
    ids=["broken-yaml", "lint-error"],
)
def test_a_bad_intent_keeps_the_last_good_policy(ctl, bad):
    ctl.publish(bad)
    assert ctl.get("br1", "/v1/policy/br1")[2] == '"cff62cd70e29"'


def test_a_new_intent_changes_the_etag_without_a_restart(ctl):
    ctl.publish(REPO / "intents" / "demos" / "voice-prefers-inet.yaml")
    status, body, etag = ctl.get("br1", "/v1/policy/br1", '"cff62cd70e29"')
    assert (status, etag) == (200, '"ba167990388b"')
    assert json.loads(body)["classes"]["voice"]["prefer"] == ["inet", "mpls"]

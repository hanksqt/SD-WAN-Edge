"""validate_policy and PolicyStore: what an edge accepts, and what it remembers."""

import copy
import json

import pytest
from fakelab import INTENT

from sdwan.agent.policy import PolicyStore, validate_policy

CLASSES, TRANSPORTS = INTENT.classes, INTENT.transports
GOOD = INTENT.policy_for("br1")


def other_version():
    p = copy.deepcopy(GOOD)
    p["version"] = "ba167990388b"
    p["classes"]["voice"]["prefer"] = ["inet", "mpls"]
    return p


def test_the_rendered_policy_is_valid():
    assert validate_policy(GOOD, CLASSES, TRANSPORTS, "br1") == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda p: p.update(version=""), "version must be a non-empty string"),
        (
            lambda p: p["classes"].pop("bulk"),
            "classes must be exactly bulk, default, interactive, voice, not default, interactive, voice",
        ),
        (
            lambda p: p["classes"]["voice"].update(prefer=["mpls", "mpls"]),
            "voice: prefer must list every transport (inet, mpls) once",
        ),
        (
            lambda p: p["classes"]["voice"].update(prefer=["mpls"]),
            "voice: prefer must list every transport (inet, mpls) once",
        ),
        (lambda p: p["classes"]["voice"]["sla"].update(max_mos=4), "voice: unknown SLA key max_mos"),
        (
            lambda p: p["classes"]["voice"]["sla"].update(max_loss_pct=-1),
            "voice: max_loss_pct must be a number at or above 0",
        ),
        (
            lambda p: p["classes"]["voice"]["sla"].update(max_rtt_ms=True),
            "voice: max_rtt_ms must be a number at or above 0",
        ),
        (
            lambda p: p["classes"]["voice"]["sla"].update(max_rtt_ms=float("nan")),
            "voice: max_rtt_ms must be a number at or above 0",
        ),
        (lambda p: p["classes"]["bulk"].update(sla=None), "bulk: sla must be an object"),
        (lambda p: p.update(site="br2"), "policy is for site br2, not br1"),
        (lambda p: p.update(classes=[]), "classes must be an object"),
    ],
)
def test_bad_policies(change, problem):
    p = copy.deepcopy(GOOD)
    change(p)
    assert problem in validate_policy(p, CLASSES, TRANSPORTS, "br1")


def test_not_an_object():
    assert validate_policy(["x"], CLASSES, TRANSPORTS) == ["policy must be a JSON object"]


def store(tmp_path, **kw):
    return PolicyStore(GOOD, CLASSES, TRANSPORTS, tmp_path / "cache" / "policy.json", "br1", **kw)


def test_bootstrap_must_be_valid(tmp_path):
    bad = copy.deepcopy(GOOD)
    bad["version"] = ""
    with pytest.raises(ValueError, match="bootstrap policy: version"):
        PolicyStore(bad, CLASSES, TRANSPORTS, tmp_path / "p.json")


def test_starts_from_bootstrap(tmp_path):
    s = store(tmp_path)
    assert (s.source, s.version) == ("bootstrap", "cff62cd70e29")


def test_a_bad_offer_is_rejected_and_counted(tmp_path):
    s = store(tmp_path)
    bad = other_version()
    bad["classes"]["voice"]["prefer"] = ["mpls"]
    assert not s.offer(bad) and not s.offer("nope")
    assert (s.rejected, s.version, s.source) == (2, "cff62cd70e29", "bootstrap")
    assert s.last_error == "policy must be a JSON object"  # the latest rejection
    assert not (tmp_path / "cache" / "policy.json").exists()


def test_a_good_offer_is_installed_and_cached(tmp_path):
    s = store(tmp_path)
    assert s.offer(other_version())
    assert (s.version, s.source) == ("ba167990388b", "controller")
    assert json.loads((tmp_path / "cache" / "policy.json").read_text())["version"] == "ba167990388b"
    assert not list((tmp_path / "cache").glob("*.tmp"))


def test_the_cache_is_used_at_the_next_start(tmp_path):
    store(tmp_path).offer(other_version())
    s = store(tmp_path)
    assert (s.version, s.source) == ("ba167990388b", "cache")


@pytest.mark.parametrize("text", ["{not json", json.dumps({"version": "x", "classes": {}})])
def test_a_corrupt_or_invalid_cache_is_ignored(tmp_path, text):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "policy.json").write_text(text)
    assert store(tmp_path).source == "bootstrap"


def test_current_is_a_copy(tmp_path):
    s = store(tmp_path)
    s.current()["classes"]["voice"]["prefer"].reverse()
    assert s.current()["classes"]["voice"]["prefer"] == ["mpls", "inet"]


def test_a_cache_write_failure_keeps_the_new_policy(tmp_path):
    (tmp_path / "cache").write_text("a file where the directory should be")
    s = store(tmp_path)
    assert s.offer(other_version())
    assert s.version == "ba167990388b" and s.last_error.startswith("cache write failed")

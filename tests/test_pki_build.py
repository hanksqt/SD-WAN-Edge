"""The PKI scripts end to end with real OpenSSL (PROJECT_SPEC.md phase 2): build,
stage, check, then revoke br2 and watch the CRL reject it."""

import subprocess

import pytest

pytestmark = pytest.mark.openssl

DEVICES = ["hub", "br1", "br2", "ctl"]


def _openssl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["openssl", *args], capture_output=True, text=True, check=False)


def _verify_with_crl(pki, name: str) -> subprocess.CompletedProcess[str]:
    return _openssl(
        "verify", "-crl_check", "-CAfile", str(pki.ca), "-CRLfile", str(pki.crl), str(pki.cert(name))
    )


def test_check_pki_passes(pki):
    r = pki.run("check_pki.sh")
    lines = r.stdout.splitlines()
    assert len([ln for ln in lines if ln.startswith("PASS")]) == 28
    assert not [ln for ln in lines if ln.startswith("FAIL")]


def test_serials_follow_issue_order(pki):
    serials = {
        n: _openssl("x509", "-in", str(pki.cert(n)), "-noout", "-serial").stdout.strip() for n in DEVICES
    }
    assert serials == {"hub": "serial=1001", "br1": "serial=1002", "br2": "serial=1003", "ctl": "serial=1004"}
    assert _openssl("x509", "-in", str(pki.ca), "-noout", "-serial").stdout.strip() == "serial=1000"


@pytest.mark.parametrize("name", DEVICES)
def test_every_device_passes_the_empty_crl(pki, name):
    r = _verify_with_crl(pki, name)
    assert r.returncode == 0, r.stdout + r.stderr


def _ext(args: list[str], name: str) -> str:
    out = subprocess.run(
        ["openssl", *args, "-noout", "-text"], capture_output=True, text=True, check=True
    ).stdout
    lines = out.splitlines()
    return next(lines[i + 1].strip() for i, line in enumerate(lines) if name in line)


def test_crl_names_the_ca_key(pki):
    # strongSwan looks a CRL up by the CA's key ID; without this the CRL is ignored.
    ski = _ext(["x509", "-in", str(pki.ca)], "Subject Key Identifier")
    assert _ext(["crl", "-in", str(pki.crl)], "Authority Key Identifier").removeprefix("keyid:") == ski


def test_revoke_br2(pki, tmp_path):
    lab = pki.clone(tmp_path / "lab")
    r = lab.run("revoke.sh", "br2")
    assert "revoked br2 (keyCompromise)" in r.stdout

    bad = _verify_with_crl(lab, "br2")
    assert bad.returncode != 0
    assert "error 23" in bad.stdout + bad.stderr  # X509_V_ERR_CERT_REVOKED
    good = _verify_with_crl(lab, "br1")
    assert good.returncode == 0, good.stdout + good.stderr

    assert (
        "Authority Key Identifier"
        in subprocess.run(
            ["openssl", "crl", "-in", str(lab.crl), "-noout", "-text"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    crl = lab.crl.read_bytes()
    for n in ("hub", "br1", "br2"):
        assert (lab.staged / n / "x509crl" / "sdwan-ca.crl").read_bytes() == crl
    assert (lab.staged / "ctl" / "sdwan-ca.crl").read_bytes() == crl

    # The session PKI is untouched.
    assert _verify_with_crl(pki, "br2").returncode == 0


@pytest.mark.parametrize("args", [(), ("nosuch",)], ids=["no-device", "unknown-device"])
def test_revoke_rejects_bad_input(pki, tmp_path, args):
    lab = pki.clone(tmp_path / "lab")
    before = lab.crl.read_bytes()
    r = lab.run("revoke.sh", *args, check=False)
    assert r.returncode != 0
    assert "revoked" not in r.stdout
    assert lab.crl.read_bytes() == before

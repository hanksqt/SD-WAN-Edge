"""Shared fixtures.

`pki` runs the real build_pki.sh and stage_pki.sh once per session into a tmp copy
of the repo layout (PROJECT_SPEC.md section 5.1): no certificate or key is ever
committed. A stub `docker` that always fails sits first on PATH, so revoke.sh
never reaches a running lab. Treat the session PKI as read-only; a test that
revokes or rebuilds calls `pki.clone(tmp_path / "x")` first.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Pki:
    root: Path  # tmp copy of the repo layout: scripts/, pki/openssl/, bin/docker

    @property
    def out(self) -> Path:
        return self.root / "pki" / "out"

    @property
    def staged(self) -> Path:
        return self.root / "build" / "pki"

    @property
    def ca(self) -> Path:
        return self.out / "sdwan-ca.crt"

    @property
    def crl(self) -> Path:
        return self.out / "sdwan-ca.crl.pem"

    def cert(self, name: str) -> Path:
        return self.out / "certs" / f"{name}.crt"

    def key(self, name: str) -> Path:
        return self.out / "private" / f"{name}.key"

    def run(self, script: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "PKI_OUT": str(self.out),
            "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
        }
        return subprocess.run(
            ["bash", str(self.root / "scripts" / script), *args],
            env=env,
            capture_output=True,
            text=True,
            check=check,
        )

    def clone(self, dest: Path) -> Pki:
        shutil.copytree(self.root, dest, symlinks=True)
        return Pki(dest)


@pytest.fixture(scope="session")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Pki:
    root = tmp_path_factory.mktemp("pki-lab")
    for rel in ("scripts", "pki/openssl"):
        shutil.copytree(REPO / rel, root / rel)
    stub = root / "bin" / "docker"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexit 1\n")
    stub.chmod(0o755)
    p = Pki(root)
    p.run("build_pki.sh")
    p.run("stage_pki.sh")
    return p

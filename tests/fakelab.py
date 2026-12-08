"""A Lab with no Docker behind it: scripted command results and capture counts."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import yaml

from sdwan.intent import load
from sdwan.labctl.lab import Lab

REPO = Path(__file__).resolve().parent.parent
INTENT = load(REPO / "intents" / "intent.yaml")
TOPOLOGY = yaml.safe_load((REPO / "sdwan.clab.yml").read_text())

Responder = Callable[[str, str], tuple[int, str, str]]


class FakeLab(Lab):
    def __init__(
        self,
        responder: Responder,
        captures: dict[tuple[str, str], int] | None = None,
        running: set[str] | None = None,
    ):
        self.calls: list[tuple] = []
        self.responder = responder
        self.captures = captures or {}
        super().__init__(
            INTENT,
            TOPOLOGY,
            exec_=self._fake_exec,
            exec_bg=lambda node, cmd: self.calls.append(("bg", node, cmd)),
            running=lambda: set(self.nodes) if running is None else running,
        )

    def _fake_exec(self, node: str, cmd: str, timeout: float = 30) -> tuple[int, str, str]:
        self.calls.append((node, cmd))
        return self.responder(node, cmd)

    def capture(self, node, iface, filt, seconds, while_=None) -> int:
        self.calls.append(("capture", node, iface, filt, while_))
        return self.captures.get((node, iface), 0)

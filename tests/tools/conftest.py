import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.config import load_config  # noqa: E402
from tools import base  # noqa: E402
from tools.audit import AuditLog  # noqa: E402
from tools.scope import Scope  # noqa: E402

SCOPE = {"engagement": "t", "authorized_targets": {"cidrs": ["172.30.0.0/24"], "domains": ["juice.lab.local"]},
         "excluded": ["172.30.0.1"], "active_scanning": True,
         "require_confirmation_for": ["destructive", "out_of_scope", "exploit"]}

HOSTS = {"evil.example.com": ["8.8.8.8"], "inlab.example": ["172.30.0.11"], "juice.lab.local": ["172.30.0.12"]}


def resolver(h):
    if h in HOSTS:
        return HOSTS[h]
    raise OSError("no resolve")


class FakeConfirmer:
    def __init__(self, answer=False):
        self.answer, self.prompts = answer, []

    def confirm(self, prompt):
        self.prompts.append(prompt)
        return self.answer


class Env:
    pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["tools"]["kali"]["backend"] = "docker"  # tool tests use the container backend
    cfg["tools"]["audit_log"] = str(tmp_path / "audit.jsonl")
    e = Env()
    e.cfg, e.tmp = cfg, tmp_path
    e.scope = Scope(SCOPE, resolver)
    e.audit = AuditLog(cfg["tools"]["audit_log"])
    e.confirmer = FakeConfirmer(False)
    e.calls = []
    e.stdout = ""
    e.rc = 0
    e.stderr = ""

    def fake_run(argv, timeout=300, cwd=None):
        e.calls.append(argv)
        return base.ProcResult(e.rc, e.stdout, e.stderr)

    for mod in ("tools.base", "tools.shell", "tools.nmap", "tools.web", "tools.exploitdb"):
        monkeypatch.setattr(f"{mod}.run_process", fake_run, raising=False)
    e.audit_lines = lambda: [json.loads(ln) for ln in Path(cfg["tools"]["audit_log"]).read_text().splitlines()]

    def mk(cls):
        return cls(cfg, e.confirmer, e.scope, e.audit)
    e.mk = mk
    return e

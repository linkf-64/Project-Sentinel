"""Plugin tools: YAML command plugins, Python plugins, loader errors, mode filter."""
from __future__ import annotations

import textwrap
from types import SimpleNamespace

import pytest

from agent.prompts import select_tools
from tools import plugins as P
from tools.audit import AuditLog
from tools.base import ProcResult
from tools.scope import Scope


class Yes:
    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    def confirm(self, prompt):
        self.asked.append(prompt)
        return self.answer


def _cfg(tmp_path, **pl):
    return {"tools": {"shell": {"timeout_s": 5}, "plugins": {"dir": str(tmp_path), **pl},
                      "kali": {"backend": "docker", "container": "k"}},
            "agent": {"mode": "regular", "modes": {"regular": {"tools": ["host_shell"]}}}}


def _scope():
    return Scope({"authorized_targets": {"cidrs": ["172.30.0.0/24"]}, "active_scanning": True,
                  "require_confirmation_for": ["destructive", "out_of_scope", "exploit"]},
                 resolver=lambda h: [])


def _load(tmp_path, files: dict, confirmer=None, **pl):
    for name, body in files.items():
        (tmp_path / name).write_text(textwrap.dedent(body))
    cfg = _cfg(tmp_path, **pl)
    audit = AuditLog(str(tmp_path / "audit.jsonl"))
    return cfg, P.load_plugins(cfg, confirmer or Yes(), _scope(), audit, taken={"host_shell"})


ECHO = """
    name: say
    description: Echo words.
    command: ["echo", "hi", "{word}", "{extra}"]
    params:
      word: {description: "A word."}
      extra: {description: "Optional.", optional: true}
"""


def test_yaml_plugin_builds_schema_and_argv(tmp_path, monkeypatch):
    _, tools = _load(tmp_path, {"say.yaml": ECHO})
    (t,) = tools
    fn = t.schema["function"]
    assert t.name == "say" and fn["parameters"]["required"] == ["word"]
    seen = {}
    monkeypatch.setattr(
        P, "run_process", lambda argv, timeout: seen.setdefault("argv", argv) and ProcResult(0, "hi x\n")
    )
    r = t.run(word="x; rm -rf /")
    assert r.ok and seen["argv"] == ["echo", "hi", "x; rm -rf /"]  # one argv item, optional left out


def test_yaml_plugin_refuses_options_and_bad_values(tmp_path):
    _, (t,) = _load(tmp_path, {"say.yaml": ECHO})
    assert not t.run(word="--help").ok
    assert not t.run(word="a\nb").ok
    assert not t.run().ok


def test_target_param_is_scope_checked(tmp_path, monkeypatch):
    spec = """
        name: ping_one
        description: Ping a host.
        run_on: kali
        risk: network_active
        command: ["ping", "-c", "1", "{host}"]
        params:
          host: {description: "Host.", target: true}
    """
    no = Yes(False)
    _, (t,) = _load(tmp_path, {"p.yaml": spec}, confirmer=no)
    monkeypatch.setattr(P, "run_process", lambda argv, timeout: ProcResult(0, "ok"))
    r = t.run(host="8.8.8.8")
    assert r.blocked and no.asked  # out of scope: asked, refused
    r = t.run(host="172.30.0.5")
    assert r.ok


def test_enum_default_and_confirm(tmp_path, monkeypatch):
    spec = """
        name: rec
        description: DNS.
        confirm: true
        command: ["dig", "{domain}", "{type}"]
        params:
          domain: {description: "D."}
          type: {description: "T.", enum: [A, MX], default: A}
    """
    c = Yes(True)
    _, (t,) = _load(tmp_path, {"r.yaml": spec}, confirmer=c)
    seen = []
    monkeypatch.setattr(P, "run_process", lambda argv, timeout: seen.append(argv) or ProcResult(0, "1.2.3.4"))
    assert t.run(domain="example.com").ok and seen[-1] == ["dig", "example.com", "A"] and c.asked
    assert not t.run(domain="example.com", type="TXT").ok
    c.answer = False
    assert t.run(domain="example.com").blocked


@pytest.mark.parametrize("body, msg", [
    ("name: Bad\ndescription: x\ncommand: [ls]\n", "name"),
    ("name: ok_name\ncommand: [ls]\n", "description"),
    ("name: ok_name\ndescription: x\ncommand: ['{p}']\nparams: {p: {}}\n", "program name"),
    ("name: ok_name\ndescription: x\ncommand: [ls, '{p}']\n", "undefined"),
    ("name: ok_name\ndescription: x\ncommand: [ls]\nrisk: huge\n", "risk"),
    ("name: host_shell\ndescription: x\ncommand: [ls]\n", "already used"),
])
def test_bad_plugins_are_skipped_with_reason(tmp_path, body, msg):
    (tmp_path / "bad.yaml").write_text(body)
    (tmp_path / "say.yaml").write_text(textwrap.dedent(ECHO))
    _, tools = _load(tmp_path, {})
    assert [t.name for t in tools] == ["say"]
    assert msg in " ".join(P.plugin_errors())


PY = """
    from core.interfaces import ToolResult
    from tools.base import BaseTool, Plan, schema

    class Hello(BaseTool):
        name = "hello_py"
        modes = ["kali"]
        schema = schema("hello_py", "Say hello.", {}, [])

        def plan(self, kw):
            return Plan(command="hello")

        def execute(self, kw, plan):
            return ToolResult(True, "hello", "Done.", {"exit_code": 0})
"""


def test_python_plugin_and_mode_filter(tmp_path):
    cfg, tools = _load(tmp_path, {"hello.py": PY, "say.yaml": ECHO})
    names = {t.name for t in tools}
    assert names == {"hello_py", "say"}
    hello = next(t for t in tools if t.name == "hello_py")
    assert hello.run().output == "hello"
    host = SimpleNamespace(name="host_shell", risk="write", schema={})
    other = SimpleNamespace(name="nmap_scan", risk="network_active", schema={})
    got = {t.name for t in select_tools(cfg, [host, other, *tools])}
    assert got == {"host_shell", "say"}  # regular: listed tool + plugin for all modes; kali-only plugin out
    cfg["agent"]["mode"] = "kali"
    assert "hello_py" in {t.name for t in select_tools(cfg, [host, *tools])}


def test_python_plugins_can_be_turned_off(tmp_path):
    _, tools = _load(tmp_path, {"hello.py": PY}, allow_python=False)
    assert tools == [] and "allow_python" in P.plugin_errors()[0]


def test_disabled_and_missing_dir(tmp_path):
    _, tools = _load(tmp_path, {"say.yaml": ECHO}, disabled=["say"])
    assert tools == []
    cfg = _cfg(tmp_path / "nope")
    assert P.load_plugins(cfg, None, _scope(), AuditLog(str(tmp_path / "a.jsonl"))) == []


def test_shipped_plugins_are_valid():
    from pathlib import Path

    import yaml
    root = Path(__file__).resolve().parents[2] / "plugins"
    for f in list(root.glob("*.yaml")) + list((root / "examples").glob("*.yaml")):
        P.validate_spec(yaml.safe_load(f.read_text()), f.name)


# ---------------------------------------------------------------- multi-action plugins
MULTI = """
    name: multi
    description: Two actions.
    run_on: host
    risk: read
    actions:
      look: {description: "safe", command: ["echo", "{name}"], max_lines: 2}
      poke: {description: "active", command: ["ping", "-c", "1", "{host}"], risk: network_active}
    params:
      name: {description: "N."}
      host: {description: "H.", target: true}
"""


def test_multi_action_schema_and_per_action_risk(tmp_path, monkeypatch):
    no = Yes(False)
    _, (t,) = _load(tmp_path, {"m.yaml": MULTI}, confirmer=no)
    fn = t.schema["function"]["parameters"]
    assert fn["properties"]["action"]["enum"] == ["look", "poke"] and fn["required"] == ["action"]
    assert t.risk == "network_active"  # the highest action risk
    seen = []
    monkeypatch.setattr(P, "run_process", lambda argv, timeout: seen.append(argv) or ProcResult(0, "a\nb\nc\nd\n"))
    r = t.run(action="look", name="x")
    assert r.ok and seen[-1] == ["echo", "x"] and r.output.startswith("a\nb\n... [2 more lines]")
    assert t.run(action="poke", host="8.8.8.8").blocked and no.asked   # scope-checked
    assert t.run(action="poke", host="172.30.0.9").ok
    assert not t.run(action="nope", name="x").ok
    assert not t.run(action="poke").ok  # host is needed for poke


def test_spec_needs_command_or_actions(tmp_path):
    with pytest.raises(ValueError, match="either command or actions"):
        P.validate_spec({"name": "x_y", "description": "d"})
    with pytest.raises(ValueError, match="reserved"):
        P.validate_spec({"name": "x_y", "description": "d", "params": {"action": {}},
                         "actions": {"a": {"command": ["ls", "{action}"]}, "b": {"command": ["ls"]}}})


def test_low_effort_drops_plugins_unless_marked(tmp_path):
    cfg, tools = _load(tmp_path, {"say.yaml": ECHO + "    low_effort: true\n", "m.yaml": MULTI})
    cfg["agent"]["effort_level"] = "low"
    assert {t.name for t in select_tools(cfg, tools)} == {"say"}
    cfg["agent"]["effort_level"] = "auto"
    assert {t.name for t in select_tools(cfg, tools)} == {"say", "multi"}


# ---------------------------------------------------------------- shipped Python plugins
ROOT = __import__("pathlib").Path(__file__).resolve().parents[2] / "plugins"


def _shipped(name, tmp_path):
    (cls,) = P._python_tools(ROOT / name)
    cfg = _cfg(tmp_path)
    return cls(cfg, None, _scope(), AuditLog(str(tmp_path / "a.jsonl")))


@pytest.mark.parametrize("kw, want", [
    ({"action": "decode", "text": "aGVsbG8=", "format": "base64"}, "hello"),
    ({"action": "decode", "text": "aGVsbG8", "format": "base64"}, "hello"),          # missing padding
    ({"action": "encode", "text": "a b&c", "format": "url"}, "a%20b%26c"),
    ({"action": "decode", "text": "68:69", "format": "hex"}, "hi"),
    ({"action": "hash", "text": "password", "format": "ntlm"}, "ntlm: 8846f7eaee8fb117ad06bdd830b7586c"),
    ({"action": "hash", "text": "abc", "format": "md5"}, "md5: 900150983cd24fb0d6963f7d28e17f72"),
    ({"action": "identify_hash", "text": "$6$salt$abc"}, "sha512crypt"),
    ({"action": "identify_hash", "text": "5f4dcc3b5aa765d61d8327deb882cf99"}, "MD5 (hashcat 0) or NTLM"),
    ({"action": "cidr", "text": "10.0.4.17/22", "format": "10.0.7.255"}, "Usable hosts: 1022 (10.0.4.1 - 10.0.7.254)"),
    ({"action": "cidr", "text": "10.0.4.17/22", "format": "10.0.8.1"}, "10.0.8.1 inside 10.0.4.0/22: False"),
])
def test_convert(tmp_path, kw, want):
    r = _shipped("convert.py", tmp_path).run(**kw)
    assert r.ok and want in r.output, r.output


def test_convert_jwt_flags_alg_none(tmp_path):
    import base64
    import json
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    tok = f"{enc({'alg': 'none'})}.{enc({'sub': 'admin'})}."
    r = _shipped("convert.py", tmp_path).run(action="jwt", text="Bearer " + tok)
    assert r.ok and "alg is none" in r.output and "does not expire" in r.output and '"admin"' in r.output


def test_convert_errors(tmp_path):
    t = _shipped("convert.py", tmp_path)
    assert not t.run(action="decode", text="x", format="nope").ok
    assert not t.run(action="decode", text="zz", format="hex").ok
    assert not t.run(action="cidr", text="300.1.1.1/8").ok
    assert not t.run(action="jwt", text="a.b").ok


class _Resp:
    def __init__(self, code, data=None):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


def test_cve_info(tmp_path):
    t = _shipped("cve_info.py", tmp_path)
    rec = {"cveMetadata": {"cveId": "CVE-2021-44228", "state": "PUBLISHED", "datePublished": "2021-12-10T00:00"},
           "containers": {"cna": {
               "descriptions": [{"lang": "en", "value": "Log4j2 JNDI features do not protect..."}],
               "metrics": [{"cvssV3_1": {"baseScore": 10.0, "baseSeverity": "CRITICAL", "vectorString": "AV:N"}}],
               "problemTypes": [{"descriptions": [{"cweId": "CWE-502"}]}],
               "affected": [{"vendor": "Apache", "product": "Log4j2",
                             "versions": [{"version": "2.0-beta9", "lessThan": "2.15.0", "status": "affected"}]}],
               "references": [{"url": "https://logging.apache.org/log4j/2.x/security.html"}]}}}
    urls = []
    t.http = SimpleNamespace(get=lambda u: urls.append(u) or _Resp(200, rec))
    r = t.run(cve_id="cve-2021-44228")
    assert r.ok and urls == ["https://cveawg.mitre.org/api/cve/CVE-2021-44228"]
    for want in ("UNTRUSTED", "CVSS: cvssV3_1 10.0 CRITICAL", "CWE-502", "Apache Log4j2: 2.0-beta9 to <2.15.0"):
        assert want in r.output
    t.http = SimpleNamespace(get=lambda u: _Resp(404))
    assert not t.run(cve_id="CVE-2099-0001").ok
    assert not t.run(cve_id="log4shell").ok
    t.cfg["tools"]["internet"] = {"enabled": False}
    assert not t.run(cve_id="CVE-2021-44228").ok


def test_host_shell_points_to_plugin(tmp_path):
    from tools.shell import HostShell
    _, tools = _load(tmp_path, {"m.yaml": MULTI})
    hints = P.host_hints(tools)
    assert hints == {"echo": "multi (action look)", "ping": "multi (action poke)"}
    cfg = _cfg(tmp_path)
    cfg["tools"]["shell"]["host_allowlist"] = ["ls"]
    hs = HostShell(cfg, None, _scope(), AuditLog(str(tmp_path / "a.jsonl")))
    hs.hints = hints
    r = hs.run(command="echo hi | head")
    assert not r.ok and "Use the multi (action look) tool instead." in r.output
    assert "Use the" not in hs.run(command="cat x | head").output

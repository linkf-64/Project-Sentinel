"""whatweb, ffuf, nikto via the Kali container. Output is compact text; raw goes to data["raw"]."""
from __future__ import annotations

import json
import re
import shlex

from .base import BaseTool, Plan, ToolError, kali_argv, run_process, schema
from .cmdscan import ambiguous_ip
from .scope import extract_host

_URLCHARS = re.compile(r"^[A-Za-z0-9_.:/\-?=&%~@+,#\[\]]+$")


def _url(kw, key="target") -> str:
    t = str(kw.get(key, "")).strip()
    if not t or t.startswith("-") or not _URLCHARS.match(t):
        raise ToolError("invalid target")
    if ambiguous_ip(extract_host(t if "://" in t else "http://" + t)):
        raise ToolError("ambiguous IP notation; write the address as a.b.c.d")
    return t if "://" in t else "http://" + t


# ---------------------------------------------------------------- whatweb
def parse_whatweb(text: str) -> list[dict]:
    text = text.strip()
    items: list = []
    try:
        j = json.loads(text)
        items = j if isinstance(j, list) else [j]
    except json.JSONDecodeError:
        for line in text.splitlines():
            line = line.strip().strip(",")
            if line.startswith("{"):
                try:
                    items.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        plugins = {}
        for k, v in (it.get("plugins") or {}).items():
            vals = []
            if isinstance(v, dict):
                vals = list(v.get("version") or v.get("string") or [])
            plugins[k] = [str(x) for x in vals]
        out.append({"target": it.get("target", ""), "status": it.get("http_status"), "plugins": plugins})
    return out


_WW_SKIP = {"Country", "IP", "HttpOnly"}


def render_whatweb(res: list[dict]) -> str:
    lines = []
    for r in res:
        bits = []
        for k, vals in r["plugins"].items():
            if k in _WW_SKIP:
                continue
            bits.append(f"{k} {','.join(vals)[:80]}".strip())
        lines.append(f"{r['target']} [{r['status']}] " + "; ".join(bits))
    return "\n".join(lines)


class Whatweb(BaseTool):
    name, risk = "whatweb", "network_active"
    schema = schema(
        "whatweb", "Fingerprint web technologies of a URL/host.", {"target": {"type": "string"}}, ["target"]
    )

    def plan(self, kw):
        u = _url(kw)
        cmd = f"whatweb --log-json=- -q --color=never {shlex.quote(u)}"
        return Plan(targets=[u], command=cmd, argv=kali_argv(self.cfg, cmd), timeout=self.timeout)

    def execute(self, kw, plan):
        p = run_process(plan.argv, plan.timeout)
        if p.returncode != 0 or p.aborted or p.timed_out:
            return self.finish(p)
        res = parse_whatweb(p.stdout)
        if not res:
            return self.parse_failed(p, "whatweb")
        first = res[0]
        names = [k for k in first["plugins"] if k not in _WW_SKIP][:8]
        return self.finish(p, f"{first['target']} returned status {first['status']}: " + ", ".join(names) + ".",
                           {"results": res}, render_whatweb(res))


# ---------------------------------------------------------------- ffuf
def parse_ffuf(text: str, base: str = "") -> list[dict]:
    """Parse `ffuf -json` newline-delimited output (FUZZ is base64 there, so take the path from the URL)."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        url = r.get("url", "")
        if not url or "status" not in r:
            continue
        path = url[len(base):] if base and url.startswith(base) else re.sub(r"^\w+://[^/]*", "", url)
        out.append({"path": "/" + path.lstrip("/"), "status": r.get("status"), "length": r.get("length"),
                    "redirect": r.get("redirectlocation", ""), "url": url})
    return out


class Ffuf(BaseTool):
    name, risk = "ffuf", "network_active"
    schema = schema("ffuf", "Discover web paths with ffuf.", {
        "target": {"type": "string", "description": "Base URL, e.g. http://172.30.0.11"},
        "wordlist": {"type": "string", "description": "Default /usr/share/wordlists/dirb/common.txt"},
        "match_codes": {"type": "string", "description": "Default 200,204,301,302,307,401,403"}}, ["target"])

    def plan(self, kw):
        u = _url(kw).rstrip("/")
        wl = str(kw.get("wordlist") or "/usr/share/wordlists/dirb/common.txt")
        mc = str(kw.get("match_codes") or "200,204,301,302,307,401,403")
        if wl.startswith("-") or not re.match(r"^[0-9,]+$|^all$", mc):
            raise ToolError("invalid wordlist or match codes")
        cmd = f"ffuf -u {shlex.quote(u + '/FUZZ')} -w {shlex.quote(wl)} -mc {mc} -json -s"
        pl = Plan(targets=[u], command=cmd, argv=kali_argv(self.cfg, cmd), timeout=self.timeout)
        pl.base = u
        return pl

    def execute(self, kw, plan):
        p = run_process(plan.argv, plan.timeout)
        if p.returncode != 0 or p.aborted or p.timed_out:
            return self.finish(p)
        res = parse_ffuf(p.stdout, plan.base)
        if not res:
            if p.stdout.strip():
                return self.parse_failed(p, "ffuf")
            return self.finish(p, "ffuf found no paths.", {"results": []}, "no paths matched")
        res.sort(key=lambda r: (r["status"] != 200, r["path"]))
        lines = [f"{r['status']} {r['path']} ({r['length']}b)" + (f" -> {r['redirect']}" if r["redirect"] else "")
                 for r in res]
        shown = lines[:60] + ([f"... {len(lines) - 60} more"] if len(lines) > 60 else [])
        top = ", ".join(r["path"] for r in res[:5])
        return self.finish(p, f"ffuf found {len(res)} paths, including {top}.", {"results": res}, "\n".join(shown))


# ---------------------------------------------------------------- nikto
def parse_nikto(text: str) -> list[dict]:
    t = text.strip()
    try:
        j = json.loads(t)
        objs = j if isinstance(j, list) else [j]
        out = []
        for o in objs:
            for v in (o.get("vulnerabilities") or []):
                out.append({"url": v.get("url", ""), "msg": str(v.get("msg") or v.get("message") or ""),
                            "id": v.get("id", "")})
        return out
    except (json.JSONDecodeError, AttributeError):
        pass
    out = []
    for line in t.splitlines():
        m = re.match(r"^\+ \[(\d+)\] (\S+?): (.*)$", line)
        if m:
            out.append({"id": m.group(1), "url": m.group(2), "msg": m.group(3)})
    return out


def _json_ok(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except json.JSONDecodeError:
        return False


class Nikto(BaseTool):
    name, risk = "nikto", "network_active"
    schema = schema("nikto", "Run a nikto web vulnerability scan.", {
        "target": {"type": "string"},
        "max_seconds": {"type": "integer", "description": "Time limit, default 120"}}, ["target"])

    def plan(self, kw):
        u = _url(kw)
        try:
            mt = max(10, min(int(kw.get("max_seconds") or 120), 1800))
        except (TypeError, ValueError) as e:
            raise ToolError("invalid max_seconds") from e
        # nikto will not write into an existing (mktemp) file, so use a fresh path; stdin closed so it never prompts
        cmd = (f'f=/tmp/nikto-$$-$RANDOM.json; nikto -h {shlex.quote(u)} -nointeractive -ask no -maxtime {mt}s '
               f'-Format json -o "$f" </dev/null >"$f.out" 2>"$f.err"; rc=$?; cat "$f" 2>/dev/null; '
               f'[ $rc -ne 0 ] && tail -c 400 "$f.err" "$f.out" >&2; rm -f "$f" "$f.out" "$f.err"; exit $rc')
        return Plan(targets=[u], command=cmd, argv=kali_argv(self.cfg, cmd), timeout=max(self.timeout, mt + 60))

    def execute(self, kw, plan):
        p = run_process(plan.argv, plan.timeout)
        if p.returncode != 0 or p.aborted or p.timed_out:
            return self.finish(p)
        if not _json_ok(p.stdout):
            return self.parse_failed(p, "nikto")
        f = parse_nikto(p.stdout)
        if not f:
            return self.finish(p, "nikto reported no findings.", {"findings": []}, "no findings")
        lines = [f"{x['url']}: {x['msg'][:200]}" for x in f[:40]]
        if len(f) > 40:
            lines.append(f"... {len(f) - 40} more")
        return self.finish(p, f"nikto reported {len(f)} findings. First: {f[0]['msg'][:120]}", {"findings": f},
                           "\n".join(lines))

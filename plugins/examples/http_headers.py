"""Sample Python plugin. Copy it to plugins/ to use it.

A Python plugin defines BaseTool subclasses: name, risk, schema, plan() and execute().
BaseTool.run does the scope check, the confirmations and the audit log for you.
"""
from core.interfaces import ToolResult
from tools.base import BaseTool, Plan, ToolError, schema


class HttpHeaders(BaseTool):
    name = "http_headers_py"
    risk = "network_active"          # needs active_scanning in scope.yaml; the URL is scope-checked
    modes = ["kali"]                 # optional: modes that get this tool (default: all)
    schema = schema("http_headers_py", "Get the HTTP response headers of a URL (HEAD request).",
                    {"url": {"type": "string", "description": "http:// or https:// URL."}}, ["url"])

    def plan(self, kw):
        url = str(kw.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            raise ToolError("url must start with http:// or https://")
        return Plan(targets=[url], command=f"HEAD {url}", timeout=15)

    def execute(self, kw, plan):
        import httpx
        r = httpx.head(plan.targets[0], timeout=plan.timeout, follow_redirects=False)
        text = "\n".join(f"{k}: {v}" for k, v in r.headers.items())
        return ToolResult(True, f"HTTP {r.status_code}\n{text}", f"HTTP {r.status_code}", {"exit_code": 0})

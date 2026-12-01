# plugins/

Drop-in tools. Sentinel loads every `*.yaml` and `*.py` file in this folder at start
(not sub-folders). Restart the app, or switch the mode, to load a new plugin.

## YAML command plugin (no code)

```yaml
name: dns_lookup                 # [a-z][a-z0-9_]*, must not match a built-in tool
description: Look up DNS records for a domain name.
run_on: kali                     # kali (Kali VM/container) | host
risk: read                       # read | write | network_active | destructive
command: ["dig", "+short", "{domain}", "{type}"]
params:
  domain: {description: "Domain name.", target: true, pattern: "[A-Za-z0-9.-]+"}
  type:   {description: "Record type.", enum: [A, MX, TXT], default: A}
modes: [kali]                    # optional (default: all modes)
timeout_s: 30                    # optional
confirm: false                   # optional: true = ask before every run
```

Several commands in ONE tool (preferred: one schema in the prompt instead of many; the model
context is only 4096 tokens). The model gets an `action` parameter:

```yaml
name: recon
description: Quick active checks of one in-scope target.
run_on: kali
risk: network_active
actions:
  http_headers: {description: "URL", command: ["curl", "-sS", "-I", "{target}"], timeout_s: 30}
  tls: {description: "host:port", command: ["sslscan", "--no-colour", "{target}"], max_lines: 60}
params:
  target: {description: "Target for the action.", target: true}
```

An action can set its own `risk`, `run_on`, `timeout_s` and `max_lines` (keep only the first N
output lines). Other top-level options: `low_effort: true` (keep the tool at the Low effort level;
default: Low has no plugins).

Parameter options: `description`, `default`, `optional`, `enum`, `pattern` (full match),
`max_len` (default 500), `target` (scope-checked), `allow_dash` (default false).

Safety:
- No shell. Each `{param}` fills one argument. The model cannot add pipes, `;` or new options.
- Values that start with `-` are refused (unless `allow_dash: true`).
- `risk: network_active` needs `active_scanning` in scope.yaml. `target: true` values are scope-checked.
- `risk: destructive` asks for confirmation every time.
- Every run goes to `logs/audit.jsonl`.

## Shipped plugins

| Tool | Mode | What it does |
|---|---|---|
| `convert` | all | base64/hex/url/html/rot13 encode and decode, hashes (also NTLM), hash type, JWT decode with weak-setting notes, subnet maths. Offline. Also at Low effort. |
| `cve_info` | all | Official CVE.org record: description, CVSS, CWE, affected versions, references. Read-only internet; off when `tools.internet.enabled` is false. |
| `cve_search` | all | Find CVEs for a product/version keyword (NVD API), newest first. Read-only internet. |
| `exploit_search` | kali | Public GitHub repositories (PoC/exploit code) for a CVE, sorted by stars. Unverified code, marked untrusted. Read-only internet. |
| `gtfobins` | kali | GTFOBins entry for a binary: how to get a shell, escalate, or read/write files via sudo/SUID/capabilities. Read-only internet. |
| `find_file` | all | Find files by name (wildcards ok) inside Sentinel's own configured `tools.files` folders, skipping the deny list. Offline. |
| `system_info` | regular | Service status, top processes, system log errors, folder size. |
| `osint` | kali | whois, DNS records. Passive: no scope check. |
| `recon` | kali | http_headers (curl), tls (sslscan), waf (wafw00f), smb_shares (smbclient), dns_enum (dnsrecon). Scope-checked. |

When `host_shell` refuses a command that a host plugin can do (for example `ps aux | head`),
the error tells the model which plugin tool to use.

Prompt cost (sentinel-ft-heretic, measured): regular mode +394 tokens (1289 -> 1683),
kali mode +524 tokens (2273 -> 2797). Keep new plugins short, or put them in `examples/`.

## Python plugin

Define one or more `tools.base.BaseTool` subclasses (or a list `TOOLS`). See
`examples/http_headers.py`. Python plugins run with full rights. Use only your own code.
Set `tools.plugins.allow_python: false` in config.yaml to turn them off.

## Tools that Sentinel makes itself

Sentinel can add its own tools during a chat:

1. It reads this file (`read_file plugins/README.md`).
2. It writes a plugin file in `plugins/` with `write_file`. You see the **full file** in the red
   confirm dialog, and it is saved only when you type `confirm`. A Python plugin shows a warning.
3. It calls `reload_tools`. The new tool is ready at once; the chat and its history stay.
   Plugin errors go back to the model, so it can fix the file.

Prefer YAML plugins: no shell, one fixed command, scope checks. To stop Python plugins, set
`tools.plugins.allow_python: false`. To stop all plugins, set `tools.plugins.enabled: false`.

## Problems

A plugin with an error is skipped, with a warning in the terminal log.
`uv run python main.py --list-tools` (add `--mode kali` for Kali mode) prints all tools and the plugin errors.

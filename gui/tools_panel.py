"""The Tools & plug-ins drop-down: catalogue, on/off switches and plug-in reload."""
from __future__ import annotations

import ast
import shutil
import time
from pathlib import Path

import yaml
from PySide6.QtCore import QPoint

from core.config import ROOT
from gui.style import ACCENT, mode_label
from tools.plugins import plugin_errors


class ToolsMixin:
    """Methods of MainWindow; they use the widgets and state that MainWindow builds."""

    BUILTIN_TOOLS = {  # name: (group, short description, where it runs)
        "nmap_scan": ("Recon", "Port and service scan of a target", "Kali"),
        "whatweb": ("Recon", "Identify the tech behind a website", "Kali"),
        "nikto": ("Web", "Web server checks for common issues", "Kali"),
        "ffuf": ("Web", "Find hidden paths and files", "Kali"),
        "searchsploit": ("Research", "Search Exploit-DB offline", "Kali"),
        "web_search": ("Research", "Search the web (SearXNG)", "Internet"),
        "fetch_page": ("Research", "Read a public web page", "Internet"),
        "search_notes": ("Research", "Search your notes", "Your notes"),
        "read_file": ("Files", "Read files in data, logs and reports", "This computer"),
        "list_dir": ("Files", "List a folder", "This computer"),
        "write_file": ("Files", "Save notes and reports", "This computer"),
        "kali_shell": ("Shell", "Run a command in the Kali box", "Kali"),
        "host_shell": ("Shell", "Run an allowlisted command on this computer", "This computer"),
    }
    DEFAULT_RISK = {"nmap_scan": "network_active", "whatweb": "network_active", "nikto": "network_active",
                    "ffuf": "network_active", "kali_shell": "network_active", "host_shell": "write", "write_file": "write"}
    RISK_LABELS = {"read": "Read", "write": "Write", "network_active": "Network", "destructive": "Destructive"}

    def _all_tools(self):
        """(agent, every tool the session loaded). The full set is remembered on the agent, so a tool that was
        switched off can be switched on again."""
        agent = getattr(self.engine.session, "agent", None)
        if agent is None:
            return None, {}
        full = getattr(agent, "_gui_all_tools", None)
        if full is None:
            full = agent._gui_all_tools = (dict(getattr(agent, "tools", None) or {}),
                                           list(getattr(agent, "schemas", None) or []))
        return agent, full[0]

    def _apply_tool_switches(self) -> None:
        """Hide switched-off tools from the model (tool list and tool schemas) before the next turn."""
        agent, tools = self._all_tools()
        off = self.gui_state.tools_off
        self.engine.set_tools_off(off)  # also applied when reload_tools rebuilds the tools
        if agent is not None:
            agent.tools = {n: t for n, t in tools.items() if n not in off}
            if hasattr(agent, "schemas"):
                agent.schemas = [sc for sc in agent._gui_all_tools[1]
                                 if (sc.get("function") or sc).get("name") not in off]
        self._update_tools_btn()

    def _update_tools_btn(self) -> None:
        _agent, tools = self._all_tools()
        on = len([n for n in tools if n not in self.gui_state.tools_off])
        self.tools_btn.setText(f"Tools  {on}")

    def _plugin_dir(self):
        pc = (self.engine.cfg.get("tools") or {}).get("plugins") or {}
        d = Path(str(pc.get("dir") or "plugins")).expanduser()
        return (d if d.is_absolute() else ROOT / d), set(pc.get("disabled") or [])

    @staticmethod
    def _read_spec(path: Path) -> dict | None:
        try:
            spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            return None
        return spec if isinstance(spec, dict) and spec.get("name") else None

    @staticmethod
    def _py_doc(path: Path) -> str:
        try:
            doc = (ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or "").strip()
        except (OSError, SyntaxError, ValueError):
            doc = ""
        return doc.splitlines()[0] if doc else "Python plug-in"

    @classmethod
    def _entry(cls, name: str, desc: str, where: str, group: str, kind: str, risk: str, on: bool = False,
               locked: str = "", **extra) -> dict:
        """One row of the Tools list. `risk` is a tool risk key (read, write, ...)."""
        return {"name": name, "desc": desc, "where": where, "group": group, "kind": kind,
                "risk": cls.RISK_LABELS.get(risk, "Read"), "on": on, "locked": locked, **extra}

    @staticmethod
    def _yaml_where(spec: dict) -> str:
        return ("Kali" if spec.get("run_on") == "kali" else "This computer") + " · YAML"

    def _tool_catalogue(self) -> list[dict]:
        _agent, tools = self._all_tools()
        off = self.gui_state.tools_off
        cur = self.engine.mode
        out = self._builtin_entries(tools, off, cur)
        for name, t in tools.items():
            inner = getattr(t, "_inner", t)
            if not getattr(inner, "plugin", False):
                continue
            spec = getattr(inner, "spec", None) or {}
            fn = (getattr(inner, "schema", None) or {}).get("function") or {}
            where = {"kali": "Kali", "host": "This computer"}.get(spec.get("run_on"), "Plug-in")
            out.append(self._entry(name, fn.get("description") or spec.get("description", ""),
                                   where + (" · YAML" if spec else " · Python"), "Installed", "plugin",
                                   getattr(inner, "risk", "read"), on=name not in off))
        pdir, disabled = self._plugin_dir()
        have = {e["name"] for e in out}
        if not pdir.is_dir():
            return out
        for f in sorted([*pdir.glob("*.yaml"), *pdir.glob("*.yml")]):
            spec = self._read_spec(f)
            if not spec or spec["name"] in have:
                continue
            why = ("Off in config.yaml" if spec["name"] in disabled else
                   "Not for this mode" if spec.get("modes") and cur not in spec["modes"] else
                   "Not loaded: see the terminal log")
            out.append(self._entry(spec["name"], str(spec.get("description", "")), self._yaml_where(spec), "Installed",
                                   "plugin", spec.get("risk", "read"), locked=why))
        ex = pdir / "examples"
        for f in sorted(ex.iterdir()) if ex.is_dir() else []:
            if f.suffix not in (".yaml", ".yml", ".py") or (pdir / f.name).exists():
                continue
            spec = self._read_spec(f) if f.suffix != ".py" else None
            out.append(self._entry(
                spec["name"] if spec else f.stem, str(spec.get("description", "")) if spec else self._py_doc(f),
                self._yaml_where(spec) if spec else "Python", "Samples in plugins/examples", "sample",
                (spec or {}).get("risk", "read"), path=str(f)))
        return out

    def _builtin_entries(self, tools: dict, off: set, cur: str) -> list[dict]:
        modes = (self.engine.cfg.get("agent") or {}).get("modes") or {}

        def allowed(name: str, mode: str) -> bool:
            al = (modes.get(mode) or {}).get("tools", "all")
            return al == "all" or name in (al or [])

        out = []
        for name, (grp, desc, where) in self.BUILTIN_TOOLS.items():
            t = tools.get(name)
            locked = ""
            if t is None:
                others = [m for m in modes if m != cur and allowed(name, m)]
                locked = (f"{mode_label(others[0])} only" if others and not allowed(name, cur)
                          else "Not loaded at this effort level")
            risk = getattr(t, "risk", None) or self.DEFAULT_RISK.get(name, "read")
            out.append(self._entry(name, desc, where, grp, "builtin", risk, on=t is not None and name not in off,
                                   locked=locked))
        return out

    def _tools_summary(self, entries: list[dict]) -> str:
        real = [e for e in entries if e["kind"] != "sample"]
        on = sum(1 for e in real if e["on"])
        tail = "" if self.engine.mode == "kali" else " Scan tools need Kali mode."
        return f"{on} of {len(real)} on in {mode_label(self.engine.mode)}.{tail}"

    def open_tools(self) -> None:
        self._apply_tool_switches()
        entries = self._tool_catalogue()
        errs = plugin_errors()
        note = ("Skipped plug-ins: " + "; ".join(errs)) if errs else ""
        self.tools_popup.set_entries(entries, self._tools_summary(entries),
                                     (self._theme or {}).get("accent", ACCENT), note)
        pos = self.tools_btn.mapToGlobal(QPoint(0, self.tools_btn.height() + 6))  # drops down under the box
        scr = self.tools_btn.screen().availableGeometry() if self.tools_btn.screen() else None
        if scr is not None:  # keep the whole list on screen
            pos.setX(max(scr.left() + 8, min(pos.x(), scr.right() - self.tools_popup.width() - 8)))
        self.tools_popup.move(pos)
        self.tools_popup.show()
        self.tools_popup.raise_()

    def toggle_tools(self) -> None:
        if self.tools_popup.isVisible():
            self.tools_popup.hide()
        elif time.monotonic() - self.tools_popup.hidden_at > 0.25:  # this click did not just close it
            self.open_tools()

    def on_tool_switch(self, name: str, on: bool) -> None:
        self.gui_state.set_tool(name, on)
        if not self.engine.busy:  # a running turn keeps its tools; the change applies from the next message
            self._apply_tool_switches()
        else:
            self._update_tools_btn()
        self.tools_popup.summary.setText(self._tools_summary(self._tool_catalogue()))

    def add_sample_plugin(self, path: str) -> None:
        src = Path(path)
        pdir, _disabled = self._plugin_dir()
        dst = pdir / src.name
        if not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError as e:
                self.show_error(f"Cannot add the plug-in: {e}")
                return
        self.reload_plugins()

    def reload_plugins(self) -> None:
        """Load plug-ins again (rebuilds the session; the chat and its history stay)."""
        if self.engine.busy:
            self.show_error("A reply is running. Press Stop first, then reload the plug-ins.")
            return
        try:
            self.engine.set_model(self.engine.model)
        except Exception as e:  # noqa: BLE001
            self.show_error(f"Cannot reload plug-ins: {e}")
            return
        self._apply_tool_switches()
        if self.tools_popup.isVisible():
            self.open_tools()


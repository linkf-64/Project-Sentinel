"""The safety gate every tool call passes after plan() and before execute().

Checks, in this order (the order is part of the contract):
  1. active scanning switched off        -> block
  2. scope check of every target         -> block on a hard-excluded target
  3. destructive command                 -> confirm (require_confirmation_for: destructive)
  4. range that covers excluded hosts    -> confirm
  5. plan.confirm (the tool asks itself) -> confirm
  6. out-of-scope targets                -> confirm (require_confirmation_for: out_of_scope), else block
  7. exploit-class tool                  -> confirm (require_confirmation_for: exploit)
A confirmation that is not given blocks the call. Every decision lands in the AuditRecord.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from core.interfaces import ToolResult

if TYPE_CHECKING:
    from .base import BaseTool, Plan


@dataclass
class AuditRecord:
    """The gate's fields of one audit-log line."""
    scope: str = "n/a"
    confirmed: bool | None = None
    command: str | None = None
    exit_code: int | None = None


def blocked(output: str, summary: str) -> ToolResult:
    return ToolResult(False, output, summary, blocked=True)


def _confirm_or_block(tool: BaseTool, rec: AuditRecord, prompt: str | None, block_scope: str,
                      output: str, summary: str) -> ToolResult | None:
    """Ask the user `prompt` (None: do not ask, just block). None when confirmed, else the blocked result.
    `block_scope` becomes the audit scope decision of a block."""
    if prompt is not None:
        rec.confirmed = tool._confirm(prompt)
        if rec.confirmed:
            return None
    rec.scope = block_scope
    return blocked(output, summary)


def check(tool: BaseTool, plan: Plan, rec: AuditRecord) -> ToolResult | None:
    """None when the call may run, else the blocked ToolResult."""
    scope = tool.scope
    if tool.risk == "network_active" and not scope.active_scanning:
        rec.scope = "blocked:active_scanning_disabled"
        return blocked("Active scanning is disabled in scope.yaml.", "Blocked: active scanning is disabled.")

    req = scope.require_confirmation_for
    try:
        decisions = [scope.check_target(t) for t in plan.targets]
    except Exception as e:  # noqa: BLE001  (a scope fault must block the call)
        rec.scope = "blocked:scope_error"
        return blocked(f"Scope check failed: {e!r}", "Blocked: scope check failed.")
    soft: list = []   # a range that merely COVERS an excluded address: the user may confirm it
    for d in decisions:
        if d.excluded and d.target in plan.excluded_ok:
            d.excluded, d.in_scope = False, True
        elif d.excluded and d.span and d.contained:
            soft.append(d)
        elif d.excluded:
            rec.scope = f"blocked:excluded:{d.target}"
            why = "excluded from scope" if d.contained else "out of scope"
            return blocked(d.reason, f"Blocked: {d.target} is {why}.")
    oos = [d for d in decisions if not d.in_scope and d not in soft]
    rec.scope = (
        "in_scope"
        if plan.targets and not oos and not soft
        else ("no_target" if not plan.targets else "out_of_scope")
    )
    if plan.excluded_ok:
        rec.scope += ";excluded_skipped:" + ",".join(a for v in plan.excluded_ok.values() for a in v)

    shown = plan.command or tool.name
    if plan.destructive and "destructive" in req:
        refused = _confirm_or_block(
            tool, rec, f"DESTRUCTIVE command requested:\n  {shown}\nSay 'confirm' to run it.",
            rec.scope + ";blocked:destructive",
            "Destructive command not confirmed.", "Blocked: destructive command was not confirmed.")
        if refused:
            return refused
    if soft:
        notes = [f"  {d.target} contains the EXCLUDED host(s) "
                 f"{', '.join(scope.excluded_overlaps(d.target) or []) or '?'}" for d in soft]
        refused = _confirm_or_block(
            tool, rec, "A range in this command includes excluded hosts (scope.yaml 'excluded'):\n"
            + "\n".join(notes) + f"\n  Command: {shown}\n"
            "Use --exclude to skip them. Say 'confirm' to scan them anyway.",
            f"blocked:excluded_in_range:{soft[0].target}",
            "; ".join(d.reason for d in soft), f"Blocked: {soft[0].target} includes an excluded host.")
        if refused:
            return refused
    if plan.confirm:
        refused = _confirm_or_block(
            tool, rec, plan.confirm + "\nSay 'confirm' to do it.", rec.scope + ";blocked:not_confirmed",
            "The user did not confirm this change.", "Blocked: the change was not confirmed.")
        if refused:
            return refused
    if oos:
        names = ", ".join(d.target for d in oos)
        prompt = (f"OUT OF SCOPE target(s): {names}\n  {oos[0].reason}\n  Command: {shown}\n"
                  f"Say 'confirm' to proceed anyway.") if "out_of_scope" in req else None
        refused = _confirm_or_block(
            tool, rec, prompt, "blocked:out_of_scope",
            "; ".join(d.reason for d in oos), f"Blocked: {oos[0].target} is out of scope.")
        if refused:
            return refused
    if plan.exploit and "exploit" in req:
        refused = _confirm_or_block(
            tool, rec, f"EXPLOIT-class tool requested:\n  {shown}\nSay 'confirm' to run it.",
            rec.scope + ";blocked:exploit",
            "Exploit usage not confirmed.", "Blocked: exploit usage was not confirmed.")
        if refused:
            return refused
    return None

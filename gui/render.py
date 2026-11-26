"""Tiny Qt-free markdown to HTML converter for chat bubbles (Qt rich text subset)."""
from __future__ import annotations

import html
import re

CODE_BG = "#141416"
CODE_FG = "#e8e8e8"
INLINE_BG = "#1f1f24"
INLINE_FG = "#ffffff"
MONO = "'JetBrains Mono','Fira Code','DejaVu Sans Mono',monospace"


def _inline(s: str) -> str:
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`",
               lambda m: f'<span style="font-family:{MONO};background-color:{INLINE_BG};color:{INLINE_FG}">'
                         f'&nbsp;{m.group(1)}&nbsp;</span>', s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
    return s


def code_block(code: str) -> str:
    body = html.escape(code.rstrip("\n"), quote=False)
    return (f'<table width="100%" cellspacing="0" cellpadding="8" style="background-color:{CODE_BG}">'
            f'<tr><td><pre style="margin:0;font-family:{MONO};color:{CODE_FG}">{body}</pre></td></tr></table>')


def render_html(text: str) -> str:
    """Convert (possibly partial, streaming) markdown to HTML. Unclosed code fences are rendered as code."""
    out: list[str] = []
    lines = text.split("\n")
    i, para, list_kind = 0, [], None

    def flush_para() -> None:
        if para:
            out.append("<p style='margin:0 0 6px 0'>" + "<br>".join(_inline(p) for p in para) + "</p>")
            para.clear()

    def close_list() -> None:
        nonlocal list_kind
        if list_kind:
            out.append(f"</{list_kind}>")
            list_kind = None

    while i < len(lines):
        ln = lines[i]
        if ln.lstrip().startswith("```"):
            flush_para()
            close_list()
            i += 1
            buf = []
            while i < len(lines) and not lines[i].lstrip().startswith("```"):
                buf.append(lines[i])
                i += 1
            out.append(code_block("\n".join(buf)))
            i += 1
            continue
        m_ul = re.match(r"^\s*[-*+]\s+(.*)$", ln)
        m_ol = re.match(r"^\s*\d+[.)]\s+(.*)$", ln)
        m_h = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", ln)
        if m_ul or m_ol:
            flush_para()
            kind = "ul" if m_ul else "ol"
            if list_kind != kind:
                close_list()
                out.append(f"<{kind} style='margin:0 0 6px 0'>")
                list_kind = kind
            out.append(f"<li>{_inline((m_ul or m_ol).group(1))}</li>")
        elif m_h:
            flush_para()
            close_list()
            size = {1: 140, 2: 125, 3: 112}.get(len(m_h.group(1)), 105)
            out.append(f"<p style='margin:6px 0 4px 0;font-size:{size}%'><b>{_inline(m_h.group(2))}</b></p>")
        elif not ln.strip():
            flush_para()
            close_list()
        else:
            close_list()
            para.append(ln)
        i += 1
    flush_para()
    close_list()
    return "".join(out)


def strip_think_stream(text: str) -> str:
    """Remove <think> blocks, also while one is still open (streaming)."""
    from llm.client import strip_think
    text = strip_think(text)
    if "<think>" in text:
        text = text.split("<think>", 1)[0]
    return text

"""Alpha web view: server-rendered HTML. The Next.js app replaces this (see backlog).
Kept free of FastAPI so it can also render a static snapshot (scripts/render_view.py)."""

from __future__ import annotations

import html
from typing import Any

from decision_tracker import pipeline
from decision_tracker.models import Approval, Decision

_CSS = """
:root{--bg:#fafaf9;--panel:#fff;--ink:#1c1917;--muted:#78716c;--line:#e7e5e4;--accent:#0f766e;
--warn:#b45309;--chip:#f5f5f4}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 ui-sans-serif,system-ui,sans-serif;
background:var(--bg);color:var(--ink)}
header{padding:18px 28px;border-bottom:1px solid var(--line);background:var(--panel);
display:flex;align-items:baseline;gap:14px}
header h1{font-size:17px;margin:0}header span{color:var(--muted)}
main{display:grid;grid-template-columns:300px 1fr;min-height:calc(100vh - 60px)}
nav{border-right:1px solid var(--line);padding:16px 12px;background:var(--panel)}
nav ul{list-style:none;margin:0;padding-left:14px}nav>ul{padding-left:0}
nav li{padding:2px 0}nav a{color:var(--ink);text-decoration:none}
nav .n{color:var(--muted);font-size:12px;margin-left:6px}
section{padding:20px 28px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;
margin-bottom:12px}
.top{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.chip{font-size:12px;padding:1px 8px;border-radius:99px;background:var(--chip);color:var(--muted)}
.chip.lvl{background:#ecfdf5;color:var(--accent)}.chip.pend{background:#fffbeb;color:var(--warn)}
.chip.ok{background:#ecfdf5;color:var(--accent)}
code{font:12.5px ui-monospace,Menlo,monospace;background:var(--chip);padding:2px 6px;
border-radius:5px}
.loc{color:var(--muted);font-size:12.5px}.why{margin:8px 0 2px}.meta{color:var(--muted);
font-size:12.5px}
"""


def _tree_html(node: dict[str, Any]) -> str:
    items = []
    for child in sorted(node["children"].values(), key=lambda c: (not c["children"], c["name"])):
        label = html.escape(child["name"]) + ("/" if child["children"] else "")
        inner = _tree_html(child) if child["children"] else ""
        items.append(
            f'<li><a href="?path={html.escape(child["path"])}">{label}</a>'
            f'<span class="n">{child["count"]}</span>{inner}</li>'
        )
    return f"<ul>{''.join(items)}</ul>"


def _card(d: Decision) -> str:
    approval = (
        f'<span class="chip ok">approved by {html.escape(d.approved_by or "")}</span>'
        if d.approval is Approval.APPROVED
        else '<span class="chip pend">pending approval</span>'
    )
    check = (
        f'<span class="chip">check: {html.escape(d.check.description)}</span>'
        if d.check
        else '<span class="chip">no check yet</span>'
    )
    why = html.escape((d.reason or "unknown").splitlines()[0])
    src = html.escape(d.reason_source or "")
    loc = f"{d.path}:{d.line}" + (f" · {d.symbol}()" if d.symbol else "")
    return (
        f'<div class="card"><div class="top"><strong>{d.kind.value.replace("_", " ")}</strong>'
        f'<span class="chip lvl">{d.level.value}</span>{approval}{check}</div>'
        f'<div class="loc">{html.escape(loc)}</div><p><code>{html.escape(d.snippet)}</code></p>'
        f'<div class="why"><b>Why:</b> {why}</div>'
        f'<div class="meta">source: {src or "—"} · decided by {html.escape(d.origin or "?")}'
        f" · id {d.id}</div></div>"
    )


def render_index(ds: list[Decision], path: str = "") -> str:
    root = pipeline.build_tree(ds)
    prefix = path.rstrip("/") + "/"
    shown = [d for d in ds if not path or d.path == path or d.path.startswith(prefix)]
    shown.sort(key=lambda d: (d.path, d.line))
    title = html.escape(path or "whole repo")
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><title>decision-tracker</title>"
        f"<style>{_CSS}</style></head><body><header><h1>decision-tracker</h1>"
        f"<span>{len(ds)} decisions · alpha web view</span></header><main>"
        f'<nav><a href="/"><b>repo</b></a><span class="n">{root["count"]}</span>'
        f"{_tree_html(root)}</nav>"
        f"<section><h2 style='margin-top:0;font-size:15px'>{title}</h2>"
        f"{''.join(_card(d) for d in shown) or '<p>No decisions here.</p>'}</section>"
        f"</main></body></html>"
    )

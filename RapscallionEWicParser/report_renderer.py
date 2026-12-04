"""Report Renderer for RapscallionEWicParser.

Transforms Markdown audit reports into standalone GitHub-styled HTML documents
with responsive tables, deduction badges, status pills, interactive dashboard
filtering/TOC/theme controls, and print styling for browsers.
"""

import hashlib
import html
import json
import os
import pathlib
import re
import tempfile
import time
import webbrowser
from typing import Any, Dict, List, Optional, Tuple

STANDALONE_BROWSER_CSS = """<style>
    :root {
        --bg-color: #ffffff;
        --card-bg: #ffffff;
        --text-color: #24292f;
        --muted-color: #57606a;
        --border-color: #d0d7de;
        --table-header-bg: #f6f8fa;
        --table-alt-row: #fbfcfd;
        --code-bg: #eff2f5;
        --badge-bg: #dafbe1;
        --badge-text: #1a7f37;
        --warn-bg: #fff8c5;
        --warn-text: #9a6700;
        --err-bg: #ffebe9;
        --err-text: #cf222e;
        --primary: #0969da;
        --sidebar-bg: #f6f8fa;
    }
    @media (prefers-color-scheme: dark) {
        :root:not([data-theme="light"]) {
            --bg-color: #0d1117;
            --card-bg: #161b22;
            --text-color: #e6edf3;
            --muted-color: #8b949e;
            --border-color: #30363d;
            --table-header-bg: #1c2128;
            --table-alt-row: #11151c;
            --code-bg: #1e242c;
            --badge-bg: rgba(46, 160, 67, 0.2);
            --badge-text: #3fb950;
            --warn-bg: rgba(187, 128, 9, 0.25);
            --warn-text: #e3b341;
            --err-bg: rgba(248, 81, 73, 0.2);
            --err-text: #ff7b72;
            --primary: #58a6ff;
            --sidebar-bg: #11151c;
        }
    }
    html[data-theme="dark"] {
        --bg-color: #0d1117;
        --card-bg: #161b22;
        --text-color: #e6edf3;
        --muted-color: #8b949e;
        --border-color: #30363d;
        --table-header-bg: #1c2128;
        --table-alt-row: #11151c;
        --code-bg: #1e242c;
        --badge-bg: rgba(46, 160, 67, 0.2);
        --badge-text: #3fb950;
        --warn-bg: rgba(187, 128, 9, 0.25);
        --warn-text: #e3b341;
        --err-bg: rgba(248, 81, 73, 0.2);
        --err-text: #ff7b72;
        --primary: #58a6ff;
        --sidebar-bg: #11151c;
    }
    * { box-sizing: border-box; }
    body {
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, sans-serif;
        font-size: 14px;
        line-height: 1.6;
        color: var(--text-color);
        background-color: var(--bg-color);
        padding: 2rem 2.5rem;
        max-width: 1120px;
        margin: 0 auto;
    }
    body.has-sidebar {
        max-width: 1380px;
        padding: 1.5rem 2rem;
    }
    .layout-shell {
        display: flex;
        gap: 24px;
        align-items: flex-start;
    }
    .toc-sidebar {
        width: 260px;
        flex-shrink: 0;
        position: sticky;
        top: 16px;
        max-height: calc(100vh - 32px);
        overflow-y: auto;
        background: var(--sidebar-bg);
        border: 1px solid var(--border-color);
        border-radius: 8px;
        padding: 12px;
        font-size: 12.5px;
    }
    .toc-title {
        font-weight: 700;
        font-size: 12px;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: var(--muted-color);
        margin-bottom: 8px;
    }
    .toc-link {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 6px;
        padding: 5px 8px;
        border-radius: 5px;
        color: var(--text-color);
        text-decoration: none;
        margin-bottom: 2px;
    }
    .toc-link:hover {
        background: var(--code-bg);
    }
    .toc-link.hidden-item {
        display: none;
    }
    .toc-status {
        font-size: 10px;
        font-weight: 700;
        padding: 1px 6px;
        border-radius: 10px;
        flex-shrink: 0;
    }
    .report-main {
        flex: 1;
        min-width: 0;
    }
    .dashboard-toolbar {
        position: sticky;
        top: 0;
        z-index: 20;
        background: var(--bg-color);
        border: 1px solid var(--border-color);
        border-radius: 8px;
        padding: 10px 12px;
        margin: 12px 0 18px 0;
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        align-items: center;
        box-shadow: 0 2px 6px rgba(0,0,0,0.06);
    }
    .search-input {
        flex: 1 1 220px;
        padding: 6px 10px;
        font-size: 13px;
        border-radius: 6px;
        border: 1px solid var(--border-color);
        background: var(--card-bg);
        color: var(--text-color);
    }
    .filter-pills {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
    }
    .filter-pill, .tool-btn {
        border: 1px solid var(--border-color);
        background: var(--card-bg);
        color: var(--text-color);
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 600;
        border-radius: 14px;
        cursor: pointer;
    }
    .filter-pill.active {
        background: var(--primary);
        border-color: var(--primary);
        color: #fff;
    }
    .visible-counter {
        font-size: 12px;
        color: var(--muted-color);
        margin-left: auto;
    }
    .filter-select {
        border: 1px solid var(--border-color);
        background: var(--card-bg);
        color: var(--text-color);
        padding: 4px 8px;
        font-size: 12px;
        border-radius: 6px;
    }
    .toggle-lbl {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        font-size: 12px;
        font-weight: 600;
        color: var(--text-color);
        cursor: pointer;
    }
    .exec-charts {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
        gap: 12px;
        margin: 12px 0 18px 0;
    }
    .chart-card {
        background: var(--card-bg);
        border: 1px solid var(--border-color);
        border-radius: 8px;
        padding: 10px 14px;
    }
    .chart-title {
        font-size: 12px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.03em;
        color: var(--muted-color);
        margin-bottom: 8px;
    }
    .chart-legend {
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
        margin-top: 6px;
        font-size: 11.5px;
        color: var(--muted-color);
    }
    .legend-dot {
        display: inline-block;
        width: 9px;
        height: 9px;
        border-radius: 2px;
        margin-right: 4px;
        vertical-align: middle;
    }
    .sortable-table th {
        cursor: pointer;
        user-select: none;
    }
    .sortable-table th:hover {
        background-color: var(--code-bg);
    }
    body.changed-only-mode .balance-table tbody tr[data-unchanged="1"] {
        display: none;
    }
    .card-btn {
        border: 1px solid var(--border-color);
        background: var(--card-bg);
        color: var(--text-color);
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
        border-radius: 5px;
        cursor: pointer;
    }
    .card-btn:hover {
        border-color: var(--primary);
        color: var(--primary);
    }
    .cmp-label {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        font-size: 11px;
        font-weight: 600;
        color: var(--muted-color);
        cursor: pointer;
        margin-right: 4px;
    }
    .triage-bar {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        align-items: center;
        padding: 6px 10px;
        margin-bottom: 10px;
        border-radius: 6px;
        background: var(--sidebar-bg);
        border: 1px solid var(--border-color);
    }
    .triage-tag {
        border: 1px solid var(--border-color);
        background: var(--card-bg);
        color: var(--text-color);
        padding: 3px 8px;
        font-size: 12px;
        border-radius: 5px;
    }
    .triage-note {
        flex: 1 1 200px;
        border: 1px solid var(--border-color);
        background: var(--card-bg);
        color: var(--text-color);
        padding: 4px 8px;
        font-size: 12px;
        border-radius: 5px;
    }
    .compare-drawer {
        position: fixed;
        left: 16px;
        right: 16px;
        bottom: 16px;
        z-index: 40;
        max-height: 45vh;
        overflow-y: auto;
        background: var(--card-bg);
        border: 2px solid var(--primary);
        border-radius: 10px;
        padding: 12px 16px;
        box-shadow: 0 8px 24px rgba(0,0,0,0.22);
    }
    .compare-drawer.hidden {
        display: none;
    }
    .compare-hdr {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 10px;
        margin-bottom: 8px;
    }
    .ewic-toast {
        position: fixed;
        bottom: 20px;
        right: 22px;
        z-index: 50;
        padding: 8px 14px;
        border-radius: 6px;
        background: var(--primary);
        color: #fff;
        font-size: 12px;
        font-weight: 600;
        opacity: 0;
        pointer-events: none;
        transition: opacity 0.2s ease;
    }
    .ewic-toast.show {
        opacity: 1;
    }
    h1 {
        font-size: 1.85rem;
        border-bottom: 2px solid var(--border-color);
        padding-bottom: 0.4rem;
        margin-top: 0;
        margin-bottom: 1rem;
    }
    h2 {
        font-size: 1.35rem;
        border-bottom: 1px solid var(--border-color);
        padding-bottom: 0.3rem;
        margin-top: 1.6rem;
        margin-bottom: 0.8rem;
    }
    h3 {
        font-size: 1.1rem;
        margin-top: 1.2rem;
        margin-bottom: 0.5rem;
    }
    hr {
        border: 0;
        border-top: 1px solid var(--border-color);
        margin: 1.5rem 0;
    }
    ul {
        padding-left: 1.5rem;
        margin: 0.5rem 0 1rem 0;
    }
    li { margin: 0.25rem 0; }
    li.alert-warn {
        list-style: none;
        margin-left: -1.5rem;
        padding: 6px 10px;
        border-radius: 6px;
        background: var(--warn-bg);
        color: var(--warn-text);
        font-weight: 600;
    }
    li.alert-err {
        list-style: none;
        margin-left: -1.5rem;
        padding: 6px 10px;
        border-radius: 6px;
        background: var(--err-bg);
        color: var(--err-text);
        font-weight: 600;
    }
    code {
        font-family: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
        font-size: 0.88em;
        padding: 0.2em 0.4em;
        border-radius: 4px;
        background-color: var(--code-bg);
    }
    table {
        border-collapse: collapse;
        width: 100%;
        margin: 1rem 0 1.4rem 0;
        border: 1px solid var(--border-color);
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
        border-radius: 6px;
        overflow: hidden;
    }
    th {
        background-color: var(--table-header-bg);
        font-weight: 600;
        padding: 9px 12px;
        border: 1px solid var(--border-color);
        text-align: left;
    }
    td {
        padding: 8px 12px;
        border: 1px solid var(--border-color);
        vertical-align: middle;
    }
    tbody tr:nth-child(even) td {
        background-color: var(--table-alt-row);
    }
    .text-center { text-align: center; }
    .text-right { text-align: right; }
    .pill-deducted, .pill-approved {
        font-weight: 600;
        padding: 0.15rem 0.5rem;
        border-radius: 12px;
        background-color: var(--badge-bg);
        color: var(--badge-text);
        display: inline-block;
    }
    .pill-warn {
        font-weight: 600;
        padding: 0.15rem 0.5rem;
        border-radius: 12px;
        background-color: var(--warn-bg);
        color: var(--warn-text);
        display: inline-block;
    }
    .pill-err {
        font-weight: 600;
        padding: 0.15rem 0.5rem;
        border-radius: 12px;
        background-color: var(--err-bg);
        color: var(--err-text);
        display: inline-block;
    }
    .tx-card {
        background: var(--card-bg);
        border: 1px solid var(--border-color);
        border-radius: 8px;
        margin-bottom: 16px;
        overflow: hidden;
    }
    .tx-card.hidden-card { display: none; }
    .tx-card-hdr {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 10px 14px;
        background: var(--table-header-bg);
        border-bottom: 1px solid var(--border-color);
        cursor: pointer;
        user-select: none;
    }
    .tx-card.collapsed .tx-card-hdr {
        border-bottom: none;
    }
    .tx-card.collapsed .tx-card-body {
        display: none;
    }
    .tx-card-hdr h2 {
        margin: 0;
        padding: 0;
        border: none;
        font-size: 1.15rem;
    }
    .tx-card-meta {
        display: flex;
        align-items: center;
        gap: 8px;
    }
    .tx-card-body {
        padding: 12px 16px;
    }
    .btn-bar {
        position: fixed;
        top: 14px;
        right: 22px;
        z-index: 30;
        display: flex;
        gap: 8px;
    }
    .action-btn {
        background-color: var(--primary);
        color: #fff;
        border: none;
        padding: 6px 14px;
        font-size: 12px;
        font-weight: 600;
        border-radius: 6px;
        cursor: pointer;
        box-shadow: 0 2px 4px rgba(0,0,0,0.15);
    }
    .secondary-btn {
        background-color: var(--card-bg);
        color: var(--text-color);
        border: 1px solid var(--border-color);
        padding: 6px 12px;
        font-size: 12px;
        font-weight: 600;
        border-radius: 6px;
        cursor: pointer;
        box-shadow: 0 2px 4px rgba(0,0,0,0.08);
    }
    @media (max-width: 960px) {
        .toc-sidebar { display: none; }
    }
    @media print {
        .btn-bar, .toc-sidebar, .dashboard-toolbar, .card-btn, .cmp-label,
        .triage-bar, .compare-drawer, .ewic-toast, .tx-card.hidden-card { display: none !important; }
        body, body.has-sidebar { padding: 0; max-width: 100%; }
        .tx-card { break-inside: avoid; border: 1px solid #ccc; }
        .tx-card.collapsed .tx-card-body { display: block !important; }
        body.print-visible-only .tx-card.collapsed { display: none !important; }
        thead { display: table-header-group; }
    }
</style>
"""

_TABLE_SPLIT_RE = re.compile(r"(?<!\\)\|")
_SEP_CELL_RE = re.compile(r"^:?-+:?$")
_DEDUCT_PILL_RE = re.compile(r"\*\*(-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?)\*\*")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_TX_HEADING_RE = re.compile(r"^##\s+(Transaction\s+\d+:\s*.+)$")
_STATUS_LINE_RE = re.compile(r"^-\s+\*\*Status\*\*:\s+`([^`]+)`")
_TERM_LINE_RE = re.compile(r"^-\s+\*\*Terminal / Store\*\*:\s+Term\s+`([^`]+)`")
_STATE_LINE_RE = re.compile(r"^-\s+\*\*State / Schema\*\*:\s+`([^`]+)`")
_RCODE_LINE_RE = re.compile(r"^-\s+\*\*Response / Host Code\*\*:\s+`([^`]+)`")
_PAID_LINE_RE = re.compile(r"^-\s+\*\*Total WIC Paid Amount\*\*:\s+`\$([\d,]+\.\d{2})")
_NTE_LINE_RE = re.compile(r"^-\s+\*\*(?:NTE Price Savings|Total NTE Savings)\*\*:\s+`\$([\d,]+\.\d{2})`")
_DISC_LINE_RE = re.compile(r"^-\s+\*\*Total Store / Coupon Discounts\*\*:\s+`\$([\d,]+\.\d{2})`")
_GROSS_NET_LINE_RE = re.compile(
    r"\*\*Gross WIC Settled\*\*:\s+`\$([\d,]+\.\d{2})`\s+\|\s+\*\*Reversed\*\*:\s+`-\$([\d,]+\.\d{2})`\s+\|\s+\*\*Net WIC Settled\*\*:\s+`\$([\d,]+\.\d{2})`"
)
_TOTAL_SETTLED_LINE_RE = re.compile(r"^-\s+\*\*Total WIC Settled\*\*:\s+`\$([\d,]+\.\d{2})`")
_LOG_FILE_LINE_RE = re.compile(r"^-\s+\*\*Log File\*\*:\s+`([^`]+)`")
_SORTABLE_HEADING_PREFIXES = (
    "Failure & Decline Breakdown",
    "Cross-File Failure & Decline Breakdown",
    "Top NTE-Reduced Items",
    "Card Continuity Warnings",
    "Per-File Audit Summary",
)


def _split_table_row(stripped_line: str):
    inner = stripped_line[1:-1]
    return [c.replace("\\|", "|").strip() for c in _TABLE_SPLIT_RE.split(inner)]


def _parse_alignments(cells):
    out = []
    for cell in cells:
        if cell.startswith(":") and cell.endswith(":"):
            out.append("text-center")
        elif cell.endswith(":"):
            out.append("text-right")
        else:
            out.append("")
    return out


def _status_pill_class(status: str) -> str:
    st = status.upper()
    if st in ("APPROVED", "SAF APPROVAL"):
        return "pill-approved"
    if st in ("DECLINED", "OFFLINE"):
        return "pill-err"
    return "pill-warn"


def _markdown_to_browser_html_body(markdown_text: str) -> str:
    """Convert Markdown audit report to semantic <table> markup for web browsers."""
    lines = markdown_text.splitlines()
    html_lines: List[str] = []
    in_table = False
    table_header_parsed = False
    in_tbody = False
    alignments: List[str] = []
    in_list = False
    last_heading = ""
    current_table_kind = ""

    def _close_table():
        nonlocal in_table, table_header_parsed, in_tbody, current_table_kind
        if in_table:
            if in_tbody:
                html_lines.append("</tbody>")
                in_tbody = False
            html_lines.append("</table>")
            in_table = False
            table_header_parsed = False
            current_table_kind = ""

    def _close_list():
        nonlocal in_list
        if in_list:
            html_lines.append("</ul>")
            in_list = False

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("# "):
            _close_table()
            _close_list()
            last_heading = stripped[2:].strip()
            html_lines.append(f"<h1>{_format_inline(stripped[2:])}</h1>")
            i += 1
            continue

        if stripped.startswith("## "):
            _close_table()
            _close_list()
            last_heading = stripped[3:].strip()
            html_lines.append(f"<h2>{_format_inline(stripped[3:])}</h2>")
            i += 1
            continue

        if stripped.startswith("### "):
            _close_table()
            _close_list()
            last_heading = stripped[4:].strip()
            html_lines.append(f"<h3>{_format_inline(stripped[4:])}</h3>")
            i += 1
            continue

        if stripped in ("---", "***", "___"):
            _close_table()
            _close_list()
            html_lines.append("<hr>")
            i += 1
            continue

        if stripped.startswith("- ") or stripped.startswith("* "):
            _close_table()
            if not in_list:
                html_lines.append("<ul>")
                in_list = True
            li_class = ""
            if (
                "**Discrepancy Warning**:" in stripped
                or "**Continuity Warning**:" in stripped
                or "**Reconciliation Warning**:" in stripped
            ):
                li_class = ' class="alert-warn"'
            elif "**Expiration Warning**:" in stripped:
                li_class = ' class="alert-err"' if "EXPIRED (" in stripped else ' class="alert-warn"'
            html_lines.append(f"<li{li_class}>{_format_inline(stripped[2:])}</li>")
            i += 1
            continue

        _close_list()

        if stripped.startswith("|") and stripped.endswith("|"):
            raw_cells = _split_table_row(stripped)

            if not in_table:
                in_table = True
                table_header_parsed = False
                in_tbody = False
                alignments = []
                if last_heading == "Balance Reconciliation Table":
                    current_table_kind = "balance"
                    tbl_cls = ' class="balance-table"'
                elif any(last_heading.startswith(p) for p in _SORTABLE_HEADING_PREFIXES):
                    current_table_kind = "sortable"
                    tbl_cls = ' class="sortable-table"'
                else:
                    current_table_kind = ""
                    tbl_cls = ""
                if i + 1 < len(lines):
                    next_s = lines[i + 1].strip()
                    if next_s.startswith("|") and next_s.endswith("|"):
                        next_cells = _split_table_row(next_s)
                        if next_cells and all(_SEP_CELL_RE.match(cell) for cell in next_cells):
                            alignments = _parse_alignments(next_cells)
                html_lines.append(f"<table{tbl_cls}>")

            if raw_cells and all(_SEP_CELL_RE.match(cell) for cell in raw_cells):
                alignments = _parse_alignments(raw_cells)
                i += 1
                if table_header_parsed:
                    html_lines.append("</thead>")
                table_header_parsed = True
                continue

            if not table_header_parsed:
                th_cells = []
                for idx, cell in enumerate(raw_cells):
                    align = alignments[idx] if idx < len(alignments) else ""
                    cls = f' class="{align}"' if align else ""
                    th_cells.append(f"<th{cls}>{_format_inline(cell)}</th>")
                html_lines.append("<thead><tr>" + "".join(th_cells) + "</tr>")
                table_header_parsed = True
            else:
                if not in_tbody:
                    html_lines.append("<tbody>")
                    in_tbody = True
                td_cells = []
                for idx, cell in enumerate(raw_cells):
                    align = alignments[idx] if idx < len(alignments) else ""
                    cls = f' class="{align}"' if align else ""
                    td_cells.append(f"<td{cls}>{_format_inline(cell)}</td>")
                tr_attr = ""
                if current_table_kind == "balance" and len(raw_cells) >= 4:
                    ded_norm = raw_cells[3].replace("*", "").replace("$", "").replace(",", "").strip()
                    if ded_norm in ("0.00", "0", "-"):
                        tr_attr = ' data-unchanged="1"'
                html_lines.append(f"<tr{tr_attr}>" + "".join(td_cells) + "</tr>")

            i += 1
            continue

        _close_table()

        if stripped:
            html_lines.append(f"<p>{_format_inline(stripped)}</p>")

        i += 1

    _close_list()
    _close_table()

    return "\n".join(html_lines)


def _format_inline(text: str) -> str:
    """Format inline markdown elements: status pills, code spans, deduction pills, and bold text."""
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    # Protect inline code spans before bold/pill formatting
    code_tokens = []

    def _stash_code(match):
        inner = match.group(1)
        idx = len(code_tokens)
        if inner == "APPROVED":
            code_tokens.append('<span class="pill-approved">APPROVED</span>')
        elif inner == "SAF APPROVAL":
            code_tokens.append('<span class="pill-approved">SAF APPROVAL</span>')
        elif inner == "PARTIAL":
            code_tokens.append('<span class="pill-warn">PARTIAL</span>')
        elif inner == "LOCAL APPROVAL":
            code_tokens.append('<span class="pill-warn">LOCAL APPROVAL</span>')
        elif inner == "CANCELLED":
            code_tokens.append('<span class="pill-warn">CANCELLED</span>')
        elif inner == "OFFLINE":
            code_tokens.append('<span class="pill-err">OFFLINE</span>')
        elif inner == "DECLINED":
            code_tokens.append('<span class="pill-err">DECLINED</span>')
        elif inner == "VOID / REVERSAL":
            code_tokens.append('<span class="pill-warn">VOID / REVERSAL</span>')
        else:
            code_tokens.append(f"<code>{inner}</code>")
        return f"\x00CODE{idx}\x00"

    escaped = _CODE_SPAN_RE.sub(_stash_code, escaped)
    escaped = _DEDUCT_PILL_RE.sub(r'<span class="pill-deducted">\1</span>', escaped)
    escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)

    for idx, replacement in enumerate(code_tokens):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", replacement)

    return escaped


def _parse_balance_rows_from_block(block_lines: List[str]) -> List[Dict[str, str]]:
    """Extract Balance Reconciliation table rows from a transaction block."""
    rows: List[Dict[str, str]] = []
    in_bal = False
    for raw in block_lines:
        s = raw.strip()
        if s == "### Balance Reconciliation Table":
            in_bal = True
            continue
        if in_bal and s.startswith("### "):
            break
        if not in_bal:
            continue
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = _split_table_row(s)
        if not cells or all(_SEP_CELL_RE.match(c) for c in cells):
            continue
        if cells[0] == "Cat/Sub":
            continue
        if len(cells) >= 6:
            rows.append({
                "cat_sub": cells[0],
                "desc": cells[1],
                "initial": cells[2],
                "deducted": cells[3].replace("**", ""),
                "remaining": cells[4],
                "uom": cells[5],
            })
    return rows


def _build_interactive_html_body(markdown_text: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Split markdown into preamble + collapsible transaction cards and extract TOC metadata."""
    lines = markdown_text.splitlines()
    preamble_lines: List[str] = []
    tx_blocks: List[Tuple[str, List[str]]] = []
    current_title = ""
    current_lines: List[str] = []

    for line in lines:
        m = _TX_HEADING_RE.match(line.strip())
        if m:
            if current_title:
                tx_blocks.append((current_title, current_lines))
            current_title = m.group(1)
            current_lines = []
        elif current_title:
            if line.strip() == "---":
                continue
            current_lines.append(line)
        else:
            if line.strip() == "---":
                continue
            preamble_lines.append(line)

    if current_title:
        tx_blocks.append((current_title, current_lines))

    if not tx_blocks:
        return _markdown_to_browser_html_body(markdown_text), []

    parts: List[str] = [_markdown_to_browser_html_body("\n".join(preamble_lines))]
    toc_entries: List[Dict[str, Any]] = []

    for idx, (tx_title, block_lines) in enumerate(tx_blocks, start=1):
        card_id = f"tx-{idx}"
        status = "APPROVED"
        terminal = ""
        state_code = ""
        rcode = ""
        paid_val = 0.0
        nte_val = 0.0
        has_warn = False

        for bl in block_lines:
            bls = bl.strip()
            ms = _STATUS_LINE_RE.match(bls)
            if ms:
                status = ms.group(1)
            mt = _TERM_LINE_RE.match(bls)
            if mt and mt.group(1) != "N/A":
                terminal = mt.group(1)
            mst = _STATE_LINE_RE.match(bls)
            if mst:
                state_code = mst.group(1)
            mrc = _RCODE_LINE_RE.match(bls)
            if mrc and mrc.group(1) != "N/A":
                rcode = mrc.group(1)
            mp = _PAID_LINE_RE.match(bls)
            if mp:
                try:
                    paid_val = float(mp.group(1).replace(",", ""))
                except ValueError:
                    pass
            mn = _NTE_LINE_RE.match(bls)
            if mn:
                try:
                    nte_val = float(mn.group(1).replace(",", ""))
                except ValueError:
                    pass
            if (
                "**Discrepancy Warning**:" in bl
                or "**Expiration Warning**:" in bl
                or "**Continuity Warning**:" in bl
                or "**Reconciliation Warning**:" in bl
            ):
                has_warn = True

        pill_cls = _status_pill_class(status)
        search_blob = (tx_title + " " + " ".join(block_lines)).lower()
        body_html = _markdown_to_browser_html_body("\n".join(block_lines))
        warn_flag = "1" if has_warn else "0"
        has_nte_flag = "1" if nte_val > 0 else "0"
        bal_rows = _parse_balance_rows_from_block(block_lines)
        bal_json = json.dumps(bal_rows, separators=(",", ":"))

        triage_html = (
            f'<div class="triage-bar">'
            f'<select class="triage-tag" data-card-id="{card_id}">'
            f'<option value="">Triage Tag: None</option>'
            f'<option value="POS Config Issue">POS Config Issue</option>'
            f'<option value="Host / NTE Mismatch">Host / NTE Mismatch</option>'
            f'<option value="Expected Customer Decline">Expected Customer Decline</option>'
            f'<option value="Reviewed / OK">Reviewed / OK</option>'
            f'</select>'
            f'<input type="text" class="triage-note" data-card-id="{card_id}" placeholder="Analyst triage note (saved locally)...">'
            f'</div>'
        )

        parts.append(
            f'<section class="tx-card" id="{card_id}" data-status="{html.escape(status)}" '
            f'data-has-warn="{warn_flag}" data-terminal="{html.escape(terminal)}" '
            f'data-state="{html.escape(state_code)}" data-rcode="{html.escape(rcode)}" '
            f'data-has-nte="{has_nte_flag}" data-paid="{paid_val:.2f}" data-nte="{nte_val:.2f}" '
            f'data-flagged="0" data-balances="{html.escape(bal_json, quote=True)}" '
            f'data-search="{html.escape(search_blob)}">\n'
            f'  <div class="tx-card-hdr" onclick="toggleCard(this)">\n'
            f'    <h2>{_format_inline(tx_title)}</h2>\n'
            f'    <div class="tx-card-meta">\n'
            f'      <label class="cmp-label" onclick="event.stopPropagation()">'
            f'<input type="checkbox" class="cmp-check" data-card-id="{card_id}"> Compare</label>\n'
            f'      <button type="button" class="card-btn" onclick="copyCardTsv(event, \'{card_id}\')">Copy TSV</button>\n'
            f'      <button type="button" class="card-btn" onclick="copyCardTicket(event, \'{card_id}\')">Copy Ticket</button>\n'
            f'      <span class="{pill_cls}">{html.escape(status)}</span>\n'
            f'      <span class="chevron">▾</span>\n'
            f'    </div>\n'
            f'  </div>\n'
            f'  <div class="tx-card-body">\n{triage_html}\n{body_html}\n  </div>\n'
            f'</section>'
        )
        toc_entries.append({
            "id": card_id,
            "title": tx_title,
            "status": status,
            "pill_cls": pill_cls,
            "has_warn": has_warn,
            "terminal": terminal,
            "rcode": rcode,
            "paid": paid_val,
            "nte": nte_val,
        })

    return "\n".join(parts), toc_entries


def _build_exec_charts_html(toc_entries: List[Dict[str, Any]], markdown_text: str) -> str:
    """Build lightweight inline SVG summary charts with zero external dependencies."""
    if len(toc_entries) <= 1:
        return ""

    bucket_specs = [
        ("APPROVED", "Approved", "#2da44e", ("APPROVED", "SAF APPROVAL")),
        ("PARTIAL", "Partial / Local", "#bf8700", ("PARTIAL", "LOCAL APPROVAL")),
        ("DECLINED", "Failed", "#cf222e", ("DECLINED", "OFFLINE", "CANCELLED")),
        ("VOID / REVERSAL", "Void", "#8250df", ("VOID / REVERSAL",)),
        ("INQUIRY ONLY", "Inquiry", "#0969da", ("INQUIRY ONLY",)),
    ]
    total_cnt = len(toc_entries)
    rects: List[str] = []
    legend: List[str] = []
    x_pos = 0.0
    for f_status, label, color, match_set in bucket_specs:
        cnt = sum(1 for e in toc_entries if e["status"] in match_set)
        if cnt <= 0:
            continue
        pct = (cnt / total_cnt) * 100.0
        w_str = f"{pct:.2f}%"
        x_str = f"{x_pos:.2f}%"
        rects.append(
            f'<rect x="{x_str}" y="0" width="{w_str}" height="20" fill="{color}" '
            f'style="cursor:pointer" onclick="filterByStatus(\'{html.escape(f_status)}\')">'
            f'<title>{html.escape(label)}: {cnt} ({pct:.1f}%)</title></rect>'
        )
        legend.append(
            f'<span><span class="legend-dot" style="background:{color}"></span>'
            f'{html.escape(label)}: <strong>{cnt}</strong></span>'
        )
        x_pos += pct

    status_svg = (
        '<div class="chart-card">'
        '<div class="chart-title">Status Distribution (Click segment to filter)</div>'
        '<svg width="100%" height="20" role="img" aria-label="Status Distribution" '
        'style="border-radius:6px;overflow:hidden;display:block">'
        + "".join(rects)
        + "</svg>"
        + f'<div class="chart-legend">{"".join(legend)}</div>'
        + "</div>"
    )

    # Financial breakdown card
    net_paid = 0.0
    rev_amt = 0.0
    nte_amt = 0.0
    disc_amt = 0.0
    for raw in markdown_text.splitlines():
        s = raw.strip()
        mg = _GROSS_NET_LINE_RE.search(s)
        if mg:
            rev_amt = float(mg.group(2).replace(",", ""))
            net_paid = float(mg.group(3).replace(",", ""))
            continue
        mt = _TOTAL_SETTLED_LINE_RE.match(s)
        if mt:
            net_paid = float(mt.group(1).replace(",", ""))
            continue
        mn = _NTE_LINE_RE.match(s)
        if mn and "Total NTE Savings" in s:
            nte_amt = float(mn.group(1).replace(",", ""))
            continue
        md = _DISC_LINE_RE.match(s)
        if md:
            disc_amt = float(md.group(1).replace(",", ""))

    charts: List[str] = [status_svg]
    fin_items = [
        ("Net Settled", net_paid, "#2da44e"),
        ("NTE Savings", nte_amt, "#0969da"),
        ("Discounts", disc_amt, "#bf8700"),
        ("Reversed", rev_amt, "#cf222e"),
    ]
    fin_non_zero = [it for it in fin_items if it[1] > 0]
    fin_max = max((it[1] for it in fin_non_zero), default=0.0)
    if fin_max > 0:
        rows_svg: List[str] = []
        y_off = 0
        for lbl, val, col in fin_non_zero:
            bar_w = max(2.0, (val / fin_max) * 100.0)
            rows_svg.append(
                f'<text x="0" y="{y_off + 12}" font-size="11" fill="currentColor">{html.escape(lbl)} (${val:,.2f})</text>'
                f'<rect x="145" y="{y_off + 2}" width="{bar_w * 0.55:.1f}%" height="12" rx="3" fill="{col}">'
                f'<title>{html.escape(lbl)}: ${val:,.2f}</title></rect>'
            )
            y_off += 20
        fin_h = max(24, y_off)
        charts.append(
            '<div class="chart-card">'
            '<div class="chart-title">Financial Breakdown</div>'
            f'<svg width="100%" height="{fin_h}" role="img" aria-label="Financial Breakdown">{"".join(rows_svg)}</svg>'
            "</div>"
        )

    # Top Failing Terminals (rendered when >=2 terminals have failures)
    fail_terms: Dict[str, int] = {}
    for e in toc_entries:
        if e["status"] in ("DECLINED", "CANCELLED", "OFFLINE") and e.get("terminal"):
            t = e["terminal"]
            fail_terms[t] = fail_terms.get(t, 0) + 1
    if len(fail_terms) >= 2:
        sorted_ft = sorted(fail_terms.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        ft_max = sorted_ft[0][1]
        ft_rows: List[str] = []
        y_off = 0
        for t_id, f_cnt in sorted_ft:
            bw = max(4.0, (f_cnt / ft_max) * 100.0)
            ft_rows.append(
                f'<text x="0" y="{y_off + 12}" font-size="11" fill="currentColor">Term {html.escape(t_id)} ({f_cnt})</text>'
                f'<rect x="120" y="{y_off + 2}" width="{bw * 0.62:.1f}%" height="12" rx="3" fill="#cf222e">'
                f'<title>Term {html.escape(t_id)}: {f_cnt} failure(s)</title></rect>'
            )
            y_off += 20
        charts.append(
            '<div class="chart-card">'
            '<div class="chart-title">Top Failing Terminals</div>'
            f'<svg width="100%" height="{max(24, y_off)}" role="img" aria-label="Top Failing Terminals">{"".join(ft_rows)}</svg>'
            "</div>"
        )

    return f'<section class="exec-charts">{"".join(charts)}</section>'


_DASHBOARD_SCRIPT = """<script>
(function() {
    var root = document.documentElement;
    var saved = localStorage.getItem('ewic_report_theme');
    if (saved === 'dark' || saved === 'light') {
        root.setAttribute('data-theme', saved);
    }
    var themeBtn = document.getElementById('theme-toggle');
    if (themeBtn) {
        themeBtn.addEventListener('click', function() {
            var cur = root.getAttribute('data-theme');
            var next = cur === 'dark' ? 'light' : 'dark';
            root.setAttribute('data-theme', next);
            localStorage.setItem('ewic_report_theme', next);
        });
    }
    var toastTimer = null;
    function showToast(msg) {
        var el = document.getElementById('ewic-toast');
        if (!el) return;
        el.textContent = msg;
        el.classList.add('show');
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(function() { el.classList.remove('show'); }, 1800);
    }
    function copyText(text, label) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function() {
                showToast(label || 'Copied to clipboard');
            }, function() {
                fallbackCopy(text, label);
            });
        } else {
            fallbackCopy(text, label);
        }
    }
    function fallbackCopy(text, label) {
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); } catch (e) {}
        document.body.removeChild(ta);
        showToast(label || 'Copied to clipboard');
    }
    window.toggleCard = function(hdr) {
        var card = hdr.closest('.tx-card');
        if (!card) return;
        card.classList.toggle('collapsed');
        var ch = hdr.querySelector('.chevron');
        if (ch) ch.textContent = card.classList.contains('collapsed') ? '▸' : '▾';
    };
    window.copyCardTsv = function(ev, cardId) {
        if (ev) ev.stopPropagation();
        var card = document.getElementById(cardId);
        if (!card) return;
        var tbl = card.querySelector('.balance-table');
        if (!tbl) { showToast('No balance table found'); return; }
        var lines = [];
        tbl.querySelectorAll('tr').forEach(function(tr) {
            var rowCells = [];
            tr.querySelectorAll('th, td').forEach(function(td) {
                rowCells.push((td.textContent || '').replace(/\\s+/g, ' ').trim());
            });
            lines.push(rowCells.join('\\t'));
        });
        copyText(lines.join('\\n'), 'Copied Balance TSV');
    };
    window.copyCardTicket = function(ev, cardId) {
        if (ev) ev.stopPropagation();
        var card = document.getElementById(cardId);
        if (!card) return;
        var titleEl = card.querySelector('.tx-card-hdr h2');
        var out = [titleEl ? titleEl.textContent.trim() : cardId];
        card.querySelectorAll('.tx-card-body > ul > li').forEach(function(li) {
            out.push('- ' + li.textContent.replace(/\\s+/g, ' ').trim());
        });
        try {
            var bals = JSON.parse(card.getAttribute('data-balances') || '[]');
            var activeBals = bals.filter(function(b) {
                var d = (b.deducted || '').replace(/[$*,]/g, '').trim();
                return d && d !== '0.00' && d !== '0';
            });
            if (activeBals.length) {
                out.push('Non-Zero Deductions:');
                activeBals.forEach(function(b) {
                    out.push('  * ' + b.cat_sub + ' (' + b.desc + '): ' + b.deducted + ' ' + b.uom + ' (Rem: ' + b.remaining + ')');
                });
            }
        } catch (e) {}
        copyText(out.join('\\n'), 'Copied Ticket Snippet');
    };

    var cards = Array.prototype.slice.call(document.querySelectorAll('.tx-card'));
    var tocLinks = Array.prototype.slice.call(document.querySelectorAll('.toc-link[data-target]'));
    var activeStatus = 'ALL';
    var searchEl = document.getElementById('ewic-search');
    var termEl = document.getElementById('filter-terminal');
    var rcodeEl = document.getElementById('filter-rcode');
    var countEl = document.getElementById('visible-count');

    function applyFilters() {
        var q = searchEl ? searchEl.value.trim().toLowerCase() : '';
        var fTerm = termEl ? termEl.value : 'ALL';
        var fRc = rcodeEl ? rcodeEl.value : 'ALL';
        var shown = 0;
        cards.forEach(function(card) {
            var st = card.getAttribute('data-status') || '';
            var warn = card.getAttribute('data-has-warn') === '1';
            var flagged = card.getAttribute('data-flagged') === '1';
            var trm = card.getAttribute('data-terminal') || '';
            var rcd = card.getAttribute('data-rcode') || '';
            var hay = card.getAttribute('data-search') || '';

            var stOk = (activeStatus === 'ALL')
                || (activeStatus === 'WARNINGS' ? warn : (activeStatus === 'FLAGGED' ? flagged : st === activeStatus));
            var termOk = (fTerm === 'ALL') || (trm === fTerm);
            var rcOk = (fRc === 'ALL') || (rcd === fRc);
            var qOk = !q || hay.indexOf(q) !== -1;

            var vis = stOk && termOk && rcOk && qOk;
            card.classList.toggle('hidden-card', !vis);
            if (vis) shown++;
            var cid = card.getAttribute('id');
            tocLinks.forEach(function(lnk) {
                if (lnk.getAttribute('data-target') === cid) {
                    lnk.classList.toggle('hidden-item', !vis);
                }
            });
        });
        if (countEl) {
            countEl.textContent = 'Showing ' + shown + ' / ' + cards.length;
        }
    }
    window.filterByStatus = function(statusName) {
        activeStatus = statusName || 'ALL';
        document.querySelectorAll('.filter-pill').forEach(function(b) {
            b.classList.toggle('active', b.getAttribute('data-filter') === activeStatus);
        });
        applyFilters();
    };
    document.querySelectorAll('.filter-pill').forEach(function(btn) {
        btn.addEventListener('click', function() {
            window.filterByStatus(btn.getAttribute('data-filter') || 'ALL');
        });
    });
    if (searchEl) searchEl.addEventListener('input', applyFilters);
    if (termEl) termEl.addEventListener('change', applyFilters);
    if (rcodeEl) rcodeEl.addEventListener('change', applyFilters);

    var changedToggle = document.getElementById('changed-only-toggle');
    if (changedToggle) {
        changedToggle.addEventListener('change', function() {
            document.body.classList.toggle('changed-only-mode', changedToggle.checked);
        });
    }

    var toggleAllBtn = document.getElementById('toggle-all-btn');
    if (toggleAllBtn) {
        var allCollapsed = false;
        toggleAllBtn.addEventListener('click', function() {
            allCollapsed = !allCollapsed;
            cards.forEach(function(card) {
                card.classList.toggle('collapsed', allCollapsed);
                var ch = card.querySelector('.chevron');
                if (ch) ch.textContent = allCollapsed ? '▸' : '▾';
            });
            toggleAllBtn.textContent = allCollapsed ? 'Expand All' : 'Collapse All';
        });
    }

    // Sortable summary tables
    document.querySelectorAll('.sortable-table').forEach(function(tbl) {
        var ths = tbl.querySelectorAll('thead th');
        ths.forEach(function(th, colIdx) {
            var baseText = th.textContent.trim();
            th.setAttribute('data-base', baseText);
            th.addEventListener('click', function() {
                var tbody = tbl.querySelector('tbody');
                if (!tbody) return;
                var dir = th.getAttribute('data-sort-dir') === 'asc' ? 'desc' : 'asc';
                ths.forEach(function(h) {
                    h.removeAttribute('data-sort-dir');
                    h.textContent = h.getAttribute('data-base') || h.textContent;
                });
                th.setAttribute('data-sort-dir', dir);
                th.textContent = baseText + (dir === 'asc' ? ' ▲' : ' ▼');

                var rows = Array.prototype.slice.call(tbody.querySelectorAll('tr'));
                rows.sort(function(a, b) {
                    var at = (a.children[colIdx] ? a.children[colIdx].textContent : '').trim();
                    var bt = (b.children[colIdx] ? b.children[colIdx].textContent : '').trim();
                    var an = parseFloat(at.replace(/[$,\\s]/g, ''));
                    var bn = parseFloat(bt.replace(/[$,\\s]/g, ''));
                    var numOk = !isNaN(an) && !isNaN(bn) && /^-?\\$?[\\d,.]+$/.test(at.replace(/\\s+/g, '')) && /^-?\\$?[\\d,.]+$/.test(bt.replace(/\\s+/g, ''));
                    var cmp = numOk ? (an - bn) : at.localeCompare(bt);
                    return dir === 'asc' ? cmp : -cmp;
                });
                rows.forEach(function(r) { tbody.appendChild(r); });
            });
        });
    });

    // Two-transaction visual compare drawer
    var cmpSelected = [];
    var drawerEl = document.getElementById('compare-drawer');
    function renderCompareDrawer() {
        if (!drawerEl) return;
        if (cmpSelected.length < 2) {
            drawerEl.classList.add('hidden');
            drawerEl.innerHTML = '';
            return;
        }
        var cardA = document.getElementById(cmpSelected[0]);
        var cardB = document.getElementById(cmpSelected[1]);
        if (!cardA || !cardB) return;
        var titleA = cardA.querySelector('h2').textContent.trim();
        var titleB = cardB.querySelector('h2').textContent.trim();
        var mapA = {}, mapB = {}, keys = {};
        try {
            JSON.parse(cardA.getAttribute('data-balances') || '[]').forEach(function(r) { mapA[r.cat_sub] = r; keys[r.cat_sub] = r; });
            JSON.parse(cardB.getAttribute('data-balances') || '[]').forEach(function(r) { mapB[r.cat_sub] = r; keys[r.cat_sub] = r; });
        } catch (e) {}

        var rowsHtml = Object.keys(keys).sort().map(function(k) {
            var ra = mapA[k] || {};
            var rb = mapB[k] || {};
            var remA = ra.remaining || '0.00';
            var initB = rb.initial || '0.00';
            var remB = rb.remaining || '0.00';
            var mismatch = remA !== initB;
            return '<tr' + (mismatch ? ' style="background:var(--warn-bg);font-weight:600"' : '') + '>'
                + '<td><code>' + k + '</code></td>'
                + '<td>' + (keys[k].desc || '') + '</td>'
                + '<td class="text-center">' + remA + '</td>'
                + '<td class="text-center">' + initB + '</td>'
                + '<td class="text-center">' + remB + '</td>'
                + '<td class="text-center">' + (mismatch ? 'Gap' : 'Match') + '</td>'
                + '</tr>';
        }).join('');

        drawerEl.innerHTML =
            '<div class="compare-hdr">'
            + '<strong>Compare: ' + titleA + ' vs ' + titleB + '</strong>'
            + '<div>'
            + '<button type="button" class="card-btn" id="cmp-swap-btn">Swap A &harr; B</button> '
            + '<button type="button" class="card-btn" id="cmp-clear-btn">Clear</button>'
            + '</div></div>'
            + '<table><thead><tr><th>Cat/Sub</th><th>Description</th><th>A Remaining</th><th>B Initial</th><th>B Remaining</th><th>Continuity</th></tr></thead>'
            + '<tbody>' + (rowsHtml || '<tr><td colspan="6">No balance rows to compare.</td></tr>') + '</tbody></table>';
        drawerEl.classList.remove('hidden');

        document.getElementById('cmp-swap-btn').addEventListener('click', function() {
            cmpSelected.reverse();
            renderCompareDrawer();
        });
        document.getElementById('cmp-clear-btn').addEventListener('click', function() {
            cmpSelected = [];
            document.querySelectorAll('.cmp-check').forEach(function(cb) { cb.checked = false; });
            renderCompareDrawer();
        });
    }
    document.querySelectorAll('.cmp-check').forEach(function(cb) {
        cb.addEventListener('change', function() {
            var cid = cb.getAttribute('data-card-id');
            if (cb.checked) {
                if (cmpSelected.indexOf(cid) === -1) cmpSelected.push(cid);
                if (cmpSelected.length > 2) {
                    var dropped = cmpSelected.shift();
                    var oldCb = document.querySelector('.cmp-check[data-card-id="' + dropped + '"]');
                    if (oldCb) oldCb.checked = false;
                }
            } else {
                cmpSelected = cmpSelected.filter(function(x) { return x !== cid; });
            }
            renderCompareDrawer();
        });
    });

    // Analyst Triage persistence & Export Triage JSON
    var logKey = document.body.getAttribute('data-log-key') || 'default';
    var storageKey = 'ewic_triage::' + logKey;
    var triageData = {};
    try { triageData = JSON.parse(localStorage.getItem(storageKey) || '{}') || {}; } catch (e) { triageData = {}; }
    function syncCardFlagged(cid) {
        var card = document.getElementById(cid);
        if (!card) return;
        var entry = triageData[cid] || {};
        var isFlagged = Boolean((entry.tag && entry.tag.length) || (entry.note && entry.note.trim().length));
        card.setAttribute('data-flagged', isFlagged ? '1' : '0');
    }
    function persistTriage() {
        try { localStorage.setItem(storageKey, JSON.stringify(triageData)); } catch (e) {}
    }
    document.querySelectorAll('.triage-tag').forEach(function(sel) {
        var cid = sel.getAttribute('data-card-id');
        if (triageData[cid] && triageData[cid].tag) sel.value = triageData[cid].tag;
        syncCardFlagged(cid);
        sel.addEventListener('change', function() {
            triageData[cid] = triageData[cid] || {};
            triageData[cid].tag = sel.value;
            syncCardFlagged(cid);
            persistTriage();
            applyFilters();
        });
    });
    document.querySelectorAll('.triage-note').forEach(function(inp) {
        var cid = inp.getAttribute('data-card-id');
        if (triageData[cid] && triageData[cid].note) inp.value = triageData[cid].note;
        syncCardFlagged(cid);
        inp.addEventListener('input', function() {
            triageData[cid] = triageData[cid] || {};
            triageData[cid].note = inp.value;
            syncCardFlagged(cid);
            persistTriage();
        });
    });
    var exportTriageBtn = document.getElementById('export-triage-btn');
    if (exportTriageBtn) {
        exportTriageBtn.addEventListener('click', function() {
            var flagged = [];
            cards.forEach(function(card) {
                var cid = card.getAttribute('id');
                var entry = triageData[cid];
                if (entry && ((entry.tag && entry.tag.length) || (entry.note && entry.note.trim().length))) {
                    var titleEl = card.querySelector('.tx-card-hdr h2');
                    flagged.push({
                        card_id: cid,
                        transaction: titleEl ? titleEl.textContent.trim() : cid,
                        status: card.getAttribute('data-status') || '',
                        terminal: card.getAttribute('data-terminal') || '',
                        tag: entry.tag || '',
                        note: entry.note || ''
                    });
                }
            });
            var payload = JSON.stringify({ log_file: logKey, exported_at: new Date().toISOString(), items: flagged }, null, 2);
            var blob = new Blob([payload], { type: 'application/json' });
            var url = URL.createObjectURL(blob);
            var a = document.createElement('a');
            a.href = url;
            a.download = 'ewic_triage_' + logKey.replace(/[^\\w.-]+/g, '_') + '.json';
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            setTimeout(function() { URL.revokeObjectURL(url); }, 1000);
            showToast('Exported ' + flagged.length + ' triage item(s)');
        });
    }

    var printFlaggedBtn = document.getElementById('print-flagged-btn');
    if (printFlaggedBtn) {
        printFlaggedBtn.addEventListener('click', function() {
            document.body.classList.add('print-visible-only');
            var cleanup = function() { document.body.classList.remove('print-visible-only'); };
            window.addEventListener('afterprint', cleanup, { once: true });
            window.print();
            setTimeout(cleanup, 1500);
        });
    }
})();
</script>"""


def markdown_to_standalone_html(markdown_text: str, title: str = "WIC Audit Report") -> str:
    """Produce a complete standalone HTML document suitable for web browsers."""
    body_content, toc_entries = _build_interactive_html_body(markdown_text)
    has_dashboard = len(toc_entries) > 1
    body_cls = ' class="has-sidebar"' if has_dashboard else ""

    log_key = title
    for raw in markdown_text.splitlines():
        ml = _LOG_FILE_LINE_RE.match(raw.strip())
        if ml:
            log_key = ml.group(1)
            break

    if has_dashboard:
        unique_statuses: List[str] = []
        unique_terms: List[str] = []
        unique_rcodes: List[str] = []
        has_any_warn = False
        for ent in toc_entries:
            if ent["status"] not in unique_statuses:
                unique_statuses.append(ent["status"])
            if ent.get("terminal") and ent["terminal"] not in unique_terms:
                unique_terms.append(ent["terminal"])
            if ent.get("rcode") and ent["rcode"] not in unique_rcodes:
                unique_rcodes.append(ent["rcode"])
            if ent["has_warn"]:
                has_any_warn = True

        pill_buttons = ['<button class="filter-pill active" data-filter="ALL">All</button>']
        for st in unique_statuses:
            pill_buttons.append(
                f'<button class="filter-pill" data-filter="{html.escape(st)}">{html.escape(st)}</button>'
            )
        if has_any_warn:
            pill_buttons.append('<button class="filter-pill" data-filter="WARNINGS">Warnings</button>')
        pill_buttons.append('<button class="filter-pill" data-filter="FLAGGED">Flagged</button>')

        term_select = ""
        if len(unique_terms) >= 2:
            t_opts = ['<option value="ALL">All Terminals</option>'] + [
                f'<option value="{html.escape(t)}">Term {html.escape(t)}</option>'
                for t in sorted(unique_terms)
            ]
            term_select = f'<select id="filter-terminal" class="filter-select">{"".join(t_opts)}</select>\n  '

        rc_select = ""
        if len(unique_rcodes) >= 2:
            r_opts = ['<option value="ALL">All RCodes</option>'] + [
                f'<option value="{html.escape(r)}">RCode {html.escape(r)}</option>'
                for r in sorted(unique_rcodes)
            ]
            rc_select = f'<select id="filter-rcode" class="filter-select">{"".join(r_opts)}</select>\n  '

        toolbar_html = (
            '<div class="dashboard-toolbar">\n'
            '  <input id="ewic-search" class="search-input" type="search" '
            'placeholder="Filter by Invoice, Auth, UPC, Item, Category...">\n'
            f'  <div class="filter-pills">{"".join(pill_buttons)}</div>\n'
            f'  {term_select}{rc_select}'
            '  <label class="toggle-lbl"><input type="checkbox" id="changed-only-toggle"> Changed Categories Only</label>\n'
            '  <button id="toggle-all-btn" class="tool-btn">Collapse All</button>\n'
            '  <button id="export-triage-btn" class="tool-btn">Export Triage JSON</button>\n'
            f'  <span id="visible-count" class="visible-counter">Showing {len(toc_entries)} / {len(toc_entries)}</span>\n'
            '</div>'
        )

        exec_charts_html = _build_exec_charts_html(toc_entries, markdown_text)

        # Inject charts + toolbar right before the first transaction card
        first_card_marker = '<section class="tx-card"'
        prefix_block = (exec_charts_html + "\n" if exec_charts_html else "") + toolbar_html
        if first_card_marker in body_content:
            body_content = body_content.replace(first_card_marker, prefix_block + "\n" + first_card_marker, 1)
        else:
            body_content = prefix_block + "\n" + body_content

        toc_links = ['<a class="toc-link" href="#top"><strong>Summary</strong></a>']
        for ent in toc_entries:
            short_t = ent["title"].split(": ", 1)[1] if ": " in ent["title"] else ent["title"]
            if len(short_t) > 26:
                short_t = short_t[:25] + "…"
            warn_dot = " ⚠" if ent["has_warn"] else ""
            toc_links.append(
                f'<a class="toc-link" data-target="{ent["id"]}" href="#{ent["id"]}">'
                f'<span>{html.escape(short_t)}{warn_dot}</span>'
                f'<span class="toc-status {ent["pill_cls"]}">{html.escape(ent["status"][:4])}</span></a>'
            )

        main_html = (
            '<div class="layout-shell">\n'
            f'  <aside class="toc-sidebar"><div class="toc-title">Transactions ({len(toc_entries)})</div>'
            f'{"".join(toc_links)}</aside>\n'
            f'  <main class="report-main" id="top">\n{body_content}\n  </main>\n'
            '</div>'
        )
    else:
        main_html = f'<main id="top">\n{body_content}\n</main>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>{html.escape(title)}</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    {STANDALONE_BROWSER_CSS}
</head>
<body{body_cls} data-log-key="{html.escape(log_key, quote=True)}">
    <div class="btn-bar">
        <button id="theme-toggle" class="secondary-btn">Theme</button>
        <button id="print-flagged-btn" class="secondary-btn">Print Flagged / Visible</button>
        <button class="action-btn" onclick="window.print()">Print / Save PDF</button>
    </div>
{main_html}
<div id="compare-drawer" class="compare-drawer hidden"></div>
<div id="ewic-toast" class="ewic-toast"></div>
{_DASHBOARD_SCRIPT}
</body>
</html>"""


def _build_browser_file_uri(file_path: str) -> str:
    return pathlib.Path(file_path).resolve().as_uri()


def _cleanup_old_temp_reports(temp_dir: str, keep: int = 20) -> None:
    """Prune stale temporary HTML reports beyond the newest `keep` files."""
    try:
        entries = []
        for name in os.listdir(temp_dir):
            if name.startswith("ewic_report_") and name.endswith(".html"):
                full_p = os.path.join(temp_dir, name)
                if os.path.isfile(full_p):
                    entries.append((os.path.getmtime(full_p), full_p))
        if len(entries) > keep:
            entries.sort(key=lambda item: item[0], reverse=True)
            for _, stale_path in entries[keep:]:
                try:
                    os.remove(stale_path)
                except OSError:
                    pass
    except OSError:
        pass


def open_in_browser(markdown_text: str, title: str = "WIC Audit Report") -> str:
    """Save standalone HTML to a temporary file and launch system default browser."""
    html_content = markdown_to_standalone_html(markdown_text, title=title)
    temp_dir = tempfile.gettempdir()
    clean_title = re.sub(r"[^\w\-_.]", "_", title) or "WIC_Audit_Report"
    uniq = hashlib.sha1(f"{title}_{time.time()}".encode("utf-8")).hexdigest()[:8]
    file_path = os.path.join(temp_dir, f"ewic_report_{clean_title}_{uniq}.html")

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    _cleanup_old_temp_reports(temp_dir, keep=20)
    webbrowser.open(_build_browser_file_uri(file_path))
    return file_path

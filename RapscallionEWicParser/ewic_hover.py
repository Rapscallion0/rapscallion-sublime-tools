"""Inline Hover Inspector for E-WIC POS logs and clickable line links in audit reports."""

import html
import os
import re
from typing import Optional, Sequence, Tuple
from urllib.parse import quote, unquote

import sublime
import sublime_plugin

from .apl_parser import get_cached_apl
from .ewic_core import parse_tlv_string, parse_ps_tags, infer_state_from_lines, is_ewic_balance_line
from .usda_fallback import resolve_category, format_balance, describe_response_code

SETTINGS_FILE = "RapscallionEWicParser.sublime-settings"

_UPC_AT_RE = re.compile(r"UPC=([^\s\"|>]+)")
_RCODE_AT_RE = re.compile(r"/(PAYRCODE|PAYHOSTCODE)=([^\s/\">]+)")
_BACKTICK_INT_CELL_RE = re.compile(r"^\s*`(\d+)`\s*$")
_REPORT_UPC_CELL_RE = re.compile(r"^`?(\d{8,17})`?$")
_REPORT_CATSUB_CELL_RE = re.compile(r"^`?(\d{2})/(\d{3})`?$")
_REPORT_RCODE_CELL_RE = re.compile(r"^`([A-Za-z0-9!]{1,4})`$")
_REPORT_STATUS_TOKENS = {
    "APPROVED",
    "PARTIAL",
    "SAF APPROVAL",
    "LOCAL APPROVAL",
    "DECLINED",
    "CANCELLED",
    "OFFLINE",
    "VOID / REVERSAL",
}
_ARTIFACT_REF_RE = re.compile(
    r"(?i)(?:[A-Za-z]:[\\/][^\s\"'<>|]+|(?:[\w.\-]+[\\/])+[\w.\-]+|[\w.\-]+)\.(?:dwr|xml|ini|dat|apl)\b"
)


def _extract_referenced_artifact_path(line_text: str, rel_col: int) -> Optional[str]:
    """Return a referenced artifact path under rel_col (e.g., .dwr/.xml/.ini/.dat/.apl)."""
    for match in _ARTIFACT_REF_RE.finditer(line_text):
        if match.start() <= rel_col <= match.end():
            return match.group(0)
    return None


def _resolve_existing_artifact_path(
    raw_path: str,
    view_file: Optional[str] = None,
    folders: Optional[Sequence[str]] = None,
) -> Optional[str]:
    """Resolve an artifact reference against the active file directory and workspace folders."""
    cleaned = (raw_path or "").strip().strip("\"'")
    if not cleaned:
        return None

    if os.path.isabs(cleaned) and os.path.isfile(cleaned):
        return os.path.normpath(cleaned)

    search_roots = []
    if view_file:
        vf_dir = os.path.dirname(os.path.abspath(view_file))
        search_roots.append(vf_dir)
        parent_dir = os.path.dirname(vf_dir)
        if parent_dir and parent_dir != vf_dir:
            search_roots.append(parent_dir)
    if folders:
        for folder in folders:
            if folder:
                search_roots.append(os.path.abspath(folder))

    base_name = os.path.basename(cleaned.replace("\\", os.sep).replace("/", os.sep))
    rel_normalized = cleaned.replace("\\", os.sep).replace("/", os.sep)
    sub_candidates = (rel_normalized, base_name, os.path.join("receipts", base_name), os.path.join("xml", base_name))

    seen = set()
    for root in search_roots:
        if not root or root in seen or not os.path.isdir(root):
            continue
        seen.add(root)
        for sub in sub_candidates:
            candidate = os.path.normpath(os.path.join(root, sub))
            if os.path.isfile(candidate):
                return candidate
    return None


def _extract_hovered_report_log_line(line_text: str, rel_col: int):
    """Return log line integer if rel_col rests on column 1 (Trace Line) or column 2 (Basket Log Line) of a Markdown table row."""
    stripped = line_text.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    pipe_positions = [idx for idx, ch in enumerate(line_text) if ch == "|"]
    if len(pipe_positions) < 3:
        return None
    for cell_idx in range(min(2, len(pipe_positions) - 1)):
        c_start = pipe_positions[cell_idx] + 1
        c_end = pipe_positions[cell_idx + 1]
        if c_start <= rel_col <= c_end:
            cell_text = line_text[c_start:c_end]
            m = _BACKTICK_INT_CELL_RE.match(cell_text)
            if m:
                tok_start = c_start + m.start(1) - 1
                tok_end = c_start + m.end(1) + 1
                if tok_start <= rel_col <= tok_end:
                    return int(m.group(1))
            return None
    return None


def _extract_report_hover_target(line_text: str, rel_col: int) -> Optional[Tuple[str, str]]:
    """Identify clickable or inspectable cells inside a Markdown audit report table row."""
    stripped = line_text.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    log_line = _extract_hovered_report_log_line(line_text, rel_col)
    if log_line is not None:
        return ("log_line", str(log_line))

    pipe_positions = [idx for idx, ch in enumerate(line_text) if ch == "|"]
    if len(pipe_positions) < 3:
        return None

    col0 = line_text[pipe_positions[0] + 1:pipe_positions[1]].strip().strip("`")
    for cell_idx in range(len(pipe_positions) - 1):
        c_start = pipe_positions[cell_idx] + 1
        c_end = pipe_positions[cell_idx + 1]
        if c_start <= rel_col <= c_end:
            cell = line_text[c_start:c_end].strip()
            if not cell or all(ch in "-: " for ch in cell):
                return None

            m_cat = _REPORT_CATSUB_CELL_RE.match(cell)
            if m_cat:
                return ("cat_sub", f"{m_cat.group(1)}/{m_cat.group(2)}")

            m_upc = _REPORT_UPC_CELL_RE.match(cell)
            if m_upc:
                return ("upc", m_upc.group(1))

            if col0 in _REPORT_STATUS_TOKENS and cell_idx in (1, 2):
                m_rc = _REPORT_RCODE_CELL_RE.match(cell)
                if m_rc and m_rc.group(1) != "N/A":
                    return ("rcode" if cell_idx == 1 else "hostcode", m_rc.group(1))
            return None
    return None

def _infer_nearby_state(view, point, default_state, cached_apl=None):
    """Infer WIC 2-letter state code from ±60 log lines around hover point."""
    fb = default_state
    if cached_apl and getattr(cached_apl, "agency_code", ""):
        ag = cached_apl.agency_code.strip().upper()
        if len(ag) >= 2 and ag[-2:].isalpha():
            fb = ag[-2:]
    row, _ = view.rowcol(point)
    start_row = max(0, row - 60)
    end_row = row + 60
    start_pt = view.text_point(start_row, 0)
    end_pt = view.full_line(view.text_point(end_row, 0)).end()
    nearby_lines = view.substr(sublime.Region(start_pt, end_pt)).splitlines()
    return infer_state_from_lines(nearby_lines, row - start_row, radius=60, fallback_state=fb)


def _is_log_view(view):
    if not view or not view.is_valid():
        return False
    fname = (view.file_name() or "").lower()
    if fname.endswith((".sls", ".sl4", ".log")):
        return True
    syntax = str(view.settings().get("syntax", "")).lower()
    if "sl4" in syntax or "sls" in syntax or "ewic" in syntax:
        return True
    sample = view.substr(sublime.Region(0, min(view.size(), 2048)))
    return any(tok in sample for tok in ("EA014", "PAY Response", "PAY Request", "Xml line item", "|sc:Api"))


def jump_to_log_line(window, source_view_id, target_line):
    if not window or not window.is_valid():
        return
    target_view = None
    for v in window.views():
        if v.id() == source_view_id and v.is_valid():
            target_view = v
            break
    if not target_view:
        sublime.status_message("Rapscallion WIC: Source log tab is no longer open.")
        return

    pt = target_view.text_point(max(0, int(target_line) - 1), 0)
    window.focus_view(target_view)
    target_view.sel().clear()
    target_view.sel().add(sublime.Region(pt, pt))
    target_view.show_at_center(pt)


def _build_hover_shell(title, rows_html):
    return f"""
    <body id="rapscallion-ewic-hover" style="padding: 8px 12px; margin: 0; font-family: system-ui, sans-serif;">
        <style>
            .hdr {{
                font-weight: bold;
                color: var(--bluish);
                padding-bottom: 4px;
                margin-bottom: 6px;
                border-bottom: 1px solid color(var(--foreground) blend(var(--background) 20%));
            }}
            .row {{
                margin: 2px 0;
                font-size: 12px;
                color: var(--foreground);
            }}
            .k {{
                font-weight: bold;
                color: var(--yellowish);
            }}
            a.jump {{
                color: var(--greenish);
                font-weight: bold;
                text-decoration: none;
            }}
        </style>
        <div class="hdr">{html.escape(title)}</div>
        {rows_html}
    </body>
    """


class EwicLogHoverListener(sublime_plugin.EventListener):
    def on_hover(self, view, point, hover_zone):
        try:
            if hover_zone != sublime.HOVER_TEXT or not view or not view.is_valid():
                return
            settings = sublime.load_settings(SETTINGS_FILE)
            if not settings.get("enable_log_hover", True):
                return

            window = view.window()
            if not window:
                return

            # 1. Clickable Go to Line & rich metadata popups inside WIC report views
            if view.settings().get("is_ewic_report_view"):
                src_id = view.settings().get("ewic_source_view_id")
                line_reg = view.line(point)
                line_text = view.substr(line_reg)
                rel_col = point - line_reg.begin()
                target = _extract_report_hover_target(line_text, rel_col)
                if not target:
                    return

                kind, val = target
                if kind == "log_line":
                    if not src_id:
                        return
                    body = f"<div class='row'><a class='jump' href='goto:{val}'>Jump to Log Line {val}</a></div>"
                    view.show_popup(
                        _build_hover_shell("E-WIC Report Navigation", body),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=360,
                        on_navigate=lambda href: href.startswith("goto:") and jump_to_log_line(window, src_id, int(href.split(":", 1)[1])),
                    )
                elif kind == "upc":
                    cached_apl = get_cached_apl(window.id(), auto_reload=False)
                    if cached_apl:
                        item_info = cached_apl.lookup_upc(val)
                        rows = f"<div class='row'><span class='k'>UPC / PLU:</span> <code>{html.escape(val)}</code></div>"
                        if item_info:
                            cat_s = f"{item_info['cat']}/{item_info['subcat']}"
                            rows += (
                                f"<div class='row'><span class='k'>Description:</span> <b>{html.escape(item_info.get('description', 'N/A'))}</b></div>"
                                f"<div class='row'><span class='k'>Category:</span> {html.escape(cat_s)} ({html.escape(item_info.get('uom', 'EA'))})</div>"
                                f"<div class='row'><span class='k'>APL Window:</span> {html.escape(item_info.get('eff_date') or 'N/A')} to {html.escape(item_info.get('end_date') or 'Open')}</div>"
                            )
                            if cached_apl.agency_code:
                                rows += f"<div class='row'><span class='k'>Agency / State:</span> {html.escape(cached_apl.agency_code)}</div>"
                        else:
                            rows += f"<div class='row'><span class='k'>APL Status:</span> Not found in {html.escape(cached_apl.file_name)}</div>"
                    else:
                        rows = (
                            f"<div class='row'><span class='k'>UPC / PLU:</span> <code>{html.escape(val)}</code></div>"
                            f"<div class='row'><span class='k'>APL Status:</span> No APL loaded in window (press Ctrl+Alt+W, L)</div>"
                        )
                    view.show_popup(
                        _build_hover_shell("Report Item APL Lookup", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=460,
                    )
                elif kind == "cat_sub":
                    cat_p, sub_p = val.split("/", 1)
                    cached_apl = get_cached_apl(window.id(), auto_reload=False)
                    custom_overrides = settings.get("custom_category_overrides", {})
                    sample_top = view.substr(sublime.Region(0, min(view.size(), 4096)))
                    m_st = re.search(r"\*\*State / Schema\*\*:\s*`([A-Z]{2})`", sample_top)
                    eff_state = m_st.group(1) if m_st else settings.get("default_state", "NZ")
                    is_nv = eff_state in ("NV", "NZ")

                    source_lbl = "USDA FNS Fallback"
                    if isinstance(custom_overrides, dict):
                        st_scope = custom_overrides.get(eff_state) if isinstance(custom_overrides.get(eff_state), dict) else {}
                        if f"{cat_p}/{sub_p}" in st_scope or cat_p in st_scope or f"{cat_p}/{sub_p}" in custom_overrides or cat_p in custom_overrides:
                            source_lbl = "Custom Override"
                    if cached_apl and source_lbl == "USDA FNS Fallback" and (cat_p, sub_p) in getattr(cached_apl, "cat_map", {}):
                        source_lbl = f"Active APL ({cached_apl.file_name})"

                    cat_info = (
                        cached_apl.lookup_category(cat_p, sub_p, is_nv_schema=is_nv, state=eff_state, custom_overrides=custom_overrides)
                        if cached_apl
                        else resolve_category(cat_p, sub_p, is_nv_schema=is_nv, state=eff_state, custom_overrides=custom_overrides)
                    )
                    rows = (
                        f"<div class='row'><span class='k'>Category:</span> <b>{html.escape(val)}</b> ({html.escape(eff_state)})</div>"
                        f"<div class='row'><span class='k'>Description:</span> {html.escape(cat_info.get('description', 'N/A'))}</div>"
                        f"<div class='row'><span class='k'>Unit / Type:</span> {html.escape(cat_info.get('uom', 'EA'))}"
                        + (" (Currency)" if cat_info.get("is_currency") else "")
                        + "</div>"
                        f"<div class='row'><span class='k'>Source:</span> {html.escape(source_lbl)}</div>"
                    )
                    view.show_popup(
                        _build_hover_shell("WIC Category Definition", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=440,
                    )
                elif kind in ("rcode", "hostcode"):
                    is_host = (kind == "hostcode")
                    meaning = describe_response_code(val, is_host=is_host)
                    lbl = "Host Code" if is_host else "POS RCode"
                    rows = (
                        f"<div class='row'><span class='k'>{lbl}:</span> <b>{html.escape(val)}</b></div>"
                        f"<div class='row'><span class='k'>Meaning:</span> {html.escape(meaning or 'Unmapped processor code')}</div>"
                    )
                    view.show_popup(
                        _build_hover_shell("Response Code Detail", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=420,
                    )
                return

            # 2. Inline POS Log Hover Inspector
            if not _is_log_view(view):
                return

            line_reg = view.line(point)
            line_text = view.substr(line_reg)
            rel_col = point - line_reg.begin()
            cached_apl = get_cached_apl(window.id())

            # A. TLV balance / PS047 / PS034 line
            if (
                is_ewic_balance_line(line_text)
                or "EA014" in line_text
                or "EA013" in line_text
                or "EA011" in line_text
                or "PS047" in line_text
                or "PS034" in line_text
            ):
                def_state = settings.get("default_state", "NZ")
                pfx_map = settings.get("state_prefix_map", {})
                custom_overrides = settings.get("custom_category_overrides", {})
                nearby_state = _infer_nearby_state(view, point, def_state, cached_apl)
                bals, exp_date, st = parse_tlv_string(line_text, default_state=nearby_state, state_prefix_map=pfx_map)
                ps_items = parse_ps_tags(line_text)
                if bals or ps_items:
                    is_nv = st in ("NV", "NZ")
                    row_parts = []
                    if bals:
                        row_parts.append(f"<div class='row'><span class='k'>State:</span> {html.escape(st or 'N/A')} &nbsp; <span class='k'>Exp:</span> {html.escape(exp_date or 'N/A')}</div>")
                        for (cat, subcat) in sorted(bals.keys()):
                            amt = bals[(cat, subcat)]
                            info = (
                                cached_apl.lookup_category(cat, subcat, is_nv_schema=is_nv, state=st or "", custom_overrides=custom_overrides)
                                if cached_apl
                                else resolve_category(cat, subcat, is_nv_schema=is_nv, state=st or "", custom_overrides=custom_overrides)
                            )
                            desc = html.escape(info.get("description", f"Category {cat}"))
                            uom = html.escape(info.get("uom", "EA"))
                            bal_str = html.escape(format_balance(amt, info.get("is_currency", False), uom))
                            row_parts.append(f"<div class='row'><span class='k'>{cat}/{subcat}</span> {desc}: <b>{bal_str}</b> {uom}</div>")
                    if ps_items:
                        if bals:
                            row_parts.append("<div class='row' style='margin-top:6px;'><span class='k'>Purchase Summary (PS047 / PS034):</span></div>")
                        for ps in ps_items:
                            apl_info = cached_apl.lookup_upc(ps.upc) if cached_apl else None
                            item_name = html.escape(apl_info.get("description", "")) if apl_info else ""
                            label = f"{html.escape(ps.upc)}" + (f" ({item_name})" if item_name else "")
                            if ps.tag_type == "PS047" and ps.nte_reduction > 0:
                                row_parts.append(
                                    f"<div class='row'><span class='k'>{ps.tag_type}</span> {label}: "
                                    f"Paid <b>${ps.paid_total:,.2f}</b> vs Orig ${ps.orig_total:,.2f} "
                                    f"(Qty {ps.approved_qty:g}, NTE -${ps.nte_reduction:,.2f})</div>"
                                )
                            else:
                                row_parts.append(
                                    f"<div class='row'><span class='k'>{ps.tag_type}</span> {label}: "
                                    f"<b>${ps.paid_total:,.2f}</b> (Qty {ps.approved_qty:g} @ ${ps.paid_unit_price:,.2f})</div>"
                                )
                    title = "Decoded E-WIC TLV Balances" if bals else "Decoded E-WIC Purchase Summary"
                    view.show_popup(
                        _build_hover_shell(title, "".join(row_parts)),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=560,
                    )
                    return

            # B. UPC lookup in Xml line item
            for m_upc in _UPC_AT_RE.finditer(line_text):
                if m_upc.start() <= rel_col <= m_upc.end():
                    upc_val = m_upc.group(1)
                    info = cached_apl.lookup_upc(upc_val) if cached_apl else None
                    if info:
                        rows = (
                            f"<div class='row'><span class='k'>UPC:</span> {html.escape(upc_val)}</div>"
                            f"<div class='row'><span class='k'>Item:</span> {html.escape(info.get('description', ''))}</div>"
                            f"<div class='row'><span class='k'>Category:</span> {html.escape(info.get('cat', ''))}/{html.escape(info.get('subcat', ''))} "
                            f"({html.escape(info.get('cat_desc', ''))}) [{html.escape(info.get('uom', 'EA'))}]</div>"
                        )
                    else:
                        rows = (
                            f"<div class='row'><span class='k'>UPC:</span> {html.escape(upc_val)}</div>"
                            "<div class='row'>No cached APL entry (load an APL catalog via Ctrl+Alt+W, L).</div>"
                        )
                    view.show_popup(
                        _build_hover_shell("E-WIC Item Lookup", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=460,
                    )
                    return

            # C. Response / Host Code
            for m_rc in _RCODE_AT_RE.finditer(line_text):
                if m_rc.start() <= rel_col <= m_rc.end():
                    tag_name = m_rc.group(1)
                    code_val = m_rc.group(2)
                    meaning = describe_response_code(code_val, is_host=(tag_name == "PAYHOSTCODE"))
                    rows = (
                        f"<div class='row'><span class='k'>{html.escape(tag_name)}:</span> <b>{html.escape(code_val)}</b></div>"
                        f"<div class='row'><span class='k'>Meaning:</span> {html.escape(meaning)}</div>"
                    )
                    view.show_popup(
                        _build_hover_shell("POS Response Code", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=420,
                    )
                    return

            # D. Referenced Receipt / XML / Config Artifact
            artifact_raw = _extract_referenced_artifact_path(line_text, rel_col)
            if artifact_raw:
                window = view.window()
                folders = window.folders() if window else []
                resolved = _resolve_existing_artifact_path(artifact_raw, view.file_name(), folders)
                if resolved and window:
                    encoded = quote(resolved, safe="")
                    bname = os.path.basename(resolved)
                    rows = (
                        f"<div class='row'><span class='k'>Artifact:</span> <b>{html.escape(bname)}</b></div>"
                        f"<div class='row'><span class='k'>Path:</span> <code>{html.escape(resolved)}</code></div>"
                        f"<div class='row'><a href='open:{encoded}'>Open {html.escape(bname)} in Sublime</a></div>"
                    )

                    def _on_nav_open(href):
                        if href.startswith("open:") and window:
                            target = unquote(href[5:])
                            if os.path.isfile(target):
                                window.open_file(target)

                    view.show_popup(
                        _build_hover_shell("Referenced Artifact", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=480,
                        on_navigate=_on_nav_open,
                    )
                    return
                else:
                    rows = (
                        f"<div class='row'><span class='k'>Artifact:</span> <code>{html.escape(artifact_raw)}</code></div>"
                        f"<div class='row'><span class='k'>Status:</span> Not found next to log or in workspace folders.</div>"
                    )
                    view.show_popup(
                        _build_hover_shell("Referenced Artifact", rows),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=440,
                    )
                    return
        except Exception as e:
            print(f"[RapscallionEWicParser] Error in on_hover: {e}")

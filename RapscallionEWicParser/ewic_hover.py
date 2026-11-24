"""Inline Hover Inspector for E-WIC POS logs and clickable line links in audit reports."""

import html
import re

import sublime
import sublime_plugin

from .apl_parser import get_cached_apl
from .ewic_core import parse_tlv_string, is_ewic_balance_line
from .usda_fallback import resolve_category, format_balance

SETTINGS_FILE = "RapscallionEWicParser.sublime-settings"

_UPC_AT_RE = re.compile(r"UPC=([^\s\"|>]+)")
_RCODE_AT_RE = re.compile(r"/(PAYRCODE|PAYHOSTCODE)=([^\s/\">]+)")
_LINE_BACKTICK_RE = re.compile(r"`(\d+)`")

_COMMON_POS_CODES = {
    "00": "Approved",
    "0": "Approved",
    "10": "Partial Approval",
    "AP": "Approved",
    "HR": "Host Reject / Declined",
    "ND": "Not Approved / Declined",
    "CA": "Cancelled / Aborted",
    "NR": "No Response from Host",
    "TO": "Host Timeout",
}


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

            # 1. Clickable Go to Line popup inside WIC report views
            if view.settings().get("is_ewic_report_view"):
                src_id = view.settings().get("ewic_source_view_id")
                if not src_id:
                    return
                line_reg = view.line(point)
                line_text = view.substr(line_reg)
                rel_col = point - line_reg.begin()
                for m in _LINE_BACKTICK_RE.finditer(line_text):
                    if m.start() <= rel_col <= m.end():
                        target_line = int(m.group(1))
                        body = f"<div class='row'><a class='jump' href='goto:{target_line}'>Jump to Log Line {target_line}</a></div>"
                        view.show_popup(
                            _build_hover_shell("E-WIC Report Navigation", body),
                            flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                            location=point,
                            max_width=360,
                            on_navigate=lambda href: href.startswith("goto:") and jump_to_log_line(window, src_id, int(href.split(":", 1)[1])),
                        )
                        return
                return

            # 2. Inline POS Log Hover Inspector
            if not _is_log_view(view):
                return

            line_reg = view.line(point)
            line_text = view.substr(line_reg)
            rel_col = point - line_reg.begin()
            cached_apl = get_cached_apl(window.id())

            # A. TLV balance line
            if is_ewic_balance_line(line_text) or "EA014" in line_text or "EA013" in line_text or "EA011" in line_text:
                def_state = settings.get("default_state", "NZ")
                pfx_map = settings.get("state_prefix_map", {})
                bals, exp_date, st = parse_tlv_string(line_text, default_state=def_state, state_prefix_map=pfx_map)
                if bals:
                    is_nv = st in ("NV", "NZ")
                    row_parts = [f"<div class='row'><span class='k'>State:</span> {html.escape(st or 'N/A')} &nbsp; <span class='k'>Exp:</span> {html.escape(exp_date or 'N/A')}</div>"]
                    for (cat, subcat) in sorted(bals.keys()):
                        amt = bals[(cat, subcat)]
                        info = cached_apl.lookup_category(cat, subcat, is_nv_schema=is_nv) if cached_apl else resolve_category(cat, subcat, is_nv_schema=is_nv)
                        desc = html.escape(info.get("description", f"Category {cat}"))
                        uom = html.escape(info.get("uom", "EA"))
                        bal_str = html.escape(format_balance(amt, info.get("is_currency", False), uom))
                        row_parts.append(f"<div class='row'><span class='k'>{cat}/{subcat}</span> {desc}: <b>{bal_str}</b> {uom}</div>")
                    view.show_popup(
                        _build_hover_shell("Decoded E-WIC TLV Balances", "".join(row_parts)),
                        flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                        location=point,
                        max_width=520,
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
                    meaning = _COMMON_POS_CODES.get(code_val.upper(), "Host-specific response code")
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
        except Exception as e:
            print(f"[RapscallionEWicParser] Error in on_hover: {e}")

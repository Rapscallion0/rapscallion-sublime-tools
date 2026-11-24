"""Sublime Text 4 Command Implementations for RapscallionEWicParser."""

import os
import re
import subprocess
import sys
import threading
from typing import Callable, List, Optional, Tuple

import sublime
import sublime_plugin

from .apl_parser import (
    APLDatabase,
    clear_apl_cache,
    discover_candidate_apls,
    get_cached_apl,
    set_cached_apl,
)
from .ewic_core import (
    LogAuditScanner,
    is_ewic_balance_line,
    parse_tlv_string,
    render_csv_report,
    render_json_report,
    render_markdown_report,
)
from .ewic_hover import jump_to_log_line
from .report_renderer import open_in_browser
from .usda_fallback import format_balance, resolve_category

SETTINGS_FILE = "RapscallionEWicParser.sublime-settings"
_LINE_NUM_RE = re.compile(r"`(\d+)`|\|\s*(\d+)\s*\|")


class _EwicProgressSpinner:
    """Non-blocking animated status bar spinner."""

    FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

    def __init__(self, view: Optional[sublime.View], message: str):
        self.view = view
        self.message = message
        self._running = False
        self._idx = 0

    def start(self):
        self._running = True
        self._tick()

    def _tick(self):
        if not self._running:
            return
        frame = self.FRAMES[self._idx % len(self.FRAMES)]
        self._idx += 1
        text = f"WIC: {frame} {self.message}"
        if self.view and self.view.is_valid():
            self.view.set_status("ewic_progress", text)
        else:
            sublime.status_message(text)
        sublime.set_timeout(self._tick, 100)

    def stop(self, final_msg: str = ""):
        self._running = False
        if self.view and self.view.is_valid():
            self.view.erase_status("ewic_progress")
        if final_msg:
            sublime.status_message(final_msg)


def get_plugin_setting(key: str, default=None):
    """Retrieve user setting with fallback."""
    settings = sublime.load_settings(SETTINGS_FILE)
    return settings.get(key, default)


def get_report_destination() -> str:
    """Resolve active destination: 'markdown', 'browser', or 'both'."""
    settings = sublime.load_settings(SETTINGS_FILE)
    dest = settings.get("report_destination", None)
    if dest in ("markdown", "browser", "both"):
        return dest
    if settings.get("auto_open_in_browser", False):
        return "both"
    legacy_mode = settings.get("report_view_mode", None)
    if legacy_mode in ("markdown", "browser", "both"):
        return legacy_mode
    return "markdown"


def browse_for_apl_file() -> Optional[str]:
    """Open a native Windows file dialog (runs off UI thread)."""
    if sys.platform == "win32":
        try:
            ps_script = (
                "[System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms') | Out-Null; "
                "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                "$d.Title = 'Select WIC APL File'; "
                "$d.Filter = 'APL Files (*.apl;*apl*.txt)|*.apl;*apl*.txt|All Files (*.*)|*.*'; "
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
            )
            res = subprocess.check_output(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                universal_newlines=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            if res and os.path.isfile(res):
                return os.path.normpath(res)
            return ""  # User cancelled Windows dialog explicitly
        except Exception as e:
            print(f"[RapscallionEWicParser] File dialog error: {e}")
    return None  # Dialog unsupported on macOS/Linux without tkinter


def _capture_view_source(view: sublime.View) -> Tuple[Optional[str], Optional[List[str]]]:
    """Capture disk path (for large clean files) or lines snapshot on UI thread."""
    file_name = view.file_name()
    if file_name and not view.is_dirty() and view.size() > 5 * 1024 * 1024 and os.path.isfile(file_name):
        return file_name, None
    return file_name, view.substr(sublime.Region(0, view.size())).splitlines()


def _load_lines_worker(disk_path: Optional[str], inline_lines: Optional[List[str]]) -> List[str]:
    if inline_lines is not None:
        return inline_lines
    if disk_path and os.path.isfile(disk_path):
        with open(disk_path, "r", encoding="latin1", errors="replace") as f:
            return f.read().splitlines()
    return []


class EwicAnalyzeTransactionByIdCommand(sublime_plugin.TextCommand):
    """Filter and audit a single E-WIC transaction by Invoice # / Sequence # / Auth ID."""

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window:
            return

        initial_val = ""
        sels = view.sel()
        if sels:
            if not sels[0].empty():
                sel_text = view.substr(sels[0]).strip()
                if len(sel_text) <= 40 and sel_text.replace("-", "").isalnum():
                    initial_val = sel_text
            else:
                word_reg = view.word(sels[0].b)
                word_text = view.substr(word_reg).strip()
                if len(word_text) <= 40 and word_text.replace("-", "").isalnum():
                    initial_val = word_text

        def on_invoice_entered(inv_str: str):
            inv_str = inv_str.strip()
            if not inv_str:
                return
            norm_inv = str(int(inv_str)) if inv_str.isdigit() else inv_str
            prompt_apl_selection(self.view, lambda apl_db: self._execute_audit(norm_inv, apl_db))

        window.show_input_panel("Enter Invoice # / Sequence # / Auth ID:", initial_val, on_invoice_entered, None, None)

    def _execute_audit(self, target_invoice: str, apl_db: Optional[APLDatabase]):
        view = self.view
        window = view.window()
        if not window:
            return

        disk_path, inline_lines = _capture_view_source(view)
        log_path = disk_path or view.name() or "Active Buffer"
        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        lookback = get_plugin_setting("correlation_lookback_lines", 1500)
        show_zeros = get_plugin_setting("show_zero_balance_items", True)
        highlight_ded = get_plugin_setting("highlight_deductions_in_markdown", True)
        apl_name = apl_db.file_name if apl_db else None

        spinner = _EwicProgressSpinner(view, f"Auditing transaction '{target_invoice}'...")
        spinner.start()

        def _worker():
            try:
                lines = _load_lines_worker(disk_path, inline_lines)
                scanner = LogAuditScanner(lines, default_state=def_state, state_prefix_map=pfx_map, lookback_limit=lookback)
                cycles = scanner.scan(target_invoice=target_invoice)

                if not cycles:
                    sublime.set_timeout(lambda: spinner.stop(), 0)
                    sublime.set_timeout(
                        lambda: sublime.error_message(
                            f"E-WIC Transaction matching '{target_invoice}' was not found in the active log buffer."
                        ),
                        0,
                    )
                    return

                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros)

                report_md, clip_table = render_markdown_report(
                    cycles,
                    log_path=log_path,
                    apl_name=apl_name,
                    show_zeros=show_zeros,
                    highlight_deductions=highlight_ded,
                    bank_name=scanner.bank_name,
                )

                def _done():
                    spinner.stop()
                    if window.is_valid():
                        display_audit_results(
                            window,
                            f"WIC Audit - Inv {target_invoice}",
                            report_md,
                            clip_table,
                            source_view=view,
                        )

                sublime.set_timeout(_done, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Audit failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"E-WIC Audit failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicAuditLogCommand(sublime_plugin.TextCommand):
    """Audit all E-WIC transactions in the active log buffer."""

    def run(self, edit):
        view = self.view
        prompt_apl_selection(view, lambda apl_db: self._execute_audit(apl_db))

    def _execute_audit(self, apl_db: Optional[APLDatabase]):
        view = self.view
        window = view.window()
        if not window:
            return

        disk_path, inline_lines = _capture_view_source(view)
        log_path = disk_path or view.name() or "Active Buffer"
        file_name = os.path.basename(view.file_name()) if view.file_name() else (view.name() or "Buffer")
        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        lookback = get_plugin_setting("correlation_lookback_lines", 1500)
        show_zeros = get_plugin_setting("show_zero_balance_items", True)
        highlight_ded = get_plugin_setting("highlight_deductions_in_markdown", True)
        apl_name = apl_db.file_name if apl_db else None

        spinner = _EwicProgressSpinner(view, "Auditing E-WIC transactions...")
        spinner.start()

        def _worker():
            try:
                lines = _load_lines_worker(disk_path, inline_lines)
                scanner = LogAuditScanner(lines, default_state=def_state, state_prefix_map=pfx_map, lookback_limit=lookback)
                cycles = scanner.scan()

                if not cycles:
                    sublime.set_timeout(lambda: spinner.stop(), 0)
                    sublime.set_timeout(
                        lambda: sublime.message_dialog("No E-WIC transactions discovered in the active log buffer."),
                        0,
                    )
                    return

                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros)

                report_md, clip_table = render_markdown_report(
                    cycles,
                    log_path=log_path,
                    apl_name=apl_name,
                    show_zeros=show_zeros,
                    highlight_deductions=highlight_ded,
                    bank_name=scanner.bank_name,
                )

                def _done():
                    spinner.stop()
                    if window.is_valid():
                        display_audit_results(
                            window,
                            f"WIC Audit - All ({file_name})",
                            report_md,
                            clip_table,
                            source_view=view,
                        )

                sublime.set_timeout(_done, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Log audit failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"E-WIC Audit failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicParseSelectionCommand(sublime_plugin.TextCommand):
    """Quick-decode cursor line/selection (or nearby balance tag) into a Markdown summary."""

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window:
            return

        text_to_parse = ""
        sels = view.sel()
        if sels and not sels[0].empty():
            text_to_parse = view.substr(sels[0])
        elif sels:
            pt = sels[0].b
            text_to_parse = view.substr(view.line(pt))
            if not is_ewic_balance_line(text_to_parse) and "EA" not in text_to_parse:
                # Look +-5 lines nearby in case cursor sits on a PAY Response line
                row, _ = view.rowcol(pt)
                for offset in (-1, 1, -2, 2, -3, 3, -4, 4, -5, 5):
                    cand_row = max(0, row + offset)
                    cand_pt = view.text_point(cand_row, 0)
                    cand_line = view.substr(view.line(cand_pt))
                    if is_ewic_balance_line(cand_line):
                        text_to_parse = cand_line
                        break

        if not text_to_parse or ("EA" not in text_to_parse and "PS047" not in text_to_parse):
            sublime.status_message("No EA TLV balance tag found in selection or nearby lines.")
            return

        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        show_zeros = get_plugin_setting("show_zero_balance_items", True)
        cached_apl = get_cached_apl(window.id())

        balances, exp_date, state = parse_tlv_string(text_to_parse, default_state=def_state, state_prefix_map=pfx_map)
        if not balances:
            sublime.status_message("Could not extract any EA benefit balance tags.")
            return

        is_nv_schema = state in ("NV", "NZ")
        lines = [
            "# Quick TLV Benefit Balance Breakdown",
            "",
            f"- **State / Schema**: `{state}`",
            f"- **Benefit Expiration**: `{exp_date or 'N/A'}`",
            f"- **APL Reference**: `{cached_apl.file_name if cached_apl else 'Standard USDA Fallback'}`",
            "",
            "| Cat/Sub | Description | Balance | UOM |",
            "| :---: | :--- | :---: | :---: |",
        ]
        clip_rows = ["| Cat/Sub | Description | Balance | UOM |", "| :---: | :--- | :---: | :---: |"]

        for cat, subcat in sorted(balances.keys()):
            amount = balances[(cat, subcat)]
            if not show_zeros and amount == 0:
                continue
            if cached_apl:
                info = cached_apl.lookup_category(cat, subcat, is_nv_schema=is_nv_schema)
            else:
                info = resolve_category(cat, subcat, is_nv_schema=is_nv_schema)

            desc = info.get("description", f"Category {cat}")
            uom = info.get("uom", "EA")
            is_curr = info.get("is_currency", False) or uom == "$$$"
            bal_str = format_balance(amount, is_curr, uom)

            row_str = f"| {cat}/{subcat} | {desc} | {bal_str} | {uom} |"
            lines.append(row_str)
            clip_rows.append(row_str)

        full_md = "\n".join(lines)
        clip_table = "\n".join(clip_rows) + "\n"
        display_audit_results(window, "WIC Quick TLV Breakdown", full_md, clip_table, source_view=view)


class EwicJumpToTransactionCommand(sublime_plugin.TextCommand):
    """Quick-Pick navigator listing all E-WIC transactions in the open log."""

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window:
            return

        disk_path, inline_lines = _capture_view_source(view)
        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        lookback = get_plugin_setting("correlation_lookback_lines", 1500)

        spinner = _EwicProgressSpinner(view, "Indexing E-WIC transactions...")
        spinner.start()

        def _worker():
            try:
                lines = _load_lines_worker(disk_path, inline_lines)
                scanner = LogAuditScanner(lines, default_state=def_state, state_prefix_map=pfx_map, lookback_limit=lookback)
                cycles = scanner.scan()

                def _show():
                    spinner.stop()
                    if not view.is_valid() or not window.is_valid():
                        return
                    if not cycles:
                        sublime.status_message("Rapscallion WIC: No E-WIC transactions found.")
                        return

                    items = []
                    target_lines = []
                    for c in cycles:
                        ln = c.settlement_line or c.inquiry_line or 1
                        target_lines.append(ln)
                        label = f"Inq #{c.sequence_no or c.invoice_id}" if c.is_inquiry_only else f"Inv #{c.invoice_id}"
                        items.append([
                            f"{label}  [{c.status}]  Paid: ${c.wic_amount:,.2f}",
                            f"Auth: {c.auth_id or 'N/A'} | Seq: {c.sequence_no or 'N/A'} | State: {c.state} | Bank: {c.bank_name} | Line {ln}",
                        ])

                    orig_sels = [sublime.Region(r.a, r.b) for r in view.sel()]
                    orig_vp = view.viewport_position()

                    def _jump(idx, preview=False):
                        if idx < 0:
                            if preview:
                                return
                            view.sel().clear()
                            for r in orig_sels:
                                view.sel().add(r)
                            view.set_viewport_position(orig_vp, False)
                            return
                        pt = view.text_point(max(0, target_lines[idx] - 1), 0)
                        view.sel().clear()
                        view.sel().add(sublime.Region(pt, pt))
                        view.show_at_center(pt)

                    window.show_quick_panel(
                        items,
                        lambda idx: _jump(idx, preview=False),
                        on_highlight=lambda idx: _jump(idx, preview=True),
                    )

                sublime.set_timeout(_show, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Jump scan failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"E-WIC Scan failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicJumpToReportLineCommand(sublime_plugin.TextCommand):
    """Jumps from a line number inside a WIC report back to the source log line."""

    def is_enabled(self):
        return bool(self.view and self.view.settings().get("is_ewic_report_view"))

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window:
            return
        src_id = view.settings().get("ewic_source_view_id")
        if not src_id:
            sublime.status_message("Rapscallion WIC: No linked source log view.")
            return
        sels = view.sel()
        if not sels:
            return
        line_text = view.substr(view.line(sels[0].b))
        m = _LINE_NUM_RE.search(line_text)
        if not m:
            sublime.status_message("Rapscallion WIC: No log line reference on current row.")
            return
        line_num = int(m.group(1) or m.group(2))
        jump_to_log_line(window, src_id, line_num)


class EwicExportReportCommand(sublime_plugin.TextCommand):
    """Exports audited E-WIC transactions from the active log into CSV or JSON."""

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window:
            return

        opts = [
            ["Export Audit as CSV", "Flat table of transactions and balance deductions"],
            ["Export Audit as JSON", "Structured JSON payload including items and balances"],
        ]

        def _on_fmt(idx):
            if idx < 0:
                return
            fmt = "csv" if idx == 0 else "json"
            prompt_apl_selection(view, lambda apl_db: self._export_async(apl_db, fmt))

        window.show_quick_panel(opts, _on_fmt)

    def _export_async(self, apl_db: Optional[APLDatabase], fmt: str):
        view = self.view
        window = view.window()
        if not window:
            return
        disk_path, inline_lines = _capture_view_source(view)
        log_path = disk_path or view.name() or "Active Buffer"
        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        lookback = get_plugin_setting("correlation_lookback_lines", 1500)
        show_zeros = get_plugin_setting("show_zero_balance_items", True)

        spinner = _EwicProgressSpinner(view, f"Exporting E-WIC audit as {fmt.upper()}...")
        spinner.start()

        def _worker():
            try:
                lines = _load_lines_worker(disk_path, inline_lines)
                scanner = LogAuditScanner(lines, default_state=def_state, state_prefix_map=pfx_map, lookback_limit=lookback)
                cycles = scanner.scan()
                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros)
                output = render_csv_report(cycles) if fmt == "csv" else render_json_report(cycles, log_path=log_path)

                def _open():
                    spinner.stop()
                    if not window.is_valid():
                        return
                    out_view = window.new_file()
                    out_view.set_scratch(True)
                    base = os.path.splitext(os.path.basename(log_path))[0] if log_path else "Buffer"
                    out_view.set_name(f"WIC Audit - {base}.{fmt}")
                    if fmt == "json":
                        out_view.assign_syntax("Packages/JSON/JSON.sublime-syntax")
                    out_view.run_command("append", {"characters": output})
                    out_view.show(0)

                sublime.set_timeout(_open, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Export failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Export failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicClearAplCacheCommand(sublime_plugin.WindowCommand):
    """Reset window session-cached APL data."""

    def run(self):
        clear_apl_cache(self.window.id())
        sublime.status_message("Rapscallion WIC: Active APL cache cleared.")


class EwicLoadAplFileCommand(sublime_plugin.WindowCommand):
    """Explicitly select and load an APL catalog file into the window cache."""

    def run(self):
        view = self.window.active_view()

        def on_loaded(apl_db: Optional[APLDatabase]):
            if apl_db:
                sublime.message_dialog(
                    f"Successfully loaded APL catalog:\n\n"
                    f"File: {apl_db.file_name}\n"
                    f"Items: {apl_db.unique_upc_count:,} unique UPC entries\n"
                    f"Categories: {len(apl_db.cat_map)} categories"
                )

        if view:
            prompt_apl_selection(view, on_loaded)
        else:
            _prompt_apl_for_window(self.window, None, on_loaded)


def _is_valid_report_view(view: Optional[sublime.View]) -> bool:
    """Determine whether the given view is a generated WIC audit report."""
    if not view or not view.is_valid():
        return False
    if view.settings().get("is_ewic_report_view"):
        return True
    vname = view.name()
    if vname and ("WIC Audit" in vname or "WIC Quick" in vname or "TLV Breakdown" in vname):
        return True
    header = view.substr(sublime.Region(0, min(view.size(), 500)))
    if any(k in header for k in (
        "E-WIC Transaction Audit Report",
        "# Quick TLV Benefit Balance Breakdown",
        "## Scanned Basket Items",
        "## Balance Reconciliation Table",
    )):
        return True
    return False


class EwicViewReportInBrowserCommand(sublime_plugin.TextCommand):
    """Render the active Markdown report in the system default web browser."""

    def is_visible(self) -> bool:
        return _is_valid_report_view(self.view)

    def is_enabled(self) -> bool:
        return self.is_visible()

    def run(self, edit):
        view = self.view
        content = view.substr(sublime.Region(0, view.size()))
        if not content.strip():
            sublime.status_message("Buffer is empty.")
            return

        title = view.name() or "WIC Audit Report"
        try:
            path = open_in_browser(content, title=title)
            sublime.status_message(f"Opened report in browser: {os.path.basename(path)}")
        except Exception as e:
            print(f"[RapscallionEWicParser] Failed to open report in browser: {e}")
            sublime.error_message(f"Failed to open report in browser:\n{e}")


DESTINATION_OPTIONS = [
    {
        "id": "markdown",
        "title": "Markdown Only (Sublime Tab)",
        "desc": "Open report as a Markdown scratch view in Sublime Text (Default)",
    },
    {
        "id": "browser",
        "title": "Web Browser Only (External HTML)",
        "desc": "Launch the report in your system default web browser (no Sublime tab created)",
    },
    {
        "id": "both",
        "title": "Both (Sublime Tab & Web Browser)",
        "desc": "Open in a Sublime Text Markdown tab AND launch in your default web browser",
    },
]


class EwicSetReportDestinationCommand(sublime_plugin.WindowCommand):
    """Interactive Quick Panel to set report output destination."""

    def run(self):
        current_dest = get_report_destination()
        items = []
        selected_idx = 0
        for idx, opt in enumerate(DESTINATION_OPTIONS):
            is_cur = opt["id"] == current_dest
            if is_cur:
                selected_idx = idx
            prefix = "✓ " if is_cur else "   "
            items.append([f"{prefix}{opt['title']}", opt["desc"]])

        def on_select(idx: int):
            if idx < 0:
                return
            chosen = DESTINATION_OPTIONS[idx]["id"]
            settings = sublime.load_settings(SETTINGS_FILE)
            settings.set("report_destination", chosen)
            sublime.save_settings(SETTINGS_FILE)
            sublime.status_message(f"WIC Report Destination set to: {DESTINATION_OPTIONS[idx]['title']}")

        self.window.show_quick_panel(items, on_select, selected_index=selected_idx)


def prompt_apl_selection(view: sublime.View, on_selected: Callable[[Optional[APLDatabase]], None]):
    window = view.window() if view else None
    if not window:
        on_selected(None)
        return
    _prompt_apl_for_window(window, view.file_name(), on_selected)


def _prompt_apl_for_window(
    window: sublime.Window,
    active_path: Optional[str],
    on_selected: Callable[[Optional[APLDatabase]], None],
):
    project_folders = window.folders()
    cached_apl = get_cached_apl(window.id())

    def _discover_bg():
        candidates = discover_candidate_apls(active_path, project_folders)

        def _show_panel():
            if not window.is_valid():
                return
            menu_items: List[Tuple[List[str], Callable[[], None]]] = []
            cached_norm = (
                os.path.normcase(os.path.abspath(cached_apl.file_path)) if cached_apl else ""
            )

            if cached_apl:
                menu_items.append((
                    [
                        f"Use Active APL ({cached_apl.file_name})",
                        f"Currently loaded session catalog ({cached_apl.unique_upc_count:,} unique UPC items)",
                    ],
                    lambda: on_selected(cached_apl),
                ))

            for c_path in candidates:
                if cached_norm and os.path.normcase(os.path.abspath(c_path)) == cached_norm:
                    continue
                fname = os.path.basename(c_path)
                menu_items.append((
                    [f"Load {fname}", c_path],
                    lambda p=c_path: _load_and_proceed(window, p, on_selected),
                ))

            menu_items.append((
                ["Browse for file...", "Locate an APL catalog file (*.apl, *.txt)"],
                lambda: _browse_and_proceed(window, active_path, on_selected),
            ))

            menu_items.append((
                ["Proceed without APL (Use Standard USDA Fallback)", "Resolve standard categories (01 Formula, 02 Cheese, 05 Cereal, 19 Whole Grains...)"],
                lambda: on_selected(None),
            ))

            quick_panel_items = [item[0] for item in menu_items]

            def on_done(idx: int):
                if idx == -1:
                    return
                menu_items[idx][1]()

            window.show_quick_panel(quick_panel_items, on_done)

        sublime.set_timeout(_show_panel, 0)

    threading.Thread(target=_discover_bg, daemon=True).start()


def _load_and_proceed(window: sublime.Window, file_path: str, callback: Callable[[Optional[APLDatabase]], None]):
    """Load an APL file asynchronously into window cache and proceed."""
    sublime.status_message(f"Loading APL catalog: {os.path.basename(file_path)}...")

    def _worker():
        try:
            db = APLDatabase(file_path)

            def _done():
                set_cached_apl(window.id(), db)
                sublime.status_message(f"APL loaded: {db.unique_upc_count:,} unique UPC items indexed.")
                callback(db)

            sublime.set_timeout(_done, 0)
        except Exception as e:
            err = str(e)
            print(f"[RapscallionEWicParser] Failed to parse APL file: {err}")
            sublime.set_timeout(lambda: sublime.error_message(f"Failed to parse APL file:\n{err}"), 0)
            sublime.set_timeout(lambda: callback(None), 0)

    threading.Thread(target=_worker, daemon=True).start()


def _browse_and_proceed(
    window: sublime.Window,
    active_path: Optional[str],
    callback: Callable[[Optional[APLDatabase]], None],
):
    """Open native file dialog (or path input panel on macOS/Linux) asynchronously."""
    def _worker():
        selected = browse_for_apl_file()

        def _handle():
            if not window.is_valid():
                return
            if selected:
                _load_and_proceed(window, selected, callback)
            elif selected == "":
                # User cancelled Windows dialog
                _prompt_apl_for_window(window, active_path, callback)
            else:
                # Non-Windows fallback: prompt cleanly for file path instead of looping
                def _on_path(p):
                    p_clean = p.strip().strip('"').strip("'")
                    if p_clean and os.path.isfile(p_clean):
                        _load_and_proceed(window, p_clean, callback)
                    elif p_clean:
                        sublime.error_message(f"APL file not found:\n{p_clean}")

                window.show_input_panel("Enter APL File Path (*.apl / *.txt):", "", _on_path, None, None)

        sublime.set_timeout(_handle, 0)

    threading.Thread(target=_worker, daemon=True).start()


def _create_markdown_view(
    window: sublime.Window,
    tab_title: str,
    markdown_content: str,
    group: int = -1,
    source_view: Optional[sublime.View] = None,
) -> sublime.View:
    """Create and populate a tagged Markdown scratch report view scrolled to top."""
    report_view = window.new_file()
    report_view.set_scratch(True)
    report_view.set_name(tab_title)
    report_view.settings().set("is_ewic_report_view", True)
    if source_view and source_view.is_valid():
        report_view.settings().set("ewic_source_view_id", source_view.id())
    report_view.assign_syntax("Packages/Markdown/Markdown.sublime-syntax")
    report_view.run_command("append", {"characters": markdown_content})
    report_view.sel().clear()
    report_view.sel().add(sublime.Region(0, 0))
    report_view.set_viewport_position((0.0, 0.0), False)
    if group >= 0 and group < window.num_groups():
        window.set_view_index(report_view, group, 0)
    return report_view


def display_audit_results(
    window: sublime.Window,
    tab_title: str,
    markdown_content: str,
    clipboard_table: str,
    source_view: Optional[sublime.View] = None,
) -> None:
    """Render markdown report according to report_destination & manage clipboard export."""
    dest = get_report_destination()

    if dest in ("markdown", "both"):
        _create_markdown_view(window, tab_title, markdown_content, source_view=source_view)

    if dest in ("browser", "both"):
        try:
            open_in_browser(markdown_content, title=tab_title)
        except Exception as e:
            print(f"[RapscallionEWicParser] Browser launch failed: {e}")
            sublime.error_message(f"Failed to open report in browser: {e}")

    auto_copy = get_plugin_setting("auto_copy_to_clipboard", True)
    if auto_copy and clipboard_table:
        sublime.set_clipboard(clipboard_table)

    if dest == "browser":
        status_msg = "WIC audit report opened in browser"
    elif dest == "both":
        status_msg = "WIC audit report opened in editor and browser"
    else:
        status_msg = "WIC audit report generated in editor"

    if auto_copy and clipboard_table:
        status_msg += " (balance table copied to clipboard)"
    sublime.status_message(status_msg)


class EwicWindowCleanupListener(sublime_plugin.EventListener):
    """Evicts window APL cache entries when a Sublime window closes."""

    def on_pre_close_window(self, window):
        try:
            if window:
                clear_apl_cache(window.id())
        except Exception as e:
            print(f"[RapscallionEWicParser] Error clearing window APL cache: {e}")

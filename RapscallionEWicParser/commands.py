"""Sublime Text 4 Command Implementations for RapscallionEWicParser."""

import html
import os
import re
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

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
    EWICTransactionCycle,
    LogAuditScanner,
    audit_log_files,
    extract_timestamp,
    find_cycle_at_line,
    filter_cycles,
    infer_state_from_lines,
    is_ewic_balance_line,
    parse_ps_tags,
    parse_tlv_string,
    render_batch_csv_report,
    render_batch_json_report,
    render_batch_markdown_report,
    render_csv_report,
    render_items_csv_report,
    render_json_report,
    render_markdown_report,
    render_tlv_diff_report,
    render_transaction_order_report,
)
from .ewic_hover import _is_log_view, jump_to_log_line
from .report_renderer import markdown_to_standalone_html, open_in_browser
from .usda_fallback import format_balance, resolve_category

SETTINGS_FILE = "RapscallionEWicParser.sublime-settings"
_BACKTICK_INT_RE = re.compile(r"^`(\d+)`$")
_REPORT_TX_HDR_RE = re.compile(r"^##\s+Transaction\s+(\d+):\s*(.+)$")
_REPORT_ISSUE_LINE_RE = re.compile(
    r"(?:\*\*(?:Discrepancy|Expiration|Continuity|Reconciliation) Warning\*\*:|"
    r"^-\s+\*\*Status\*\*:\s+`(?:DECLINED|CANCELLED|OFFLINE|VOID / REVERSAL)`)"
)

_REPORT_SESSION_CACHE: Dict[int, Dict[str, Any]] = {}
_REPORT_PHANTOM_SETS: Dict[int, Any] = {}
_SYNC_TIMERS: Dict[int, int] = {}


def _extract_report_table_log_line(line_text: str) -> Optional[int]:
    """Extract a log line number from column 1 (Trace Line) or column 2 (Basket Log Line) of a Markdown table row."""
    stripped = line_text.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    cells = [c.strip() for c in stripped[1:-1].split("|")]
    for col_idx in (0, 1):
        if col_idx < len(cells):
            m = _BACKTICK_INT_RE.match(cells[col_idx])
            if m:
                return int(m.group(1))
    return None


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


def browse_for_folder() -> Optional[str]:
    """Open a native Windows FolderBrowserDialog (runs off UI thread)."""
    if sys.platform == "win32":
        try:
            ps_script = (
                "[System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms') | Out-Null; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "$d.Description = 'Select Folder Containing POS Log Files (*.sls / *.sl4)'; "
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
            )
            res = subprocess.check_output(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                universal_newlines=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            if res and os.path.isdir(res):
                return os.path.normpath(res)
            return ""
        except Exception as e:
            print(f"[RapscallionEWicParser] Folder dialog error: {e}")
    return None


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


def browse_for_save_file(default_name: str, ext: str) -> Optional[str]:
    """Open a native Windows SaveFileDialog (runs off UI thread)."""
    if sys.platform == "win32":
        try:
            safe_name = default_name.replace("'", "''")
            safe_ext = ext.lstrip(".").lower()
            ps_script = (
                "[System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms') | Out-Null; "
                "$d = New-Object System.Windows.Forms.SaveFileDialog; "
                "$d.Title = 'Save E-WIC Audit Export'; "
                f"$d.FileName = '{safe_name}'; "
                f"$d.Filter = '{safe_ext.upper()} Files (*.{safe_ext})|*.{safe_ext}|All Files (*.*)|*.*'; "
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
            )
            res = subprocess.check_output(
                ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
                universal_newlines=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).strip()
            return os.path.normpath(res) if res else ""
        except Exception as e:
            print(f"[RapscallionEWicParser] Save dialog error: {e}")
    return None


def _extract_filename_date(path_str: Optional[str]) -> str:
    if not path_str:
        return ""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(path_str))
    return m.group(1) if m else ""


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
            lines = f.read().splitlines()
        if lines:
            if lines[0].startswith("\ufeff"):
                lines[0] = lines[0][1:]
            elif lines[0].startswith("\xef\xbb\xbf"):
                lines[0] = lines[0][3:]
        return lines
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
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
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

                ref_date = _extract_filename_date(log_path)
                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros, custom_overrides=custom_overrides, ref_date=ref_date)

                sanity_mode = get_plugin_setting("report_sanity_check_mode", "variance_only")
                report_md, clip_table = render_markdown_report(
                    cycles,
                    log_path=log_path,
                    apl_name=apl_name,
                    show_zeros=show_zeros,
                    highlight_deductions=highlight_ded,
                    bank_name=scanner.bank_name,
                    sanity_check_mode=sanity_mode,
                )
                tab_title = f"WIC Audit - Inv {target_invoice}"
                session_data = {
                    "cycles": cycles,
                    "filtered_cycles": list(cycles),
                    "log_path": log_path,
                    "apl_name": apl_name,
                    "bank_name": scanner.bank_name,
                    "show_zeros": show_zeros,
                    "highlight_ded": highlight_ded,
                    "sanity_mode": sanity_mode,
                    "source_view_id": view.id(),
                    "tab_title": tab_title,
                    "active_filter": {"kind": "all"},
                    "pinned_tlv_a": None,
                }

                def _done():
                    spinner.stop()
                    if window.is_valid():
                        display_audit_results(
                            window,
                            tab_title,
                            report_md,
                            clip_table,
                            source_view=view,
                            session_data=session_data,
                        )

                sublime.set_timeout(_done, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Audit failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"E-WIC Audit failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicAuditTransactionAtCursorCommand(sublime_plugin.TextCommand):
    """Identify and audit the E-WIC transaction cycle enclosing the current cursor line."""

    def run(self, edit):
        view = self.view
        sels = view.sel()
        if not sels:
            return
        cursor_row, _ = view.rowcol(sels[0].b)
        cursor_line = cursor_row + 1
        prompt_apl_selection(view, lambda apl_db: self._execute_audit(cursor_line, apl_db))

    def _execute_audit(self, cursor_line: int, apl_db: Optional[APLDatabase]):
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
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
        apl_name = apl_db.file_name if apl_db else None

        spinner = _EwicProgressSpinner(view, f"Auditing transaction near line {cursor_line}...")
        spinner.start()

        def _worker():
            try:
                lines = _load_lines_worker(disk_path, inline_lines)
                scanner = LogAuditScanner(lines, default_state=def_state, state_prefix_map=pfx_map, lookback_limit=lookback)
                cycles = scanner.scan()
                match_cycle = find_cycle_at_line(cycles, cursor_line)

                if not match_cycle:
                    sublime.set_timeout(lambda: spinner.stop(f"Rapscallion WIC: No E-WIC transaction found near line {cursor_line}."), 0)
                    return

                ref_date = _extract_filename_date(log_path)
                match_cycle.reconcile(apl_db, show_zeros=show_zeros, custom_overrides=custom_overrides, ref_date=ref_date)

                sanity_mode = get_plugin_setting("report_sanity_check_mode", "variance_only")
                report_md, clip_table = render_markdown_report(
                    [match_cycle],
                    log_path=log_path,
                    apl_name=apl_name,
                    show_zeros=show_zeros,
                    highlight_deductions=highlight_ded,
                    bank_name=scanner.bank_name,
                    sanity_check_mode=sanity_mode,
                )
                label = f"Seq {match_cycle.sequence_no or match_cycle.invoice_id}" if match_cycle.is_inquiry_only else f"Inv {match_cycle.invoice_id}"
                tab_title = f"WIC Audit - {label}"
                session_data = {
                    "cycles": [match_cycle],
                    "filtered_cycles": [match_cycle],
                    "log_path": log_path,
                    "apl_name": apl_name,
                    "bank_name": scanner.bank_name,
                    "show_zeros": show_zeros,
                    "highlight_ded": highlight_ded,
                    "sanity_mode": sanity_mode,
                    "source_view_id": view.id(),
                    "tab_title": tab_title,
                    "active_filter": {"kind": "all"},
                    "pinned_tlv_a": None,
                }

                def _done():
                    spinner.stop()
                    if window.is_valid():
                        display_audit_results(
                            window,
                            tab_title,
                            report_md,
                            clip_table,
                            source_view=view,
                            session_data=session_data,
                        )

                sublime.set_timeout(_done, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Cursor audit failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"E-WIC Cursor Audit failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicAuditTransactionOrderCommand(sublime_plugin.TextCommand):
    """Generate a chronological multi-lane Log Event Trace across all E-WIC cycles."""

    def run(self, edit):
        view = self.view
        prompt_apl_selection(view, lambda apl_db: self._execute_trace(apl_db))

    def _execute_trace(self, apl_db: Optional[APLDatabase]):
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
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
        apl_name = apl_db.file_name if apl_db else None

        spinner = _EwicProgressSpinner(view, "Building chronological E-WIC log trace...")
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

                ref_date = _extract_filename_date(log_path)
                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros, custom_overrides=custom_overrides, ref_date=ref_date)

                report_md, clip_table = render_transaction_order_report(
                    cycles,
                    log_path=log_path,
                    apl_name=apl_name,
                    bank_name=scanner.bank_name,
                )

                def _done():
                    spinner.stop()
                    if window.is_valid():
                        display_audit_results(
                            window,
                            f"WIC Log Trace - {file_name}",
                            report_md,
                            clip_table,
                            source_view=view,
                        )

                sublime.set_timeout(_done, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Log trace failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"E-WIC Log Trace failed:\n{err_msg}"), 0)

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
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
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

                ref_date = _extract_filename_date(log_path)
                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros, custom_overrides=custom_overrides, ref_date=ref_date)

                sanity_mode = get_plugin_setting("report_sanity_check_mode", "variance_only")
                report_md, clip_table = render_markdown_report(
                    cycles,
                    log_path=log_path,
                    apl_name=apl_name,
                    show_zeros=show_zeros,
                    highlight_deductions=highlight_ded,
                    bank_name=scanner.bank_name,
                    sanity_check_mode=sanity_mode,
                )
                tab_title = f"WIC Audit - All ({file_name})"
                session_data = {
                    "cycles": cycles,
                    "filtered_cycles": list(cycles),
                    "log_path": log_path,
                    "apl_name": apl_name,
                    "bank_name": scanner.bank_name,
                    "show_zeros": show_zeros,
                    "highlight_ded": highlight_ded,
                    "sanity_mode": sanity_mode,
                    "source_view_id": view.id(),
                    "tab_title": tab_title,
                    "active_filter": {"kind": "all"},
                    "pinned_tlv_a": None,
                }

                def _done():
                    spinner.stop()
                    if window.is_valid():
                        display_audit_results(
                            window,
                            tab_title,
                            report_md,
                            clip_table,
                            source_view=view,
                            session_data=session_data,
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
        cursor_pt = 0
        sels = view.sel()
        if sels and not sels[0].empty():
            text_to_parse = view.substr(sels[0])
            cursor_pt = sels[0].b
        elif sels:
            pt = sels[0].b
            cursor_pt = pt
            text_to_parse = view.substr(view.line(pt))
            if (
                not is_ewic_balance_line(text_to_parse)
                and "EA" not in text_to_parse
                and "PS047" not in text_to_parse
                and "PS034" not in text_to_parse
            ):
                # Look +-5 lines nearby in case cursor sits on a PAY Response line
                row, _ = view.rowcol(pt)
                for offset in (-1, 1, -2, 2, -3, 3, -4, 4, -5, 5):
                    cand_row = max(0, row + offset)
                    cand_pt = view.text_point(cand_row, 0)
                    cand_line = view.substr(view.line(cand_pt))
                    if is_ewic_balance_line(cand_line) or "PS047" in cand_line or "PS034" in cand_line:
                        text_to_parse = cand_line
                        break

        if not text_to_parse or (
            "EA" not in text_to_parse
            and "PS047" not in text_to_parse
            and "PS034" not in text_to_parse
        ):
            sublime.status_message("No EA / PS047 / PS034 TLV tag found in selection or nearby lines.")
            return

        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        show_zeros = get_plugin_setting("show_zero_balance_items", True)
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
        cached_apl = get_cached_apl(window.id())

        # Infer state from ±60 surrounding log lines when selection omits /PAYWICSTATE=
        row, _ = view.rowcol(cursor_pt)
        start_r = max(0, row - 60)
        start_pt = view.text_point(start_r, 0)
        end_pt = view.full_line(view.text_point(row + 60, 0)).end()
        nearby_lines = view.substr(sublime.Region(start_pt, end_pt)).splitlines()
        nearby_state = infer_state_from_lines(nearby_lines, row - start_r, radius=60, fallback_state=def_state)

        balances, exp_date, state = parse_tlv_string(text_to_parse, default_state=nearby_state, state_prefix_map=pfx_map)
        ps_items = parse_ps_tags(text_to_parse)
        if not balances and not ps_items:
            sublime.status_message("Could not extract any EA or PS047/PS034 TLV tags.")
            return

        is_nv_schema = state in ("NV", "NZ")
        lines = [
            "# Quick TLV Benefit Balance Breakdown",
            "",
            f"- **State / Schema**: `{state}`",
            f"- **Benefit Expiration**: `{exp_date or 'N/A'}`",
            f"- **APL Reference**: `{cached_apl.file_name if cached_apl else 'Standard USDA Fallback'}`",
            "",
        ]
        clip_rows: List[str] = []

        if balances:
            lines.extend([
                "| Cat/Sub | Description | Balance | UOM |",
                "| :---: | :--- | :---: | :---: |",
            ])
            clip_rows.extend(["| Cat/Sub | Description | Balance | UOM |", "| :---: | :--- | :---: | :---: |"])

            for cat, subcat in sorted(balances.keys()):
                amount = balances[(cat, subcat)]
                if not show_zeros and amount == 0:
                    continue
                if cached_apl:
                    info = cached_apl.lookup_category(
                        cat,
                        subcat,
                        is_nv_schema=is_nv_schema,
                        state=state or "",
                        custom_overrides=custom_overrides,
                    )
                else:
                    info = resolve_category(
                        cat,
                        subcat,
                        is_nv_schema=is_nv_schema,
                        state=state or "",
                        custom_overrides=custom_overrides,
                    )

                desc = info.get("description", f"Category {cat}")
                uom = info.get("uom", "EA")
                is_curr = info.get("is_currency", False) or uom == "$$$"
                bal_str = format_balance(amount, is_curr, uom)

                row_str = f"| {cat}/{subcat} | {desc} | {bal_str} | {uom} |"
                lines.append(row_str)
                clip_rows.append(row_str)
            lines.append("")

        if ps_items:
            lines.extend([
                "## Purchase Summary (PS047 / PS034)",
                "",
                "| Tag | UPC / PLU | Description | Qty | Paid | Orig | NTE Adj |",
                "| :---: | :--- | :--- | :---: | :---: | :---: | :---: |",
            ])
            for ps in ps_items:
                apl_info = cached_apl.lookup_upc(ps.upc) if cached_apl else None
                item_desc = apl_info.get("description", "-") if apl_info else "-"
                nte_str = f"-${ps.nte_reduction:,.2f}" if ps.nte_reduction > 0 else "-"
                lines.append(
                    f"| {ps.tag_type} | `{ps.upc}` | {item_desc} | {ps.approved_qty:g} | "
                    f"${ps.paid_total:,.2f} | ${ps.orig_total:,.2f} | {nte_str} |"
                )
            lines.append("")

        full_md = "\n".join(lines)
        clip_table = ("\n".join(clip_rows) + "\n") if clip_rows else ""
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
                        ts = ""
                        for ev in reversed(c.events):
                            if ev.timestamp:
                                ts = ev.timestamp
                                break
                        flags = []
                        if c.log_channel_id:
                            flags.append(f"Lane {c.log_channel_id}")
                        if not c.is_inquiry_only:
                            flags.append(f"{len(c.items)} item(s)")
                        if c.nte_savings > 0:
                            flags.append(f"NTE -${c.nte_savings:,.2f}")
                        if c.is_reversed:
                            flags.append("Reversed")
                        if c.discrepancy_note or c.expiration_warning:
                            flags.append("⚠ Warning")
                        flag_str = ("  [" + " · ".join(flags) + "]") if flags else ""
                        ts_part = f"{ts} | " if ts else ""
                        items.append([
                            f"{label}  [{c.status}]  Paid: ${c.wic_amount:,.2f}{flag_str}",
                            f"{ts_part}Auth: {c.auth_id or 'N/A'} | Seq: {c.sequence_no or 'N/A'} | State: {c.state} | Bank: {c.bank_name} | Line {ln}",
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
        line_num = _extract_report_table_log_line(line_text)
        if line_num is None:
            sublime.status_message("Rapscallion WIC: No log line reference on current row.")
            return
        jump_to_log_line(window, src_id, line_num)


class EwicExportReportCommand(sublime_plugin.TextCommand):
    """Exports audited E-WIC transactions into CSV, JSON, HTML, or Markdown (Tab or File)."""

    _FORMATS = [
        ("csv_bal", "csv", "Export CSV — Balance Reconciliation", "Flat table of transactions, codes, and category balance deductions"),
        ("csv_items", "csv", "Export CSV — Basket Items & NTE", "Item-level basket CSV with extended shelf prices and PS047 NTE reductions"),
        ("json", "json", "Export JSON — Full Structured Audit", "Structured JSON payload including items, NTE adjustments, and balances"),
        ("html", "html", "Export HTML — Interactive Dashboard", "Standalone interactive HTML dashboard with filters, search, and TOC"),
        ("md", "md", "Export Markdown — Full Audit Report", "Complete Markdown report with Executive Summary, baskets, and traces"),
    ]

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window:
            return

        opts = [[title, desc] for _, _, title, desc in self._FORMATS]

        def _on_fmt(idx):
            if idx < 0:
                return
            fmt_key, ext, _, _ = self._FORMATS[idx]
            dest_opts = [
                ["Open in Sublime Text Tab", "Create an unsaved scratch buffer in Sublime Text"],
                ["Save to Disk…", f"Write .{ext} file directly to disk"],
            ]

            def _on_dest(d_idx):
                if d_idx < 0:
                    return
                save_to_disk = (d_idx == 1)
                prompt_apl_selection(view, lambda apl_db: self._export_async(apl_db, fmt_key, ext, save_to_disk))

            window.show_quick_panel(dest_opts, _on_dest)

        window.show_quick_panel(opts, _on_fmt)

    def _export_async(self, apl_db: Optional[APLDatabase], fmt_key: str, ext: str, save_to_disk: bool):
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
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
        apl_name = apl_db.file_name if apl_db else None

        spinner = _EwicProgressSpinner(view, f"Exporting E-WIC audit as {ext.upper()}...")
        spinner.start()

        def _worker():
            try:
                lines = _load_lines_worker(disk_path, inline_lines)
                scanner = LogAuditScanner(lines, default_state=def_state, state_prefix_map=pfx_map, lookback_limit=lookback)
                cycles = scanner.scan()
                ref_date = _extract_filename_date(log_path)
                for c in cycles:
                    c.reconcile(apl_db, show_zeros=show_zeros, custom_overrides=custom_overrides, ref_date=ref_date)

                base = os.path.splitext(os.path.basename(log_path))[0] if log_path else "Buffer"
                if fmt_key == "csv_bal":
                    output = render_csv_report(cycles)
                    default_name = f"WIC_Audit_{base}.csv"
                elif fmt_key == "csv_items":
                    output = render_items_csv_report(cycles)
                    default_name = f"WIC_Items_{base}.csv"
                elif fmt_key == "json":
                    output = render_json_report(cycles, log_path=log_path)
                    default_name = f"WIC_Audit_{base}.json"
                elif fmt_key == "html":
                    md, _ = render_markdown_report(
                        cycles,
                        log_path=log_path,
                        apl_name=apl_name,
                        show_zeros=show_zeros,
                        highlight_deductions=highlight_ded,
                        bank_name=scanner.bank_name,
                    )
                    output = markdown_to_standalone_html(md, title=f"WIC Audit - {base}")
                    default_name = f"WIC_Audit_{base}.html"
                else:
                    output, _ = render_markdown_report(
                        cycles,
                        log_path=log_path,
                        apl_name=apl_name,
                        show_zeros=show_zeros,
                        highlight_deductions=highlight_ded,
                        bank_name=scanner.bank_name,
                    )
                    default_name = f"WIC_Audit_{base}.md"

                def _open():
                    spinner.stop()
                    if not window.is_valid():
                        return
                    if save_to_disk:
                        self._save_export_to_disk(window, disk_path, default_name, ext, output)
                        return

                    out_view = window.new_file()
                    out_view.set_scratch(True)
                    out_view.set_name(default_name)
                    if ext == "json":
                        out_view.assign_syntax("Packages/JSON/JSON.sublime-syntax")
                    elif ext == "html":
                        out_view.assign_syntax("Packages/HTML/HTML.sublime-syntax")
                    elif ext == "md":
                        out_view.assign_syntax("Packages/Markdown/Markdown.sublime-syntax")
                    out_view.run_command("append", {"characters": output})
                    out_view.show(0)

                sublime.set_timeout(_open, 0)
            except Exception as e:
                err_msg = str(e)
                print(f"[RapscallionEWicParser] Export failed: {err_msg}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Export failed:\n{err_msg}"), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _save_export_to_disk(
        self,
        window: sublime.Window,
        disk_path: Optional[str],
        default_name: str,
        ext: str,
        content: str,
    ) -> None:
        def _write_path(target_path: str):
            try:
                parent = os.path.dirname(target_path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(target_path, "w", encoding="utf-8", newline="") as f:
                    f.write(content)
                sublime.status_message(f"Rapscallion WIC: Exported {os.path.basename(target_path)}")
            except Exception as e:
                sublime.error_message(f"Failed to write export file:\n{e}")

        def _bg_dialog():
            selected = browse_for_save_file(default_name, ext)

            def _after():
                if not window.is_valid():
                    return
                if selected:
                    _write_path(selected)
                elif selected == "":
                    return
                else:
                    base_dir = os.path.dirname(disk_path) if disk_path else (window.folders()[0] if window.folders() else "")
                    prefill = os.path.join(base_dir, default_name) if base_dir else default_name

                    def _on_path(p: str):
                        p_clean = p.strip().strip('"').strip("'")
                        if p_clean:
                            _write_path(p_clean)

                    window.show_input_panel(f"Save {ext.upper()} Export Path:", prefill, _on_path, None, None)

            sublime.set_timeout(_after, 0)

        threading.Thread(target=_bg_dialog, daemon=True).start()


class EwicClearAplCacheCommand(sublime_plugin.WindowCommand):
    """Reset window session-cached APL data."""

    def run(self):
        clear_apl_cache(self.window.id())
        _refresh_window_apl_status(self.window)
        sublime.status_message("Rapscallion WIC: Active APL cache cleared.")


class EwicLoadAplFileCommand(sublime_plugin.WindowCommand):
    """Explicitly select and load an APL catalog file into the window cache."""

    def run(self):
        view = self.window.active_view()

        def on_loaded(apl_db: Optional[APLDatabase]):
            _refresh_window_apl_status(self.window)
            if apl_db:
                sublime.message_dialog(
                    f"Successfully loaded APL catalog:\n\n"
                    f"File: {apl_db.file_name}\n"
                    f"Items: {apl_db.unique_upc_count:,} unique UPC entries\n"
                    f"Categories: {len(apl_db.cat_map)} categories"
                )

        if view:
            prompt_apl_selection(view, on_loaded, force_prompt=True)
        else:
            _prompt_apl_for_window(self.window, None, on_loaded)


class EwicSearchAplCommand(sublime_plugin.WindowCommand):
    """Search the active window's loaded APL catalog by UPC, PLU, keyword, or category."""

    def run(self):
        cached = get_cached_apl(self.window.id())
        if cached:
            self._prompt_search(cached)
            return

        active = self.window.active_view()
        active_path = active.file_name() if active else None

        def _after_load(db: Optional[APLDatabase]):
            if db:
                _refresh_window_apl_status(self.window)
                self._prompt_search(db)

        _prompt_apl_for_window(self.window, active_path, _after_load)

    def _prompt_search(self, apl_db: APLDatabase):
        def _on_query(query: str):
            def _worker():
                results = apl_db.search_items(query, limit=200)

                def _show():
                    if not self.window.is_valid():
                        return
                    if not results:
                        sublime.status_message(f"Rapscallion WIC: No APL items matched '{query}'.")
                        return

                    panel_items = []
                    for it in results:
                        line1 = f"{it['description']}  [{it['cat']}/{it['subcat']}]"
                        meta_parts = [f"UPC: {it['raw_upc']}"]
                        if it.get("cat_desc"):
                            meta_parts.append(it["cat_desc"])
                        uom = it.get("uom") or "EA"
                        if it.get("package_size") is not None and it.get("size_uom"):
                            meta_parts.append(f"{it['package_size']:g} {it['size_uom']} ({uom})")
                        else:
                            meta_parts.append(f"UOM: {uom}")
                        if it.get("effective_date"):
                            meta_parts.append(f"Eff: {it['effective_date']}")
                        panel_items.append([line1, " | ".join(meta_parts)])

                    def _on_pick(idx: int):
                        if idx < 0:
                            return
                        picked = results[idx]
                        sublime.set_clipboard(picked["raw_upc"])
                        sublime.status_message(
                            f"Copied UPC {picked['raw_upc']} ({picked['description']} - {picked['cat']}/{picked['subcat']})"
                        )

                    self.window.show_quick_panel(panel_items, _on_pick)

                sublime.set_timeout(_show, 0)

            threading.Thread(target=_worker, daemon=True).start()

        self.window.show_input_panel(
            f"Search APL [{apl_db.file_name}] (UPC, PLU, keyword, or cat:05):",
            "",
            _on_query,
            None,
            None,
        )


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


def _update_view_apl_status(view: Optional[sublime.View]) -> None:
    """Display or clear the cached APL badge on POS log and WIC report views."""
    if not view or not view.is_valid():
        return
    if not get_plugin_setting("show_apl_status_bar", True):
        view.erase_status("ewic_apl")
        return
    window = view.window()
    if not window or not window.is_valid():
        view.erase_status("ewic_apl")
        return
    if not (_is_log_view(view) or view.settings().get("is_ewic_report_view")):
        view.erase_status("ewic_apl")
        return
    db = get_cached_apl(window.id(), auto_reload=False)
    if db:
        view.set_status("ewic_apl", f"WIC APL: {db.file_name} ({db.unique_upc_count:,})")
    else:
        view.erase_status("ewic_apl")


def _refresh_window_apl_status(window: Optional[sublime.Window]) -> None:
    if not window or not window.is_valid():
        return
    for v in window.views():
        _update_view_apl_status(v)


def prompt_apl_selection(
    view: sublime.View,
    on_selected: Callable[[Optional[APLDatabase]], None],
    force_prompt: bool = False,
):
    window = view.window() if view else None
    if not window:
        on_selected(None)
        return
    if not force_prompt and get_plugin_setting("auto_use_cached_apl", True):
        cached = get_cached_apl(window.id())
        if cached is not None:
            _refresh_window_apl_status(window)
            on_selected(cached)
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
                ["Proceed without APL (Use Standard USDA Fallback)", "Resolve standard categories (01 Formula, 02 Cheese, 05 Cereal, 19 CVB Produce...)"],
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
                _refresh_window_apl_status(window)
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


def _find_report_tx_headings(markdown_text: str) -> List[Tuple[int, int, str]]:
    """Return (0_based_line_idx, 0_based_tx_idx, title) for each Transaction heading."""
    hits: List[Tuple[int, int, str]] = []
    for line_idx, raw_line in enumerate(markdown_text.splitlines()):
        m = _REPORT_TX_HDR_RE.match(raw_line.strip())
        if m:
            hits.append((line_idx, len(hits), m.group(2).strip()))
    return hits


def _extract_tx_balance_table(cycle: EWICTransactionCycle, highlight_deductions: bool = True) -> str:
    """Format a single transaction's clean Markdown balance reconciliation table for clipboard export."""
    hdr = (
        f"### WIC Balance Inquiry - Seq: {cycle.sequence_no or cycle.invoice_id} "
        f"(Auth: {cycle.auth_id or 'APPROVED'})\n"
        if cycle.is_inquiry_only
        else f"### WIC Balance Reconciliation - Invoice #{cycle.invoice_id} "
        f"(Auth: {cycle.auth_id or 'APPROVED'})\n"
    )
    table_lines = [
        "| Cat/Sub | Description | Initial Balance | Deducted | Remaining Balance | UOM |",
        "| :---: | :--- | :---: | :---: | :---: | :---: |",
    ]
    for row in cycle.reconciled_rows:
        is_curr = row["is_currency"]
        uom = str(row["uom"]).replace("|", "/")
        init_s = format_balance(row["initial"], is_curr, uom)
        rem_s = format_balance(row["remaining"], is_curr, uom)
        ded_val = row["deducted"]
        ded_s = format_balance(ded_val, is_curr, uom)
        if highlight_deductions and ded_val != 0:
            ded_s = f"**{ded_s}**"
        table_lines.append(
            f"| {row['cat_sub']} | {row['description']} | {init_s} | {ded_s} | {rem_s} | {uom} |"
        )
    if not cycle.reconciled_rows:
        table_lines.append("| - | No benefit categories reported | 0.00 | 0.00 | 0.00 | - |")
    return hdr + "\n".join(table_lines) + "\n"


def _cycle_to_tlv_snapshot(cycle: EWICTransactionCycle) -> str:
    """Serialize a cycle's ending (or inquiry) balances back into an EA014 TLV string for diffing."""
    bal_map = cycle.settled_balances if cycle.settled_balances else cycle.inquiry_balances
    parts: List[str] = []
    for (cat, subcat), qty in sorted(bal_map.items()):
        cents = max(0, int(round(qty * 100)))
        parts.append(f"EA014000{str(cat).zfill(3)}{str(subcat).zfill(3)}{cents:05d}")
    if cycle.exp_date:
        digits = cycle.exp_date.replace("-", "")
        if len(digits) == 8 and digits.isdigit():
            parts.append(f"EF008{digits}")
    prefix = f"/PAYWICSTATE={cycle.state} " if cycle.state else ""
    return prefix + 'dat="' + "".join(parts) + '"'


def _erase_report_phantoms(view_id: int) -> None:
    pset = _REPORT_PHANTOM_SETS.pop(view_id, None)
    if pset is not None:
        try:
            pset.update([])
        except Exception:
            pass


def _render_report_phantoms(report_view: Optional[sublime.View]) -> None:
    """Render inline clickable action pills below each transaction header in an audit report."""
    if not report_view or not report_view.is_valid():
        return
    vid = report_view.id()
    if report_view.settings().has("ewic_phantoms_enabled"):
        enabled = bool(report_view.settings().get("ewic_phantoms_enabled"))
    else:
        enabled = bool(get_plugin_setting("enable_report_phantoms", True))

    session = _REPORT_SESSION_CACHE.get(vid)
    phantom_set_cls = getattr(sublime, "PhantomSet", None)
    phantom_cls = getattr(sublime, "Phantom", None)
    if not enabled or not session or phantom_set_cls is None or phantom_cls is None:
        _erase_report_phantoms(vid)
        return

    filtered_cycles: List[EWICTransactionCycle] = session.get("filtered_cycles", [])
    if not filtered_cycles:
        _erase_report_phantoms(vid)
        return

    pset = _REPORT_PHANTOM_SETS.get(vid)
    if pset is None:
        pset = phantom_set_cls(report_view, "ewic_report_lenses")
        _REPORT_PHANTOM_SETS[vid] = pset

    full_text = report_view.substr(sublime.Region(0, report_view.size()))
    headings = _find_report_tx_headings(full_text)
    src_id = session.get("source_view_id")
    pinned = session.get("pinned_tlv_a")
    highlight_ded = session.get("highlight_ded", True)

    def _on_nav(href: str):
        window = report_view.window()
        if not window or ":" not in href:
            return
        act, idx_s = href.split(":", 1)
        try:
            t_idx = int(idx_s)
        except ValueError:
            return
        if not (0 <= t_idx < len(filtered_cycles)):
            return
        cyc = filtered_cycles[t_idx]

        if act == "jump" and src_id:
            target_ln = cyc.settlement_line or cyc.inquiry_line
            if target_ln:
                jump_to_log_line(window, src_id, target_ln)
        elif act == "copy":
            clip = _extract_tx_balance_table(cyc, highlight_deductions=highlight_ded)
            sublime.set_clipboard(clip)
            sublime.status_message(f"Rapscallion WIC: Copied table for Inv #{cyc.invoice_id}")
        elif act == "json":
            js = render_json_report([cyc], log_path=session.get("log_path", "Buffer"))
            jv = window.new_file()
            jv.set_scratch(True)
            jv.set_name(f"WIC Tx JSON - Inv {cyc.invoice_id}")
            jv.assign_syntax("Packages/JSON/JSON.sublime-syntax")
            jv.run_command("append", {"characters": js})
            jv.sel().clear()
            jv.sel().add(sublime.Region(0, 0))
        elif act == "diff":
            snap_b = _cycle_to_tlv_snapshot(cyc)
            lbl_b = f"Tx {t_idx + 1}: Inv #{cyc.invoice_id}"
            cur_pinned = session.get("pinned_tlv_a")
            if not cur_pinned:
                session["pinned_tlv_a"] = (lbl_b, snap_b)
                _render_report_phantoms(report_view)
                sublime.status_message(f"Pinned {lbl_b} as Snapshot A — click 'Diff vs A' on another transaction")
            else:
                lbl_a, snap_a = cur_pinned
                session["pinned_tlv_a"] = None
                _render_report_phantoms(report_view)
                def_state = get_plugin_setting("default_state", "NZ")
                pfx_map = get_plugin_setting("state_prefix_map", {})
                custom_ov = get_plugin_setting("custom_category_overrides", {})
                apl_db = get_cached_apl(window.id(), auto_reload=False)
                md, clip = render_tlv_diff_report(
                    snap_a,
                    snap_b,
                    label_a=lbl_a,
                    label_b=lbl_b,
                    default_state=def_state,
                    state_prefix_map=pfx_map,
                    apl_db=apl_db,
                    custom_overrides=custom_ov,
                )
                display_audit_results(window, f"WIC Diff ({lbl_a} vs {lbl_b})", md, clip, source_view=report_view)

    style = (
        "<style>"
        "body{margin:0;padding:2px 0;font-family:system-ui,sans-serif;font-size:11px;}"
        ".bar{display:inline;}"
        "a.pill{color:var(--bluish);background:color(var(--foreground) blend(var(--background) 8%));"
        "padding:1px 6px;border-radius:4px;text-decoration:none;margin-right:6px;font-weight:bold;}"
        "a.diff{color:var(--greenish);}"
        "</style>"
    )
    phantoms = []
    layout = getattr(sublime, "LAYOUT_BELOW", 2)
    for line_idx, tx_idx, _ in headings:
        if tx_idx >= len(filtered_cycles):
            continue
        cyc = filtered_cycles[tx_idx]
        links: List[str] = []
        if src_id and (cyc.settlement_line or cyc.inquiry_line):
            links.append(f"<a class='pill' href='jump:{tx_idx}'>Open in Log</a>")
        links.append(f"<a class='pill' href='copy:{tx_idx}'>Copy Table</a>")
        links.append(f"<a class='pill' href='json:{tx_idx}'>Export JSON</a>")
        diff_lbl = "Diff vs A" if pinned else "Pin Diff A"
        diff_cls = "pill diff" if pinned else "pill"
        links.append(f"<a class='{diff_cls}' href='diff:{tx_idx}'>{html.escape(diff_lbl)}</a>")
        body = f"<body>{style}<div class='bar'>{''.join(links)}</div></body>"
        pt = report_view.text_point(line_idx, 0)
        line_reg = report_view.line(pt)
        phantoms.append(phantom_cls(line_reg, body, layout, on_navigate=_on_nav))

    pset.update(phantoms)


class EwicReplaceViewContentCommand(sublime_plugin.TextCommand):
    """Replace full contents of a scratch report view and scroll to top."""

    def run(self, edit, content: str = ""):
        self.view.replace(edit, sublime.Region(0, self.view.size()), content)
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(0, 0))
        self.view.set_viewport_position((0.0, 0.0), False)


def _create_markdown_view(
    window: sublime.Window,
    tab_title: str,
    markdown_content: str,
    group: int = -1,
    source_view: Optional[sublime.View] = None,
    session_data: Optional[Dict[str, Any]] = None,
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
    if session_data is not None:
        _REPORT_SESSION_CACHE[report_view.id()] = session_data
        report_view.settings().set("ewic_phantoms_enabled", bool(get_plugin_setting("enable_report_phantoms", True)))
        _render_report_phantoms(report_view)
    if group >= 0 and group < window.num_groups():
        window.set_view_index(report_view, group, 0)
    return report_view


def display_audit_results(
    window: sublime.Window,
    tab_title: str,
    markdown_content: str,
    clipboard_table: str,
    source_view: Optional[sublime.View] = None,
    session_data: Optional[Dict[str, Any]] = None,
) -> None:
    """Render markdown report according to report_destination & manage clipboard export."""
    dest = get_report_destination()

    if dest in ("markdown", "both"):
        _create_markdown_view(
            window,
            tab_title,
            markdown_content,
            source_view=source_view,
            session_data=session_data,
        )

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


_HL_KEYS = ("ewic_hl_approved", "ewic_hl_declined", "ewic_hl_inquiry")


def _discover_folder_logs(folder_path: str, recursive: bool = True) -> List[str]:
    """Collect *.sls and *.sl4 POS log files in `folder_path`."""
    results: List[str] = []
    if not folder_path or not os.path.isdir(folder_path):
        return results
    skip_dirs = {".git", ".hg", ".svn", "node_modules", "__pycache__"}
    if not recursive:
        for name in sorted(os.listdir(folder_path)):
            full = os.path.join(folder_path, name)
            if os.path.isfile(full) and name.lower().endswith((".sls", ".sl4")):
                results.append(full)
        return results

    for root, dirs, files in os.walk(folder_path):
        dirs[:] = [d for d in sorted(dirs) if d not in skip_dirs]
        for name in sorted(files):
            if name.lower().endswith((".sls", ".sl4")):
                results.append(os.path.join(root, name))
    return results


class EwicToggleLogHighlightsCommand(sublime_plugin.TextCommand):
    """Toggle green/blue/red E-WIC gutter highlights directly in the active POS log view."""

    def _resolve_target_view(self) -> Optional[sublime.View]:
        window = self.view.window()
        if _is_log_view(self.view):
            return self.view
        src_id = self.view.settings().get("ewic_source_view_id")
        if src_id and window:
            for v in window.views():
                if v.id() == src_id and v.is_valid():
                    return v
        if self.view.size() > 0:
            return self.view
        return None

    def run(self, edit):
        target_view = self._resolve_target_view()
        if not target_view or not target_view.is_valid():
            sublime.status_message("Rapscallion WIC: Open a POS log file to toggle gutter highlights.")
            return

        if target_view.settings().get("ewic_highlights_enabled", False):
            for key in _HL_KEYS:
                target_view.erase_regions(key)
            target_view.settings().set("ewic_highlights_enabled", False)
            sublime.status_message("Rapscallion WIC: Gutter highlights cleared.")
            return

        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        lookback = get_plugin_setting("correlation_lookback_lines", 1500)
        raw_text = target_view.substr(sublime.Region(0, target_view.size()))
        lines = raw_text.splitlines()
        log_path = target_view.file_name() or target_view.name() or "Active Buffer"
        ref_date = _extract_filename_date(log_path)

        spinner = _EwicProgressSpinner(target_view, "Indexing WIC gutter highlights...")
        spinner.start()

        def _worker():
            try:
                scanner = LogAuditScanner(
                    lines,
                    default_state=def_state,
                    state_prefix_map=pfx_map,
                    lookback_limit=lookback,
                )
                cycles = scanner.scan()
                for c in cycles:
                    c.reconcile(ref_date=ref_date)

                approved_lines: List[int] = []
                warn_lines: List[int] = []
                inq_lines: List[int] = []

                for c in cycles:
                    has_warn = bool(c.expiration_warning or c.continuity_note or c.discrepancy_note)
                    if c.is_inquiry_only:
                        if c.inquiry_line > 0:
                            inq_lines.append(c.inquiry_line)
                    elif c.is_unsuccessful or c.is_void or has_warn:
                        ln = c.settlement_line or c.inquiry_line
                        if ln > 0:
                            warn_lines.append(ln)
                    else:
                        if c.settlement_line > 0:
                            approved_lines.append(c.settlement_line)
                        if c.inquiry_line > 0:
                            inq_lines.append(c.inquiry_line)

                def _apply():
                    if not target_view.is_valid():
                        spinner.stop()
                        return
                    flags = sublime.DRAW_NO_FILL | sublime.DRAW_NO_OUTLINE
                    app_regs = [target_view.line(target_view.text_point(ln - 1, 0)) for ln in sorted(set(approved_lines))]
                    wrn_regs = [target_view.line(target_view.text_point(ln - 1, 0)) for ln in sorted(set(warn_lines))]
                    inq_regs = [target_view.line(target_view.text_point(ln - 1, 0)) for ln in sorted(set(inq_lines))]

                    target_view.add_regions("ewic_hl_approved", app_regs, "region.greenish", "dot", flags)
                    target_view.add_regions("ewic_hl_declined", wrn_regs, "region.redish", "dot", flags)
                    target_view.add_regions("ewic_hl_inquiry", inq_regs, "region.bluish", "dot", flags)
                    target_view.settings().set("ewic_highlights_enabled", True)
                    spinner.stop(
                        f"WIC gutter highlights ON ({len(app_regs)} approved, "
                        f"{len(wrn_regs)} failed/void/warn, {len(inq_regs)} inquiry)"
                    )

                sublime.set_timeout(_apply, 0)
            except Exception as e:
                err = str(e)
                print(f"[RapscallionEWicParser] Highlight scan error: {err}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"WIC highlight scan failed:\n{err}"), 0)

        threading.Thread(target=_worker, daemon=True).start()


class EwicDiffTlvBalancesCommand(sublime_plugin.TextCommand):
    """Compare two E-WIC TLV benefit balance strings (or log lines) side-by-side."""

    def _collect_balance_lines(self, max_items: int = 80) -> List[Tuple[int, str]]:
        hits: List[Tuple[int, str]] = []
        total_lines = self.view.rowcol(self.view.size())[0] + 1
        step_cap = min(total_lines, 50000)
        for row_idx in range(step_cap):
            pt = self.view.text_point(row_idx, 0)
            line_text = self.view.substr(self.view.line(pt))
            if is_ewic_balance_line(line_text):
                hits.append((row_idx + 1, line_text))
                if len(hits) >= max_items:
                    break
        return hits

    def _render_diff(self, raw_a: str, label_a: str, raw_b: str, label_b: str):
        window = self.view.window()
        if not window:
            return
        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
        apl_db = get_cached_apl(window.id(), auto_reload=True)
        md, clip = render_tlv_diff_report(
            raw_a,
            raw_b,
            label_a=label_a,
            label_b=label_b,
            default_state=def_state,
            state_prefix_map=pfx_map,
            apl_db=apl_db,
            custom_overrides=custom_overrides,
        )
        display_audit_results(window, "E-WIC TLV Balance Diff", md, clip, source_view=self.view)

    def _prompt_snapshot(
        self,
        window: sublime.Window,
        step_label: str,
        log_hits: List[Tuple[int, str]],
        callback: Callable[[str, str], None],
    ):
        clip_text = (sublime.get_clipboard() or "").strip()
        options: List[Tuple[List[str], Callable[[], None]]] = []

        if clip_text and ("EA" in clip_text or "EF" in clip_text):
            preview = clip_text[:80] + ("..." if len(clip_text) > 80 else "")
            options.append((
                [f"Use Clipboard for {step_label}", preview],
                lambda: callback(clip_text, f"{step_label} (Clipboard)"),
            ))

        options.append((
            [f"Paste / Enter {step_label} Text…", "Enter raw EA/EF TLV hex/digits or a log line"],
            lambda: window.show_input_panel(
                f"Enter {step_label} TLV / Balance Line:",
                "",
                lambda val: callback(val.strip(), step_label) if val.strip() else None,
                None,
                None,
            ),
        ))

        for ln_no, ln_txt in log_hits:
            ts = extract_timestamp(ln_txt) or "No timestamp"
            bal, _, _ = parse_tlv_string(ln_txt)
            if not bal:
                continue
            options.append((
                [f"Line {ln_no} | {ts} ({len(bal)} categories)", ln_txt.strip()[:90]],
                lambda txt=ln_txt, no=ln_no: callback(txt, f"Line {no}"),
            ))

        if len(options) <= 1:
            window.show_input_panel(
                f"Enter {step_label} TLV / Balance Line:",
                "",
                lambda val: callback(val.strip(), step_label) if val.strip() else None,
                None,
                None,
            )
            return

        qp_items = [o[0] for o in options]
        window.show_quick_panel(qp_items, lambda idx: options[idx][1]() if idx >= 0 else None)

    def run(self, edit):
        window = self.view.window()
        if not window:
            return
        non_empty = [r for r in self.view.sel() if not r.empty()]
        if len(non_empty) >= 2:
            raw_a = self.view.substr(non_empty[0]).strip()
            raw_b = self.view.substr(non_empty[1]).strip()
            la = self.view.rowcol(non_empty[0].begin())[0] + 1
            lb = self.view.rowcol(non_empty[1].begin())[0] + 1
            lbl_a = f"Line {la}" if la != lb else "Selection 1"
            lbl_b = f"Line {lb}" if la != lb else "Selection 2"
            self._render_diff(raw_a, lbl_a, raw_b, lbl_b)
            return

        log_hits = self._collect_balance_lines() if _is_log_view(self.view) else []

        if len(non_empty) == 1:
            raw_a = self.view.substr(non_empty[0]).strip()
            la = self.view.rowcol(non_empty[0].begin())[0] + 1
            lbl_a = f"Selection (Line {la})"
            self._prompt_snapshot(
                window,
                "Snapshot B",
                log_hits,
                lambda rb, lb: self._render_diff(raw_a, lbl_a, rb, lb),
            )
            return

        self._prompt_snapshot(
            window,
            "Snapshot A",
            log_hits,
            lambda ra, la: self._prompt_snapshot(
                window,
                "Snapshot B",
                log_hits,
                lambda rb, lb: self._render_diff(ra, la, rb, lb),
            ),
        )


class EwicBatchFolderAuditCommand(sublime_plugin.WindowCommand):
    """Audit all *.sls / *.sl4 POS log files inside a selected folder."""

    def run(self):
        active_view = self.window.active_view()
        active_path = active_view.file_name() if active_view else None
        active_dir = os.path.dirname(active_path) if active_path and os.path.isfile(active_path) else None

        options: List[Tuple[List[str], Callable[[], None]]] = []
        seen_dirs = set()
        if active_dir:
            seen_dirs.add(os.path.normcase(active_dir))
            options.append((
                [f"Audit Active File Folder: {os.path.basename(active_dir) or active_dir}", active_dir],
                lambda d=active_dir: self._select_apl_and_run(d, active_path),
            ))

        for fld in self.window.folders():
            if not fld or not os.path.isdir(fld):
                continue
            norm_f = os.path.normcase(os.path.abspath(fld))
            if norm_f in seen_dirs:
                continue
            seen_dirs.add(norm_f)
            options.append((
                [f"Audit Project Folder: {os.path.basename(fld) or fld}", fld],
                lambda d=fld: self._select_apl_and_run(d, active_path),
            ))

        options.append((
            ["Browse for Folder…", "Select any directory containing *.sls or *.sl4 logs"],
            lambda: self._browse_folder(active_path, active_dir),
        ))

        self.window.show_quick_panel(
            [o[0] for o in options],
            lambda idx: options[idx][1]() if idx >= 0 else None,
        )

    def _browse_folder(self, active_path: Optional[str], fallback_dir: Optional[str]):
        def _worker():
            chosen = browse_for_folder()

            def _after():
                if not self.window.is_valid():
                    return
                if chosen:
                    self._select_apl_and_run(chosen, active_path)
                elif chosen == "":
                    return
                else:
                    prefill = fallback_dir or (self.window.folders()[0] if self.window.folders() else "")
                    self.window.show_input_panel(
                        "Enter Folder Path to Batch Audit:",
                        prefill,
                        lambda p: self._select_apl_and_run(p.strip().strip('"').strip("'"), active_path)
                        if p.strip()
                        else None,
                        None,
                        None,
                    )

            sublime.set_timeout(_after, 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _select_apl_and_run(self, folder_path: str, active_path: Optional[str]):
        if not os.path.isdir(folder_path):
            sublime.error_message(f"Folder not found:\n{folder_path}")
            return
        log_files = _discover_folder_logs(folder_path, recursive=True)
        if not log_files:
            sublime.error_message(f"No *.sls or *.sl4 log files were found in:\n{folder_path}")
            return

        if get_plugin_setting("auto_use_cached_apl", True):
            cached = get_cached_apl(self.window.id())
            if cached is not None:
                _refresh_window_apl_status(self.window)
                self._execute_batch(folder_path, log_files, cached)
                return

        _prompt_apl_for_window(
            self.window,
            active_path,
            lambda apl_db: self._execute_batch(folder_path, log_files, apl_db),
        )

    def _execute_batch(self, folder_path: str, log_files: List[str], apl_db: Optional[APLDatabase]):
        def_state = get_plugin_setting("default_state", "NZ")
        pfx_map = get_plugin_setting("state_prefix_map", {})
        lookback = get_plugin_setting("correlation_lookback_lines", 1500)
        show_zeros = get_plugin_setting("show_zero_balance_items", True)
        custom_overrides = get_plugin_setting("custom_category_overrides", {})
        apl_name = apl_db.file_name if apl_db else None
        active_view = self.window.active_view()

        spinner = _EwicProgressSpinner(active_view, f"Batch auditing {len(log_files)} log file(s)...")
        spinner.start()

        def _worker():
            try:
                batch_res = audit_log_files(
                    log_files,
                    apl_db=apl_db,
                    default_state=def_state,
                    state_prefix_map=pfx_map,
                    lookback_limit=lookback,
                    show_zeros=show_zeros,
                    custom_overrides=custom_overrides,
                )
                md_report, clip_table = render_batch_markdown_report(
                    batch_res,
                    folder_path=folder_path,
                    apl_name=apl_name,
                )
                tot = batch_res["totals"]

                def _after():
                    spinner.stop()
                    if not self.window.is_valid():
                        return
                    folder_label = os.path.basename(folder_path) or "Batch"
                    choices = [
                        ["Open Batch Audit Report", f"{tot['total_tx']} tx across {tot['total_files']} files | Net ${tot['net_settled']:,.2f}"],
                        ["Save Batch Summary as CSV…", "One summary row per log file"],
                        ["Save Batch Summary as JSON…", "Full structured totals, failures, and Top NTE items"],
                    ]

                    def _on_choice(idx: int):
                        if idx < 0:
                            return
                        if idx == 0:
                            display_audit_results(
                                self.window,
                                f"WIC Batch Audit - {folder_label}",
                                md_report,
                                clip_table,
                            )
                        elif idx == 1:
                            self._save_batch_export(
                                f"ewic_batch_{folder_label}.csv",
                                "csv",
                                render_batch_csv_report(batch_res),
                                folder_path,
                            )
                        elif idx == 2:
                            self._save_batch_export(
                                f"ewic_batch_{folder_label}.json",
                                "json",
                                render_batch_json_report(batch_res, folder_path=folder_path),
                                folder_path,
                            )

                    self.window.show_quick_panel(choices, _on_choice)

                sublime.set_timeout(_after, 0)
            except Exception as e:
                err = str(e)
                print(f"[RapscallionEWicParser] Batch folder audit failed: {err}")
                sublime.set_timeout(lambda: spinner.stop(), 0)
                sublime.set_timeout(lambda: sublime.error_message(f"Batch folder audit failed:\n{err}"), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _save_batch_export(self, default_name: str, ext: str, content: str, base_dir: str):
        def _bg():
            chosen = browse_for_save_file(default_name, ext)

            def _after():
                if not self.window.is_valid():
                    return
                if chosen:
                    try:
                        with open(chosen, "w", encoding="utf-8", newline="") as fh:
                            fh.write(content)
                        sublime.status_message(f"Batch export saved: {os.path.basename(chosen)}")
                        self.window.open_file(chosen)
                    except Exception as e:
                        sublime.error_message(f"Failed to save batch export:\n{e}")
                elif chosen == "":
                    return
                else:
                    prefill = os.path.join(base_dir, default_name)

                    def _on_path(p: str):
                        p_clean = p.strip().strip('"').strip("'")
                        if p_clean:
                            try:
                                with open(p_clean, "w", encoding="utf-8", newline="") as fh:
                                    fh.write(content)
                                sublime.status_message(f"Batch export saved: {os.path.basename(p_clean)}")
                                self.window.open_file(p_clean)
                            except Exception as e:
                                sublime.error_message(f"Failed to save batch export:\n{e}")

                    self.window.show_input_panel(f"Save Batch {ext.upper()} Path:", prefill, _on_path, None, None)

            sublime.set_timeout(_after, 0)

        threading.Thread(target=_bg, daemon=True).start()


class EwicToggleReportPhantomsCommand(sublime_plugin.TextCommand):
    """Toggle inline transaction action pills inside the active WIC audit report."""

    def run(self, edit):
        if not self.view.settings().get("is_ewic_report_view"):
            sublime.status_message("Rapscallion WIC: Focus an E-WIC audit report view first.")
            return
        if self.view.settings().has("ewic_phantoms_enabled"):
            cur = bool(self.view.settings().get("ewic_phantoms_enabled"))
        else:
            cur = bool(get_plugin_setting("enable_report_phantoms", True))
        nxt = not cur
        self.view.settings().set("ewic_phantoms_enabled", nxt)
        _render_report_phantoms(self.view)
        sublime.status_message(f"Rapscallion WIC: Report action lenses {'ON' if nxt else 'OFF'}")


class EwicNextReportIssueCommand(sublime_plugin.TextCommand):
    """Jump to next/previous warning or declined/void transaction inside an audit report."""

    def run(self, edit, forward: bool = True):
        if not self.view.settings().get("is_ewic_report_view"):
            return
        full_text = self.view.substr(sublime.Region(0, self.view.size()))
        issue_rows: List[int] = []
        for row_idx, raw_line in enumerate(full_text.splitlines()):
            if _REPORT_ISSUE_LINE_RE.search(raw_line.strip()):
                issue_rows.append(row_idx)

        if not issue_rows:
            sublime.status_message("Rapscallion WIC: No warnings or failed transactions found in this report.")
            return

        cur_row = self.view.rowcol(self.view.sel()[0].b)[0] if self.view.sel() else 0
        target_pos = 0
        if forward:
            candidates = [i for i, r in enumerate(issue_rows) if r > cur_row]
            target_pos = candidates[0] if candidates else 0
        else:
            candidates = [i for i, r in enumerate(issue_rows) if r < cur_row]
            target_pos = candidates[-1] if candidates else len(issue_rows) - 1

        target_row = issue_rows[target_pos]
        pt = self.view.text_point(target_row, 0)
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(pt, pt))
        self.view.show_at_center(pt)
        sublime.status_message(f"WIC Issue {target_pos + 1}/{len(issue_rows)} (Line {target_row + 1})")


class EwicToggleReportSyncCommand(sublime_plugin.TextCommand):
    """Toggle split-pane synchronized scrolling from report transactions to source POS log."""

    def run(self, edit):
        if not self.view.settings().get("is_ewic_report_view"):
            sublime.status_message("Rapscallion WIC: Focus an E-WIC audit report view first.")
            return
        src_id = self.view.settings().get("ewic_source_view_id")
        if not src_id:
            sublime.status_message("Rapscallion WIC: No linked source POS log view for this report.")
            return
        cur = bool(self.view.settings().get("ewic_sync_enabled", False))
        nxt = not cur
        self.view.settings().set("ewic_sync_enabled", nxt)
        if not nxt:
            window = self.view.window()
            if window:
                for v in window.views():
                    if v.id() == src_id and v.is_valid():
                        v.erase_regions("ewic_sync_span")
                        break
        sublime.status_message(f"Rapscallion WIC: Report split-pane sync {'ON' if nxt else 'OFF'}")


class EwicFilterReportCommand(sublime_plugin.TextCommand):
    """Re-filter the active WIC audit report tab in place without re-scanning disk."""

    def run(self, edit):
        view = self.view
        window = view.window()
        session = _REPORT_SESSION_CACHE.get(view.id())
        if not window or not view.settings().get("is_ewic_report_view") or not session:
            sublime.status_message("Rapscallion WIC: In-place filtering is available on single-log audit reports.")
            return

        cycles: List[EWICTransactionCycle] = session["cycles"]

        def _apply_filter(spec: Dict[str, Any]):
            filtered, filter_lbl = filter_cycles(cycles, spec)
            session["active_filter"] = spec
            session["filtered_cycles"] = filtered
            session["pinned_tlv_a"] = None
            if not filtered:
                md = (
                    f"# {session.get('bank_name') or 'E-WIC'} Transaction Audit Report\n\n"
                    f"- **Log File**: `{os.path.basename(session['log_path']) if session['log_path'] else 'Active Buffer'}`\n"
                    f"- **Active Filter**: `{filter_lbl or spec.get('kind', 'Filtered')}`\n\n"
                    "No transactions matched the active filter. Run `Ctrl+Alt+W, R` and choose **All Transactions** to restore.\n"
                )
            else:
                md, _ = render_markdown_report(
                    filtered,
                    log_path=session["log_path"],
                    apl_name=session["apl_name"],
                    show_zeros=session["show_zeros"],
                    highlight_deductions=session["highlight_ded"],
                    bank_name=session["bank_name"],
                    sanity_check_mode=session.get("sanity_mode", "variance_only"),
                    active_filter_label=filter_lbl,
                )
            view.run_command("ewic_replace_view_content", {"content": md})
            _render_report_phantoms(view)
            sublime.status_message(
                f"Rapscallion WIC: Filter applied ({len(filtered)}/{len(cycles)} transactions)"
            )

        terms = sorted({c.terminal_id for c in cycles if c.terminal_id})
        cats: Dict[str, str] = {}
        for c in cycles:
            for r in c.reconciled_rows:
                cs = r.get("cat_sub", "")
                if cs and cs not in cats:
                    cats[cs] = r.get("description", cs)

        menu: List[Tuple[List[str], Callable[[], None]]] = [
            (["All Transactions (Clear Filter)", f"Show all {len(cycles)} audited transactions"], lambda: _apply_filter({"kind": "all"})),
            (["Failures & Declines Only", "DECLINED, CANCELLED, and OFFLINE settlements"], lambda: _apply_filter({"kind": "failures"})),
            (["Warnings Only", "Expiration, Card Continuity, Discrepancy, or Reconciliation Variances"], lambda: _apply_filter({"kind": "warnings"})),
            (["Transactions with NTE Adjustments", "Basket purchases with PS047 / NTE savings > $0.00"], lambda: _apply_filter({"kind": "nte"})),
        ]

        if terms:
            def _pick_term():
                t_items = [[f"Terminal {t}", f"{sum(1 for c in cycles if c.terminal_id == t)} transaction(s)"] for t in terms]
                window.show_quick_panel(
                    t_items,
                    lambda i: _apply_filter({"kind": "terminal", "value": terms[i]}) if i >= 0 else None,
                )

            menu.append((["Filter by Terminal ID…", f"{len(terms)} unique terminal(s)"], _pick_term))

        if cats:
            sorted_cats = sorted(cats.items())

            def _pick_cat():
                c_items = [[f"{cs} — {desc}", f"Transactions referencing {cs}"] for cs, desc in sorted_cats]
                window.show_quick_panel(
                    c_items,
                    lambda i: _apply_filter({"kind": "category", "value": sorted_cats[i][0]}) if i >= 0 else None,
                )

            menu.append((["Filter by Category / Subcategory…", f"{len(sorted_cats)} category code(s)"], _pick_cat))

        window.show_quick_panel(
            [m[0] for m in menu],
            lambda idx: menu[idx][1]() if idx >= 0 else None,
        )


class EwicWindowCleanupListener(sublime_plugin.EventListener):
    """Evicts window APL cache and report session entries when views or windows close."""

    def on_pre_close(self, view):
        try:
            if view:
                vid = view.id()
                _REPORT_SESSION_CACHE.pop(vid, None)
                _SYNC_TIMERS.pop(vid, None)
                _erase_report_phantoms(vid)
        except Exception as e:
            print(f"[RapscallionEWicParser] Error cleaning closed report view: {e}")

    def on_pre_close_window(self, window):
        try:
            if window:
                clear_apl_cache(window.id())
        except Exception as e:
            print(f"[RapscallionEWicParser] Error clearing window APL cache: {e}")


class EwicReportSyncListener(sublime_plugin.EventListener):
    """Synchronizes cursor navigation in an audit report with the linked source POS log pane."""

    def on_selection_modified_async(self, view):
        try:
            if not view or not view.is_valid():
                return
            if not view.settings().get("is_ewic_report_view"):
                return
            if not view.settings().get("ewic_sync_enabled", False):
                return
            vid = view.id()
            src_id = view.settings().get("ewic_source_view_id")
            session = _REPORT_SESSION_CACHE.get(vid)
            if not src_id or not session:
                return

            gen = _SYNC_TIMERS.get(vid, 0) + 1
            _SYNC_TIMERS[vid] = gen

            def _sync_delayed():
                if _SYNC_TIMERS.get(vid) != gen or not view.is_valid():
                    return
                window = view.window()
                if not window or not window.is_valid():
                    return
                source_view = None
                for v in window.views():
                    if v.id() == src_id and v.is_valid():
                        source_view = v
                        break
                if not source_view or not view.sel():
                    return

                cur_row = view.rowcol(view.sel()[0].b)[0]
                full_text = view.substr(sublime.Region(0, view.size()))
                headings = _find_report_tx_headings(full_text)
                chosen_idx: Optional[int] = None
                for h_row, tx_idx, _ in headings:
                    if h_row <= cur_row:
                        chosen_idx = tx_idx
                    else:
                        break
                if chosen_idx is None:
                    return
                f_cycles: List[EWICTransactionCycle] = session.get("filtered_cycles", [])
                if not (0 <= chosen_idx < len(f_cycles)):
                    return
                cyc = f_cycles[chosen_idx]
                pts = [ev.line_no for ev in cyc.events if ev.line_no > 0]
                if cyc.inquiry_line > 0:
                    pts.append(cyc.inquiry_line)
                if cyc.settlement_line > 0:
                    pts.append(cyc.settlement_line)
                if not pts:
                    return
                lo = max(0, min(pts) - 1)
                hi = max(lo, max(pts) - 1)
                lo_pt = source_view.text_point(lo, 0)
                hi_pt = source_view.line(source_view.text_point(hi, 0)).end()
                source_view.add_regions(
                    "ewic_sync_span",
                    [sublime.Region(lo_pt, hi_pt)],
                    "region.yellowish",
                    "",
                    sublime.DRAW_NO_FILL,
                )
                center_pt = source_view.text_point(max(0, (cyc.settlement_line or cyc.inquiry_line) - 1), 0)
                source_view.show_at_center(center_pt)

            sublime.set_timeout(_sync_delayed, 150)
        except Exception as e:
            print(f"[RapscallionEWicParser] Error in report sync listener: {e}")


class EwicStatusBarListener(sublime_plugin.EventListener):
    """Maintains the active APL status bar indicator on POS log and WIC report views."""

    def on_activated_async(self, view):
        try:
            sublime.set_timeout(lambda: _update_view_apl_status(view), 0)
        except Exception as e:
            print(f"[RapscallionEWicParser] Error in on_activated_async: {e}")

    def on_load_async(self, view):
        try:
            sublime.set_timeout(lambda: _update_view_apl_status(view), 0)
        except Exception as e:
            print(f"[RapscallionEWicParser] Error in on_load_async: {e}")

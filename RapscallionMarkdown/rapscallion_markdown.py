# -*- coding: utf-8 -*-
"""RapscallionMarkdown — Live Markdown viewer & editor for Sublime Text 4.

Provides:
  - Theme-aware minihtml side-panel preview (HtmlSheet)
  - Zero-dependency localhost SSE live browser preview with cursor sync
  - Interactive checkbox toggling, heading quick-jump, inline formatting, and HTML export
"""

import os
import re
import threading
import webbrowser
from typing import Dict, Optional

import sublime
import sublime_plugin

from .md_parser import (
    extract_headings,
    render_browser_fragment,
    render_minihtml,
    render_standalone_html,
)
from .md_server import MarkdownPreviewServer


SETTINGS_FILE = "RapscallionMarkdown.sublime-settings"
PANEL_SHEET_ID_KEY = "rapscallion_markdown_sheet_id"
ACTIVE_SIDE_PANEL_KEY = "rapscallion_active_side_panel"
SOURCE_VIEW_ID_KEY = "rapscallion_markdown_source_view_id"
STATUS_KEY = "rapscallion_markdown_server"

_TASK_LINE_RE = re.compile(r"^(\s*(?:[-*+]|\d+\.)\s+\[)([ xX])(\](?:\s.*)?)$")

_SERVER = MarkdownPreviewServer()
_DEBOUNCE_LOCK = threading.Lock()
_DEBOUNCE_TIMERS: Dict[int, threading.Timer] = {}
_WATCHED_WINDOWS = set()
_SAVED_LAYOUTS_BY_WINDOW: Dict[int, dict] = {}


def get_setting(key: str, default=None):
    s = sublime.load_settings(SETTINGS_FILE)
    return s.get(key, default)


def is_markdown_view(view: Optional[sublime.View]) -> bool:
    if view is None or not view.is_valid():
        return False
    if view.settings().get("is_widget"):
        return False
    if not view.sel():
        return False
    pt = view.sel()[0].begin()
    return view.match_selector(pt, "text.html.markdown")


def get_view_title(view: sublime.View) -> str:
    fname = view.file_name()
    if fname:
        return os.path.basename(fname)
    return view.name() or "Untitled.md"


def get_cursor_line(view: sublime.View) -> int:
    if not view.sel():
        return 1
    row, _ = view.rowcol(view.sel()[0].begin())
    return row + 1


def find_preview_sheet(window: Optional[sublime.Window]) -> Optional[sublime.HtmlSheet]:
    if not window:
        return None
    sheet_id = window.settings().get(PANEL_SHEET_ID_KEY)
    if not sheet_id:
        return None
    for sheet in window.sheets():
        if isinstance(sheet, sublime.HtmlSheet) and sheet.id() == sheet_id:
            return sheet
    return None


def _get_panel_groups() -> tuple:
    side = str(get_setting("preview_panel_side", "right") or "right").lower()
    if side == "left":
        return 0, 1
    return 1, 0


def _save_current_panel_width(window: sublime.Window) -> None:
    if not find_preview_sheet(window):
        return
    layout = window.layout()
    cols = layout.get("cols", [0.0, 1.0])
    if len(cols) != 3:
        return
    side = str(get_setting("preview_panel_side", "right") or "right").lower()
    ratio = (cols[1] - cols[0]) if side == "left" else (cols[2] - cols[1])
    if 0.2 <= ratio <= 0.75:
        s = sublime.load_settings(SETTINGS_FILE)
        s.set("preview_panel_width", round(ratio, 4))
        sublime.save_settings(SETTINGS_FILE)


def _restore_layout(window: sublime.Window) -> None:
    _save_current_panel_width(window)
    saved = _SAVED_LAYOUTS_BY_WINDOW.pop(window.id(), None)
    if saved and isinstance(saved, dict) and "cols" in saved:
        window.set_layout(saved)
    else:
        window.set_layout({
            "cols": [0.0, 1.0],
            "rows": [0.0, 1.0],
            "cells": [[0, 0, 1, 1]],
        })
    window.settings().erase(PANEL_SHEET_ID_KEY)
    window.settings().erase(SOURCE_VIEW_ID_KEY)
    if window.settings().get(ACTIVE_SIDE_PANEL_KEY) == "markdown":
        window.settings().erase(ACTIVE_SIDE_PANEL_KEY)


def _check_and_restore_layout(window: Optional[sublime.Window]) -> None:
    if not window or not window.is_valid():
        return
    if window.settings().get(PANEL_SHEET_ID_KEY) and find_preview_sheet(window) is None:
        _restore_layout(window)


def _start_panel_watchdog(window: sublime.Window) -> None:
    wid = window.id()
    if wid in _WATCHED_WINDOWS:
        return
    _WATCHED_WINDOWS.add(wid)

    def _tick():
        if not window.is_valid():
            _WATCHED_WINDOWS.discard(wid)
            _SAVED_LAYOUTS_BY_WINDOW.pop(wid, None)
            return
        if not window.settings().get(PANEL_SHEET_ID_KEY):
            _WATCHED_WINDOWS.discard(wid)
            return
        if find_preview_sheet(window) is None:
            _WATCHED_WINDOWS.discard(wid)
            _restore_layout(window)
            return
        sublime.set_timeout(_tick, 250)

    sublime.set_timeout(_tick, 250)


def _find_source_view_for_window(window: sublime.Window) -> Optional[sublime.View]:
    active = window.active_view()
    if is_markdown_view(active):
        return active
    src_id = window.settings().get(SOURCE_VIEW_ID_KEY)
    if src_id:
        for v in window.views():
            if v.id() == src_id and is_markdown_view(v):
                return v
    return None


def _refresh_previews_for_view(view: sublime.View, content_changed: bool = True) -> None:
    """Update HtmlSheet and/or Browser Server; send lightweight cursor SSE when only selection changed."""
    if not view or not view.is_valid():
        return
    window = view.window()
    cursor_line = get_cursor_line(view)
    sync_scroll = bool(get_setting("browser_sync_scroll", True))
    highlight_cursor = bool(get_setting("highlight_cursor_line", True))
    highlight_line = cursor_line if highlight_cursor else None

    if not content_changed:
        if _SERVER.is_running() and (sync_scroll or highlight_cursor):
            _SERVER.publish_cursor(
                cursor_line=cursor_line,
                sync_scroll=sync_scroll,
                highlight_cursor=highlight_cursor,
            )
        if window and highlight_cursor:
            sheet = find_preview_sheet(window)
            if sheet:
                text = view.substr(sublime.Region(0, view.size()))
                mini_html = render_minihtml(
                    text,
                    source_path=view.file_name() or "",
                    title=get_view_title(view),
                    cursor_line=highlight_line,
                )
                window.settings().set(SOURCE_VIEW_ID_KEY, view.id())
                sublime.set_timeout(lambda: _apply_sheet_html(sheet, mini_html), 0)
        return

    text = view.substr(sublime.Region(0, view.size()))
    title = get_view_title(view)
    source_path = view.file_name() or ""

    if window:
        sheet = find_preview_sheet(window)
        if sheet:
            mini_html = render_minihtml(
                text,
                source_path=source_path,
                title=title,
                cursor_line=highlight_line,
            )
            window.settings().set(SOURCE_VIEW_ID_KEY, view.id())
            sublime.set_timeout(lambda: _apply_sheet_html(sheet, mini_html), 0)

    if _SERVER.is_running():
        roots = list(window.folders()) if window else []
        frag = render_browser_fragment(text, source_path=source_path)
        table_controls = bool(get_setting("browser_table_controls", True))
        _SERVER.publish(
            html_fragment=frag,
            title=title,
            source_path=source_path,
            cursor_line=cursor_line,
            allowed_roots=roots,
            view_id=view.id(),
            sync_scroll=sync_scroll,
            highlight_cursor=highlight_cursor,
            table_controls=table_controls,
        )


def _apply_sheet_html(sheet: sublime.HtmlSheet, html_content: str) -> None:
    try:
        if sheet and sheet.window():
            sheet.set_contents(html_content)
    except Exception as exc:
        print(f"[RapscallionMarkdown] Failed updating HtmlSheet: {exc}")


def _schedule_debounced_refresh(view: sublime.View, content_changed: bool = True) -> None:
    vid = view.id()
    delay_s = float(get_setting("live_preview_debounce_ms", 150)) / 1000.0
    key = vid if content_changed else -vid

    with _DEBOUNCE_LOCK:
        old = _DEBOUNCE_TIMERS.pop(key, None)
        if old is not None:
            old.cancel()

        def _fire():
            with _DEBOUNCE_LOCK:
                _DEBOUNCE_TIMERS.pop(key, None)
            sublime.set_timeout_async(
                lambda: _refresh_previews_for_view(view, content_changed=content_changed), 0
            )

        t = threading.Timer(delay_s, _fire)
        t.daemon = True
        _DEBOUNCE_TIMERS[key] = t
        t.start()


def _handle_browser_toggle_task(line: int, source_path: str, view_id: Optional[int] = None) -> None:
    """Callback invoked from HTTP server thread when browser checkbox is clicked."""
    def _on_ui():
        target_view: Optional[sublime.View] = None
        if view_id is not None:
            for win in sublime.windows():
                for v in win.views():
                    if v.id() == view_id and v.is_valid():
                        target_view = v
                        break
                if target_view:
                    break
        if target_view is None and source_path:
            norm_src = os.path.normcase(os.path.abspath(source_path))
            for win in sublime.windows():
                for v in win.views():
                    vf = v.file_name()
                    if vf and os.path.normcase(os.path.abspath(vf)) == norm_src:
                        target_view = v
                        break
                if target_view:
                    break
        if target_view is None:
            win = sublime.active_window()
            if win:
                target_view = _find_source_view_for_window(win)
        if target_view and target_view.is_valid():
            target_view.run_command("rapscallion_markdown_toggle_task", {"line": line})

    sublime.set_timeout(_on_ui, 0)


_SERVER.set_toggle_task_callback(_handle_browser_toggle_task)


# ==============================================================================
# Commands
# ==============================================================================

class RapscallionMarkdownTogglePreviewCommand(sublime_plugin.WindowCommand):
    """Toggle the side-by-side minihtml Markdown preview sheet."""

    def is_visible(self):
        return _find_source_view_for_window(self.window) is not None or find_preview_sheet(self.window) is not None

    def run(self):
        sheet = find_preview_sheet(self.window)
        if sheet:
            _restore_layout(self.window)
            sheet.close()
            return

        view = _find_source_view_for_window(self.window)
        if not view:
            sublime.status_message("RapscallionMarkdown: Open a Markdown file to preview.")
            return

        # Close competing RapscallionBookmarks or RapscallionProjects side sheet cleanly before opening Markdown sheet
        competing = self.window.settings().get(ACTIVE_SIDE_PANEL_KEY)
        if competing == "bookmarks":
            self.window.run_command("rapscallion_toggle_side_panel")
        elif competing == "projects":
            self.window.run_command("rapscallion_projects_toggle_manager")

        width = float(get_setting("preview_panel_width", 0.45))
        width = max(0.2, min(0.75, width))
        side = str(get_setting("preview_panel_side", "right") or "right").lower()
        panel_group, editor_group = _get_panel_groups()

        _SAVED_LAYOUTS_BY_WINDOW[self.window.id()] = self.window.layout()

        if side == "left":
            layout = {
                "cols": [0.0, width, 1.0],
                "rows": [0.0, 1.0],
                "cells": [[0, 0, 1, 1], [1, 0, 2, 1]],
            }
        else:
            layout = {
                "cols": [0.0, 1.0 - width, 1.0],
                "rows": [0.0, 1.0],
                "cells": [[0, 0, 1, 1], [1, 0, 2, 1]],
            }

        self.window.set_layout(layout)
        text = view.substr(sublime.Region(0, view.size()))
        highlight_line = get_cursor_line(view) if get_setting("highlight_cursor_line", True) else None
        html_content = render_minihtml(
            text,
            source_path=view.file_name() or "",
            title=get_view_title(view),
            cursor_line=highlight_line,
        )
        new_sheet = self.window.new_html_sheet("Markdown Preview", html_content, group=panel_group)
        self.window.settings().set(PANEL_SHEET_ID_KEY, new_sheet.id())
        self.window.settings().set(SOURCE_VIEW_ID_KEY, view.id())
        self.window.settings().set(ACTIVE_SIDE_PANEL_KEY, "markdown")
        _start_panel_watchdog(self.window)
        self.window.focus_group(editor_group)
        self.window.focus_view(view)


class RapscallionMarkdownBrowserPreviewCommand(sublime_plugin.WindowCommand):
    """Start the zero-dep SSE preview server off the UI thread and open in browser."""

    def is_visible(self):
        return _find_source_view_for_window(self.window) is not None or _SERVER.is_running()

    def run(self):
        view = _find_source_view_for_window(self.window)

        def _worker():
            url = _SERVER.start()

            def _finish():
                if view and view.is_valid():
                    _refresh_previews_for_view(view, content_changed=True)
                    view.set_status(STATUS_KEY, f"MD Live: {url}")
                webbrowser.open(url)
                sublime.status_message(f"RapscallionMarkdown: Live browser preview at {url}")

            sublime.set_timeout(_finish, 0)

        threading.Thread(target=_worker, daemon=True).start()


class RapscallionMarkdownStopBrowserServerCommand(sublime_plugin.WindowCommand):
    """Stop the background localhost SSE preview server off the UI thread."""

    def is_visible(self):
        return _SERVER.is_running()

    def run(self):
        if not _SERVER.is_running():
            sublime.status_message("RapscallionMarkdown: Browser preview server is not running.")
            return

        def _worker():
            _SERVER.stop()

            def _clear():
                for win in sublime.windows():
                    for v in win.views():
                        v.erase_status(STATUS_KEY)
                sublime.status_message("RapscallionMarkdown: Browser preview server stopped.")

            sublime.set_timeout(_clear, 0)

        threading.Thread(target=_worker, daemon=True).start()


class RapscallionMarkdownToggleTaskCommand(sublime_plugin.TextCommand):
    """Toggle Markdown task checkbox(es) (- [ ] <-> - [x]) at `line` or current cursor(s)."""

    def run(self, edit, line=0):
        if self.view.is_read_only():
            sublime.status_message("RapscallionMarkdown: Buffer is read-only.")
            return

        lines_to_toggle = []
        if line and int(line) >= 1:
            lines_to_toggle.append(int(line) - 1)
        else:
            seen_rows = set()
            for r in self.view.sel():
                row, _ = self.view.rowcol(r.begin())
                if row not in seen_rows:
                    seen_rows.add(row)
                    lines_to_toggle.append(row)

        changed = False
        for row in sorted(lines_to_toggle, reverse=True):
            pt = self.view.text_point(row, 0)
            line_region = self.view.line(pt)
            line_text = self.view.substr(line_region)
            m = _TASK_LINE_RE.match(line_text)
            if m:
                new_mark = " " if m.group(2).lower() == "x" else "x"
                replacement = f"{m.group(1)}{new_mark}{m.group(3)}"
                self.view.replace(edit, line_region, replacement)
                changed = True

        if changed:
            _schedule_debounced_refresh(self.view, content_changed=True)


class RapscallionMarkdownToggleTaskFromSheetCommand(sublime_plugin.WindowCommand):
    """Dispatch task checkbox toggle from HtmlSheet to the source Markdown view."""

    def run(self, line=0):
        view = _find_source_view_for_window(self.window)
        if view and view.is_valid():
            view.run_command("rapscallion_markdown_toggle_task", {"line": line})


class RapscallionMarkdownJumpLineCommand(sublime_plugin.WindowCommand):
    """Jump the source Markdown view to a specific 1-based line."""

    def run(self, line=1):
        view = _find_source_view_for_window(self.window)
        if not view or not view.is_valid():
            return
        group, _ = self.window.get_view_index(view)
        if group >= 0:
            self.window.focus_group(group)
        self.window.focus_view(view)
        pt = view.text_point(max(0, int(line) - 1), 0)
        view.sel().clear()
        view.sel().add(sublime.Region(pt))
        view.show_at_center(pt)


class RapscallionMarkdownOpenLinkCommand(sublime_plugin.WindowCommand):
    """Open an external URL, scroll to `#anchor`, or open a relative file in Sublime."""

    def run(self, href="", source_path=""):
        if not href:
            return
        if href.startswith(("http://", "https://", "mailto:")):
            webbrowser.open(href)
            return

        if href.startswith("#"):
            target_slug = href[1:].strip().lower()
            view = _find_source_view_for_window(self.window)
            if view and view.is_valid() and target_slug:
                text = view.substr(sublime.Region(0, view.size()))
                for _, _, line_no, slug in extract_headings(text):
                    if slug == target_slug:
                        self.window.run_command("rapscallion_markdown_jump_line", {"line": line_no})
                        return
            sublime.status_message(f"RapscallionMarkdown: Heading not found ({href})")
            return

        base_dir = os.path.dirname(source_path) if source_path else ""
        if not base_dir:
            folders = self.window.folders()
            base_dir = folders[0] if folders else ""

        if base_dir:
            clean_href = href.split("#")[0]
            target = os.path.normpath(os.path.join(base_dir, clean_href))
            if os.path.isfile(target):
                self.window.open_file(target)
                return

        sublime.status_message(f"RapscallionMarkdown: Target not found ({href})")


class RapscallionMarkdownJumpHeadingCommand(sublime_plugin.WindowCommand):
    """Open a Quick Panel listing document headings with live scroll preview."""

    def run(self):
        view = _find_source_view_for_window(self.window)
        if not view or not view.is_valid():
            sublime.status_message("RapscallionMarkdown: Open a Markdown file to navigate headings.")
            return

        text = view.substr(sublime.Region(0, view.size()))
        headings = extract_headings(text)
        if not headings:
            sublime.status_message("RapscallionMarkdown: No headings found.")
            return

        items = [[f"{'  ' * (lvl - 1)}{'#' * lvl} {title}", f"Line {ln}  (#{slug})"] for lvl, title, ln, slug in headings]
        orig_sel = list(view.sel())
        orig_vp = view.viewport_position()

        def _on_highlight(idx):
            if 0 <= idx < len(headings) and view.is_valid():
                pt = view.text_point(max(0, headings[idx][2] - 1), 0)
                view.show_at_center(pt)

        def _on_select(idx):
            if idx < 0:
                if view.is_valid():
                    view.sel().clear()
                    for r in orig_sel:
                        view.sel().add(r)
                    view.set_viewport_position(orig_vp, False)
                return
            self.window.run_command("rapscallion_markdown_jump_line", {"line": headings[idx][2]})

        self.window.show_quick_panel(items, _on_select, on_highlight=_on_highlight)


class RapscallionMarkdownExportHtmlCommand(sublime_plugin.WindowCommand):
    """Export the active Markdown buffer to a standalone HTML5 file with TOC sidebar."""

    def run(self, open_in_browser=True):
        view = _find_source_view_for_window(self.window)
        if not view or not view.is_valid():
            sublime.status_message("RapscallionMarkdown: Open a Markdown file to export.")
            return

        text = view.substr(sublime.Region(0, view.size()))
        title = get_view_title(view)
        src = view.file_name() or ""
        interactive_tables = bool(get_setting("browser_table_controls", True))
        if src:
            default_out = os.path.splitext(src)[0] + ".html"
        else:
            import tempfile
            default_out = os.path.join(tempfile.gettempdir(), "markdown_export.html")

        def _on_done(out_path):
            out_path = out_path.strip()
            if not out_path:
                return

            def _worker():
                try:
                    html_doc = render_standalone_html(
                        text,
                        title=title,
                        source_path=src,
                        interactive_tables=interactive_tables,
                    )
                    parent = os.path.dirname(os.path.abspath(out_path))
                    if parent:
                        os.makedirs(parent, exist_ok=True)
                    with open(out_path, "w", encoding="utf-8") as f:
                        f.write(html_doc)
                    if open_in_browser:
                        from pathlib import Path
                        webbrowser.open(Path(os.path.abspath(out_path)).as_uri())
                    sublime.set_timeout(
                        lambda: sublime.status_message(f"RapscallionMarkdown: Exported {out_path}"), 0
                    )
                except Exception as exc:
                    err = str(exc)
                    sublime.set_timeout(
                        lambda: sublime.error_message(f"[RapscallionMarkdown] Export failed:\n{err}"), 0
                    )

            threading.Thread(target=_worker, daemon=True).start()

        self.window.show_input_panel("Export HTML Path:", default_out, _on_done, None, None)


class RapscallionMarkdownFormatInlineCommand(sublime_plugin.TextCommand):
    """Toggle inline Markdown formatting markers (`**`, `*`, `` ` ``, `~~`) on selection(s)."""

    _MARKERS = {
        "bold": "**",
        "italic": "*",
        "code": "`",
        "strike": "~~",
    }

    def run(self, edit, style="bold"):
        marker = self._MARKERS.get(style)
        if not marker or self.view.is_read_only():
            return
        mlen = len(marker)
        for region in reversed(list(self.view.sel())):
            if region.empty():
                self.view.insert(edit, region.begin(), marker + marker)
                new_pt = region.begin() + mlen
                self.view.sel().subtract(region)
                self.view.sel().add(sublime.Region(new_pt, new_pt))
                continue
            selected = self.view.substr(region)
            if len(selected) >= mlen * 2 and selected.startswith(marker) and selected.endswith(marker):
                self.view.replace(edit, region, selected[mlen:-mlen])
            else:
                self.view.replace(edit, region, marker + selected + marker)
        _schedule_debounced_refresh(self.view, content_changed=True)


# ==============================================================================
# Event Listener & Lifecycle
# ==============================================================================

class RapscallionMarkdownListener(sublime_plugin.EventListener):
    """Handles live preview updates, cursor SSE dispatch, and side-panel layout guarding."""

    def on_activated_async(self, view):
        try:
            window = view.window()
            if not window:
                return

            if window.settings().get(PANEL_SHEET_ID_KEY):
                sheet = find_preview_sheet(window)
                if sheet is None:
                    sublime.set_timeout(lambda: _check_and_restore_layout(window), 0)
                elif window.num_groups() > 1:
                    panel_group, editor_group = _get_panel_groups()
                    view_group, _ = window.get_view_index(view)
                    if view_group == panel_group:
                        def _move_view():
                            if view.is_valid() and window.num_groups() > 1:
                                window.set_view_index(
                                    view,
                                    editor_group,
                                    len(window.views_in_group(editor_group)),
                                )
                                window.focus_group(editor_group)
                                window.focus_view(view)
                        sublime.set_timeout(_move_view, 0)

            if is_markdown_view(view):
                if _SERVER.is_running():
                    url = _SERVER.get_url()
                    if url:
                        sublime.set_timeout(
                            lambda: view.set_status(STATUS_KEY, f"MD Live: {url}") if view.is_valid() else None,
                            0,
                        )
                _refresh_previews_for_view(view, content_changed=True)
            else:
                sublime.set_timeout(
                    lambda: view.erase_status(STATUS_KEY) if view.is_valid() else None, 0
                )
        except Exception as exc:
            print(f"[RapscallionMarkdown] Error in on_activated_async: {exc}")

    def on_modified_async(self, view):
        try:
            if not is_markdown_view(view):
                view.erase_status(STATUS_KEY)
                return
            window = view.window()
            has_sheet = bool(window and find_preview_sheet(window))
            if has_sheet or _SERVER.is_running():
                _schedule_debounced_refresh(view, content_changed=True)
        except Exception as exc:
            print(f"[RapscallionMarkdown] Error in on_modified_async: {exc}")

    def on_selection_modified_async(self, view):
        try:
            if not is_markdown_view(view):
                return
            window = view.window()
            has_sheet = bool(window and find_preview_sheet(window))
            should_sync_browser = _SERVER.is_running() and (
                get_setting("browser_sync_scroll", True) or get_setting("highlight_cursor_line", True)
            )
            should_sync_sheet = has_sheet and get_setting("highlight_cursor_line", True)
            if should_sync_browser or should_sync_sheet:
                _schedule_debounced_refresh(view, content_changed=False)
        except Exception as exc:
            print(f"[RapscallionMarkdown] Error in on_selection_modified_async: {exc}")

    def on_window_command(self, window, command_name, args):
        try:
            if command_name in ("close", "close_by_index", "close_sheet", "close_file"):
                if window.settings().get(PANEL_SHEET_ID_KEY):
                    _save_current_panel_width(window)
                    sublime.set_timeout(lambda: _check_and_restore_layout(window), 50)
        except Exception as exc:
            print(f"[RapscallionMarkdown] Error in on_window_command: {exc}")
        return None


def plugin_unloaded():
    """Ensure background HTTP server and debounce timers are cleaned up."""
    with _DEBOUNCE_LOCK:
        for t in _DEBOUNCE_TIMERS.values():
            t.cancel()
        _DEBOUNCE_TIMERS.clear()
    _SERVER.stop()

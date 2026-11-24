import datetime
import html
import os
import stat

import sublime
import sublime_plugin

SETTINGS_FILE = "RapscallionTools.sublime-settings"
CACHE_TOTAL_LINES = {}   # view_id -> (change_count, formatted_lines)
CACHE_FILE_STATS = {}    # view_id -> (file_path, os.stat_result | None, is_writable)
_MODIFIED_TIMERS = {}    # view_id -> generation


def get_setting(key, default=None):
    return sublime.load_settings(SETTINGS_FILE).get(key, default)


def format_byte_size(sz):
    if sz < 1024:
        return f"{sz} B"
    if sz < 1048576:
        return f"{sz / 1024:.1f} KB"
    if sz < 1073741824:
        return f"{sz / 1048576:.2f} MB"
    return f"{sz / 1073741824:.2f} GB"


def map_line_endings(raw_eol):
    norm = str(raw_eol or "").strip()
    lower = norm.lower()
    if lower in ("windows", "crlf"):
        return "CRLF", "Windows (CRLF)"
    if lower in ("unix", "lf"):
        return "LF", "Unix (LF)"
    if lower == "cr":
        return "CR", "Classic Mac (CR)"
    return (norm.upper() or "LF"), (norm or "Unknown")


def _safe_format_mtime(mtime, fmt):
    dt = datetime.datetime.fromtimestamp(mtime)
    try:
        return dt.strftime(fmt or "%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return dt.strftime("%Y-%m-%d %H:%M")


def refresh_file_stats(view):
    if not view or not view.is_valid():
        return None, None, True
    vid = view.id()
    file_path = view.file_name()
    stats = None
    writable = True
    if file_path and os.path.exists(file_path):
        try:
            stats = os.stat(file_path)
            writable = os.access(file_path, os.W_OK)
        except OSError:
            stats = None
            writable = True
    CACHE_FILE_STATS[vid] = (file_path, stats, writable)
    return file_path, stats, writable


def _get_cached_stats(view, force_stat=False):
    vid = view.id()
    file_path = view.file_name()
    if not force_stat:
        cached = CACHE_FILE_STATS.get(vid)
        if cached and cached[0] == file_path:
            return cached
    return refresh_file_stats(view)


def plugin_loaded():
    s = sublime.load_settings(SETTINGS_FILE)
    s.clear_on_change("rapscallion_status_bar_reload")
    s.add_on_change("rapscallion_status_bar_reload", on_settings_changed)
    sublime.set_timeout_async(_refresh_all_open_views, 0)


def plugin_unloaded():
    s = sublime.load_settings(SETTINGS_FILE)
    s.clear_on_change("rapscallion_status_bar_reload")
    CACHE_TOTAL_LINES.clear()
    CACHE_FILE_STATS.clear()
    _MODIFIED_TIMERS.clear()
    for window in sublime.windows():
        for view in window.views():
            view.erase_status("sb_info")


def _refresh_all_open_views():
    listener = StatusBarInfoListener()
    for window in sublime.windows():
        for view in window.views():
            refresh_file_stats(view)
            listener.update_status(view)


def on_settings_changed():
    enabled = get_setting("show_status_bar_info", True)
    if not enabled:
        for window in sublime.windows():
            for view in window.views():
                view.erase_status("sb_info")
        return
    sublime.set_timeout_async(_refresh_all_open_views, 0)


def collect_file_metrics(view, settings=None, force_stat=False, include_all=False):
    if not view or not view.is_valid():
        return []
    if settings is None:
        settings = sublime.load_settings(SETTINGS_FILE)

    items = settings.get("status_bar_items", {})
    if not isinstance(items, dict):
        items = {}

    def _enabled(name):
        return True if include_all else bool(items.get(name, False))

    data = []
    file_path, stats, is_writable = _get_cached_stats(view, force_stat=force_stat)

    # Read-only
    if _enabled("read_only"):
        is_ro = view.is_read_only() or (stats is not None and not is_writable)
        if is_ro:
            data.append({"key": "Status", "label": "Status", "val": "[RO]", "desc": "Read-Only on disk or locked in editor"})
        elif include_all:
            data.append({"key": "Status", "label": "Status", "val": "Writable", "desc": "Editable buffer and writable on disk"})

    # Encoding
    if _enabled("encoding"):
        enc = view.encoding()
        if enc == "Undefined":
            enc = view.settings().get("default_encoding", "UTF-8")
        data.append({"key": "Enc", "label": "Encoding", "val": enc, "desc": "Character encoding"})

    # Line endings
    if _enabled("line_endings"):
        eol_code, desc = map_line_endings(view.line_endings())
        data.append({"key": "EOL", "label": "Line Endings", "val": eol_code, "desc": desc})

    # Total lines
    if _enabled("total_lines"):
        vid = view.id()
        cc = view.change_count()
        cached = CACHE_TOTAL_LINES.get(vid)
        if cached and cached[0] == cc:
            total_lines = cached[1]
        else:
            total_lines = f"{view.rowcol(view.size())[0] + 1:,}L"
            CACHE_TOTAL_LINES[vid] = (cc, total_lines)
        data.append({"key": "Lines", "label": "Total Lines", "val": total_lines, "desc": "Total lines in buffer"})

    # File size
    if _enabled("size") and stats is not None:
        sz = stats.st_size
        size_str = format_byte_size(sz)
        data.append({"key": "Size", "label": "File Size", "val": size_str, "desc": f"On-disk size ({sz:,} bytes)"})

    # Permissions
    if _enabled("permissions") and stats is not None:
        perms = stat.filemode(stats.st_mode)
        data.append({"key": "Perms", "label": "Permissions", "val": perms, "desc": "File mode / permissions"})

    # Date modified
    if _enabled("modified") and stats is not None:
        fmt = settings.get("status_bar_date_format", "%Y-%m-%d %H:%M")
        mod_time = _safe_format_mtime(stats.st_mtime, fmt)
        data.append({"key": "Mod", "label": "Modified", "val": mod_time, "desc": "Last modified timestamp"})

    return data


def build_status_details_html(metrics):
    rows_html = []
    for m in metrics:
        label = html.escape(str(m.get("label", "")))
        val = html.escape(str(m.get("val", "")))
        desc = html.escape(str(m.get("desc", "")))
        rows_html.append(
            "<div class='row'>"
            f"<span class='lbl'>{label}:</span> "
            f"<span class='val'>{val}</span> "
            f"<span class='desc'>({desc})</span>"
            "</div>"
        )
    return f"""
    <body id="rapscallion-status-popup" style="padding: 8px 12px; margin: 0; font-family: system-ui, sans-serif;">
        <style>
            .hdr {{
                font-weight: bold;
                color: var(--foreground);
                padding-bottom: 5px;
                margin-bottom: 6px;
                border-bottom: 1px solid color(var(--foreground) blend(var(--background) 20%));
            }}
            .row {{
                margin: 3px 0;
                font-size: 12px;
            }}
            .lbl {{
                font-weight: bold;
                color: var(--yellowish);
            }}
            .val {{
                font-family: monospace;
                color: var(--foreground);
            }}
            .desc {{
                color: var(--bluish);
                font-size: 11px;
            }}
        </style>
        <div class="hdr">File Status Details</div>
        {"".join(rows_html)}
    </body>
    """


class RapscallionShowStatusDetailsCommand(sublime_plugin.TextCommand):
    def run(self, edit):
        view = self.view
        if not view or not view.is_valid():
            return
        settings = sublime.load_settings(SETTINGS_FILE)

        def _worker():
            metrics = collect_file_metrics(view, settings=settings, force_stat=True, include_all=True)

            def _show():
                if not view.is_valid():
                    return
                if not metrics:
                    sublime.status_message("No status bar metrics available.")
                    return
                popup_html = build_status_details_html(metrics)
                view.show_popup(popup_html, max_width=650, flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY)

            sublime.set_timeout(_show, 0)

        sublime.set_timeout_async(_worker, 0)


class RapscallionToggleStatusBarCommand(sublime_plugin.ApplicationCommand):
    def run(self):
        s = sublime.load_settings(SETTINGS_FILE)
        new_val = not s.get("show_status_bar_info", True)
        s.set("show_status_bar_info", new_val)
        sublime.save_settings(SETTINGS_FILE)
        state = "Enabled" if new_val else "Disabled"
        sublime.status_message(f"RapscallionTools: Status Bar Info {state}")

    def is_checked(self):
        return get_setting("show_status_bar_info", True)


class StatusBarInfoListener(sublime_plugin.EventListener):
    def _is_regular_view(self, view):
        return bool(view and view.is_valid() and not view.settings().get("is_widget", False))

    def on_close(self, view):
        try:
            vid = view.id()
            CACHE_TOTAL_LINES.pop(vid, None)
            CACHE_FILE_STATS.pop(vid, None)
            _MODIFIED_TIMERS.pop(vid, None)
        except Exception as e:
            print(f"[RapscallionTools] Error in status bar on_close: {e}")

    def on_load_async(self, view):
        try:
            if not self._is_regular_view(view):
                return
            refresh_file_stats(view)
            self.update_status(view)
        except Exception as e:
            print(f"[RapscallionTools] Error in status bar on_load_async: {e}")

    def on_activated_async(self, view):
        try:
            if not self._is_regular_view(view):
                return
            refresh_file_stats(view)
            self.update_status(view)
        except Exception as e:
            print(f"[RapscallionTools] Error in status bar on_activated_async: {e}")

    def on_post_save_async(self, view):
        try:
            if not self._is_regular_view(view):
                return
            refresh_file_stats(view)
            self.update_status(view)
        except Exception as e:
            print(f"[RapscallionTools] Error in status bar on_post_save_async: {e}")

    def on_modified_async(self, view):
        try:
            if not self._is_regular_view(view):
                return
            settings = sublime.load_settings(SETTINGS_FILE)
            if not settings.get("show_status_bar_info", True):
                return
            items = settings.get("status_bar_items", {})
            if not isinstance(items, dict) or not items.get("total_lines", False):
                return

            vid = view.id()
            gen = _MODIFIED_TIMERS.get(vid, 0) + 1
            _MODIFIED_TIMERS[vid] = gen

            def _debounced():
                if _MODIFIED_TIMERS.get(vid) == gen and view.is_valid():
                    self.update_status(view)

            sublime.set_timeout_async(_debounced, 250)
        except Exception as e:
            print(f"[RapscallionTools] Error in status bar on_modified_async: {e}")

    def update_status(self, view):
        try:
            if not self._is_regular_view(view):
                return
            settings = sublime.load_settings(SETTINGS_FILE)
            if not settings.get("show_status_bar_info", True):
                view.erase_status("sb_info")
                return

            use_labels = settings.get("status_bar_use_labels", True)
            metrics = collect_file_metrics(view, settings=settings, force_stat=False, include_all=False)

            parts = []
            for m in metrics:
                if use_labels and m["key"] != "Status":
                    parts.append(f"{m['key']}: {m['val']}")
                else:
                    parts.append(m["val"])

            if parts:
                view.set_status("sb_info", " | ".join(parts))
            else:
                view.erase_status("sb_info")
        except Exception as e:
            print(f"[RapscallionTools] Error updating status bar: {e}")

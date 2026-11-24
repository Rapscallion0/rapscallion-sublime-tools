import html
import json
import os
import re
import tempfile
import threading
import uuid

import sublime
import sublime_plugin


CONFIG_DIR = ".sublime"
CONFIG_FILE = "RapscallionBooks.json"
GLOBAL_CONFIG_FILE = "RapscallionBookmarks.global.json"
SETTINGS_FILE = "RapscallionBookmarks.sublime-settings"
REGION_KEY_PREFIX = "rapscallion_bookmarks"
TRACK_KEY_PREFIX = "rapscallion_bookmark_id_"
PANEL_ID_KEY = "rapscallion_bookmarks_sheet"
ACTIVE_SIDE_PANEL_KEY = "rapscallion_active_side_panel"
OUTPUT_PANEL_NAME = "rapscallion_bookmarks"

ARCHIVE_EXTENSIONS = (".zip", ".jar", ".war", ".nupkg", ".whl", ".epub", ".apk", ".sublime-package")

PENDING_HIGHLIGHTS = {}
COLLAPSED_FILES_BY_WINDOW = {}
SHEET_FILTER_BY_WINDOW = {}
_SAVED_LAYOUTS_BY_WINDOW = {}
_WATCHED_WINDOWS = set()

_STORAGE_LOCK = threading.Lock()
_STORAGE_CACHE = {}  # norm_path -> {"sig": (mtime_ns, size), "data": dict}


# ==============================================================================
# Helper & Path Functions
# ==============================================================================

def get_setting(key, default=None):
    s = sublime.load_settings(SETTINGS_FILE)
    val = s.get(key, default)
    return default if val is None else val


def norm_path_key(path):
    if not path:
        return ""
    return os.path.normcase(os.path.abspath(path))


def get_collapsed_files(window):
    if not window or not window.is_valid():
        return set()
    wid = window.id()
    if wid not in COLLAPSED_FILES_BY_WINDOW:
        COLLAPSED_FILES_BY_WINDOW[wid] = set()
    return COLLAPSED_FILES_BY_WINDOW[wid]


def get_sheet_category_filter(window):
    if not window or not window.is_valid():
        return None
    return SHEET_FILTER_BY_WINDOW.get(window.id())


def get_project_folders(window):
    if not window or not window.is_valid():
        return []
    return list(window.folders() or [])


def get_project_root(window):
    folders = get_project_folders(window)
    return folders[0] if folders else None


def _is_within_folder(path_norm, folder_norm):
    if path_norm == folder_norm:
        return True
    prefix = folder_norm if folder_norm.endswith(os.sep) else folder_norm + os.sep
    return path_norm.startswith(prefix)


def safe_relpath(file_path, root_or_folders):
    """Compute a portable POSIX relative path against best-matching project root(s)."""
    if not file_path:
        return ""
    if isinstance(root_or_folders, (list, tuple)):
        roots = [r for r in root_or_folders if r]
    elif root_or_folders:
        roots = [root_or_folders]
    else:
        roots = []

    if not roots:
        return os.path.normpath(file_path).replace("\\", "/")

    norm_file = os.path.normcase(os.path.abspath(file_path))
    best_root = None
    best_len = -1
    for r in roots:
        norm_r = os.path.normcase(os.path.abspath(r))
        if _is_within_folder(norm_file, norm_r) and len(norm_r) > best_len:
            best_len = len(norm_r)
            best_root = r

    target_root = best_root or roots[0]
    try:
        rel = os.path.relpath(file_path, target_root)
        # Avoid escaping across unrelated folders unless no matching root was found
        return rel.replace("\\", "/")
    except ValueError:
        return os.path.normpath(file_path).replace("\\", "/")


def resolve_target_path(stored_path, root_or_folders):
    """Resolve a stored POSIX/Windows bookmark path across one or more workspace folders."""
    if not stored_path:
        return ""
    native = stored_path.replace("/", os.sep)
    if os.path.isabs(native) or not root_or_folders:
        return os.path.normpath(native)

    roots = list(root_or_folders) if isinstance(root_or_folders, (list, tuple)) else [root_or_folders]
    roots = [r for r in roots if r]
    if not roots:
        return os.path.normpath(native)

    candidates = [os.path.normpath(os.path.join(r, native)) for r in roots]
    for cand in candidates:
        if os.path.exists(cand):
            return cand
    return candidates[0]


def find_stored_file_key(data, file_path, window):
    """Locate the dictionary key in `data` corresponding to `file_path`."""
    if not data or not file_path:
        return safe_relpath(file_path, get_project_folders(window))

    folders = get_project_folders(window)
    canonical = safe_relpath(file_path, folders)
    if canonical in data:
        return canonical

    target_norm = norm_path_key(file_path)
    for k in data.keys():
        resolved = resolve_target_path(k, folders)
        if resolved and norm_path_key(resolved) == target_norm:
            return k
    return canonical


def get_storage_path(window):
    root = get_project_root(window)
    if root:
        sublime_dir = os.path.join(root, CONFIG_DIR)
        if not os.path.exists(sublime_dir):
            try:
                os.makedirs(sublime_dir, exist_ok=True)
            except Exception:
                pass
        return os.path.join(sublime_dir, CONFIG_FILE)

    user_dir = os.path.join(sublime.packages_path(), "User")
    if not os.path.exists(user_dir):
        os.makedirs(user_dir, exist_ok=True)
    return os.path.join(user_dir, GLOBAL_CONFIG_FILE)


def get_category_config():
    categories = get_setting("categories", {})
    return categories if isinstance(categories, dict) else {}


def get_category_info(category_key):
    categories = get_category_config()
    default_scope = get_setting("default_category_scope", "region.yellowish")
    default_icon = get_setting("default_category_icon", "bookmark")

    if category_key and category_key in categories and isinstance(categories[category_key], dict):
        info = categories[category_key]
        scope = info.get("scope", default_scope)
        icon = info.get("icon", default_icon)
        label = info.get("label", category_key)
        return scope, icon, label
    if category_key:
        return default_scope, default_icon, category_key
    return default_scope, default_icon, ""


def get_panel_group(side=None):
    eff = str(side or get_setting("side", "right")).lower()
    return 0 if eff == "left" else 1


def get_editor_group(side=None):
    eff = str(side or get_setting("side", "right")).lower()
    return 1 if eff == "left" else 0


def select_all_in_input(input_view):
    if input_view and input_view.is_valid():
        input_view.run_command("select_all")


def schedule_select_all(input_view):
    if not input_view:
        return
    select_all_in_input(input_view)
    sublime.set_timeout(lambda: select_all_in_input(input_view), 30)
    sublime.set_timeout(lambda: select_all_in_input(input_view), 100)


def find_bookmark_sheet(window):
    if not window or not window.is_valid():
        return None
    target_id = window.settings().get(PANEL_ID_KEY)
    if not target_id:
        return None
    for s in window.sheets():
        if s.id() == target_id:
            return s
    return None


def save_current_panel_width(window):
    if not get_setting("remember_panel_width", True):
        return
    if not find_bookmark_sheet(window):
        return

    layout = window.layout()
    cols = layout.get("cols", [0.0, 1.0])
    if len(cols) != 3:
        return

    side = str(get_setting("side", "right")).lower()
    ratio = (cols[1] - cols[0]) if side == "left" else (cols[2] - cols[1])
    min_ratio = max(0.05, float(get_setting("min_panel_ratio", 0.12)))
    if min_ratio <= ratio <= 0.80:
        s = sublime.load_settings(SETTINGS_FILE)
        s.set("panel_width", round(ratio, 4))
        sublime.save_settings(SETTINGS_FILE)


def get_dynamic_max_chars(window):
    side = str(get_setting("side", "right")).lower()
    layout = window.layout()
    cols = layout.get("cols", [0.0, 1.0])

    if len(cols) == 3:
        panel_ratio = (cols[1] - cols[0]) if side == "left" else (cols[2] - cols[1])
        editor_ratio = (cols[2] - cols[1]) if side == "left" else (cols[1] - cols[0])
    else:
        panel_ratio = float(get_setting("panel_width", 0.22))
        editor_ratio = 1.0 - panel_ratio

    editor_views = window.views_in_group(get_editor_group(side))
    view_candidate = editor_views[0] if editor_views else window.active_view()

    total_window_px = 1400.0
    if view_candidate and hasattr(view_candidate, "viewport_extent"):
        extent = view_candidate.viewport_extent()[0]
        if extent > 150 and editor_ratio > 0.05:
            total_window_px = extent / editor_ratio

    panel_px = max(total_window_px * panel_ratio, 80.0)
    usable_px = max(panel_px - 96.0, 30.0)
    return max(int(usable_px / 6.2), 8)


def _new_bookmark_id():
    return uuid.uuid4().hex[:12]


def _sanitize_bookmark_entry(entry):
    if not isinstance(entry, dict):
        return None
    line = entry.get("line", 1)
    col = entry.get("col", 1)
    length = entry.get("len", 0)
    try:
        line_i = max(1, int(line))
    except (TypeError, ValueError):
        line_i = 1
    try:
        col_i = max(1, int(col))
    except (TypeError, ValueError):
        col_i = 1
    try:
        len_i = max(0, int(length))
    except (TypeError, ValueError):
        len_i = 0

    b_id = entry.get("id")
    if not isinstance(b_id, str) or not b_id.strip():
        b_id = _new_bookmark_id()

    return {
        "id": b_id.strip(),
        "name": str(entry.get("name") or f"Line {line_i}"),
        "line": line_i,
        "col": col_i,
        "len": len_i,
        "preview": str(entry.get("preview") or ""),
        "category": str(entry.get("category") or ""),
    }


def _normalize_storage_dict(raw):
    if not isinstance(raw, dict):
        return {}
    clean = {}
    for file_key, entries in raw.items():
        if not isinstance(file_key, str) or not isinstance(entries, list):
            continue
        sanitized_list = []
        for item in entries:
            clean_item = _sanitize_bookmark_entry(item)
            if clean_item is not None:
                sanitized_list.append(clean_item)
        if sanitized_list:
            clean[file_key] = sanitized_list
    return clean


def _clone_data(data):
    return {k: [dict(item) for item in v] for k, v in data.items()}


def _is_blocked_buffer(file_path):
    return bool(file_path and file_path.lower().endswith(ARCHIVE_EXTENSIONS))


# ==============================================================================
# Flash Highlighting & Centering Engine
# ==============================================================================

def flash_line_only(view, line):
    """Flash the target line softly without altering cursor or viewport."""
    if not view or not view.is_valid():
        return
    if not get_setting("flash_jump", True):
        return

    line = max(1, int(line))
    pt_start = view.text_point(line - 1, 0)
    flash_scope = get_setting("flash_scope", "region.yellowish")
    flash_duration = int(get_setting("flash_duration_ms", 700))
    flash_key = "rapscallion_flash_jump"
    line_reg = view.line(pt_start)

    view.add_regions(
        flash_key,
        [line_reg],
        flash_scope,
        flags=sublime.DRAW_NO_OUTLINE,
    )
    sublime.set_timeout(
        lambda: view.is_valid() and view.erase_regions(flash_key),
        flash_duration,
    )


def flash_and_center_bookmark(view, line, col=1, length=0):
    if not view or not view.is_valid():
        return

    line = max(1, int(line))
    col = max(1, int(col))
    length = max(0, int(length))
    pt_start = view.text_point(line - 1, col - 1)
    pt_end = pt_start + length if length > 0 else pt_start

    view.sel().clear()
    view.sel().add(sublime.Region(pt_start, pt_end))
    view.show_at_center(pt_start)
    flash_line_only(view, line)


# ==============================================================================
# Storage Management (Mtime Cached + Atomic Writes)
# ==============================================================================

class BookmarkStorage:
    @staticmethod
    def clear_cache():
        with _STORAGE_LOCK:
            _STORAGE_CACHE.clear()

    @staticmethod
    def load(window):
        path = get_storage_path(window)
        if not path:
            return {}
        key = norm_path_key(path)
        try:
            st = os.stat(path)
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            with _STORAGE_LOCK:
                _STORAGE_CACHE.pop(key, None)
            return {}

        with _STORAGE_LOCK:
            cached = _STORAGE_CACHE.get(key)
            if cached and cached["sig"] == sig:
                return _clone_data(cached["data"])

        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            clean = _normalize_storage_dict(raw)
        except Exception as e:
            sublime.status_message(f"RapscallionBookmarks: Error loading ({e})")
            return {}

        with _STORAGE_LOCK:
            _STORAGE_CACHE[key] = {"sig": sig, "data": _clone_data(clean)}
        return clean

    @staticmethod
    def save(window, data):
        path = get_storage_path(window)
        if not path:
            return
        clean = _normalize_storage_dict(data)
        key = norm_path_key(path)
        parent = os.path.dirname(path)
        tmp_path = None
        try:
            if parent:
                os.makedirs(parent, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=parent or None,
                prefix=".raps_books_",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                json.dump(clean, tmp, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, path)
            tmp_path = None
            st = os.stat(path)
            with _STORAGE_LOCK:
                _STORAGE_CACHE[key] = {"sig": (st.st_mtime_ns, st.st_size), "data": _clone_data(clean)}
        except Exception as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            sublime.status_message(f"RapscallionBookmarks: Error saving ({e})")


def _update_view_status_bar(view, window=None, data=None):
    if not view or not view.is_valid():
        return
    if not get_setting("status_bar_indicator", True):
        view.erase_status("rapscallion_bookmark")
        return

    window = window or view.window()
    file_path = view.file_name()
    if not window or not file_path or not view.sel():
        view.erase_status("rapscallion_bookmark")
        return

    data = data if data is not None else BookmarkStorage.load(window)
    stored_path = find_stored_file_key(data, file_path, window)
    if stored_path not in data:
        view.erase_status("rapscallion_bookmark")
        return

    curr_line = view.rowcol(view.sel()[0].begin())[0] + 1
    found = next((b for b in data[stored_path] if b.get("line") == curr_line), None)
    if found:
        cat = found.get("category", "")
        cat_label = f" [{cat}]" if cat else ""
        view.set_status("rapscallion_bookmark", f"★ Bookmark: {found.get('name', 'Bookmark')}{cat_label}")
    else:
        view.erase_status("rapscallion_bookmark")


def refresh_all_bookmark_views(window):
    """Refreshes all visible UI elements: side sheet, output panel, decorations, status bar."""
    if not window or not window.is_valid():
        return

    sheet = find_bookmark_sheet(window)
    if sheet:
        sheet.set_contents(build_panel_html(window))

    if window.active_panel() == f"output.{OUTPUT_PANEL_NAME}":
        render_output_panel(window)

    for v in window.views():
        v.run_command("rapscallion_refresh_decorations")
        _update_view_status_bar(v, window=window)


def _find_bookmark_in_list(bookmarks, b_id=None, line=1, col=1):
    if b_id:
        match = next((b for b in bookmarks if b.get("id") == b_id), None)
        if match:
            return match
    return next((b for b in bookmarks if b.get("line") == line and b.get("col", 1) == col), None)


# ==============================================================================
# Feature 1: Floating Quick Panel with Smooth Live Preview & Category Filtering
# ==============================================================================

class RapscallionQuickBookmarksCommand(sublime_plugin.WindowCommand):
    """Opens a fuzzy-searchable Quick Panel with smooth scrolling preview."""

    def run(self, category=None):
        window = self.window
        data = BookmarkStorage.load(window)
        if not data:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks found.")
            return

        items = []
        entries = []  # (stored_file, line, col, length, category, id)

        folders = get_project_folders(window)
        initial_view = window.active_view()
        initial_file = find_stored_file_key(data, initial_view.file_name(), window) if initial_view and initial_view.file_name() else None
        current_cursor_line = (initial_view.rowcol(initial_view.sel()[0].begin())[0] + 1) if initial_view and initial_view.sel() else 1

        closest_idx = 0
        min_distance = float("inf")

        for stored_file in sorted(data.keys()):
            full_path = resolve_target_path(stored_file, folders)
            is_missing = not os.path.exists(full_path)

            file_bookmarks = sorted(data[stored_file], key=lambda x: (x.get("line", 1), x.get("col", 1)))
            for b in file_bookmarks:
                b_cat = b.get("category", "")
                if category is not None and b_cat != category:
                    continue

                b_id = b.get("id", "")
                b_name = b.get("name", "Bookmark")
                b_line = max(1, int(b.get("line", 1)))
                b_col = max(1, int(b.get("col", 1)))
                b_len = max(0, int(b.get("len", 0)))
                b_prev = b.get("preview", "").strip()

                tag_badge = f"[{b_cat}] " if b_cat else ""
                trigger = f"{tag_badge}{b_name}"
                display_details = b_prev if b_prev else f"Line {b_line}"
                if is_missing:
                    display_annotation = f"[MISSING] {stored_file}:{b_line}"
                else:
                    display_annotation = f"{stored_file}:{b_line}"

                item = sublime.QuickPanelItem(
                    trigger=trigger,
                    details=display_details,
                    annotation=display_annotation,
                    kind=(sublime.KIND_ID_MARKUP, "B", "Bookmark"),
                )
                items.append(item)
                entries.append((stored_file, b_line, b_col, b_len, b_cat, b_id))

                if initial_file and stored_file == initial_file:
                    dist = abs(b_line - current_cursor_line)
                    if dist < min_distance:
                        min_distance = dist
                        closest_idx = len(entries) - 1

        if not items:
            msg = f"No bookmarks in category '{category}'." if category else "No bookmarks found."
            sublime.status_message(f"Rapscallion Bookmarks: {msg}")
            return

        initial_sel = list(initial_view.sel()) if initial_view else []
        initial_viewport = initial_view.viewport_position() if initial_view else None
        live_preview = get_setting("quick_panel_preview", True)
        preview_on_open = get_setting("quick_panel_preview_on_open", False)
        is_initial_call = [True]

        def on_highlight(idx):
            if not live_preview or idx < 0 or idx >= len(entries):
                return
            if is_initial_call[0]:
                is_initial_call[0] = False
                if not preview_on_open:
                    return

            s_file, line, col, _, _, _ = entries[idx]
            target_path = resolve_target_path(s_file, folders)
            if not os.path.exists(target_path):
                return

            target_view = window.open_file(
                f"{target_path}:{line}:{col}",
                sublime.TRANSIENT | sublime.ENCODED_POSITION,
            )
            if target_view and not target_view.is_loading():
                pt = target_view.text_point(line - 1, col - 1)
                target_view.show_at_center(pt)

        def on_select(idx):
            if idx == -1:
                if initial_view and initial_view.is_valid():
                    window.focus_view(initial_view)
                    initial_view.sel().clear()
                    for r in initial_sel:
                        initial_view.sel().add(r)
                    if initial_viewport:
                        initial_view.set_viewport_position(initial_viewport)
                return

            s_file, line, col, length, _, _ = entries[idx]
            window.run_command("rapscallion_jump_bookmark", {
                "stored_file": s_file,
                "line": line,
                "col": col,
                "length": length,
            })

        window.show_quick_panel(
            items,
            on_select,
            flags=sublime.MONOSPACE_FONT,
            selected_index=closest_idx,
            on_highlight=on_highlight,
        )


class RapscallionFilterBookmarksByCategoryCommand(sublime_plugin.WindowCommand):
    """Prompts for a category filter before opening the Quick Bookmarks Palette."""

    def run(self):
        data = BookmarkStorage.load(self.window)
        counts = {}
        total = 0
        for entries in data.values():
            for b in entries:
                total += 1
                cat = b.get("category", "")
                counts[cat] = counts.get(cat, 0) + 1

        if total == 0:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks found.")
            return

        categories = get_category_config()
        options = [[f"All Bookmarks ({total})", "Show all project bookmarks"]]
        keys = [None]
        for cat in sorted(k for k in counts.keys() if k):
            label = categories.get(cat, {}).get("label", cat)
            options.append([f"[{cat}] {label} ({counts[cat]})", f"Filter to category '{cat}'"])
            keys.append(cat)
        if "" in counts:
            options.append([f"Uncategorized ({counts['']})", "Show bookmarks without a category tag"])
            keys.append("")

        def _on_select(idx):
            if idx >= 0:
                self.window.run_command("rapscallion_quick_bookmarks", {"category": keys[idx]})

        self.window.show_quick_panel(options, _on_select)


# ==============================================================================
# Feature 2: Dedicated Bottom Dock Output Panel (Alt + Shift + B)
# ==============================================================================

def render_output_panel(window):
    """Builds and writes the structured bookmark content into the output panel."""
    panel = window.create_output_panel(OUTPUT_PANEL_NAME)
    folders = get_project_folders(window)
    root = folders[0] if folders else None
    data = BookmarkStorage.load(window)

    all_files = sorted(data.keys())
    total_bookmarks = sum(len(b_list) for b_list in data.values())

    lines = [
        "=" * 80,
        f"RAPSCALLION BOOKMARKS ({total_bookmarks} bookmark{'s' if total_bookmarks != 1 else ''} across {len(all_files)} file{'s' if len(all_files) != 1 else ''})",
        "[Enter] Jump  |  [r] Rename  |  [t] Tag  |  [Del] Delete  |  [F5] Refresh  |  [Esc] Close",
        "=" * 80,
        "",
    ]

    if not all_files:
        lines.append("  No bookmarks found. Use Ctrl+F2 to toggle a bookmark at cursor.")
    else:
        for stored_file in all_files:
            target_path = resolve_target_path(stored_file, folders)
            is_missing = not os.path.exists(target_path)
            file_header = f"{stored_file} [MISSING]:" if is_missing else f"{stored_file}:"

            lines.append(file_header)
            file_bookmarks = sorted(data[stored_file], key=lambda x: (x.get("line", 1), x.get("col", 1)))
            for b in file_bookmarks:
                b_name = b.get("name", "Bookmark")
                b_line = max(1, int(b.get("line", 1)))
                b_col = max(1, int(b.get("col", 1)))
                b_cat = b.get("category", "")
                b_prev = b.get("preview", "").strip()

                loc_tag = f"{b_line}:{b_col}"
                cat_badge = f"[{b_cat}] " if b_cat else ""
                lines.append(f"  {loc_tag:<10}  {cat_badge}{b_name}")
                if b_prev:
                    clean_prev = b_prev[:120] + ("..." if len(b_prev) > 120 else "")
                    lines.append(f"        {clean_prev}")
            lines.append("")

    panel_text = "\n".join(lines)

    panel.set_read_only(False)
    panel.run_command("select_all")
    panel.run_command("left_delete")
    panel.run_command("append", {"characters": panel_text, "force": True, "scroll_to_end": False})
    panel.set_read_only(True)

    panel.settings().set("word_wrap", False)
    panel.settings().set("gutter", False)
    panel.settings().set("line_numbers", False)
    panel.settings().set("scroll_past_end", False)
    panel.settings().set("rapscallion_bookmarks_panel", True)

    panel.settings().set("result_file_regex", r"^([^\s\t].*?)(?:\s+\[MISSING\])?:$")
    panel.settings().set("result_line_regex", r"^\s+(\d+):?(\d+)?")
    if root:
        panel.settings().set("result_base_dir", root)

    panel.assign_syntax("Packages/RapscallionBookmarks/RapscallionBookmarksPanel.sublime-syntax")
    return panel


class RapscallionTogglePanelCommand(sublime_plugin.WindowCommand):
    """Toggles the bookmarks panel according to configured panel_mode ('bottom_panel' or 'side_dock')."""

    def run(self):
        window = self.window
        mode = str(get_setting("panel_mode", "bottom_panel")).lower()

        if mode == "side_dock":
            window.run_command("rapscallion_toggle_side_panel")
            return

        active = window.active_panel()
        if active == f"output.{OUTPUT_PANEL_NAME}":
            window.run_command("hide_panel")
        else:
            render_output_panel(window)
            window.run_command("show_panel", {"panel": f"output.{OUTPUT_PANEL_NAME}"})


class RapscallionRefreshPanelCommand(sublime_plugin.WindowCommand):
    """Refreshes the bottom dock bookmarks panel content."""

    def run(self):
        render_output_panel(self.window)
        sublime.status_message("Rapscallion Bookmarks: Panel refreshed.")


# ==============================================================================
# Panel Interaction Commands (Jump, Rename, Tag, Delete under cursor)
# ==============================================================================

_PANEL_ROW_RE = re.compile(r"^\s{2,4}(\d+)(?::(\d+))?\s{2,}(?:\[([a-zA-Z0-9_\-]+)\]\s+)?(.*)$")
_PANEL_FILE_HEADER_RE = re.compile(r"^([^\s\t].*?)(?:\s+\[MISSING\])?:$")


def get_bookmark_from_panel_cursor(view):
    """Parses `(stored_file, line_num, col_num, bookmark_dict)` at current panel cursor."""
    if not view.settings().get("rapscallion_bookmarks_panel"):
        return None

    sel = view.sel()
    if not sel:
        return None

    cursor_pt = sel[0].begin()
    cursor_line = view.substr(view.line(cursor_pt)).rstrip("\r\n")

    target_line = cursor_line
    line_pt = cursor_pt

    # If cursor is on preview row (indented with 8 spaces), inspect row directly above
    if target_line.startswith("        "):
        prev_row = view.rowcol(cursor_pt)[0] - 1
        if prev_row >= 0:
            line_pt = view.text_point(prev_row, 0)
            target_line = view.substr(view.line(line_pt)).rstrip("\r\n")

    m_row = _PANEL_ROW_RE.match(target_line)
    if not m_row:
        return None

    b_line = max(1, int(m_row.group(1)))
    b_col = max(1, int(m_row.group(2))) if m_row.group(2) else 1

    # Search backward for unindented file header ("path/to/file.ext:" or "path/to/file.ext [MISSING]:")
    cur_row = view.rowcol(line_pt)[0]
    stored_file = None
    for r in range(cur_row, -1, -1):
        raw_line = view.substr(view.line(view.text_point(r, 0))).rstrip("\r\n")
        m_file = _PANEL_FILE_HEADER_RE.match(raw_line)
        if m_file:
            stored_file = m_file.group(1)
            break

    if not stored_file:
        return None

    window = view.window()
    data = BookmarkStorage.load(window) if window else {}
    if stored_file in data:
        b = _find_bookmark_in_list(data[stored_file], None, b_line, b_col)
        if b:
            return stored_file, b_line, b_col, b

    return stored_file, b_line, b_col, None


class RapscallionPanelJumpCommand(sublime_plugin.TextCommand):
    """Jumps to the bookmark currently under cursor in the output panel."""

    def run(self, edit):
        result = get_bookmark_from_panel_cursor(self.view)
        if not result:
            return

        stored_file, b_line, b_col, b_dict = result
        window = self.view.window()
        if not window:
            return

        b_len = b_dict.get("len", 0) if b_dict else 0
        window.run_command("rapscallion_jump_bookmark", {
            "stored_file": stored_file,
            "line": b_line,
            "col": b_col,
            "length": b_len,
        })


class RapscallionPanelRenameCommand(sublime_plugin.TextCommand):
    """Renames the bookmark currently under cursor in the output panel."""

    def run(self, edit):
        result = get_bookmark_from_panel_cursor(self.view)
        if not result:
            return

        stored_file, b_line, b_col, b_dict = result
        b_id = b_dict.get("id") if b_dict else None
        current_name = b_dict.get("name", "") if b_dict else ""
        window = self.view.window()
        if not window:
            return

        def on_done(new_name):
            new_name = new_name.strip()
            if not new_name or new_name == current_name:
                return

            data = BookmarkStorage.load(window)
            if stored_file in data:
                target = _find_bookmark_in_list(data[stored_file], b_id, b_line, b_col)
                if target:
                    target["name"] = new_name
                    BookmarkStorage.save(window, data)
                    refresh_all_bookmark_views(window)
                    sublime.status_message(f"Bookmark renamed to '{new_name}'.")

        input_view = window.show_input_panel("Rename Bookmark:", current_name, on_done, None, None)
        schedule_select_all(input_view)


def _prompt_category_picker(window, current_cat, on_apply):
    categories = get_category_config()
    cat_keys = sorted(list(categories.keys()))
    options = (
        ["(No Category / Clear Tag)"]
        + [f"{k} — {categories[k].get('label', k)}" for k in cat_keys]
        + ["[Custom Tag...]"]
    )

    def on_select(idx):
        if idx == -1:
            return
        if idx == 0:
            on_apply("")
        elif idx == len(options) - 1:
            window.show_input_panel("Custom Tag / Category:", current_cat, on_apply, None, None)
        else:
            on_apply(cat_keys[idx - 1])

    window.show_quick_panel(options, on_select)


class RapscallionPanelSetTagCommand(sublime_plugin.TextCommand):
    """Sets or edits the category/tag for the bookmark currently under cursor in the output panel."""

    def run(self, edit):
        result = get_bookmark_from_panel_cursor(self.view)
        if not result:
            return

        stored_file, b_line, b_col, b_dict = result
        b_id = b_dict.get("id") if b_dict else None
        current_cat = b_dict.get("category", "") if b_dict else ""
        window = self.view.window()
        if not window:
            return

        def _apply_tag(new_tag):
            new_tag = new_tag.strip().lstrip("#")
            data = BookmarkStorage.load(window)
            if stored_file in data:
                target = _find_bookmark_in_list(data[stored_file], b_id, b_line, b_col)
                if target:
                    target["category"] = new_tag
                    BookmarkStorage.save(window, data)
                    refresh_all_bookmark_views(window)
                    sublime.status_message(f"Tag set to '{new_tag}'." if new_tag else "Tag cleared.")

        _prompt_category_picker(window, current_cat, _apply_tag)


class RapscallionPanelDeleteCommand(sublime_plugin.TextCommand):
    """Deletes the bookmark currently under cursor in the output panel."""

    def run(self, edit):
        result = get_bookmark_from_panel_cursor(self.view)
        if not result:
            return

        stored_file, b_line, b_col, b_dict = result
        b_id = b_dict.get("id") if b_dict else None
        b_name = b_dict.get("name", f"Line {b_line}") if b_dict else f"Line {b_line}"
        window = self.view.window()
        if not window:
            return

        if sublime.ok_cancel_dialog(f"Delete bookmark '{b_name}'?", "Delete"):
            data = BookmarkStorage.load(window)
            if stored_file in data:
                target = _find_bookmark_in_list(data[stored_file], b_id, b_line, b_col)
                if target is not None:
                    data[stored_file] = [b for b in data[stored_file] if b is not target]
                if not data[stored_file]:
                    del data[stored_file]
                BookmarkStorage.save(window, data)
                refresh_all_bookmark_views(window)
                sublime.status_message(f"Bookmark '{b_name}' deleted.")


# ==============================================================================
# In-Editor Commands (Toggle, Named, Tag, Cycling, Jump, Decorations)
# ==============================================================================

class RapscallionToggleBookmarkCommand(sublime_plugin.TextCommand):
    """Instantly toggles a bookmark at the cursor without prompting or jarring scrolling."""

    def is_enabled(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def is_visible(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window or not view.file_name():
            sublime.status_message("Rapscallion Bookmarks: Save file before bookmarking.")
            return

        file_path = view.file_name()
        if _is_blocked_buffer(file_path):
            sublime.status_message("Rapscallion Bookmarks: Cannot bookmark inside archive buffers.")
            return

        if not view.sel():
            return
        sel = view.sel()[0]
        line_region = view.line(sel)
        row, col = view.rowcol(sel.begin())
        line_num = row + 1
        col_num = col + 1
        sel_length = len(sel)
        line_text = view.substr(line_region).strip()

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, file_path, window)
        existing = None
        if stored_path in data:
            existing = next((b for b in data[stored_path] if b.get("line") == line_num), None)

        if existing:
            data[stored_path] = [b for b in data[stored_path] if b.get("line") != line_num]
            if not data[stored_path]:
                del data[stored_path]
            BookmarkStorage.save(window, data)
            sublime.status_message(f"Bookmark removed from line {line_num}.")
            refresh_all_bookmark_views(window)
        else:
            suggested = view.substr(sel).strip() if not sel.empty() else (line_text[:40] or f"Line {line_num}")
            data.setdefault(stored_path, []).append({
                "id": _new_bookmark_id(),
                "name": suggested,
                "line": line_num,
                "col": col_num,
                "len": sel_length,
                "preview": line_text,
                "category": "",
            })
            BookmarkStorage.save(window, data)
            sublime.status_message(f"Bookmark '{suggested}' added.")
            refresh_all_bookmark_views(window)
            flash_line_only(view, line_num)


class RapscallionSetNamedBookmarkCommand(sublime_plugin.TextCommand):
    """Prompts for a custom bookmark name and optional category."""

    def is_enabled(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def is_visible(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window or not view.file_name():
            sublime.status_message("Rapscallion Bookmarks: Save file before bookmarking.")
            return

        file_path = view.file_name()
        if _is_blocked_buffer(file_path):
            sublime.status_message("Rapscallion Bookmarks: Cannot bookmark inside archive buffers.")
            return

        if not view.sel():
            return
        sel = view.sel()[0]
        line_region = view.line(sel)
        row, col = view.rowcol(sel.begin())
        line_num = row + 1
        col_num = col + 1
        sel_length = len(sel)
        line_text = view.substr(line_region).strip()

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, file_path, window)
        existing_name = ""
        existing_cat = ""
        existing_id = _new_bookmark_id()
        if stored_path in data:
            existing = next((b for b in data[stored_path] if b.get("line") == line_num), None)
            if existing:
                existing_name = existing.get("name", "")
                existing_cat = existing.get("category", "")
                existing_id = existing.get("id") or existing_id

        suggested = existing_name or (view.substr(sel).strip() if not sel.empty() else (line_text[:40] or f"Line {line_num}"))

        def on_done(name):
            final_name = name.strip() or suggested
            detected_cat = existing_cat
            m_bracket = re.match(r"^\[([a-zA-Z0-9_\-]+)\]\s*(.*)$", final_name)
            m_hash = re.match(r"^#([a-zA-Z0-9_\-]+)\s+(.*)$", final_name)

            if m_bracket:
                detected_cat = m_bracket.group(1)
                final_name = m_bracket.group(2) or final_name
            elif m_hash:
                detected_cat = m_hash.group(1)
                final_name = m_hash.group(2) or final_name

            # Reload fresh storage so concurrent edits are never overwritten
            fresh_data = BookmarkStorage.load(window)
            key = find_stored_file_key(fresh_data, file_path, window)
            fresh_list = [b for b in fresh_data.get(key, []) if b.get("line") != line_num]
            fresh_list.append({
                "id": existing_id,
                "name": final_name,
                "line": line_num,
                "col": col_num,
                "len": sel_length,
                "preview": line_text,
                "category": detected_cat,
            })
            fresh_data[key] = fresh_list
            BookmarkStorage.save(window, fresh_data)
            sublime.status_message(f"Bookmark '{final_name}' saved.")
            refresh_all_bookmark_views(window)
            flash_line_only(view, line_num)

        input_view = window.show_input_panel("Bookmark Name (use #tag or [tag] to categorize):", suggested, on_done, None, None)
        schedule_select_all(input_view)


class RapscallionSetBookmarkCommand(RapscallionSetNamedBookmarkCommand):
    """Backwards compatibility alias for rapscallion_set_named_bookmark."""
    pass


class RapscallionTagBookmarkCommand(sublime_plugin.TextCommand):
    """Assigns or clears a category tag on the bookmark at cursor (creating one if absent)."""

    def is_enabled(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def run(self, edit):
        view = self.view
        window = view.window()
        file_path = view.file_name()
        if not window or not file_path or not view.sel() or _is_blocked_buffer(file_path):
            sublime.status_message("Rapscallion Bookmarks: Save file before tagging.")
            return

        sel = view.sel()[0]
        row, col = view.rowcol(sel.begin())
        line_num = row + 1
        col_num = col + 1
        line_text = view.substr(view.line(sel)).strip()

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, file_path, window)
        existing = next((b for b in data.get(stored_path, []) if b.get("line") == line_num), None)
        cur_cat = existing.get("category", "") if existing else ""

        def _apply(new_tag):
            tag_val = new_tag.strip().lstrip("#")
            fresh = BookmarkStorage.load(window)
            key = find_stored_file_key(fresh, file_path, window)
            items = fresh.setdefault(key, [])
            target = next((b for b in items if b.get("line") == line_num), None)
            if target is None:
                items.append({
                    "id": _new_bookmark_id(),
                    "name": line_text[:40] or f"Line {line_num}",
                    "line": line_num,
                    "col": col_num,
                    "len": len(sel),
                    "preview": line_text,
                    "category": tag_val,
                })
            else:
                target["category"] = tag_val
            BookmarkStorage.save(window, fresh)
            refresh_all_bookmark_views(window)
            sublime.status_message(f"Tag set to '{tag_val}'." if tag_val else "Tag cleared.")

        _prompt_category_picker(window, cur_cat, _apply)


class RapscallionNextBookmarkCommand(sublime_plugin.TextCommand):
    """Jumps to the next bookmark in the active file (wrapping around)."""

    def is_enabled(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window or not view.file_name() or not view.sel():
            return

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, view.file_name(), window)
        if stored_path not in data or not data[stored_path]:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks in this file.")
            return

        bookmarks = sorted(data[stored_path], key=lambda x: (x.get("line", 1), x.get("col", 1)))
        curr_line = view.rowcol(view.sel()[0].begin())[0] + 1
        next_b = next((b for b in bookmarks if b.get("line", 1) > curr_line), bookmarks[0])

        line = next_b.get("line", 1)
        flash_and_center_bookmark(view, line, next_b.get("col", 1), next_b.get("len", 0))
        sublime.status_message(f"Bookmark: {next_b.get('name', 'Bookmark')} (Line {line})")


class RapscallionPrevBookmarkCommand(sublime_plugin.TextCommand):
    """Jumps to the previous bookmark in the active file (wrapping around)."""

    def is_enabled(self):
        return not self.view.settings().get("is_rapscallion_zip_view", False)

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window or not view.file_name() or not view.sel():
            return

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, view.file_name(), window)
        if stored_path not in data or not data[stored_path]:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks in this file.")
            return

        bookmarks = sorted(data[stored_path], key=lambda x: (x.get("line", 1), x.get("col", 1)))
        curr_line = view.rowcol(view.sel()[0].begin())[0] + 1
        prev_b = next((b for b in reversed(bookmarks) if b.get("line", 1) < curr_line), bookmarks[-1])

        line = prev_b.get("line", 1)
        flash_and_center_bookmark(view, line, prev_b.get("col", 1), prev_b.get("len", 0))
        sublime.status_message(f"Bookmark: {prev_b.get('name', 'Bookmark')} (Line {line})")


class RapscallionNextProjectBookmarkCommand(sublime_plugin.WindowCommand):
    """Steps to the next bookmark across all project files."""

    def run(self):
        window = self.window
        data = BookmarkStorage.load(window)
        if not data:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks found.")
            return

        all_bookmarks = [
            (s_file, b)
            for s_file in sorted(data.keys())
            for b in sorted(data[s_file], key=lambda x: (x.get("line", 1), x.get("col", 1)))
        ]
        if not all_bookmarks:
            return

        active_view = window.active_view()
        curr_file = find_stored_file_key(data, active_view.file_name(), window) if active_view and active_view.file_name() else ""
        curr_line = (active_view.rowcol(active_view.sel()[0].begin())[0] + 1) if active_view and active_view.sel() else 0

        target_entry = None
        for s_file, b in all_bookmarks:
            if (s_file == curr_file and b.get("line", 1) > curr_line) or (s_file > curr_file):
                target_entry = (s_file, b)
                break
        target_entry = target_entry or all_bookmarks[0]

        s_file, b = target_entry
        window.run_command("rapscallion_jump_bookmark", {
            "stored_file": s_file,
            "line": b.get("line", 1),
            "col": b.get("col", 1),
            "length": b.get("len", 0),
        })


class RapscallionPrevProjectBookmarkCommand(sublime_plugin.WindowCommand):
    """Steps to the previous bookmark across all project files."""

    def run(self):
        window = self.window
        data = BookmarkStorage.load(window)
        if not data:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks found.")
            return

        all_bookmarks = [
            (s_file, b)
            for s_file in sorted(data.keys())
            for b in sorted(data[s_file], key=lambda x: (x.get("line", 1), x.get("col", 1)))
        ]
        if not all_bookmarks:
            return

        active_view = window.active_view()
        curr_file = find_stored_file_key(data, active_view.file_name(), window) if active_view and active_view.file_name() else ""
        curr_line = (active_view.rowcol(active_view.sel()[0].begin())[0] + 1) if active_view and active_view.sel() else 0

        target_entry = None
        for s_file, b in reversed(all_bookmarks):
            if (s_file == curr_file and b.get("line", 1) < curr_line) or (s_file < curr_file):
                target_entry = (s_file, b)
                break
        target_entry = target_entry or all_bookmarks[-1]

        s_file, b = target_entry
        window.run_command("rapscallion_jump_bookmark", {
            "stored_file": s_file,
            "line": b.get("line", 1),
            "col": b.get("col", 1),
            "length": b.get("len", 0),
        })


class RapscallionClearFileBookmarksCommand(sublime_plugin.TextCommand):
    """Clears all bookmarks in the current active file."""

    def run(self, edit):
        view = self.view
        window = view.window()
        if not window or not view.file_name():
            return

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, view.file_name(), window)
        if stored_path in data:
            del data[stored_path]
            BookmarkStorage.save(window, data)
            refresh_all_bookmark_views(window)
            sublime.status_message("Rapscallion Bookmarks: Cleared all bookmarks in current file.")


class RapscallionClearAllBookmarksCommand(sublime_plugin.WindowCommand):
    """Clears all bookmarks in the entire project after confirmation."""

    def run(self):
        window = self.window
        data = BookmarkStorage.load(window)
        total = sum(len(b_list) for b_list in data.values())
        if total == 0:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks to clear.")
            return

        if sublime.ok_cancel_dialog(f"Are you sure you want to delete all {total} bookmarks in this project?", "Clear All"):
            BookmarkStorage.save(window, {})
            refresh_all_bookmark_views(window)
            sublime.status_message("Rapscallion Bookmarks: All bookmarks cleared.")


class RapscallionCleanDeadBookmarksCommand(sublime_plugin.WindowCommand):
    """Prunes bookmarks pointing to files that no longer exist on disk."""

    def run(self):
        window = self.window
        folders = get_project_folders(window)
        data = BookmarkStorage.load(window)
        dead_files = [
            s_file for s_file in list(data.keys())
            if not os.path.exists(resolve_target_path(s_file, folders))
        ]

        if not dead_files:
            sublime.status_message("Rapscallion Bookmarks: No dead/missing bookmarks found.")
            return

        if sublime.ok_cancel_dialog(f"Remove bookmarks for {len(dead_files)} missing file(s)?\n" + "\n".join(dead_files[:5]), "Prune"):
            for df in dead_files:
                del data[df]
            BookmarkStorage.save(window, data)
            refresh_all_bookmark_views(window)
            sublime.status_message(f"Rapscallion Bookmarks: Pruned bookmarks for {len(dead_files)} file(s).")


class RapscallionExportMarkdownCommand(sublime_plugin.WindowCommand):
    """Generates a GitHub-flavored Markdown checklist of all project bookmarks."""

    def run(self):
        window = self.window
        data = BookmarkStorage.load(window)
        if not data:
            sublime.status_message("Rapscallion Bookmarks: No bookmarks to export.")
            return

        lines = [
            "# Project Bookmarks",
            "",
            "> Exported via Rapscallion Bookmarks",
            "",
        ]

        for s_file in sorted(data.keys()):
            lines.append(f"### `{s_file}`")
            lines.append("")
            file_bookmarks = sorted(data[s_file], key=lambda x: (x.get("line", 1), x.get("col", 1)))
            for b in file_bookmarks:
                b_name = b.get("name", "Bookmark")
                b_line = max(1, int(b.get("line", 1)))
                b_cat = b.get("category", "")
                b_prev = b.get("preview", "").strip()

                cat_prefix = f"**[{b_cat}]** " if b_cat else ""
                lines.append(f"- [ ] `Line {b_line}`: {cat_prefix}{b_name}")
                if b_prev:
                    lines.append(f"  > `{b_prev}`")
            lines.append("")

        md_content = "\n".join(lines)
        sublime.set_clipboard(md_content)

        scratch = window.new_file()
        scratch.set_name("Project Bookmarks Export.md")
        scratch.set_scratch(True)
        scratch.assign_syntax("Packages/Markdown/Markdown.sublime-syntax")
        scratch.run_command("append", {"characters": md_content})
        sublime.status_message("Rapscallion Bookmarks: Markdown checklist copied to clipboard and opened.")


class RapscallionJumpBookmarkCommand(sublime_plugin.WindowCommand):
    """Navigates to a bookmark, ensuring centering, focus, and flash highlight."""

    def run(self, stored_file, line=1, col=1, length=0):
        window = self.window
        folders = get_project_folders(window)
        target_path = resolve_target_path(stored_file, folders)

        if not os.path.exists(target_path):
            sublime.status_message(f"Rapscallion Bookmarks: File not found ({stored_file})")
            return

        if window.num_groups() > 1 and find_bookmark_sheet(window):
            window.focus_group(get_editor_group())

        key = norm_path_key(target_path)
        line_i, col_i, len_i = max(1, int(line)), max(1, int(col)), max(0, int(length))
        PENDING_HIGHLIGHTS[key] = (line_i, col_i, len_i)
        target_view = window.open_file(f"{target_path}:{line_i}:{col_i}", sublime.ENCODED_POSITION)
        if target_view and not target_view.is_loading():
            PENDING_HIGHLIGHTS.pop(key, None)
            flash_and_center_bookmark(target_view, line_i, col_i, len_i)


class RapscallionRefreshDecorationsCommand(sublime_plugin.TextCommand):
    """Refreshes gutter badges and per-bookmark hidden UUID tracking regions."""

    def run(self, edit):
        view = self.view

        if view.settings().get("is_rapscallion_zip_view", False):
            self._erase_all_regions(view)
            return

        window = view.window()
        file_path = view.file_name()
        if not window or not file_path:
            return

        if _is_blocked_buffer(file_path):
            self._erase_all_regions(view)
            return

        data = BookmarkStorage.load(window)
        stored_path = find_stored_file_key(data, file_path, window)
        self._erase_all_regions(view)

        if stored_path not in data:
            return

        regions_by_category = {}
        tracked_ids = []
        for b in data[stored_path]:
            cat = b.get("category", "")
            b_id = b.get("id", "")
            b_line = max(1, int(b.get("line", 1)))
            b_col = max(1, int(b.get("col", 1)))
            pt = view.text_point(b_line - 1, b_col - 1)
            reg = sublime.Region(pt, pt)
            regions_by_category.setdefault(cat, []).append(reg)

            if b_id:
                t_key = f"{TRACK_KEY_PREFIX}{b_id}"
                tracked_ids.append(t_key)
                view.add_regions(
                    t_key,
                    [reg],
                    "",
                    "",
                    sublime.HIDDEN | sublime.PERSISTENT,
                )

        added_keys = []
        for cat, regions in regions_by_category.items():
            scope, icon, _ = get_category_info(cat)
            key = f"{REGION_KEY_PREFIX}_{cat}" if cat else REGION_KEY_PREFIX
            added_keys.append(key)
            view.add_regions(
                key,
                regions,
                scope,
                icon,
                sublime.PERSISTENT | sublime.DRAW_NO_FILL | sublime.DRAW_NO_OUTLINE,
            )
        view.settings().set("rapscallion_bookmark_region_keys", added_keys)
        view.settings().set("rapscallion_bookmark_track_keys", tracked_ids)

    def _erase_all_regions(self, view):
        categories = get_category_config()
        keys = set(view.settings().get("rapscallion_bookmark_region_keys", []))
        keys.update(view.settings().get("rapscallion_bookmark_track_keys", []))
        keys.add(REGION_KEY_PREFIX)
        for cat in categories.keys():
            keys.add(f"{REGION_KEY_PREFIX}_{cat}")
        for key in keys:
            view.erase_regions(key)
        view.settings().erase("rapscallion_bookmark_region_keys")
        view.settings().erase("rapscallion_bookmark_track_keys")


# ==============================================================================
# Side Dock HTML Sheet (Theme-Aware, Category Filters, Preview Snippets)
# ==============================================================================

def build_panel_html(window):
    data = BookmarkStorage.load(window)
    folders = get_project_folders(window)
    all_files = sorted(data.keys())
    total_files = len(all_files)
    total_bookmarks = sum(len(b_list) for b_list in data.values())

    active_filter = get_sheet_category_filter(window)
    present_cats = sorted({
        b.get("category", "")
        for entries in data.values()
        for b in entries
        if b.get("category", "")
    })

    collapsed = get_collapsed_files(window)
    all_collapsed = (total_files > 0 and len(collapsed.intersection(set(all_files))) == total_files)
    toggle_label = "Expand All" if all_collapsed else "Collapse All"
    toggle_cmd = "rapscallion_expand_all_bookmarks" if all_collapsed else "rapscallion_collapse_all_bookmarks"

    max_label_chars = get_dynamic_max_chars(window)

    css = """
    <style>
        body {
            background-color: var(--background);
            color: var(--foreground);
            font-family: monospace;
            margin: 0;
            padding: 8px 10px;
            font-size: 11px;
            white-space: nowrap;
        }
        a { text-decoration: none; color: inherit; }
        .header-box { margin-bottom: 4px; line-height: 1.4; white-space: nowrap; overflow: hidden; }
        .meta-line { color: var(--foreground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .meta-label { color: color(var(--foreground) alpha(0.55)); display: inline-block; width: 76px; }
        .double-divider { border-bottom: 2px solid color(var(--foreground) alpha(0.25)); margin: 6px 0; }
        .tree-toolbar { margin: 4px 0 6px 0; white-space: nowrap; }
        .tool-btn { color: var(--bluish); padding: 2px 5px; }
        .filter-bar { margin: 4px 0 6px 0; white-space: normal; line-height: 1.7; }
        .filter-pill {
            color: var(--bluish);
            background-color: color(var(--background) blend(var(--bluish) 86%));
            padding: 1px 5px;
            border-radius: 3px;
            font-size: 10px;
            margin-right: 4px;
        }
        .filter-pill.active {
            color: var(--yellowish);
            background-color: color(var(--background) blend(var(--yellowish) 78%));
            font-weight: bold;
        }
        .file-banner { margin-top: 8px; margin-bottom: 2px; font-weight: bold; color: var(--foreground); }
        .missing-badge { color: var(--redish); font-size: 10px; margin-left: 4px; }
        .bookmark-row { margin: 2px 0; padding-left: 8px; line-height: 1.3; }
        .preview-row {
            padding-left: 26px;
            color: color(var(--foreground) alpha(0.55));
            font-size: 10px;
            margin-bottom: 3px;
        }
        .tree-stem { color: color(var(--foreground) alpha(0.32)); }
        .line-pill { color: var(--yellowish); font-size: 10px; }
        .tag-pill { color: var(--purplish); font-size: 10px; margin-right: 4px; }
        .bookmark-link { color: var(--greenish); }
        .edit-badge { color: var(--bluish); font-size: 10px; padding: 0 3px; }
        .del-badge { color: var(--redish); font-size: 10px; padding: 0 3px; }
    </style>
    """

    content = [
        '<div class="header-box">',
        f'<div class="meta-line"><span class="meta-label">Files:</span>{total_files}</div>',
        f'<div class="meta-line"><span class="meta-label">Bookmarks:</span>{total_bookmarks}</div>',
        '</div>',
        '<div class="double-divider"></div>',
        '<div class="tree-toolbar">'
        f'<a class="tool-btn" href="subl:{toggle_cmd}">{toggle_label}</a>'
        ' &nbsp;|&nbsp; '
        '<a class="tool-btn" href="subl:rapscallion_refresh_side_panel">Refresh</a>'
        '</div>',
    ]

    if present_cats:
        all_cls = "filter-pill active" if not active_filter else "filter-pill"
        all_href = 'subl:rapscallion_filter_sheet_category {"category":""}'
        pills = [f'<a class="{all_cls}" href="{html.escape(all_href)}">All</a>']
        for cat in present_cats:
            cls = "filter-pill active" if active_filter == cat else "filter-pill"
            c_href = f"subl:rapscallion_filter_sheet_category {json.dumps({'category': cat})}"
            pills.append(f'<a class="{cls}" href="{html.escape(c_href)}">{html.escape(cat)}</a>')
        content.append(f'<div class="filter-bar">{"".join(pills)}</div>')

    for stored_file in all_files:
        bookmarks = sorted(data[stored_file], key=lambda x: (x.get("line", 1), x.get("col", 1)))
        if active_filter:
            bookmarks = [b for b in bookmarks if b.get("category", "") == active_filter]
            if not bookmarks:
                continue

        is_missing = not os.path.exists(resolve_target_path(stored_file, folders))
        missing_html = '<span class="missing-badge">[MISSING]</span>' if is_missing else ""

        is_collapsed = stored_file in collapsed
        arrow = "+" if is_collapsed else "-"
        disp_file = html.escape(stored_file)
        toggle_args = html.escape(json.dumps({"stored_file": stored_file}))
        toggle_href = f"subl:rapscallion_toggle_file_branch {toggle_args}"

        content.append(f'<div class="file-banner"><a href="{toggle_href}">{arrow} {disp_file}</a>{missing_html}</div>')

        if not is_collapsed:
            for i, b in enumerate(bookmarks):
                is_last = (i == len(bookmarks) - 1)
                branch = "`--" if is_last else "|--"
                b_id = b.get("id", "")
                raw_name = b.get("name", "Bookmark")
                b_line = max(1, int(b.get("line", 1)))
                b_col = max(1, int(b.get("col", 1)))
                b_len = max(0, int(b.get("len", 0)))
                b_cat = b.get("category", "")
                raw_prev = b.get("preview", "").strip()

                tag_html = f'<span class="tag-pill">[{html.escape(b_cat)}]</span>' if b_cat else ""

                disp_name = raw_name if len(raw_name) <= max_label_chars else raw_name[:max_label_chars - 1] + "..."
                b_name = html.escape(disp_name)
                tooltip_name = html.escape(f"{raw_name} (Line {b_line})")

                jump_args = html.escape(json.dumps({"stored_file": stored_file, "line": b_line, "col": b_col, "length": b_len}))
                ident_args = html.escape(json.dumps({"stored_file": stored_file, "line": b_line, "col": b_col, "bookmark_id": b_id}))

                jump_href = f"subl:rapscallion_jump_bookmark {jump_args}"
                rename_href = f"subl:rapscallion_rename_from_sheet {ident_args}"
                tag_href = f"subl:rapscallion_tag_from_sheet {ident_args}"
                delete_href = f"subl:rapscallion_delete_from_sheet {ident_args}"

                content.append(
                    f'<div class="bookmark-row">'
                    f'<span class="tree-stem">{branch} </span><span class="line-pill">L:{b_line}</span> {tag_html}'
                    f'<a class="bookmark-link" href="{jump_href}" title="{tooltip_name}">{b_name}</a> '
                    f'<a href="{rename_href}" title="Rename"><span class="edit-badge">edit</span></a> '
                    f'<a href="{tag_href}" title="Set Category Tag"><span class="tag-pill">tag</span></a> '
                    f'<a href="{delete_href}" title="Delete"><span class="del-badge">x</span></a>'
                    f'</div>'
                )
                if raw_prev:
                    prev_clip = raw_prev if len(raw_prev) <= max_label_chars else raw_prev[:max_label_chars - 1] + "..."
                    content.append(f'<div class="preview-row">{html.escape(prev_clip)}</div>')

    return f"<html><head>{css}</head><body>{''.join(content)}</body></html>"


class RapscallionRefreshSidePanelCommand(sublime_plugin.WindowCommand):
    def run(self):
        sheet = find_bookmark_sheet(self.window)
        if sheet:
            sheet.set_contents(build_panel_html(self.window))


class RapscallionFilterSheetCategoryCommand(sublime_plugin.WindowCommand):
    def run(self, category=""):
        cat = category.strip() or None
        if cat:
            SHEET_FILTER_BY_WINDOW[self.window.id()] = cat
        else:
            SHEET_FILTER_BY_WINDOW.pop(self.window.id(), None)
        refresh_all_bookmark_views(self.window)


class RapscallionToggleFileBranchCommand(sublime_plugin.WindowCommand):
    def run(self, stored_file):
        collapsed = get_collapsed_files(self.window)
        if stored_file in collapsed:
            collapsed.remove(stored_file)
        else:
            collapsed.add(stored_file)
        refresh_all_bookmark_views(self.window)


class RapscallionExpandAllBookmarksCommand(sublime_plugin.WindowCommand):
    def run(self):
        get_collapsed_files(self.window).clear()
        refresh_all_bookmark_views(self.window)


class RapscallionCollapseAllBookmarksCommand(sublime_plugin.WindowCommand):
    def run(self):
        collapsed = get_collapsed_files(self.window)
        data = BookmarkStorage.load(self.window)
        for key in data.keys():
            collapsed.add(key)
        refresh_all_bookmark_views(self.window)


class RapscallionRenameFromSheetCommand(sublime_plugin.WindowCommand):
    def run(self, stored_file, line=1, col=1, bookmark_id=None):
        window = self.window
        line = max(1, int(line))
        col = max(1, int(col))
        data = BookmarkStorage.load(window)
        current_name = ""

        if stored_file in data:
            target_b = _find_bookmark_in_list(data[stored_file], bookmark_id, line, col)
            if target_b:
                current_name = target_b.get("name", "")

        def on_done(new_name):
            new_name = new_name.strip()
            if not new_name or new_name == current_name:
                return
            fresh_data = BookmarkStorage.load(window)
            if stored_file not in fresh_data:
                return
            target = _find_bookmark_in_list(fresh_data[stored_file], bookmark_id, line, col)
            if target:
                target["name"] = new_name
                BookmarkStorage.save(window, fresh_data)
                refresh_all_bookmark_views(window)

        input_view = window.show_input_panel("Rename Bookmark:", current_name, on_done, None, None)
        schedule_select_all(input_view)


class RapscallionTagFromSheetCommand(sublime_plugin.WindowCommand):
    def run(self, stored_file, line=1, col=1, bookmark_id=None):
        window = self.window
        line = max(1, int(line))
        col = max(1, int(col))
        data = BookmarkStorage.load(window)
        target_b = _find_bookmark_in_list(data.get(stored_file, []), bookmark_id, line, col)
        current_cat = target_b.get("category", "") if target_b else ""

        def _apply(new_tag):
            tag_val = new_tag.strip().lstrip("#")
            fresh = BookmarkStorage.load(window)
            target = _find_bookmark_in_list(fresh.get(stored_file, []), bookmark_id, line, col)
            if target:
                target["category"] = tag_val
                BookmarkStorage.save(window, fresh)
                refresh_all_bookmark_views(window)
                sublime.status_message(f"Tag set to '{tag_val}'." if tag_val else "Tag cleared.")

        _prompt_category_picker(window, current_cat, _apply)


class RapscallionDeleteFromSheetCommand(sublime_plugin.WindowCommand):
    def run(self, stored_file, line=1, col=1, bookmark_id=None):
        window = self.window
        line = max(1, int(line))
        col = max(1, int(col))
        data = BookmarkStorage.load(window)

        if stored_file in data:
            target_b = _find_bookmark_in_list(data[stored_file], bookmark_id, line, col)
            b_name = target_b.get("name", "Bookmark") if target_b else "Bookmark"

            if sublime.ok_cancel_dialog(f"Delete '{b_name}'?", "Delete"):
                if target_b is not None:
                    data[stored_file] = [b for b in data[stored_file] if b is not target_b]
                if not data[stored_file]:
                    del data[stored_file]
                BookmarkStorage.save(window, data)
                refresh_all_bookmark_views(window)


class RapscallionToggleSidePanelCommand(sublime_plugin.WindowCommand):
    """Optional side column HTML view with layout preservation and Markdown panel coordination."""

    def run(self, side=None):
        window = self.window
        eff_side = str(side or get_setting("side", "right")).lower()
        width = max(0.05, min(0.80, float(get_setting("panel_width", 0.22))))

        panel_sheet = find_bookmark_sheet(window)
        if panel_sheet:
            save_current_panel_width(window)
            window.settings().erase(PANEL_ID_KEY)
            if window.settings().get(ACTIVE_SIDE_PANEL_KEY) == "bookmarks":
                window.settings().erase(ACTIVE_SIDE_PANEL_KEY)
            self._restore_layout(window)
            panel_sheet.close()
            return

        # Close competing RapscallionMarkdown or RapscallionProjects side sheet cleanly before opening Bookmarks sheet
        competing = window.settings().get(ACTIVE_SIDE_PANEL_KEY)
        if competing == "markdown":
            window.run_command("rapscallion_markdown_toggle_preview")
        elif competing == "projects":
            window.run_command("rapscallion_projects_toggle_manager")

        _SAVED_LAYOUTS_BY_WINDOW[window.id()] = window.layout()

        panel_group = get_panel_group(eff_side)
        editor_group = get_editor_group(eff_side)

        if eff_side == "left":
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

        window.set_layout(layout)
        html_content = build_panel_html(window)
        sheet = window.new_html_sheet("Bookmarks", html_content, group=panel_group)
        window.settings().set(PANEL_ID_KEY, sheet.id())
        window.settings().set(ACTIVE_SIDE_PANEL_KEY, "bookmarks")
        self._start_panel_watchdog(window)
        window.focus_group(editor_group)

    def _start_panel_watchdog(self, window):
        wid = window.id()
        if wid in _WATCHED_WINDOWS:
            return
        _WATCHED_WINDOWS.add(wid)

        def _tick():
            if not window.is_valid():
                _WATCHED_WINDOWS.discard(wid)
                _SAVED_LAYOUTS_BY_WINDOW.pop(wid, None)
                return
            if not window.settings().has(PANEL_ID_KEY):
                _WATCHED_WINDOWS.discard(wid)
                return
            if find_bookmark_sheet(window) is None:
                _WATCHED_WINDOWS.discard(wid)
                self._collapse_layout(window)
                return
            sublime.set_timeout(_tick, 250)

        sublime.set_timeout(_tick, 250)

    def _collapse_layout(self, window):
        window.settings().erase(PANEL_ID_KEY)
        if window.settings().get(ACTIVE_SIDE_PANEL_KEY) == "bookmarks":
            window.settings().erase(ACTIVE_SIDE_PANEL_KEY)
        self._restore_layout(window)

    def _restore_layout(self, window=None):
        win = window or self.window
        saved = _SAVED_LAYOUTS_BY_WINDOW.pop(win.id(), None)
        if saved and isinstance(saved, dict) and "cols" in saved:
            win.set_layout(saved)
        else:
            win.set_layout({
                "cols": [0.0, 1.0],
                "rows": [0.0, 1.0],
                "cells": [[0, 0, 1, 1]],
            })


# ==============================================================================
# Event Listeners (UUID Drift Tracking, Status Bar, Hover Popup, Sync)
# ==============================================================================

class RapscallionBookmarksListener(sublime_plugin.EventListener):
    def on_activated(self, view):
        try:
            window = view.window()
            if not window:
                return

            if window.num_groups() > 1:
                sheet = find_bookmark_sheet(window)
                if sheet:
                    panel_group = get_panel_group()
                    editor_group = get_editor_group()
                    view_group, _ = window.get_view_index(view)
                    if view_group == panel_group:
                        window.set_view_index(view, editor_group, len(window.views_in_group(editor_group)))
                        window.focus_group(editor_group)
                        window.focus_view(view)
                elif window.settings().has(PANEL_ID_KEY):
                    sublime.set_timeout(lambda: self._check_collapse(window), 0)

            self._check_highlights(view)
            view.run_command("rapscallion_refresh_decorations")
            _update_view_status_bar(view, window=window)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_activated: {e}")

    def on_selection_modified_async(self, view):
        try:
            _update_view_status_bar(view)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_selection_modified_async: {e}")

    def on_pre_save(self, view):
        """UUID-based Line-Drift Sync: updates each bookmark independently across edits/deletions."""
        try:
            window = view.window()
            file_path = view.file_name()
            if not window or not file_path:
                return

            data = BookmarkStorage.load(window)
            stored_path = find_stored_file_key(data, file_path, window)
            if stored_path not in data or not data[stored_path]:
                return

            changed = False
            for b in data[stored_path]:
                b_id = b.get("id")
                if not b_id:
                    continue
                regs = view.get_regions(f"{TRACK_KEY_PREFIX}{b_id}")
                if not regs:
                    continue
                r = regs[0]
                row, col = view.rowcol(r.begin())
                new_line = row + 1
                new_col = col + 1
                new_prev = view.substr(view.line(r.begin())).strip()
                if b.get("line") != new_line or b.get("col") != new_col or b.get("preview") != new_prev:
                    b["line"] = new_line
                    b["col"] = new_col
                    b["preview"] = new_prev
                    changed = True

            if changed:
                BookmarkStorage.save(window, data)
                sublime.set_timeout(lambda: refresh_all_bookmark_views(window), 0)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_pre_save drift sync: {e}")

    def on_hover(self, view, point, hover_zone):
        """Displays theme-aware minihtml popup on gutter icon hover."""
        try:
            if hover_zone != sublime.HOVER_GUTTER or not get_setting("gutter_hover_popup", True):
                return

            window = view.window()
            file_path = view.file_name()
            if not window or not file_path:
                return

            data = BookmarkStorage.load(window)
            stored_path = find_stored_file_key(data, file_path, window)
            if stored_path not in data:
                return

            hover_line = view.rowcol(point)[0] + 1
            target_b = next((b for b in data[stored_path] if b.get("line") == hover_line), None)
            if not target_b:
                return

            b_id = target_b.get("id", "")
            b_name = html.escape(target_b.get("name", "Bookmark"))
            b_cat = target_b.get("category", "")
            b_line = max(1, int(target_b.get("line", hover_line)))
            b_col = max(1, int(target_b.get("col", 1)))
            b_len = max(0, int(target_b.get("len", 0)))
            raw_prev = target_b.get("preview", "")
            clipped_prev = raw_prev[:70] + ("..." if len(raw_prev) > 70 else "")
            b_prev = html.escape(clipped_prev)

            tag_badge = f'<span style="color: var(--purplish); font-weight: bold;">[{html.escape(b_cat)}] </span>' if b_cat else ""

            jump_args = html.escape(json.dumps({"stored_file": stored_path, "line": b_line, "col": b_col, "length": b_len}))
            ident_args = html.escape(json.dumps({"stored_file": stored_path, "line": b_line, "col": b_col, "bookmark_id": b_id}))

            popup_html = f"""
            <body id="rapscallion-hover-popup" style="margin: 0; padding: 6px 10px; font-family: sans-serif; font-size: 11px; background-color: var(--background); color: var(--foreground);">
                <div style="font-weight: bold; margin-bottom: 3px;">★ {tag_badge}{b_name} <span style="color: color(var(--foreground) alpha(0.55)); font-weight: normal;">(L:{b_line})</span></div>
                <div style="color: var(--greenish); font-family: monospace; margin-bottom: 6px;">{b_prev}</div>
                <div>
                    <a style="color: var(--bluish); text-decoration: none;" href="subl:rapscallion_jump_bookmark {jump_args}">Jump</a> &nbsp;|&nbsp;
                    <a style="color: var(--yellowish); text-decoration: none;" href="subl:rapscallion_rename_from_sheet {ident_args}">Rename</a> &nbsp;|&nbsp;
                    <a style="color: var(--purplish); text-decoration: none;" href="subl:rapscallion_tag_from_sheet {ident_args}">Tag</a> &nbsp;|&nbsp;
                    <a style="color: var(--redish); text-decoration: none;" href="subl:rapscallion_delete_from_sheet {ident_args}">Delete</a>
                </div>
            </body>
            """

            view.show_popup(
                popup_html,
                flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                location=point,
                max_width=500,
            )
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_hover: {e}")

    def on_pre_close(self, view):
        try:
            window = view.window()
            if window and window.settings().has(PANEL_ID_KEY):
                sublime.set_timeout(lambda: self._check_collapse(window), 50)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_pre_close: {e}")

    def on_window_command(self, window, command_name, args):
        try:
            if command_name in ("close", "close_by_index", "close_sheet", "close_file"):
                if window.settings().has(PANEL_ID_KEY):
                    save_current_panel_width(window)
                    sublime.set_timeout(lambda: self._check_collapse(window), 50)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_window_command: {e}")
        return None

    def on_pre_close_window(self, window):
        try:
            wid = window.id()
            COLLAPSED_FILES_BY_WINDOW.pop(wid, None)
            SHEET_FILTER_BY_WINDOW.pop(wid, None)
            _SAVED_LAYOUTS_BY_WINDOW.pop(wid, None)
            _WATCHED_WINDOWS.discard(wid)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_pre_close_window: {e}")

    def _check_collapse(self, window):
        try:
            if not window.is_valid():
                return
            if window.settings().has(PANEL_ID_KEY) and not find_bookmark_sheet(window):
                window.settings().erase(PANEL_ID_KEY)
                if window.settings().get(ACTIVE_SIDE_PANEL_KEY) == "bookmarks":
                    window.settings().erase(ACTIVE_SIDE_PANEL_KEY)
                saved = _SAVED_LAYOUTS_BY_WINDOW.pop(window.id(), None)
                if window.num_groups() > 1:
                    if saved and isinstance(saved, dict) and "cols" in saved:
                        window.set_layout(saved)
                    else:
                        window.set_layout({
                            "cols": [0.0, 1.0],
                            "rows": [0.0, 1.0],
                            "cells": [[0, 0, 1, 1]],
                        })
        except Exception as e:
            print(f"[RapscallionBookmarks] Error collapsing panel layout: {e}")

    def on_load(self, view):
        try:
            self._check_highlights(view)
            view.run_command("rapscallion_refresh_decorations")
            _update_view_status_bar(view)
        except Exception as e:
            print(f"[RapscallionBookmarks] Error in on_load: {e}")

    def _check_highlights(self, view):
        file_path = view.file_name()
        if not file_path:
            return
        key = norm_path_key(file_path)
        if key in PENDING_HIGHLIGHTS:
            line, col, length = PENDING_HIGHLIGHTS.pop(key)
            flash_and_center_bookmark(view, line, col, length)

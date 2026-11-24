import datetime
import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile

import sublime
import sublime_plugin

SETTINGS_FILE = "RapscallionZip.sublime-settings"
DEFAULT_ARCHIVE_EXTENSIONS = (
    ".zip",
    ".jar",
    ".war",
    ".nupkg",
    ".whl",
    ".epub",
    ".apk",
    ".sublime-package",
)

ACTIVE_ZIP_VIEWS = {}  # (window_id, norm_path) -> view_id
_EXTRACT_CHUNK_BYTES = 64 * 1024


def get_cache_root():
    return os.path.abspath(os.path.join(tempfile.gettempdir(), "RapscallionTools_ZipCache"))


def open_with_default_app(path):
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def get_setting(key, default=None):
    return sublime.load_settings(SETTINGS_FILE).get(key, default)


def get_archive_extensions():
    configured = get_setting("archive_extensions", None)
    if not isinstance(configured, list) or not configured:
        return DEFAULT_ARCHIVE_EXTENSIONS
    result = []
    for item in configured:
        if not isinstance(item, str):
            continue
        ext = item.strip().lower()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        if ext not in result:
            result.append(ext)
    return tuple(result) if result else DEFAULT_ARCHIVE_EXTENSIONS


def normalize_path(path):
    if not path:
        return ""
    expanded = os.path.expandvars(os.path.expanduser(path.strip()))
    return os.path.normcase(os.path.abspath(os.path.realpath(expanded)))


def format_size(bytes_val):
    for unit in ("B", "KB", "MB", "GB"):
        if bytes_val < 1024.0:
            return "{0:.1f} {1}".format(bytes_val, unit) if unit != "B" else "{0} B".format(bytes_val)
        bytes_val /= 1024.0
    return "{0:.1f} TB".format(bytes_val)


def is_ignored(filename, patterns):
    if not patterns:
        return False
    norm = filename.replace("\\", "/")
    parts = [p for p in norm.strip("/").split("/") if p]
    base = parts[-1] if parts else norm
    for pattern in patterns:
        if not pattern:
            continue
        pat_norm = pattern.replace("\\", "/")
        if fnmatch.fnmatch(norm, pat_norm) or fnmatch.fnmatch(base, pat_norm):
            return True
        if parts:
            for idx in range(len(parts)):
                sub_path = "/".join(parts[idx:])
                if fnmatch.fnmatch(sub_path, pat_norm) or fnmatch.fnmatch(parts[idx], pat_norm):
                    return True
    return False


def _resolve_safe_extract_path(base_dir, member_name):
    if not member_name:
        raise ValueError("Empty archive member path.")
    if member_name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", member_name):
        raise ValueError("Absolute path traversal blocked: {0}".format(member_name))

    norm_member = member_name.replace("\\", "/")
    raw_parts = [p for p in norm_member.split("/") if p and p != "."]
    if not raw_parts or any(p == ".." for p in raw_parts):
        raise ValueError("Path traversal detected in archive entry: {0}".format(member_name))

    base_real = os.path.realpath(base_dir)
    target_real = os.path.realpath(os.path.join(base_real, *raw_parts))

    try:
        is_inside = os.path.commonpath([base_real, target_real]) == base_real and target_real != base_real
    except ValueError:
        is_inside = False

    if not is_inside:
        raise ValueError("Symlink or path escape blocked: {0}".format(member_name))

    return target_real


def _stream_extract_member(zf, info, target_path, max_file_bytes=0, remaining_total_bytes=None):
    parent = os.path.dirname(target_path)
    if parent:
        os.makedirs(parent, exist_ok=True)

    written = 0
    try:
        with zf.open(info, "r") as src, open(target_path, "wb") as dst:
            while True:
                chunk = src.read(_EXTRACT_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if max_file_bytes and written > max_file_bytes:
                    raise ValueError(
                        "Entry exceeds max_extract_size_mb ({0}): {1}".format(
                            format_size(max_file_bytes), info.filename
                        )
                    )
                if remaining_total_bytes is not None and written > remaining_total_bytes:
                    raise ValueError(
                        "Archive exceeds max_total_extract_size_mb limit at entry: {0}".format(info.filename)
                    )
                dst.write(chunk)
    except Exception:
        try:
            if os.path.isfile(target_path):
                os.remove(target_path)
        except OSError:
            pass
        raise

    return written


def _mark_extracted_view_readonly(view, retries=40):
    if not view or not view.is_valid():
        return
    if view.is_loading():
        if retries > 0:
            sublime.set_timeout(lambda: _mark_extracted_view_readonly(view, retries - 1), 50)
        return
    view.set_read_only(True)
    view.set_scratch(True)
    view.settings().set("is_rapscallion_zip_extracted", True)


class TreeNode:
    def __init__(self, name, is_dir=False, info=None, full_path=""):
        self.name = name
        self.is_dir = is_dir
        self.info = info
        self.full_path = full_path
        self.children = {}

    def add_child(self, parts, info, full_path=""):
        clean_parts = [p for p in parts if p]
        if not clean_parts:
            return
        part = clean_parts[0]
        is_leaf = len(clean_parts) == 1
        is_directory = not is_leaf or info.filename.endswith(("/", "\\"))

        if part not in self.children:
            self.children[part] = TreeNode(
                name=part,
                is_dir=is_directory,
                info=info if is_leaf else None,
                full_path=full_path if is_leaf else "",
            )
        else:
            existing = self.children[part]
            if is_directory and not existing.is_dir:
                existing.is_dir = True
            if is_leaf and existing.info is None:
                existing.info = info
                existing.full_path = full_path

        if not is_leaf:
            self.children[part].add_child(clean_parts[1:], info, full_path)

    def matches_filter(self, query):
        if not query:
            return True
        if query.lower() in self.name.lower():
            return True
        return any(child.matches_filter(query) for child in self.children.values())


def update_row_highlight(view, row):
    pt = view.text_point(row, 0)
    line_region = view.line(pt)
    view.add_regions(
        "rapscallion_zip_active_row",
        [line_region],
        "region.bluish",
        "",
        sublime.DRAW_SOLID_UNDERLINE | sublime.DRAW_NO_FILL | sublime.DRAW_NO_OUTLINE,
    )


def _build_zip_tree_data(path, expanded, filter_query, ignored_patterns):
    stat_info = os.stat(path)
    archive_size_str = format_size(stat_info.st_size)
    mod_time_str = datetime.datetime.fromtimestamp(stat_info.st_mtime).strftime("%Y-%m-%d %H:%M:%S")

    with zipfile.ZipFile(path, "r") as zf:
        root = TreeNode(os.path.basename(path), is_dir=True)
        items = zf.infolist()

        total_files = 0
        all_dirs = set()
        total_uncomp = 0

        for info in items:
            if is_ignored(info.filename, ignored_patterns):
                continue

            norm_name = info.filename.replace("\\", "/")
            clean_path = norm_name.strip("/")
            parts = [p for p in clean_path.split("/") if p]
            if not parts:
                continue
            root.add_child(parts, info, full_path=info.filename)

            if norm_name.endswith("/"):
                all_dirs.add(clean_path)
            else:
                total_files += 1
                total_uncomp += info.file_size
                for i in range(1, len(parts)):
                    all_dirs.add("/".join(parts[:i]))

        total_folders = len(all_dirs)
        uncomp_size_str = format_size(total_uncomp)
        parent_dir = os.path.dirname(path).rstrip("\\/") + os.sep

        NAME_WIDTH = 56
        SIZE_WIDTH = 12
        COMP_WIDTH = 12
        DATE_WIDTH = 16

        header_line = "{0:<{1}} {2:>{3}}   {4:>{5}}   {6}".format(
            "Name", NAME_WIDTH, "Size", SIZE_WIDTH, "Compressed", COMP_WIDTH, "Date"
        )
        line_target_len = NAME_WIDTH + 1 + SIZE_WIDTH + 3 + COMP_WIDTH + 3 + DATE_WIDTH
        divider = "-" * line_target_len
        double_divider = "=" * line_target_len

        lines = [
            "ARCHIVE:       {0}".format(os.path.basename(path)),
            "PATH:          {0}".format(parent_dir),
            "ARCHIVE SIZE:  {0} ({1:,} bytes) [Uncompressed: {2} ({3:,} bytes)]".format(
                archive_size_str, stat_info.st_size, uncomp_size_str, total_uncomp
            ),
            "DATE MODIFIED: {0}".format(mod_time_str),
            "CONTENTS:      {0} files, {1} folders{2}".format(
                total_files, total_folders, (" (Filtered: '{0}')".format(filter_query) if filter_query else "")
            ),
            double_divider,
            "ℹ Click ▸ / ▾ to toggle folder, double-click item or press Enter to open",
            header_line,
            divider,
        ]

        header_map = {"0": "archive", "1": "path"}
        line_map = {}
        dir_line_map = {}

        def render_node(node, depth=0, current_path=""):
            sorted_children = sorted(
                node.children.values(),
                key=lambda x: (not x.is_dir, x.name.lower()),
            )

            indent = "    " * depth

            for child in sorted_children:
                if filter_query and not child.matches_filter(filter_query):
                    continue

                child_path = "{0}{1}/".format(current_path, child.name) if child.is_dir else child.full_path

                if child.is_dir:
                    is_open = child_path in expanded or bool(filter_query)
                    icon = "▾" if is_open else "▸"
                    display_str = "{0}{1} 📁 {2}/".format(indent, icon, child.name)

                    line_idx = len(lines)
                    dir_line_map[str(line_idx)] = child_path
                    lines.append(display_str)

                    if is_open:
                        render_node(child, depth + 1, child_path)
                else:
                    info = child.info
                    if not info:
                        continue
                    sz_str = format_size(info.file_size)
                    comp_str = format_size(info.compress_size)
                    dt_str = "%d-%02d-%02d %02d:%02d" % info.date_time[:5]
                    lock_badge = " 🔒" if (info.flag_bits & 0x1) else ""

                    raw_name_col = "{0}  📄 {1}{2}".format(indent, child.name, lock_badge)
                    visual_name_len = len(raw_name_col) + 1
                    padding = max(1, NAME_WIDTH - visual_name_len)
                    padded_name = raw_name_col + (" " * padding)

                    line_idx = len(lines)
                    line_map[str(line_idx)] = child.full_path
                    lines.append("{0} {1:>{2}}   {3:>{4}}   {5}".format(
                        padded_name, sz_str, SIZE_WIDTH, comp_str, COMP_WIDTH, dt_str
                    ))

        render_node(root)
        lines.append(double_divider)

    return "\n".join(lines), header_map, line_map, dir_line_map


class RapscallionApplyZipTreeCommand(sublime_plugin.TextCommand):
    def run(self, edit, content="", header_map=None, line_map=None, dir_line_map=None):
        view = self.view
        if not view.is_valid():
            return

        viewport = view.viewport_position()

        view.set_read_only(False)
        view.replace(edit, sublime.Region(0, view.size()), content)
        view.set_read_only(True)
        view.set_scratch(True)

        view.settings().set("zip_header_map", header_map or {})
        view.settings().set("zip_line_map", line_map or {})
        view.settings().set("zip_dir_line_map", dir_line_map or {})

        active_row = view.settings().get("zip_active_row")
        if active_row is not None:
            update_row_highlight(view, active_row)

        view.set_viewport_position(viewport, False)


class RapscallionRenderZipTreeCommand(sublime_plugin.TextCommand):
    def run(self, edit):
        view = self.view
        path = view.settings().get("zip_archive_path")
        if not path:
            return

        gen = int(view.settings().get("zip_render_gen", 0) or 0) + 1
        view.settings().set("zip_render_gen", gen)

        expanded = set(view.settings().get("zip_expanded_dirs", []))
        filter_query = str(view.settings().get("zip_filter_query", "") or "").strip()
        ignored_patterns = get_setting("archive_ignored_patterns", [])

        def _worker():
            try:
                if not zipfile.is_zipfile(path):
                    return
                content, header_map, line_map, dir_line_map = _build_zip_tree_data(
                    path, expanded, filter_query, ignored_patterns
                )

                def _apply():
                    if view.is_valid() and view.settings().get("zip_render_gen") == gen:
                        view.run_command(
                            "rapscallion_apply_zip_tree",
                            {
                                "content": content,
                                "header_map": header_map,
                                "line_map": line_map,
                                "dir_line_map": dir_line_map,
                            },
                        )

                sublime.set_timeout(_apply, 0)
            except Exception as e:
                err_msg = str(e)
                sublime.set_timeout(
                    lambda: sublime.error_message("[RapscallionZip] Render failed:\n{0}".format(err_msg)),
                    0,
                )

        threading.Thread(target=_worker, daemon=True).start()


def _create_detached_zip_view(window, file_path, orig_view):
    if not window or not window.is_valid():
        window = sublime.active_window()
    if not window or not window.is_valid():
        return

    norm_path = normalize_path(file_path)
    key = (window.id(), norm_path)

    existing_id = ACTIVE_ZIP_VIEWS.get(key)
    if existing_id is not None:
        for v in window.views():
            if v.id() == existing_id and v.is_valid():
                window.focus_view(v)
                if orig_view and orig_view.is_valid() and orig_view.id() != v.id():
                    orig_view.set_scratch(True)
                    orig_view.close()
                return

    tree_view = window.new_file()
    tree_view.set_scratch(True)
    tree_view.set_read_only(True)
    tree_view.set_name("Zip: {0}".format(os.path.basename(file_path)))

    s = tree_view.settings()
    s.set("is_rapscallion_zip_view", True)
    s.set("zip_archive_path", file_path)
    s.set("zip_expanded_dirs", [])
    s.set("zip_filter_query", "")
    s.set("zip_render_gen", 0)
    s.set("fold_buttons", False)
    s.set("show_folding_indicators", False)

    syntax_path = "Packages/RapscallionZip/RapscallionZip.sublime-syntax"
    if sublime.find_resources("RapscallionZip.sublime-syntax"):
        tree_view.assign_syntax(syntax_path)
    else:
        syntax = sublime.find_syntax_by_name("Plain Text")
        if syntax:
            tree_view.assign_syntax(syntax[0])

    ACTIVE_ZIP_VIEWS[key] = tree_view.id()
    window.focus_view(tree_view)

    if orig_view and orig_view.is_valid() and orig_view.id() != tree_view.id():
        orig_view.set_scratch(True)
        orig_view.close()

    tree_view.run_command("rapscallion_render_zip_tree")


class RapscallionZipOpenInterceptor(sublime_plugin.EventListener):
    def on_load(self, view):
        try:
            if not view or not view.is_valid():
                return
            if view.settings().get("is_rapscallion_zip_view") or view.settings().get("is_rapscallion_zip_extracted"):
                return
            if not get_setting("auto_intercept_archives", True):
                return

            file_path = view.file_name()
            if not file_path:
                return

            ext = os.path.splitext(file_path)[1].lower()
            if ext not in get_archive_extensions():
                return

            window = view.window() or sublime.active_window()

            def _verify_and_open():
                try:
                    if not zipfile.is_zipfile(file_path):
                        return
                    sublime.set_timeout(lambda: _create_detached_zip_view(window, file_path, view), 0)
                except Exception as exc:
                    print("[RapscallionZip] Error checking archive in background: {0}".format(exc))

            threading.Thread(target=_verify_and_open, daemon=True).start()
        except Exception as e:
            print("[RapscallionZip] Error in zip open interceptor: {0}".format(e))

    def on_selection_modified(self, view):
        try:
            if not view or not view.is_valid():
                return
            if not view.settings().get("is_rapscallion_zip_view"):
                return
            sels = view.sel()
            if not sels:
                return
            row, _ = view.rowcol(sels[0].b)
            view.settings().set("zip_active_row", row)
            update_row_highlight(view, row)
        except Exception as e:
            print("[RapscallionZip] Error in zip on_selection_modified: {0}".format(e))

    def on_close(self, view):
        try:
            vid = view.id()
            for key, tracked_id in list(ACTIVE_ZIP_VIEWS.items()):
                if tracked_id == vid:
                    del ACTIVE_ZIP_VIEWS[key]
        except Exception as e:
            print("[RapscallionZip] Error in zip on_close: {0}".format(e))


class RapscallionHandleZipClickCommand(sublime_plugin.TextCommand):
    """Unified handler: single-click arrow toggle, double-click row toggle/open."""

    def run(self, edit, event=None, count=1):
        view = self.view
        if not view.settings().get("is_rapscallion_zip_view"):
            return

        if event:
            pt = view.window_to_text((event["x"], event["y"]))
            row, col = view.rowcol(pt)
            view.sel().clear()
            view.sel().add(sublime.Region(pt, pt))
        else:
            sels = view.sel()
            if not sels:
                return
            pt = sels[0].b
            row, col = view.rowcol(pt)

        view.settings().set("zip_active_row", row)
        update_row_highlight(view, row)

        row_str = str(row)
        header_map = view.settings().get("zip_header_map", {})
        dir_line_map = view.settings().get("zip_dir_line_map", {})
        line_map = view.settings().get("zip_line_map", {})
        zip_path = view.settings().get("zip_archive_path")

        # Double-click header items
        if count == 2 and row_str in header_map and zip_path:
            header_type = header_map[row_str]
            target_to_open = None
            err_label = "item"
            if header_type == "archive":
                target_to_open = zip_path
                err_label = "archive"
            elif header_type == "path":
                parent_dir = os.path.dirname(zip_path)
                if os.path.isdir(parent_dir):
                    target_to_open = parent_dir
                    err_label = "folder"

            if target_to_open:
                def _open_bg(path_to_open=target_to_open, label=err_label):
                    try:
                        open_with_default_app(path_to_open)
                    except Exception as exc:
                        err = str(exc)
                        sublime.set_timeout(
                            lambda: sublime.error_message("[RapscallionZip] Could not open {0}:\n{1}".format(label, err)),
                            0,
                        )

                threading.Thread(target=_open_bg, daemon=True).start()
            return

        # Folder toggle handling
        if row_str in dir_line_map:
            dir_path = dir_line_map[row_str]
            line_str = view.substr(view.line(pt))

            arrow_idx = -1
            for symbol in ("▸", "▾", "▶", "▼"):
                idx = line_str.find(symbol)
                if idx != -1:
                    arrow_idx = idx
                    break

            clicked_arrow = (arrow_idx != -1 and abs(col - arrow_idx) <= 4)

            if (count == 1 and clicked_arrow) or count == 2:
                expanded = set(view.settings().get("zip_expanded_dirs", []))
                if dir_path in expanded:
                    expanded.remove(dir_path)
                else:
                    expanded.add(dir_path)

                view.settings().set("zip_expanded_dirs", list(expanded))
                view.run_command("rapscallion_render_zip_tree")
            return

        # Double-click file opens it
        if count == 2 and row_str in line_map:
            inner_file_path = line_map[row_str]
            safe_extract_and_open(self.view.window() or sublime.active_window(), zip_path, inner_file_path)

    def want_event(self):
        return True


def safe_extract_and_open(window, zip_path, file_path):
    if not zip_path or not file_path:
        return

    archive_hash = hashlib.sha1(normalize_path(zip_path).encode("utf-8")).hexdigest()[:12]
    temp_dir = os.path.join(get_cache_root(), archive_hash)

    max_mb = get_setting("max_extract_size_mb", 100)
    max_bytes = int(max_mb) * 1024 * 1024 if max_mb and max_mb > 0 else 0

    def _worker():
        try:
            if not os.path.exists(zip_path):
                return
            os.makedirs(temp_dir, exist_ok=True)
            target_path = _resolve_safe_extract_path(temp_dir, file_path)
            with zipfile.ZipFile(zip_path, "r") as zf:
                info = zf.getinfo(file_path)
                _stream_extract_member(zf, info, target_path, max_file_bytes=max_bytes)

            def _open():
                if window and window.is_valid():
                    extracted_view = window.open_file(target_path)
                    _mark_extracted_view_readonly(extracted_view)

            sublime.set_timeout(_open, 0)
        except Exception as e:
            err_msg = str(e)
            sublime.set_timeout(
                lambda: sublime.error_message("[RapscallionZip] Failed to extract item:\n{0}".format(err_msg)),
                0,
            )

    threading.Thread(target=_worker, daemon=True).start()


class RapscallionActivateZipItemCommand(sublime_plugin.TextCommand):
    """Enter key handler: toggles folder or opens file."""

    def run(self, edit):
        view = self.view
        if not view.settings().get("is_rapscallion_zip_view"):
            return

        sels = view.sel()
        if sels:
            row, _ = view.rowcol(sels[0].b)
        else:
            row = view.settings().get("zip_active_row")
            if row is None:
                return

        view.settings().set("zip_active_row", row)
        update_row_highlight(view, row)

        dir_map = view.settings().get("zip_dir_line_map", {})
        line_map = view.settings().get("zip_line_map", {})
        zip_path = view.settings().get("zip_archive_path")

        target_dir = dir_map.get(str(row))
        target_file = line_map.get(str(row))

        if target_dir:
            expanded = set(view.settings().get("zip_expanded_dirs", []))
            if target_dir in expanded:
                expanded.remove(target_dir)
            else:
                expanded.add(target_dir)
            view.settings().set("zip_expanded_dirs", list(expanded))
            view.run_command("rapscallion_render_zip_tree")
        elif target_file and zip_path:
            window = view.window() or sublime.active_window()
            safe_extract_and_open(window, zip_path, target_file)


class RapscallionFilterZipCommand(sublime_plugin.WindowCommand):
    def is_enabled(self):
        view = self.window.active_view()
        return bool(view and view.settings().get("is_rapscallion_zip_view"))

    def run(self):
        view = self.window.active_view()
        if not view or not view.settings().get("is_rapscallion_zip_view"):
            return

        current_query = view.settings().get("zip_filter_query", "")

        def _on_done(query):
            if view.is_valid():
                view.settings().set("zip_filter_query", query.strip())
                view.run_command("rapscallion_render_zip_tree")

        self.window.show_input_panel("Filter Archive:", current_query, _on_done, None, None)


class RapscallionClearZipCacheCommand(sublime_plugin.ApplicationCommand):
    def run(self):
        cache_root = get_cache_root()

        def _worker():
            locked = []

            def _on_rm_error(func, path, exc_info):
                locked.append(path)

            try:
                if os.path.exists(cache_root):
                    shutil.rmtree(cache_root, onerror=_on_rm_error)
                if locked:
                    msg = "[RapscallionZip] Cleared cache ({0} locked open file(s) skipped).".format(len(locked))
                else:
                    msg = "[RapscallionZip] Extracted cache cleared."
                sublime.set_timeout(lambda: sublime.status_message(msg), 0)
            except Exception as e:
                err_msg = str(e)
                sublime.set_timeout(
                    lambda: sublime.error_message("[RapscallionZip] Failed to clear cache:\n{0}".format(err_msg)),
                    0,
                )

        threading.Thread(target=_worker, daemon=True).start()


class RapscallionExtractZipCommand(sublime_plugin.WindowCommand):
    def _archive_files(self, files):
        exts = get_archive_extensions()
        return [
            f for f in (files or [])
            if os.path.isfile(f) and os.path.splitext(f)[1].lower() in exts
        ]

    def is_visible(self, files=None):
        if files is not None:
            return len(self._archive_files(files)) > 0
        view = self.window.active_view() if self.window else None
        if view and view.settings().get("is_rapscallion_zip_view"):
            zp = view.settings().get("zip_archive_path")
            return bool(zp and os.path.isfile(zp))
        return False

    def run(self, files=None):
        targets = self._archive_files(files)
        if not targets and files is None:
            view = self.window.active_view()
            if view and view.settings().get("is_rapscallion_zip_view"):
                zp = view.settings().get("zip_archive_path")
                if zp and os.path.isfile(zp):
                    targets = [zp]
        if not targets:
            return

        max_file_mb = get_setting("max_extract_size_mb", 100)
        max_file_bytes = int(max_file_mb) * 1024 * 1024 if max_file_mb and max_file_mb > 0 else 0
        max_total_mb = get_setting("max_total_extract_size_mb", 500)
        max_total_bytes = int(max_total_mb) * 1024 * 1024 if max_total_mb and max_total_mb > 0 else 0

        def _worker():
            extracted_count = 0
            errors = []

            for zip_path in targets:
                try:
                    base_name = os.path.splitext(os.path.basename(zip_path))[0]
                    dest_dir = os.path.join(os.path.dirname(zip_path), base_name)
                    os.makedirs(dest_dir, exist_ok=True)
                    dest_real = os.path.realpath(dest_dir)
                    remaining_total = max_total_bytes if max_total_bytes > 0 else None

                    with zipfile.ZipFile(zip_path, "r") as zf:
                        for info in zf.infolist():
                            target_path = _resolve_safe_extract_path(dest_real, info.filename)
                            if info.filename.endswith(("/", "\\")):
                                os.makedirs(target_path, exist_ok=True)
                                continue
                            bytes_written = _stream_extract_member(
                                zf,
                                info,
                                target_path,
                                max_file_bytes=max_file_bytes,
                                remaining_total_bytes=remaining_total,
                            )
                            if remaining_total is not None:
                                remaining_total -= bytes_written
                    extracted_count += 1
                except Exception as e:
                    errors.append("{0}: {1}".format(os.path.basename(zip_path), str(e)))

            def _notify():
                if errors:
                    sublime.error_message(
                        "[RapscallionZip] Extracted {0} archive(s) with error(s):\n{1}".format(
                            extracted_count, "\n".join(errors)
                        )
                    )
                else:
                    sublime.status_message("[RapscallionZip] Extracted {0} archive(s).".format(extracted_count))

            sublime.set_timeout(_notify, 0)

        threading.Thread(target=_worker, daemon=True).start()


def _collect_all_dir_paths(zip_path, ignored_patterns):
    dirs = set()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if is_ignored(info.filename, ignored_patterns):
                continue
            norm_name = info.filename.replace("\\", "/")
            parts = [p for p in norm_name.strip("/").split("/") if p]
            if not parts:
                continue
            limit = len(parts) if norm_name.endswith("/") else len(parts) - 1
            for i in range(1, limit + 1):
                dirs.add("/".join(parts[:i]) + "/")
    return sorted(dirs)


def _find_parent_dir_row(view, entry_path, is_dir_entry=False):
    norm = entry_path.replace("\\", "/").strip("/")
    parts = [p for p in norm.split("/") if p]
    if len(parts) <= 1:
        return None
    parent_path = "/".join(parts[:-1]) + "/"
    dir_map = view.settings().get("zip_dir_line_map", {})
    for row_str, dpath in dir_map.items():
        if dpath.replace("\\", "/") == parent_path:
            return int(row_str)
    return None


class RapscallionZipExpandCollapseCommand(sublime_plugin.TextCommand):
    """Expand/collapse directories with Right/Left keys or navigate to parent folder."""

    def is_enabled(self):
        return bool(self.view and self.view.settings().get("is_rapscallion_zip_view"))

    def run(self, edit, action="expand"):
        view = self.view
        if not view.settings().get("is_rapscallion_zip_view"):
            return
        sels = view.sel()
        if not sels:
            return
        row, _ = view.rowcol(sels[0].b)
        dir_map = view.settings().get("zip_dir_line_map", {})
        line_map = view.settings().get("zip_line_map", {})
        expanded = set(view.settings().get("zip_expanded_dirs", []))
        row_str = str(row)

        if row_str in dir_map:
            dir_path = dir_map[row_str]
            if action == "expand":
                if dir_path not in expanded:
                    expanded.add(dir_path)
                    view.settings().set("zip_expanded_dirs", list(expanded))
                    view.run_command("rapscallion_render_zip_tree")
                return
            if action == "collapse":
                if dir_path in expanded:
                    expanded.remove(dir_path)
                    view.settings().set("zip_expanded_dirs", list(expanded))
                    view.run_command("rapscallion_render_zip_tree")
                    return
                parent_row = _find_parent_dir_row(view, dir_path, is_dir_entry=True)
                if parent_row is not None:
                    pt = view.text_point(parent_row, 0)
                    sels.clear()
                    sels.add(sublime.Region(pt, pt))
                    view.show(pt)
                return

        if action == "collapse" and row_str in line_map:
            parent_row = _find_parent_dir_row(view, line_map[row_str], is_dir_entry=False)
            if parent_row is not None:
                pt = view.text_point(parent_row, 0)
                sels.clear()
                sels.add(sublime.Region(pt, pt))
                view.show(pt)


class RapscallionZipExpandAllCommand(sublime_plugin.WindowCommand):
    def is_enabled(self):
        v = self.window.active_view() if self.window else None
        return bool(v and v.settings().get("is_rapscallion_zip_view"))

    def run(self):
        view = self.window.active_view()
        if not view or not view.settings().get("is_rapscallion_zip_view"):
            return
        zip_path = view.settings().get("zip_archive_path")
        if not zip_path or not os.path.isfile(zip_path):
            return
        ignored = get_setting("archive_ignored_patterns", [])

        def _worker():
            try:
                all_dirs = _collect_all_dir_paths(zip_path, ignored)

                def _apply():
                    if view.is_valid():
                        view.settings().set("zip_expanded_dirs", all_dirs)
                        view.run_command("rapscallion_render_zip_tree")

                sublime.set_timeout(_apply, 0)
            except Exception as exc:
                print("[RapscallionZip] Error expanding all folders: {0}".format(exc))

        threading.Thread(target=_worker, daemon=True).start()


class RapscallionZipCollapseAllCommand(sublime_plugin.WindowCommand):
    def is_enabled(self):
        v = self.window.active_view() if self.window else None
        return bool(v and v.settings().get("is_rapscallion_zip_view"))

    def run(self):
        view = self.window.active_view()
        if view and view.settings().get("is_rapscallion_zip_view"):
            view.settings().set("zip_expanded_dirs", [])
            view.run_command("rapscallion_render_zip_tree")


class RapscallionZipClearFilterCommand(sublime_plugin.WindowCommand):
    def is_enabled(self):
        v = self.window.active_view() if self.window else None
        return bool(v and v.settings().get("is_rapscallion_zip_view") and v.settings().get("zip_filter_query"))

    def run(self):
        view = self.window.active_view()
        if view and view.settings().get("is_rapscallion_zip_view"):
            view.settings().set("zip_filter_query", "")
            view.run_command("rapscallion_render_zip_tree")


class RapscallionZipRefreshCommand(sublime_plugin.WindowCommand):
    def is_enabled(self):
        v = self.window.active_view() if self.window else None
        return bool(v and v.settings().get("is_rapscallion_zip_view"))

    def run(self):
        view = self.window.active_view()
        if view and view.settings().get("is_rapscallion_zip_view"):
            view.run_command("rapscallion_render_zip_tree")
            sublime.status_message("[RapscallionZip] Archive view refreshed.")


class RapscallionZipCopyInnerPathCommand(sublime_plugin.TextCommand):
    def is_enabled(self):
        return bool(self.view and self.view.settings().get("is_rapscallion_zip_view"))

    def run(self, edit):
        view = self.view
        sels = view.sel()
        if not sels:
            return
        row_str = str(view.rowcol(sels[0].b)[0])
        dir_map = view.settings().get("zip_dir_line_map", {})
        line_map = view.settings().get("zip_line_map", {})
        inner = line_map.get(row_str) or dir_map.get(row_str)
        if not inner:
            sublime.status_message("[RapscallionZip] Place cursor on an archive entry.")
            return
        sublime.set_clipboard(inner)
        sublime.status_message("[RapscallionZip] Copied path: {0}".format(inner))


class RapscallionZipExtractSelectedCommand(sublime_plugin.WindowCommand):
    """Extract only the selected file or directory subtree to a chosen folder."""

    def is_enabled(self):
        v = self.window.active_view() if self.window else None
        return bool(v and v.settings().get("is_rapscallion_zip_view"))

    def run(self):
        view = self.window.active_view()
        if not view or not view.settings().get("is_rapscallion_zip_view"):
            return
        zip_path = view.settings().get("zip_archive_path")
        if not zip_path or not os.path.isfile(zip_path):
            return
        sels = view.sel()
        if not sels:
            return
        row_str = str(view.rowcol(sels[0].b)[0])
        dir_map = view.settings().get("zip_dir_line_map", {})
        line_map = view.settings().get("zip_line_map", {})
        selected_dir = dir_map.get(row_str)
        selected_file = line_map.get(row_str)
        if not selected_dir and not selected_file:
            sublime.status_message("[RapscallionZip] Place cursor on a file or folder entry to extract.")
            return

        default_dest = os.path.join(
            os.path.dirname(zip_path),
            os.path.splitext(os.path.basename(zip_path))[0],
        )

        def _on_done(dest_dir):
            dest_dir = dest_dir.strip()
            if not dest_dir:
                return
            max_file_mb = get_setting("max_extract_size_mb", 100)
            max_file_bytes = int(max_file_mb) * 1024 * 1024 if max_file_mb and max_file_mb > 0 else 0
            max_total_mb = get_setting("max_total_extract_size_mb", 500)
            max_total_bytes = int(max_total_mb) * 1024 * 1024 if max_total_mb and max_total_mb > 0 else 0

            def _worker():
                try:
                    os.makedirs(dest_dir, exist_ok=True)
                    dest_real = os.path.realpath(dest_dir)
                    remaining = max_total_bytes if max_total_bytes > 0 else None
                    count = 0
                    with zipfile.ZipFile(zip_path, "r") as zf:
                        for info in zf.infolist():
                            norm_fn = info.filename.replace("\\", "/")
                            if selected_file and info.filename != selected_file:
                                continue
                            if selected_dir and not (
                                norm_fn == selected_dir or norm_fn.startswith(selected_dir)
                            ):
                                continue
                            target_path = _resolve_safe_extract_path(dest_real, info.filename)
                            if norm_fn.endswith("/"):
                                os.makedirs(target_path, exist_ok=True)
                                continue
                            written = _stream_extract_member(
                                zf,
                                info,
                                target_path,
                                max_file_bytes=max_file_bytes,
                                remaining_total_bytes=remaining,
                            )
                            if remaining is not None:
                                remaining -= written
                            count += 1
                    sublime.set_timeout(
                        lambda: sublime.status_message("[RapscallionZip] Extracted {0} entry(ies).".format(count)), 0
                    )
                except Exception as exc:
                    err = str(exc)
                    sublime.set_timeout(
                        lambda: sublime.error_message("[RapscallionZip] Extract failed:\n{0}".format(err)), 0
                    )

            threading.Thread(target=_worker, daemon=True).start()

        self.window.show_input_panel("Extract Selected To Folder:", default_dest, _on_done, None, None)

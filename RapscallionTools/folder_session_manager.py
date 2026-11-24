import hashlib
import json
import os
import tempfile
import threading

import sublime
import sublime_plugin

SETTINGS_FILE = "RapscallionTools.sublime-settings"
SESSION_DIR_NAME = ".sublime"
STATE_FILE_NAME = "folder-session.json"

CLOSING_WINDOWS = set()
RESTORED_WINDOWS = {}       # window_id -> norm_folder_root
_SAVE_TIMERS = {}           # window_id -> generation


def _norm_path(path):
    if not path:
        return ""
    return os.path.normcase(os.path.abspath(os.path.realpath(path)))


def _is_enabled(settings=None):
    if settings is None:
        settings = sublime.load_settings(SETTINGS_FILE)
    return bool(settings.get("folder_session_enabled", True))


def _should_skip_for_project(window, settings=None):
    if settings is None:
        settings = sublime.load_settings(SETTINGS_FILE)
    if not settings.get("folder_session_skip_when_project_active", True):
        return False
    return hasattr(window, "project_file_name") and bool(window.project_file_name())


def get_session_file(window, settings=None):
    if not window or not window.is_valid():
        return None
    if _should_skip_for_project(window, settings=settings):
        return None
    folders = window.folders()
    if not folders:
        return None

    if settings is None:
        settings = sublime.load_settings(SETTINGS_FILE)
    mode = str(settings.get("folder_session_storage", "cache") or "cache").strip().lower()
    folder_root = _norm_path(folders[0])

    if mode == "project":
        session_dir = os.path.join(folders[0], SESSION_DIR_NAME)
        return session_dir, os.path.join(session_dir, STATE_FILE_NAME)

    folder_hash = hashlib.sha1(folder_root.encode("utf-8")).hexdigest()[:16]
    session_dir = os.path.join(sublime.cache_path(), "RapscallionTools", "sessions")
    return session_dir, os.path.join(session_dir, f"{folder_hash}.json")


def _snapshot_window_state(window, exclude_view_id=None):
    if not window or not window.is_valid():
        return None
    settings = sublime.load_settings(SETTINGS_FILE)
    if not _is_enabled(settings):
        return None
    paths = get_session_file(window, settings=settings)
    if not paths:
        return None
    session_dir, session_file = paths

    active_v = window.active_view()
    active_path = active_v.file_name() if (active_v and active_v.id() != exclude_view_id) else None

    files = []
    for view in window.views():
        if exclude_view_id is not None and view.id() == exclude_view_id:
            continue
        file_path = view.file_name()
        if not file_path:
            continue
        group, _ = window.get_view_index(view) if hasattr(window, "get_view_index") else (0, 0)
        files.append({
            "path": file_path,
            "selections": [[s.a, s.b] for s in view.sel()],
            "viewport": list(view.viewport_position()),
            "group": group,
        })

    data = {
        "files": files,
        "active_file": active_path,
    }
    return session_dir, session_file, data


def _write_session_atomic(session_dir, session_file, data):
    tmp_path = None
    try:
        os.makedirs(session_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".folder_session_", suffix=".tmp", dir=session_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp_path, session_file)
    except Exception as e:
        print(f"[RapscallionTools] Failed to write session file: {e}")
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def save_window_state(window, exclude_view_id=None, allow_empty=False):
    snapshot = _snapshot_window_state(window, exclude_view_id=exclude_view_id)
    if not snapshot:
        return
    session_dir, session_file, data = snapshot
    if not allow_empty and not data["files"]:
        return

    def _worker():
        _write_session_atomic(session_dir, session_file, data)

    threading.Thread(target=_worker, daemon=True).start()


def _apply_restored_session(window, data):
    if not window or not window.is_valid() or not isinstance(data, dict):
        return

    existing_map = {}
    for v in window.views():
        fn = v.file_name()
        if fn:
            existing_map[_norm_path(fn)] = v

    active_file = data.get("active_file")
    norm_active = _norm_path(active_file) if active_file else ""
    opened_views = {}

    for item in data.get("files", []):
        if not isinstance(item, dict):
            continue
        file_path = item.get("path")
        if not file_path or not os.path.exists(file_path):
            continue
        norm_item = _norm_path(file_path)
        if norm_item in existing_map:
            opened_views[norm_item] = existing_map[norm_item]
            continue

        group = item.get("group", -1)
        if isinstance(group, int) and 0 <= group < window.num_groups() if hasattr(window, "num_groups") else False:
            view = window.open_file(file_path, group=group)
        else:
            view = window.open_file(file_path)
        opened_views[norm_item] = view
        existing_map[norm_item] = view

        selections = item.get("selections", [])
        vp = item.get("viewport")

        def apply_view_state(v=view, sels=selections, viewport=vp, retries=30, target_focus=norm_item == norm_active):
            if not v or not v.is_valid():
                return
            if v.is_loading():
                if retries > 0:
                    sublime.set_timeout(
                        lambda: apply_view_state(v, sels, viewport, retries - 1, target_focus),
                        50,
                    )
                return
            if isinstance(sels, list) and sels:
                v.sel().clear()
                for sel in sels:
                    if isinstance(sel, (list, tuple)) and len(sel) == 2:
                        try:
                            v.sel().add(sublime.Region(int(sel[0]), int(sel[1])))
                        except (TypeError, ValueError):
                            pass
            if isinstance(viewport, (list, tuple)) and len(viewport) == 2:
                try:
                    v.set_viewport_position((float(viewport[0]), float(viewport[1])), animate=False)
                except (TypeError, ValueError):
                    pass
            if target_focus and window.is_valid():
                window.focus_view(v)

        sublime.set_timeout(apply_view_state, 50)

    if norm_active and norm_active in existing_map:
        target_v = existing_map[norm_active]
        if target_v and target_v.is_valid() and not target_v.is_loading():
            window.focus_view(target_v)


def restore_window_state(window):
    if not window or not window.is_valid():
        return
    settings = sublime.load_settings(SETTINGS_FILE)
    if not _is_enabled(settings):
        return
    paths = get_session_file(window, settings=settings)
    if not paths:
        return
    _, session_file = paths

    def _worker():
        if not os.path.exists(session_file):
            return
        try:
            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"[RapscallionTools] Failed to read session file: {e}")
            return
        sublime.set_timeout(lambda: _apply_restored_session(window, data), 0)

    threading.Thread(target=_worker, daemon=True).start()


class FolderSessionListener(sublime_plugin.EventListener):
    def on_pre_close_window(self, window):
        try:
            if not window:
                return
            wid = window.id()
            CLOSING_WINDOWS.add(wid)
            RESTORED_WINDOWS.pop(wid, None)
            _SAVE_TIMERS.pop(wid, None)
            save_window_state(window, allow_empty=True)
            sublime.set_timeout(lambda: CLOSING_WINDOWS.discard(wid), 2000)
        except Exception as e:
            print(f"[RapscallionTools] Failed to save session on pre_close_window: {e}")

    def on_pre_close(self, view):
        try:
            if not view:
                return
            window = view.window()
            if not window or not window.is_valid():
                return
            wid = window.id()
            if wid in CLOSING_WINDOWS:
                return

            closing_id = view.id()
            gen = _SAVE_TIMERS.get(wid, 0) + 1
            _SAVE_TIMERS[wid] = gen

            def _debounced():
                if _SAVE_TIMERS.get(wid) == gen and wid not in CLOSING_WINDOWS and window.is_valid():
                    save_window_state(window, exclude_view_id=None, allow_empty=False)

            # Capture immediately if closing a single tab while others remain
            snapshot = _snapshot_window_state(window, exclude_view_id=closing_id)
            if snapshot and snapshot[2]["files"]:
                sublime.set_timeout(_debounced, 150)
        except Exception as e:
            print(f"[RapscallionTools] Failed to save session on view pre_close: {e}")

    def _check_restore(self, window):
        if not window or not window.is_valid():
            return
        folders = window.folders()
        if not folders:
            return
        norm_root = _norm_path(folders[0])
        wid = window.id()
        if RESTORED_WINDOWS.get(wid) == norm_root:
            return
        RESTORED_WINDOWS[wid] = norm_root
        restore_window_state(window)

    def on_load(self, view):
        try:
            self._check_restore(view.window())
        except Exception as e:
            print(f"[RapscallionTools] Failed to restore folder session: {e}")

    def on_new_window(self, window):
        try:
            sublime.set_timeout(lambda: self._check_restore(window), 250)
        except Exception as e:
            print(f"[RapscallionTools] Failed to schedule folder session restore: {e}")


class SaveFolderSessionCommand(sublime_plugin.WindowCommand):
    def run(self):
        save_window_state(self.window, allow_empty=True)
        sublime.status_message("[RapscallionTools] Folder session saved.")


class RestoreFolderSessionCommand(sublime_plugin.WindowCommand):
    def run(self):
        restore_window_state(self.window)

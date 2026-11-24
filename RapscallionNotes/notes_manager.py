import getpass
import os
import platform
import threading
import uuid
from datetime import datetime
from string import Template

import sublime
import sublime_plugin


SETTINGS_FILE = "RapscallionNotes.sublime-settings"
DEFAULT_FALLBACK_TEMPLATE = (
    "# ${folder_name}\n"
    "Date Created: ${date} ${time}\n"
    "Author: ${user}\n\n"
    "Notes:\n\n"
)

_ARCHIVE_EXTS = (".zip", ".jar", ".war", ".nupkg", ".tar", ".gz", ".whl", ".epub", ".apk", ".sublime-package")
_INIT_LOCK = threading.Lock()
_INITIALIZED_WINDOWS = set()  # (window_id, norm_folder)


def get_settings():
    return sublime.load_settings(SETTINGS_FILE)


def get_setting(key, default=None):
    val = get_settings().get(key, default)
    return default if val is None else val


def get_safe_rules(settings=None):
    s = settings or get_settings()
    raw = s.get("notes_path_rules", [])
    if not isinstance(raw, list):
        return []
    return [r for r in raw if isinstance(r, dict)]


def ensure_rule_ids(rules):
    changed = False
    for r in rules:
        if not isinstance(r.get("id"), str) or not r.get("id", "").strip():
            r["id"] = uuid.uuid4().hex[:12]
            changed = True
    return changed


def normalize_path(path):
    if not path or not isinstance(path, str):
        return ""
    expanded = os.path.expandvars(os.path.expanduser(path.strip()))
    return os.path.normcase(os.path.abspath(os.path.realpath(expanded)))


def is_path_within(path, prefix):
    """Return True if `path` equals `prefix` or lives inside it, including drive/POSIX roots."""
    norm_path = normalize_path(path)
    norm_prefix = normalize_path(prefix)
    if not norm_path or not norm_prefix:
        return False
    if norm_path == norm_prefix:
        return True
    prefix_sep = norm_prefix if norm_prefix.endswith(os.sep) else (norm_prefix + os.sep)
    return norm_path.startswith(prefix_sep)


def find_matching_rule(folder_path):
    settings = get_settings()
    rules = get_safe_rules(settings)
    norm_folder = normalize_path(folder_path)
    if not norm_folder:
        return None

    best_rule = None
    best_len = -1

    for rule in rules:
        raw_prefix = rule.get("path_prefix", "")
        if not raw_prefix or not isinstance(raw_prefix, str):
            continue
        norm_prefix = normalize_path(raw_prefix)
        if is_path_within(norm_folder, norm_prefix):
            if len(norm_prefix) > best_len:
                best_len = len(norm_prefix)
                best_rule = rule

    return best_rule


def resolve_target_folder(window, active_view=None, allow_file_parent=False):
    if not window or not window.is_valid():
        return None
    folders = list(window.folders() or [])
    view = active_view or window.active_view()
    file_path = view.file_name() if view and view.is_valid() else None

    if folders:
        if file_path:
            norm_file = normalize_path(file_path)
            best_folder = None
            best_len = -1
            for folder in folders:
                norm_folder = normalize_path(folder)
                if is_path_within(norm_file, norm_folder) and len(norm_folder) > best_len:
                    best_len = len(norm_folder)
                    best_folder = folder
            if best_folder:
                return best_folder
        return folders[0]

    if allow_file_parent and file_path:
        parent_dir = os.path.dirname(file_path)
        if parent_dir and os.path.isdir(parent_dir):
            return parent_dir

    return None


def get_configured_note_filenames(settings=None):
    s = settings or get_settings()
    names = {".notes.md", "notes.md"}
    default_fn = str(s.get("notes_default_filename") or "").strip().lower()
    if default_fn:
        names.add(default_fn)
    for rule in get_safe_rules(s):
        fn = str(rule.get("filename") or "").strip().lower()
        if fn:
            names.add(fn)
    return names


def build_token_dict(root_folder):
    now = datetime.now()
    norm_folder = os.path.normpath(root_folder or "")
    stripped = norm_folder.rstrip("\\/")
    folder_name = os.path.basename(stripped) if stripped else ""
    if not folder_name:
        drive, _ = os.path.splitdrive(norm_folder)
        folder_name = drive.rstrip("\\:") or "Root"

    configured_tac = str(get_setting("default_tac_name", "") or "").strip()
    user_name = getpass.getuser()
    tac_name = configured_tac if configured_tac else user_name

    return {
        "folder_name": folder_name,
        "ticket_number": folder_name,
        "folder_path": root_folder,
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "year": str(now.year),
        "month": now.strftime("%m"),
        "day": now.strftime("%d"),
        "tac_name": tac_name,
        "user": user_name,
        "workstation": platform.node(),
    }


def render_template_safely(raw_template, tokens):
    try:
        tmpl = Template(str(raw_template or ""))
        return tmpl.safe_substitute(tokens)
    except Exception as e:
        print(f"[RapscallionNotes] Template substitution error: {e}")
        return str(raw_template or "")


def resolve_note_target(window, orig_view=None, force_open=False):
    """Resolve `(notes_path, target_dir, raw_template, root_folder)` or return None if inapplicable."""
    settings = get_settings()
    root_folder = resolve_target_folder(window, active_view=orig_view, allow_file_parent=force_open)
    if not root_folder:
        return None

    rule = find_matching_rule(root_folder)
    if not rule and not force_open:
        if not bool(get_setting("notes_auto_create_outside_rules", False)):
            return None

    if rule and "subfolder" in rule:
        subfolder_name = str(rule.get("subfolder") or "").strip()
    else:
        subfolder_name = str(get_setting("notes_subfolder", ".sublime") or ".sublime").strip()
        if rule is None and settings.get("notes_subfolder") == "":
            subfolder_name = ""

    raw_fn = (rule.get("filename") if rule else None) or get_setting("notes_default_filename", ".notes.md")
    filename = str(raw_fn or ".notes.md").strip() or ".notes.md"

    target_dir = os.path.join(root_folder, subfolder_name) if subfolder_name else root_folder
    notes_path = os.path.join(target_dir, filename)
    raw_tmpl = (
        (rule.get("template") if rule else None)
        or get_setting("notes_default_template", DEFAULT_FALLBACK_TEMPLATE)
        or DEFAULT_FALLBACK_TEMPLATE
    )
    return notes_path, target_dir, raw_tmpl, root_folder


def create_note_atomically(notes_path, target_dir, rendered_content):
    """Create `notes_path` non-destructively using exclusive open('x')."""
    if target_dir:
        os.makedirs(target_dir, exist_ok=True)
    try:
        with open(notes_path, "x", encoding="utf-8") as f:
            f.write(rendered_content)
        return True
    except FileExistsError:
        return False


def format_quick_append_entry(entry_text, when=None):
    """Format a timestamped Markdown log entry block."""
    now = when or datetime.now()
    header = now.strftime("## %Y-%m-%d %H:%M")
    return f"\n{header}\n\n{entry_text.strip()}\n"


def _open_and_position_note(window, notes_path, orig_view=None, force_open=False, on_ready=None):
    if not window or not window.is_valid():
        return
    auto_open = bool(get_setting("notes_auto_open", True))
    if not auto_open and not force_open:
        return

    pin_first = bool(get_setting("notes_pin_first_tab", True))
    norm_notes_path = normalize_path(notes_path)
    existing_view = None
    for v in window.views():
        if v.file_name() and normalize_path(v.file_name()) == norm_notes_path:
            existing_view = v
            break

    target_view = existing_view or window.open_file(notes_path)
    if existing_view and force_open:
        grp, _ = window.get_view_index(existing_view)
        if grp >= 0:
            window.focus_group(grp)
        window.focus_view(existing_view)

    def position_and_restore_focus(retries=20):
        if not window.is_valid() or not target_view or not target_view.is_valid():
            return
        group, current_idx = window.get_view_index(target_view)
        if group == -1 or target_view.is_loading():
            if retries > 0:
                sublime.set_timeout(lambda: position_and_restore_focus(retries - 1), 30)
            return

        if pin_first and current_idx != 0:
            window.set_view_index(target_view, group, 0)

        if not force_open and orig_view and orig_view.is_valid() and orig_view != target_view:
            window.focus_view(orig_view)
        elif force_open:
            window.focus_view(target_view)

        if on_ready:
            on_ready(target_view)

    sublime.set_timeout(position_and_restore_focus, 30)


def ensure_notes_file(window, orig_view=None, force_open=False, on_ready=None):
    if not window or not window.is_valid():
        return
    resolved = resolve_note_target(window, orig_view=orig_view, force_open=force_open)
    if not resolved:
        if force_open:
            sublime.status_message("Rapscallion Notes: Open a folder or save a file first to create a note.")
        return

    notes_path, target_dir, raw_tmpl, root_folder = resolved
    tokens = build_token_dict(root_folder)
    rendered_content = render_template_safely(raw_tmpl, tokens)

    def _worker():
        try:
            create_note_atomically(notes_path, target_dir, rendered_content)
        except Exception as e:
            print(f"[RapscallionNotes] Failed to create note at {notes_path}: {e}")
            if force_open:
                err = str(e)
                sublime.set_timeout(
                    lambda: sublime.error_message(f"[RapscallionNotes] Failed to create note:\n{err}"), 0
                )
            return
        sublime.set_timeout(
            lambda: _open_and_position_note(window, notes_path, orig_view=orig_view, force_open=force_open, on_ready=on_ready),
            0,
        )

    threading.Thread(target=_worker, daemon=True).start()


def scan_workspace_notes(window):
    """Discover existing note files across open folders and configured rule directories."""
    settings = get_settings()
    note_names = get_configured_note_filenames(settings)
    search_roots = []
    seen_roots = set()

    for root in (get_safe_rules(settings) + [{"path_prefix": f} for f in (window.folders() or [])]):
        raw = root.get("path_prefix", "")
        if not raw or not isinstance(raw, str):
            continue
        expanded = os.path.expandvars(os.path.expanduser(raw.strip()))
        norm = normalize_path(expanded)
        if norm and norm not in seen_roots and os.path.isdir(expanded):
            seen_roots.add(norm)
            search_roots.append(expanded)

    found = []
    seen_files = set()
    for base in search_roots:
        for dirpath, dirnames, filenames in os.walk(base):
            # Prune deep noisy directories while keeping .sublime and docs visible
            dirnames[:] = [
                d for d in dirnames
                if d not in (".git", "__pycache__", "node_modules", ".venv", "venv")
            ]
            rel_depth = os.path.relpath(dirpath, base)
            if rel_depth != "." and rel_depth.count(os.sep) >= 3:
                dirnames[:] = []
            for fn in filenames:
                if fn.lower() in note_names:
                    full = os.path.join(dirpath, fn)
                    norm_f = normalize_path(full)
                    if norm_f not in seen_files:
                        seen_files.add(norm_f)
                        found.append(full)
    found.sort(key=lambda p: p.lower())
    return found


class RapscallionNotesInsertEntryCommand(sublime_plugin.TextCommand):
    """Appends a timestamped log entry cleanly using a fresh TextCommand edit token."""

    def run(self, edit, entry_text=""):
        if not entry_text or self.view.is_read_only():
            return
        size = self.view.size()
        prefix = "" if size == 0 else "\n"
        block = prefix + entry_text.lstrip("\n")
        self.view.insert(edit, size, block)
        end_pt = self.view.size()
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(end_pt, end_pt))
        self.view.show(end_pt)


class NotesEventListener(sublime_plugin.EventListener):
    def on_load(self, view):
        try:
            window = view.window()
            if not window:
                return

            file_path = view.file_name() or ""
            if file_path.lower().endswith(_ARCHIVE_EXTS):
                return

            settings = get_settings()
            if os.path.basename(file_path).lower() in get_configured_note_filenames(settings):
                return

            folders = window.folders() or []
            if not folders:
                return

            target_folder = resolve_target_folder(window, active_view=view, allow_file_parent=False)
            if not target_folder:
                return
            init_key = (window.id(), normalize_path(target_folder))
            with _INIT_LOCK:
                if init_key in _INITIALIZED_WINDOWS:
                    return
                _INITIALIZED_WINDOWS.add(init_key)

            sublime.set_timeout(lambda: ensure_notes_file(window, orig_view=view, force_open=False), 200)
        except Exception as e:
            print(f"[RapscallionNotes] Failed to initialize notes listener: {e}")

    def on_pre_close_window(self, window):
        try:
            wid = window.id()
            with _INIT_LOCK:
                for k in list(_INITIALIZED_WINDOWS):
                    if k[0] == wid:
                        _INITIALIZED_WINDOWS.discard(k)
        except Exception as e:
            print(f"[RapscallionNotes] Error in on_pre_close_window: {e}")


class CreateNoteCommand(sublime_plugin.WindowCommand):
    """Command to create or open the project/folder note manually."""

    def run(self):
        ensure_notes_file(self.window, force_open=True)


class RapscallionNotesCreateCommand(CreateNoteCommand):
    """Normalized alias for create_note."""
    pass


class CreateTicketNoteCommand(CreateNoteCommand):
    """Backward-compatible alias for create_ticket_note."""
    pass


class RapscallionNotesQuickAppendCommand(sublime_plugin.WindowCommand):
    """Prompt for a quick log entry and append it with a timestamp to the active note."""

    def run(self):
        window = self.window

        def _on_done(text):
            if not text.strip():
                return
            formatted = format_quick_append_entry(text)
            ensure_notes_file(
                window,
                force_open=True,
                on_ready=lambda view: view.run_command("rapscallion_notes_insert_entry", {"entry_text": formatted}),
            )

        window.show_input_panel("Append Timestamped Note Entry:", "", _on_done, None, None)


class RapscallionNotesBrowseCommand(sublime_plugin.WindowCommand):
    """Scan workspace folders and rule roots for notes and display a Quick Panel browser."""

    def run(self):
        window = self.window

        def _worker():
            try:
                notes = scan_workspace_notes(window)

                def _show():
                    if not notes:
                        sublime.status_message("Rapscallion Notes: No notes found in workspace or rule folders.")
                        return
                    items = [[os.path.basename(os.path.dirname(p)) + "/" + os.path.basename(p), p] for p in notes]
                    window.show_quick_panel(
                        items,
                        lambda idx: window.open_file(notes[idx]) if idx >= 0 else None,
                    )

                sublime.set_timeout(_show, 0)
            except Exception as e:
                print(f"[RapscallionNotes] Error browsing notes: {e}")

        threading.Thread(target=_worker, daemon=True).start()

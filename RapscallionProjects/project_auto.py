# -*- coding: utf-8 -*-
"""Automatic folder project creation, single-file detection, and status bar listener."""

import os
import threading

import sublime
import sublime_plugin

from . import project_core as core
from . import project_storage as storage


STATUS_BAR_KEY = "raps_project_info"

_STATE_LOCK = threading.Lock()
_FOLDER_CHECK_GEN = {}       # window_id -> int
_FILE_CHECK_GEN = {}         # window_id -> int
_HANDLED_FOLDER_KEYS = {}    # window_id -> tuple(norm_folders)
_SESSION_IGNORED = {}        # window_id -> set(norm_paths)
_KNOWN_ACTIVE_PROJECTS = {}  # window_id -> norm_project_file
_PROMPTING_WINDOWS = set()   # window_id


def mark_session_ignored(window_id, path):
    if not path:
        return
    with _STATE_LOCK:
        _SESSION_IGNORED.setdefault(window_id, set()).add(core.normalize_path(path))


def is_session_ignored(window_id, path):
    if not path:
        return False
    norm = core.normalize_path(path)
    with _STATE_LOCK:
        return norm in _SESSION_IGNORED.get(window_id, set())


def clear_window_state(window_id):
    with _STATE_LOCK:
        _FOLDER_CHECK_GEN.pop(window_id, None)
        _FILE_CHECK_GEN.pop(window_id, None)
        _HANDLED_FOLDER_KEYS.pop(window_id, None)
        _SESSION_IGNORED.pop(window_id, None)
        _KNOWN_ACTIVE_PROJECTS.pop(window_id, None)
        _PROMPTING_WINDOWS.discard(window_id)


def _is_virtual_or_transient_view(view):
    if not view or not view.is_valid():
        return True
    if view.is_scratch():
        return True
    if not view.file_name():
        return True
    s = view.settings()
    for key in core.RAPSCALLION_VIRTUAL_VIEW_KEYS:
        if s.get(key):
            return True
    if hasattr(view, "sheet"):
        try:
            sh = view.sheet()
            if sh and hasattr(sh, "is_transient") and sh.is_transient():
                return True
        except Exception:
            pass
    return False


# ==============================================================================
# Status Bar Telemetry
# ==============================================================================

def update_status_bar(window, view=None):
    """Update or clear `raps_project_info` on the window's active view."""
    if not window or not window.is_valid():
        return
    target_view = view or window.active_view()
    if not target_view or not target_view.is_valid():
        return

    cfg = storage.get_settings_snapshot()
    if not cfg.get("show_status_bar_project", True):
        target_view.erase_status(STATUS_BAR_KEY)
        return

    pfile = window.project_file_name() if hasattr(window, "project_file_name") else None
    if pfile:
        reg = storage.load_registry()
        _, entry = core.find_entry_by_project_file(reg, pfile)
        if entry:
            name = entry.get("name") or os.path.basename(pfile)
            scope_raw = str(entry.get("scope") or "global").lower()
            scope_label = "Local" if scope_raw == "local" else "Global"
            kind_raw = str(entry.get("kind") or "folder").lower()
            kind_label = "Loose" if entry.get("is_loose_workspace") else ("Files" if kind_raw == "files" else "Folder")
        else:
            stem = os.path.basename(pfile)
            if stem.lower().endswith(".sublime-project"):
                stem = stem[:-len(".sublime-project")]
            name = stem or "Project"
            folders = list(window.folders() or [])
            scope_raw = storage.infer_project_scope(pfile, folders, cfg)
            scope_label = "Local" if scope_raw == "local" else "Global"
            kind_label = "Folder" if folders else "Files"

        fmt = str(cfg.get("status_bar_format") or "Project: {name} [{scope}]")
        try:
            text = fmt.format(name=name, scope=scope_label, kind=kind_label)
        except Exception:
            text = f"Project: {name} [{scope_label}]"
        target_view.set_status(STATUS_BAR_KEY, text)
        return

    if window.folders() and cfg.get("status_bar_show_unbound", False):
        target_view.set_status(STATUS_BAR_KEY, "Project: Unbound")
    else:
        target_view.erase_status(STATUS_BAR_KEY)


def _sync_active_project_registration(window):
    if not window or not window.is_valid():
        return
    pfile = window.project_file_name() if hasattr(window, "project_file_name") else None
    if not pfile:
        return
    wid = window.id()
    norm_pf = core.normalize_path(pfile)
    with _STATE_LOCK:
        prev = _KNOWN_ACTIVE_PROJECTS.get(wid)
        if prev == norm_pf:
            return
        _KNOWN_ACTIVE_PROJECTS[wid] = norm_pf

    folders = list(window.folders() or [])

    def _worker():
        storage.register_or_update_project(
            project_file=pfile,
            folders=folders if folders else None,
            bump_open=True,
        )
        sublime.set_timeout(lambda: _refresh_ui(window), 0)

    threading.Thread(target=_worker, daemon=True).start()


def _refresh_ui(window):
    if not window or not window.is_valid():
        return
    update_status_bar(window)
    window.run_command("rapscallion_projects_refresh_manager")


# ==============================================================================
# Git Local Exclude Prompt Helper
# ==============================================================================

def handle_git_local_exclude(folder_path, local_subfolder, cfg):
    """Offer or automatically append Local project paths to .git/info/exclude."""
    mode = str(cfg.get("git_auto_exclude_local_files") or "prompt").strip().lower()
    if mode == "off" or not folder_path or not core.find_git_dir(folder_path):
        return
    sub = str(local_subfolder or core.DEFAULT_LOCAL_SUBFOLDER).strip().strip("\\/")
    if sub:
        patterns = [f"{sub.replace(chr(92), '/')}/"]
    else:
        patterns = ["*.sublime-project", "*.sublime-workspace"]

    if mode == "auto":
        core.ensure_git_info_exclude(folder_path, patterns)
        return

    def _ask():
        msg = (
            f"RapscallionProjects created a Local project inside a Git repository:\n\n"
            f"{folder_path}\n\n"
            f"Add {', '.join(patterns)} to .git/info/exclude (local-only ignore, keeps git status clean)?"
        )
        if sublime.ok_cancel_dialog(msg, "Add to .git/info/exclude"):
            threading.Thread(
                target=lambda: core.ensure_git_info_exclude(folder_path, patterns),
                daemon=True,
            ).start()

    sublime.set_timeout(_ask, 150)


# ==============================================================================
# Folder Auto-Create / Auto-Attach Engine
# ==============================================================================

def _schedule_folder_check(window, delay_ms=250, retries=3):
    if not window or not window.is_valid():
        return
    wid = window.id()
    with _STATE_LOCK:
        gen = _FOLDER_CHECK_GEN.get(wid, 0) + 1
        _FOLDER_CHECK_GEN[wid] = gen

    def _run(rem_retries=retries):
        with _STATE_LOCK:
            if _FOLDER_CHECK_GEN.get(wid) != gen:
                return
        if not window.is_valid():
            return
        if not window.project_file_name() and not window.folders() and rem_retries > 0:
            next_delay = (1000, 600, 350)[min(rem_retries - 1, 2)]
            sublime.set_timeout(lambda: _run(rem_retries - 1), next_delay)
            return
        _evaluate_window_folders(window)

    sublime.set_timeout(lambda: _run(retries), delay_ms)


def _evaluate_window_folders(window):
    if not window or not window.is_valid():
        return
    if window.project_file_name():
        _sync_active_project_registration(window)
        update_status_bar(window)
        return

    folders = list(window.folders() or [])
    if not folders:
        return

    cfg = storage.get_settings_snapshot()
    if not cfg.get("auto_create_enabled", True) and not cfg.get("auto_attach_existing", True):
        return

    wid = window.id()
    folder_key = tuple(core.normalize_path(f) for f in folders)
    with _STATE_LOCK:
        if _HANDLED_FOLDER_KEYS.get(wid) == folder_key:
            return
        if wid in _PROMPTING_WINDOWS:
            return
    if is_session_ignored(wid, folders[0]):
        return

    tabs_snapshot = storage.snapshot_window_tabs(window)
    existing_pdata = window.project_data() if hasattr(window, "project_data") else None

    threading.Thread(
        target=lambda: _resolve_window_folders_worker(window, folders, tabs_snapshot, existing_pdata, cfg),
        daemon=True,
    ).start()


def _resolve_window_folders_worker(window, folders, tabs_snapshot, existing_pdata, cfg):
    wid = window.id()
    folder_key = tuple(core.normalize_path(f) for f in folders)
    primary = folders[0]
    has_git = bool(core.find_git_dir(primary))
    decision = core.evaluate_folder_policy(primary, cfg, has_git=has_git)
    list_type = decision.get("list_type", "")
    is_blacklisted = list_type in ("blacklist_rules", "builtin_blacklist")
    explicit_wl_scope = (
        decision.get("action")
        if list_type in ("local_whitelist", "global_whitelist")
        else None
    )

    # 1. Check existing Local & Global projects (reconciling stale auto_created scopes if needed)
    if cfg.get("auto_attach_existing", True):
        reg = storage.load_registry()
        chosen = None
        matched_entry = None

        local_matches = storage.find_existing_local_project(primary) if len(folders) == 1 else []
        if local_matches:
            chosen = local_matches[0]
            _, matched_entry = core.find_entry_by_project_file(reg, chosen)
        else:
            global_matches = [
                e for e in core.find_projects_for_folders(reg, folders)
                if e.get("project_file") and os.path.isfile(e["project_file"])
            ]
            if len(global_matches) == 1:
                matched_entry = global_matches[0]
                chosen = matched_entry["project_file"]
            elif len(global_matches) > 1:
                sublime.set_timeout(
                    lambda: _prompt_multiple_matches(window, folders, global_matches, tabs_snapshot),
                    0,
                )
                return

        if chosen:
            is_auto = bool(matched_entry and matched_entry.get("auto_created", False))
            if is_blacklisted and is_auto:
                with _STATE_LOCK:
                    _HANDLED_FOLDER_KEYS[wid] = folder_key
                sublime.set_timeout(lambda: update_status_bar(window), 0)
                return

            if explicit_wl_scope and is_auto and matched_entry.get("scope") != explicit_wl_scope:
                reconcile_mode = str(cfg.get("reconcile_scope_on_rule_change") or "auto_migrate").strip().lower()
                if reconcile_mode == "auto_migrate":
                    rule_sub = (decision.get("matched_rule") or {}).get("local_subfolder") or None
                    updated_entry, err = storage.migrate_project_scope(
                        matched_entry["id"],
                        explicit_wl_scope,
                        settings_dict=cfg,
                        host_folder=primary,
                        remove_source=True,
                        local_subfolder=rule_sub,
                    )
                    if updated_entry and updated_entry.get("project_file") and not err:
                        if explicit_wl_scope == "local" and has_git:
                            handle_git_local_exclude(
                                primary,
                                rule_sub or cfg.get("local_project_subfolder", core.DEFAULT_LOCAL_SUBFOLDER),
                                cfg,
                            )
                        with _STATE_LOCK:
                            _HANDLED_FOLDER_KEYS[wid] = folder_key
                        new_pf = updated_entry["project_file"]
                        msg = (
                            f"RapscallionProjects: Migrated '{updated_entry['name']}' "
                            f"to {explicit_wl_scope.title()} per whitelist rule."
                        )
                        sublime.set_timeout(
                            lambda: _attach_existing(window, new_pf, tabs_snapshot, msg=msg),
                            0,
                        )
                        return
                elif reconcile_mode == "prompt":
                    sublime.set_timeout(
                        lambda: _prompt_reconcile_migration(
                            window, folders, matched_entry, explicit_wl_scope, decision, tabs_snapshot, cfg
                        ),
                        0,
                    )
                    return

            with _STATE_LOCK:
                _HANDLED_FOLDER_KEYS[wid] = folder_key
            sublime.set_timeout(
                lambda: _attach_existing(window, chosen, tabs_snapshot),
                0,
            )
            return

    if not cfg.get("auto_create_enabled", True):
        return

    # 2. Apply Whitelist / Blacklist policy for new project
    action = decision.get("action", "ignore")

    if action == "ignore":
        with _STATE_LOCK:
            _HANDLED_FOLDER_KEYS[wid] = folder_key
        sublime.set_timeout(lambda: update_status_bar(window), 0)
        return

    if action == "prompt":
        sublime.set_timeout(
            lambda: _prompt_folder_creation(window, folders, decision, tabs_snapshot, existing_pdata, cfg),
            0,
        )
        return

    # Auto-create Local or Global project
    _create_and_attach_from_decision(window, folders, decision, tabs_snapshot, existing_pdata, cfg)


def _attach_existing(window, project_file, tabs_snapshot, msg=None):
    if not window or not window.is_valid():
        return
    storage.open_project_in_window(
        window,
        project_file,
        new_window=False,
        preserve_tabs=tabs_snapshot,
        focus_existing=False,
    )
    if msg:
        sublime.status_message(msg)
    sublime.set_timeout(lambda: _refresh_ui(window), 250)


def _prompt_reconcile_migration(window, folders, matched_entry, target_scope, decision, tabs_snapshot, cfg):
    if not window or not window.is_valid():
        return
    wid = window.id()
    with _STATE_LOCK:
        if wid in _PROMPTING_WINDOWS:
            return
        _PROMPTING_WINDOWS.add(wid)

    cur_scope = str(matched_entry.get("scope") or "global").title()
    tgt_title = str(target_scope).title()
    items = [
        [f"Migrate '{matched_entry.get('name', 'Project')}' to {tgt_title}", f"Matches {decision.get('list_type')}"],
        [f"Keep Existing {cur_scope} Project", matched_entry.get("project_file", "")],
    ]

    def _on_done(idx):
        with _STATE_LOCK:
            _PROMPTING_WINDOWS.discard(wid)
            _HANDLED_FOLDER_KEYS[wid] = tuple(core.normalize_path(f) for f in folders)
        if idx == 0:
            rule_sub = (decision.get("matched_rule") or {}).get("local_subfolder") or None

            def _migrate():
                updated_entry, err = storage.migrate_project_scope(
                    matched_entry["id"],
                    target_scope,
                    settings_dict=cfg,
                    host_folder=folders[0],
                    remove_source=True,
                    local_subfolder=rule_sub,
                )
                if updated_entry and updated_entry.get("project_file") and not err:
                    sublime.set_timeout(
                        lambda: _attach_existing(window, updated_entry["project_file"], tabs_snapshot),
                        0,
                    )

            threading.Thread(target=_migrate, daemon=True).start()
        elif idx == 1:
            _attach_existing(window, matched_entry["project_file"], tabs_snapshot)

    window.show_quick_panel(items, _on_done)


def _create_and_attach_from_decision(window, folders, decision, tabs_snapshot, existing_pdata, cfg):
    wid = window.id()
    folder_key = tuple(core.normalize_path(f) for f in folders)
    scope = "local" if decision.get("action") == "local" else "global"
    rule = decision.get("matched_rule") or {}
    primary = folders[0]
    tpl_name = core.detect_template_for_folder(primary, cfg, rule=rule)
    local_sub = rule.get("local_subfolder") or cfg.get("local_project_subfolder", core.DEFAULT_LOCAL_SUBFOLDER)

    entry, pfile = storage.create_project(
        name=core.default_folder_display_name(primary),
        scope=scope,
        folders=folders,
        settings_dict=cfg,
        kind="folder",
        group=rule.get("group", ""),
        tags=rule.get("tags", []),
        template_name=tpl_name,
        local_subfolder=local_sub,
        auto_created=True,
        existing_project_data=existing_pdata,
    )
    if not pfile:
        return

    with _STATE_LOCK:
        _HANDLED_FOLDER_KEYS[wid] = folder_key

    if scope == "local" and core.find_git_dir(primary):
        handle_git_local_exclude(primary, local_sub, cfg)

    def _finish():
        if not window.is_valid():
            return
        storage.open_project_in_window(
            window,
            pfile,
            new_window=False,
            preserve_tabs=tabs_snapshot,
            focus_existing=False,
        )
        sublime.status_message(f"RapscallionProjects: Auto-created {scope.title()} project '{entry['name']}'.")
        sublime.set_timeout(lambda: _refresh_ui(window), 250)

    sublime.set_timeout(_finish, 0)


def _prompt_multiple_matches(window, folders, matches, tabs_snapshot):
    if not window or not window.is_valid():
        return
    wid = window.id()
    with _STATE_LOCK:
        if wid in _PROMPTING_WINDOWS:
            return
        _PROMPTING_WINDOWS.add(wid)

    items = []
    for m in matches:
        items.append([m.get("name", "Project"), f"[{m.get('scope', 'global').title()}] {m.get('project_file', '')}"])
    items.append(["Create New Global Project for Folder(s)", folders[0]])
    items.append(["Keep Window Unbound (This Session)", "Do not auto-attach"])

    def _on_done(idx):
        with _STATE_LOCK:
            _PROMPTING_WINDOWS.discard(wid)
            _HANDLED_FOLDER_KEYS[wid] = tuple(core.normalize_path(f) for f in folders)
        if idx < 0:
            return
        if idx < len(matches):
            _attach_existing(window, matches[idx]["project_file"], tabs_snapshot)
        elif idx == len(matches):
            window.run_command("rapscallion_projects_create_global")
        else:
            mark_session_ignored(wid, folders[0])

    window.show_quick_panel(items, _on_done)


def _prompt_folder_creation(window, folders, decision, tabs_snapshot, existing_pdata, cfg):
    if not window or not window.is_valid():
        return
    wid = window.id()
    with _STATE_LOCK:
        if wid in _PROMPTING_WINDOWS:
            return
        _PROMPTING_WINDOWS.add(wid)

    primary = folders[0]
    items = [
        ["Create Global Project (Zero Folder Pollution)", primary],
        ["Create Local Project (Inside .sublime/project/)", primary],
        ["Ignore This Folder (This Session)", "Do not prompt again while window is open"],
        ["Add Folder to Blacklist", "Never auto-create a project for this folder"],
    ]

    def _on_done(idx):
        with _STATE_LOCK:
            _PROMPTING_WINDOWS.discard(wid)
            _HANDLED_FOLDER_KEYS[wid] = tuple(core.normalize_path(f) for f in folders)
        if idx == 0:
            dec = dict(decision, action="global")
            threading.Thread(
                target=lambda: _create_and_attach_from_decision(window, folders, dec, tabs_snapshot, existing_pdata, cfg),
                daemon=True,
            ).start()
        elif idx == 1:
            dec = dict(decision, action="local")
            threading.Thread(
                target=lambda: _create_and_attach_from_decision(window, folders, dec, tabs_snapshot, existing_pdata, cfg),
                daemon=True,
            ).start()
        elif idx == 2:
            mark_session_ignored(wid, primary)
        elif idx == 3:
            rules = list(storage.get_setting("blacklist_rules", []) or [])
            rules.append({"path": primary, "match_mode": "any"})
            storage.save_setting("blacklist_rules", rules)
            sublime.status_message(f"RapscallionProjects: Added '{primary}' to Blacklist.")

    window.show_quick_panel(items, _on_done)


# ==============================================================================
# Single-File Detection & Loose Files Workspace Routing
# ==============================================================================

def _schedule_single_file_check(window, view, delay_ms=250):
    if not window or not window.is_valid() or not view or not view.is_valid():
        return
    if window.folders() or window.project_file_name():
        return
    if _is_virtual_or_transient_view(view):
        return

    wid = window.id()
    file_path = view.file_name()
    if is_session_ignored(wid, file_path):
        return

    with _STATE_LOCK:
        gen = _FILE_CHECK_GEN.get(wid, 0) + 1
        _FILE_CHECK_GEN[wid] = gen

    def _run():
        with _STATE_LOCK:
            if _FILE_CHECK_GEN.get(wid) != gen:
                return
        if not window.is_valid() or not view.is_valid():
            return
        if window.folders() or window.project_file_name():
            return
        _evaluate_single_file(window, view)

    sublime.set_timeout(_run, delay_ms)


def _evaluate_single_file(window, view):
    file_path = view.file_name() if view and view.is_valid() else None
    if not file_path or not os.path.isfile(file_path):
        return
    cfg = storage.get_settings_snapshot()
    policy = str(cfg.get("single_file_policy") or "detect_or_loose_workspace").strip().lower()
    if policy == "ignore":
        return

    wid = window.id()
    if wid in _PROMPTING_WINDOWS or is_session_ignored(wid, file_path):
        return

    tabs_snapshot = storage.snapshot_window_tabs(window)

    def _worker():
        if cfg.get("loose_workspace_ignore_blacklisted", True):
            blacklisted, _ = core.is_path_blacklisted(file_path, cfg)
            if blacklisted:
                return

        # Step 1: Detect known project
        matched_entry = None
        if policy in ("detect_or_loose_workspace", "detect_and_prompt"):
            reg = storage.load_registry()
            matched_entry = core.find_project_for_file(reg, file_path)
            if not matched_entry:
                depth = int(cfg.get("single_file_ancestor_search_depth", 4))
                anc_pf = storage.find_ancestor_local_project(file_path, max_depth=depth)
                if anc_pf:
                    _, matched_entry = storage.register_or_update_project(anc_pf, settings_dict=cfg)

        if matched_entry:
            known_action = str(cfg.get("single_file_known_project_action") or "prompt").strip().lower()
            if known_action == "status_only":
                sublime.set_timeout(
                    lambda: sublime.status_message(
                        f"RapscallionProjects: File belongs to '{matched_entry.get('name')}' "
                        f"[{matched_entry.get('scope', 'global').title()}]."
                    ),
                    0,
                )
                return
            if known_action == "auto_open":
                sublime.set_timeout(
                    lambda: _open_file_in_known_project(window, file_path, matched_entry),
                    0,
                )
                return
            sublime.set_timeout(
                lambda: _prompt_known_project_for_file(window, file_path, matched_entry, tabs_snapshot, cfg),
                0,
            )
            return

        if policy == "parent_folder_whitelisted":
            parent_dir = os.path.dirname(core.display_path(file_path))
            if parent_dir and os.path.isdir(parent_dir):
                # Only promote if an explicit whitelist rule matches
                test_cfg = dict(cfg)
                test_cfg["whitelist_strict_mode"] = True
                test_cfg["unmatched_folder_policy"] = "ignore"
                dec = core.evaluate_folder_policy(parent_dir, test_cfg, has_git=False)
                if dec.get("action") in ("local", "global") and dec.get("matched_rule"):
                    _create_and_attach_from_decision(window, [parent_dir], dec, tabs_snapshot, None, cfg)
            return

        # Step 2: Loose Files Global Workspace fallback
        if policy in ("detect_or_loose_workspace", "loose_workspace") and cfg.get("loose_workspace_enabled", True):
            _, loose_pf = storage.ensure_loose_workspace(cfg)
            sublime.set_timeout(
                lambda: _route_to_loose_workspace(window, file_path, loose_pf, tabs_snapshot, cfg),
                0,
            )

    threading.Thread(target=_worker, daemon=True).start()


def _open_file_in_known_project(window, file_path, entry):
    pfile = entry.get("project_file", "")
    if not pfile or not os.path.isfile(pfile):
        return
    storage.open_project_in_window(
        window,
        pfile,
        new_window=False,
        preserve_tabs={"files": [{"path": file_path, "selections": [], "viewport": None, "group": -1}], "active_file": file_path},
        focus_existing=True,
    )


def _route_to_loose_workspace(window, file_path, loose_pf, tabs_snapshot, cfg):
    if not window or not window.is_valid():
        return
    existing_win = storage.find_window_for_project(loose_pf)
    if existing_win and existing_win.id() != window.id() and cfg.get("loose_workspace_reuse_existing_window", True):
        if hasattr(existing_win, "bring_to_front"):
            existing_win.bring_to_front()
        existing_win.open_file(file_path)
        # Close stray empty single-file window only if it has no dirty views and <=1 view
        views = [v for v in window.views() if v.is_valid()]
        if len(views) <= 1 and not any(v.is_dirty() for v in views):
            window.run_command("close_window")
        return

    storage.open_project_in_window(
        window,
        loose_pf,
        new_window=False,
        preserve_tabs=tabs_snapshot,
        focus_existing=False,
    )
    sublime.set_timeout(lambda: _refresh_ui(window), 250)


def _prompt_known_project_for_file(window, file_path, matched_entry, tabs_snapshot, cfg):
    if not window or not window.is_valid():
        return
    wid = window.id()
    with _STATE_LOCK:
        if wid in _PROMPTING_WINDOWS:
            return
        _PROMPTING_WINDOWS.add(wid)

    pname = matched_entry.get("name", "Project")
    scope_lbl = str(matched_entry.get("scope", "global")).title()
    items = [
        [f"Open in '{pname}' [{scope_lbl}]", matched_entry.get("project_file", "")],
    ]
    has_loose = bool(cfg.get("loose_workspace_enabled", True))
    if has_loose:
        items.append(["Route to Loose Files Workspace", "Keep out of project window"])
    items.append(["Keep Standalone (This Session)", file_path])

    def _on_done(idx):
        with _STATE_LOCK:
            _PROMPTING_WINDOWS.discard(wid)
        if idx < 0:
            return
        if idx == 0:
            _open_file_in_known_project(window, file_path, matched_entry)
        elif has_loose and idx == 1:
            def _route():
                _, loose_pf = storage.ensure_loose_workspace(cfg)
                sublime.set_timeout(
                    lambda: _route_to_loose_workspace(window, file_path, loose_pf, tabs_snapshot, cfg),
                    0,
                )
            threading.Thread(target=_route, daemon=True).start()
        else:
            mark_session_ignored(wid, file_path)

    window.show_quick_panel(items, _on_done)


# ==============================================================================
# EventListener & Plugin Startup
# ==============================================================================

class RapscallionProjectsListener(sublime_plugin.EventListener):
    """Sublime Text 4 listener for folder auto-projects, single-file routing, and status bar."""

    def on_new_window(self, window):
        try:
            _schedule_folder_check(window, delay_ms=250, retries=3)
        except Exception as exc:
            print(f"[RapscallionProjects] on_new_window error: {exc}")

    def on_load_async(self, view):
        try:
            if not view or not view.is_valid():
                return
            window = view.window()
            if not window or not window.is_valid():
                return
            if window.project_file_name():
                _sync_active_project_registration(window)
                sublime.set_timeout(lambda: update_status_bar(window, view), 0)
                return
            if window.folders():
                _schedule_folder_check(window, delay_ms=200)
            else:
                _schedule_single_file_check(window, view, delay_ms=250)
        except Exception as exc:
            print(f"[RapscallionProjects] on_load_async error: {exc}")

    def on_activated_async(self, view):
        try:
            if not view or not view.is_valid():
                return
            window = view.window()
            if not window or not window.is_valid():
                return
            if window.project_file_name():
                _sync_active_project_registration(window)
            elif window.folders():
                _schedule_folder_check(window, delay_ms=250)
            sublime.set_timeout(lambda: update_status_bar(window, view), 0)
        except Exception as exc:
            print(f"[RapscallionProjects] on_activated_async error: {exc}")

    def on_post_window_command(self, window, command_name, args):
        try:
            if not window or not window.is_valid():
                return
            if command_name in (
                "prompt_add_folder",
                "open_dir",
                "add_folder",
                "open_project_or_workspace",
                "open_project",
                "close_workspace",
                "save_project_and_workspace_as",
            ):
                if command_name == "close_workspace":
                    with _STATE_LOCK:
                        _HANDLED_FOLDER_KEYS.pop(window.id(), None)
                        _KNOWN_ACTIVE_PROJECTS.pop(window.id(), None)
                if window.project_file_name():
                    _sync_active_project_registration(window)
                elif window.folders():
                    _schedule_folder_check(window, delay_ms=250)
                sublime.set_timeout(lambda: _refresh_ui(window), 300)
        except Exception as exc:
            print(f"[RapscallionProjects] on_post_window_command error: {exc}")

    def on_pre_close_window(self, window):
        try:
            if window:
                clear_window_state(window.id())
        except Exception as exc:
            print(f"[RapscallionProjects] on_pre_close_window error: {exc}")


def plugin_loaded():
    def _startup_windows_check():
        try:
            for w in sublime.windows():
                if not w or not w.is_valid():
                    continue
                if w.project_file_name():
                    _sync_active_project_registration(w)
                    update_status_bar(w)
                elif w.folders():
                    _schedule_folder_check(w, delay_ms=100, retries=3)
                else:
                    _schedule_folder_check(w, delay_ms=250, retries=2)
                    av = w.active_view()
                    if av and av.is_valid():
                        _schedule_single_file_check(w, av, delay_ms=300)
        except Exception as exc:
            print(f"[RapscallionProjects] startup windows check error: {exc}")

    def _startup_scan():
        try:
            cfg = storage.get_settings_snapshot()
            if cfg.get("auto_scan_on_startup", True):
                threading.Thread(
                    target=lambda: storage.scan_and_verify_projects(cfg),
                    daemon=True,
                ).start()
        except Exception as exc:
            print(f"[RapscallionProjects] startup scan error: {exc}")

    sublime.set_timeout(_startup_windows_check, 300)
    sublime.set_timeout(_startup_scan, 1500)

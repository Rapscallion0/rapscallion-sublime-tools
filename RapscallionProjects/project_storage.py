# -*- coding: utf-8 -*-
"""Atomic storage, discovery, Local <-> Global migration, and ST4 window orchestration."""

import json
import os
import shutil
import subprocess
import tempfile
import threading

import sublime

from . import project_core as core


_REGISTRY_LOCK = threading.RLock()

_SETTINGS_KEYS = (
    "auto_create_enabled",
    "auto_attach_existing",
    "reconcile_scope_on_rule_change",
    "local_project_subfolder",
    "global_projects_dir",
    "global_group_subfolders",
    "unmatched_folder_policy",
    "whitelist_strict_mode",
    "enable_builtin_blacklist",
    "local_whitelist",
    "global_whitelist",
    "blacklist_rules",
    "single_file_policy",
    "single_file_known_project_action",
    "single_file_ancestor_search_depth",
    "loose_workspace_enabled",
    "loose_workspace_name",
    "loose_workspace_reuse_existing_window",
    "loose_workspace_ignore_blacklisted",
    "auto_detect_template",
    "default_template",
    "templates",
    "git_repo_prefer_global",
    "git_auto_exclude_local_files",
    "show_git_branch_in_manager",
    "migration_remove_source_files",
    "discovery_roots",
    "discovery_max_depth",
    "auto_scan_on_startup",
    "manager_display_mode",
    "panel_side",
    "panel_width",
    "min_panel_ratio",
    "remember_panel_width",
    "show_status_bar_project",
    "status_bar_format",
    "status_bar_show_unbound",
)


# ==============================================================================
# Settings & Directory Resolvers
# ==============================================================================

def get_settings():
    return sublime.load_settings(core.SETTINGS_FILE)


def get_setting(key, default=None):
    val = get_settings().get(key, default)
    return default if val is None else val


def get_settings_snapshot():
    """Return a plain dict snapshot safe for background threads."""
    s = get_settings()
    snap = {}
    for k in _SETTINGS_KEYS:
        val = s.get(k, None)
        if val is not None:
            snap[k] = val
    snap.setdefault("auto_create_enabled", True)
    snap.setdefault("auto_attach_existing", True)
    snap.setdefault("reconcile_scope_on_rule_change", "auto_migrate")
    snap.setdefault("local_project_subfolder", core.DEFAULT_LOCAL_SUBFOLDER)
    snap.setdefault("global_projects_dir", "")
    snap.setdefault("global_group_subfolders", False)
    snap.setdefault("unmatched_folder_policy", "global")
    snap.setdefault("whitelist_strict_mode", False)
    snap.setdefault("enable_builtin_blacklist", True)
    snap.setdefault("local_whitelist", [])
    snap.setdefault("global_whitelist", [])
    snap.setdefault("blacklist_rules", [])
    snap.setdefault("single_file_policy", "detect_or_loose_workspace")
    snap.setdefault("single_file_known_project_action", "prompt")
    snap.setdefault("single_file_ancestor_search_depth", 4)
    snap.setdefault("loose_workspace_enabled", True)
    snap.setdefault("loose_workspace_name", "Loose Files")
    snap.setdefault("loose_workspace_reuse_existing_window", True)
    snap.setdefault("loose_workspace_ignore_blacklisted", True)
    snap.setdefault("auto_detect_template", True)
    snap.setdefault("default_template", "default")
    snap.setdefault("templates", dict(core.DEFAULT_TEMPLATES))
    snap.setdefault("git_repo_prefer_global", True)
    snap.setdefault("git_auto_exclude_local_files", "prompt")
    snap.setdefault("show_git_branch_in_manager", True)
    snap.setdefault("migration_remove_source_files", True)
    snap.setdefault("discovery_roots", [])
    snap.setdefault("discovery_max_depth", 3)
    snap.setdefault("auto_scan_on_startup", True)
    return snap


def save_setting(key, value):
    s = get_settings()
    s.set(key, value)
    sublime.save_settings(core.SETTINGS_FILE)


def get_data_root():
    return core.display_path(os.path.join(sublime.packages_path(), "User", "RapscallionProjects"))


def get_global_projects_dir(settings_dict=None):
    cfg = settings_dict or get_settings_snapshot()
    custom = str(cfg.get("global_projects_dir") or "").strip()
    if custom:
        return core.display_path(custom)
    return core.display_path(os.path.join(get_data_root(), "projects"))


def get_registry_path():
    return os.path.join(get_data_root(), "registry.json")


# ==============================================================================
# Atomic File I/O
# ==============================================================================

def read_json_safe(path, default=None):
    if not path or not os.path.isfile(path):
        return default
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
        parsed = core.parse_jsonc(raw, default=default)
        return parsed if parsed is not None else default
    except OSError:
        return default


def write_json_atomic(path, data):
    target = core.display_path(path)
    parent = os.path.dirname(target)
    tmp_path = None
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".raps_proj_", suffix=".tmp", dir=parent or None)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                json.dump(data, f, indent=4)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp_path, target)
        return True
    except Exception as exc:
        print(f"[RapscallionProjects] Failed to write {target}: {exc}")
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def _copy_file_atomic(src_path, dst_path):
    if not src_path or not os.path.isfile(src_path):
        return False
    dst = core.display_path(dst_path)
    parent = os.path.dirname(dst)
    tmp_path = None
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".raps_ws_", suffix=".tmp", dir=parent or None)
        try:
            with os.fdopen(fd, "wb") as dst_f, open(src_path, "rb") as src_f:
                shutil.copyfileobj(src_f, dst_f)
                dst_f.flush()
                os.fsync(dst_f.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp_path, dst)
        return True
    except Exception as exc:
        print(f"[RapscallionProjects] Failed to copy {src_path} -> {dst}: {exc}")
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


# ==============================================================================
# Registry Persistence
# ==============================================================================

def load_registry():
    with _REGISTRY_LOCK:
        data = read_json_safe(get_registry_path(), default=None)
        if not isinstance(data, dict) or not isinstance(data.get("projects"), dict):
            return core.empty_registry()
        data.setdefault("version", 1)
        data.setdefault("mru_order", [])
        return data


def save_registry(registry):
    with _REGISTRY_LOCK:
        return write_json_atomic(get_registry_path(), registry)


def infer_project_scope(project_file, folders, settings_dict=None):
    """Determine whether `project_file` is Local or Global based on location."""
    cfg = settings_dict or get_settings_snapshot()
    global_dir = core.normalize_path(get_global_projects_dir(cfg))
    norm_pfile = core.normalize_path(project_file)
    if global_dir and core.is_path_within(norm_pfile, global_dir):
        return "global"
    for f in folders or []:
        if core.is_path_within(norm_pfile, f):
            return "local"
    return "global"


def register_or_update_project(
    project_file,
    folders=None,
    files=None,
    name=None,
    scope=None,
    kind=None,
    group=None,
    tags=None,
    template=None,
    auto_created=None,
    is_loose_workspace=None,
    bump_open=False,
    settings_dict=None,
):
    """Register or update a project in registry.json safely."""
    if not project_file:
        return None, None
    cfg = settings_dict or get_settings_snapshot()
    disp_file = core.display_path(project_file)

    proj_data = read_json_safe(disp_file, default={})
    parsed_folders, parsed_files = core.extract_project_folders_and_files(proj_data, disp_file)
    eff_folders = list(folders) if folders is not None else parsed_folders
    eff_files = list(files) if files is not None else parsed_files

    meta = proj_data.get(core.RAPSCALLION_META_KEY) if isinstance(proj_data, dict) else None
    if not isinstance(meta, dict):
        meta = {}

    eff_scope = scope or meta.get("scope") or infer_project_scope(disp_file, eff_folders, cfg)
    eff_is_loose = bool(is_loose_workspace if is_loose_workspace is not None else meta.get("is_loose_workspace", False))
    if not eff_is_loose and os.path.basename(disp_file).lower() == core.LOOSE_PROJECT_FILENAME.lower():
        eff_is_loose = True

    eff_name = name or meta.get("name")
    if not eff_name:
        if eff_is_loose:
            eff_name = str(cfg.get("loose_workspace_name") or "Loose Files")
        elif eff_folders:
            eff_name = core.default_folder_display_name(eff_folders[0])
        else:
            stem = os.path.basename(disp_file)
            if stem.lower().endswith(".sublime-project"):
                stem = stem[:-len(".sublime-project")]
            eff_name = stem or "Project"

    eff_kind = kind or meta.get("kind") or (
        "loose" if eff_is_loose else ("files" if eff_files and not eff_folders else "folder")
    )

    with _REGISTRY_LOCK:
        reg = load_registry()
        _, existing = core.find_entry_by_project_file(reg, disp_file)
        entry_payload = {
            "name": existing.get("name") if (existing and name is None and not meta.get("name")) else eff_name,
            "scope": eff_scope,
            "kind": eff_kind,
            "project_file": disp_file,
            "workspace_file": core.workspace_path_for_project(disp_file),
            "folders": [core.display_path(f) for f in eff_folders if f],
            "files": [core.display_path(f) for f in eff_files if f],
            "is_loose_workspace": eff_is_loose,
            "missing": not os.path.isfile(disp_file),
            "missing_folders": [f for f in eff_folders if f and not os.path.isdir(f)],
            "missing_files": [f for f in eff_files if f and not os.path.isfile(f)],
        }
        if group is not None:
            entry_payload["group"] = group
        elif meta.get("group") and not (existing and existing.get("group")):
            entry_payload["group"] = meta.get("group")
        if tags is not None:
            entry_payload["tags"] = list(tags)
        elif meta.get("tags") and not (existing and existing.get("tags")):
            entry_payload["tags"] = list(meta.get("tags"))
        if template is not None:
            entry_payload["template"] = template
        if auto_created is not None:
            entry_payload["auto_created"] = bool(auto_created)

        pid, entry = core.upsert_project_entry(reg, entry_payload)
        if bump_open:
            core.record_project_open(reg, pid)
        save_registry(reg)
        return pid, entry


# ==============================================================================
# Project CRUD & Loose Workspace
# ==============================================================================

def _all_registered_project_files(registry):
    return [
        e.get("project_file", "")
        for e in (registry.get("projects") or {}).values()
        if isinstance(e, dict) and e.get("project_file")
    ]


def _resolve_dest_dir(scope, folders, group, local_subfolder, settings_dict):
    if scope == "local":
        if not folders:
            raise ValueError("Local project requires at least one folder.")
        sub = core.DEFAULT_LOCAL_SUBFOLDER if local_subfolder is None else str(local_subfolder).strip()
        base = core.display_path(folders[0])
        return os.path.join(base, sub) if sub else base

    global_root = get_global_projects_dir(settings_dict)
    if group and settings_dict.get("global_group_subfolders", False):
        return os.path.join(global_root, core.slugify_name(group))
    return global_root


def create_project(
    name,
    scope,
    folders,
    settings_dict=None,
    kind="folder",
    files=None,
    group="",
    tags=None,
    template_name=None,
    local_subfolder=None,
    auto_created=False,
    existing_project_data=None,
):
    """Create a .sublime-project file atomically and register it in registry.json."""
    cfg = settings_dict or get_settings_snapshot()
    eff_scope = "local" if str(scope).lower() == "local" else "global"
    eff_folders = [core.display_path(f) for f in (folders or []) if f]
    eff_files = [core.display_path(f) for f in (files or []) if f] if files is not None else None

    if eff_scope == "local" and not eff_folders:
        eff_scope = "global"

    eff_name = str(name or "").strip()
    if not eff_name:
        eff_name = core.default_folder_display_name(eff_folders[0]) if eff_folders else "File-Set Project"

    dest_dir = _resolve_dest_dir(eff_scope, eff_folders, group, local_subfolder, cfg)
    os.makedirs(dest_dir, exist_ok=True)

    with _REGISTRY_LOCK:
        reg = load_registry()
        existing_paths = _all_registered_project_files(reg)
        primary_folder = eff_folders[0] if eff_folders else ""
        project_file = core.build_unique_project_filename(
            eff_name, primary_folder, existing_paths, dest_dir, scope=eff_scope
        )

    eff_tpl_name = template_name or core.detect_template_for_folder(
        eff_folders[0] if eff_folders else "", cfg
    )
    tpl_cfg = core.get_template_config(eff_tpl_name, cfg)

    eff_kind = "files" if (kind == "files" or (eff_files and not eff_folders)) else "folder"
    meta = {
        "name": eff_name,
        "scope": eff_scope,
        "kind": eff_kind,
        "group": str(group or ""),
        "tags": list(tags or []),
    }
    proj_json = core.build_project_json(
        folders=eff_folders,
        project_dir=dest_dir,
        scope=eff_scope,
        template_cfg=tpl_cfg,
        extra_files=eff_files,
        existing_data=existing_project_data,
        meta=meta,
    )
    if not write_json_atomic(project_file, proj_json):
        return None, None

    pid, entry = register_or_update_project(
        project_file=project_file,
        folders=eff_folders,
        files=eff_files or [],
        name=eff_name,
        scope=eff_scope,
        kind=eff_kind,
        group=str(group or ""),
        tags=list(tags or []),
        template=eff_tpl_name,
        auto_created=auto_created,
        settings_dict=cfg,
    )
    return entry, project_file


def get_loose_workspace_path(settings_dict=None):
    cfg = settings_dict or get_settings_snapshot()
    return core.display_path(os.path.join(get_global_projects_dir(cfg), core.LOOSE_PROJECT_FILENAME))


def ensure_loose_workspace(settings_dict=None):
    """Ensure the persistent _Loose-Files.sublime-project exists and is registered."""
    cfg = settings_dict or get_settings_snapshot()
    loose_path = get_loose_workspace_path(cfg)
    loose_name = str(cfg.get("loose_workspace_name") or "Loose Files")
    os.makedirs(os.path.dirname(loose_path), exist_ok=True)
    if not os.path.isfile(loose_path):
        tpl_cfg = core.get_template_config("default", cfg)
        proj_json = core.build_project_json(
            folders=[],
            project_dir=os.path.dirname(loose_path),
            scope="global",
            template_cfg=tpl_cfg,
            extra_files=[],
            meta={
                "name": loose_name,
                "scope": "global",
                "kind": "loose",
                "is_loose_workspace": True,
            },
        )
        write_json_atomic(loose_path, proj_json)

    _, entry = register_or_update_project(
        project_file=loose_path,
        folders=[],
        name=loose_name,
        scope="global",
        kind="loose",
        is_loose_workspace=True,
        auto_created=True,
        settings_dict=cfg,
    )
    return entry, loose_path


def update_project_folders(project_id, new_folders):
    """Update folders inside a project's .sublime-project JSON and registry."""
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return False
        pfile = entry.get("project_file", "")
        if not pfile or not os.path.isfile(pfile):
            return False

        cleaned = []
        seen = set()
        for f in new_folders or []:
            nf = core.normalize_path(f)
            if nf and nf not in seen:
                seen.add(nf)
                cleaned.append(core.display_path(f))

        existing_data = read_json_safe(pfile, default={})
        scope = entry.get("scope", "global")
        updated_json = core.build_project_json(
            folders=cleaned,
            project_dir=os.path.dirname(pfile),
            scope=scope,
            existing_data=existing_data,
        )
        if cleaned and entry.get("kind") == "files":
            entry["kind"] = "folder"
            if isinstance(updated_json.get(core.RAPSCALLION_META_KEY), dict):
                updated_json[core.RAPSCALLION_META_KEY]["kind"] = "folder"

        if not write_json_atomic(pfile, updated_json):
            return False

        entry["folders"] = cleaned
        entry["missing_folders"] = [f for f in cleaned if not os.path.isdir(f)]
        save_registry(reg)
        _sync_open_window_project_data(pfile, updated_json)
        return True


def update_project_files(project_id, new_files):
    """Update tracked files (rapscallion_files) inside a File-Set Global project."""
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return False
        pfile = entry.get("project_file", "")
        if not pfile or not os.path.isfile(pfile):
            return False

        cleaned = []
        seen = set()
        for f in new_files or []:
            nf = core.normalize_path(f)
            if nf and nf not in seen:
                seen.add(nf)
                cleaned.append(core.display_path(f))

        existing_data = read_json_safe(pfile, default={})
        updated_json = core.build_project_json(
            folders=entry.get("folders") or [],
            project_dir=os.path.dirname(pfile),
            scope=entry.get("scope", "global"),
            extra_files=cleaned,
            existing_data=existing_data,
        )
        if not write_json_atomic(pfile, updated_json):
            return False

        entry["files"] = cleaned
        entry["missing_files"] = [f for f in cleaned if not os.path.isfile(f)]
        save_registry(reg)
        _sync_open_window_project_data(pfile, updated_json)
        return True


def clone_global_project(project_id, new_name, settings_dict=None):
    """Clone an existing project into a new Global project preserving settings & folders/files."""
    cfg = settings_dict or get_settings_snapshot()
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return None, None
        src_file = entry.get("project_file", "")
        src_data = read_json_safe(src_file, default={}) if src_file else {}
        folders, files = core.extract_project_folders_and_files(src_data, src_file)
        if not folders:
            folders = list(entry.get("folders") or [])
        if not files:
            files = list(entry.get("files") or [])

    return create_project(
        name=new_name,
        scope="global",
        folders=folders,
        settings_dict=cfg,
        kind=entry.get("kind", "folder"),
        files=files if entry.get("kind") in ("files", "loose") or files else None,
        group=entry.get("group", ""),
        tags=list(entry.get("tags") or []),
        template_name=entry.get("template"),
        auto_created=False,
        existing_project_data=src_data,
    )


def rename_project(project_id, new_name):
    cleaned = str(new_name or "").strip()
    if not cleaned:
        return False
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return False
        entry["name"] = cleaned
        pfile = entry.get("project_file", "")
        if pfile and os.path.isfile(pfile):
            pdata = read_json_safe(pfile, default={})
            if isinstance(pdata, dict):
                meta = pdata.setdefault(core.RAPSCALLION_META_KEY, {})
                if isinstance(meta, dict):
                    meta["name"] = cleaned
                write_json_atomic(pfile, pdata)
        save_registry(reg)
        return True


def toggle_pin(project_id):
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return None
        entry["pinned"] = not bool(entry.get("pinned", False))
        save_registry(reg)
        return entry["pinned"]


def toggle_archive(project_id):
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return None
        entry["archived"] = not bool(entry.get("archived", False))
        save_registry(reg)
        return entry["archived"]


def set_project_meta(project_id, group=None, tags=None):
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return False
        if group is not None:
            entry["group"] = str(group).strip()
        if tags is not None:
            entry["tags"] = [str(t).strip() for t in tags if str(t).strip()]
        pfile = entry.get("project_file", "")
        if pfile and os.path.isfile(pfile):
            pdata = read_json_safe(pfile, default={})
            if isinstance(pdata, dict):
                meta = pdata.setdefault(core.RAPSCALLION_META_KEY, {})
                if isinstance(meta, dict):
                    meta["group"] = entry.get("group", "")
                    meta["tags"] = list(entry.get("tags") or [])
                write_json_atomic(pfile, pdata)
        save_registry(reg)
        return True


def _cleanup_empty_local_dirs(project_file, folders):
    """Remove empty .sublime/project/ (and .sublime/ only if empty) after deleting a Local project."""
    if not project_file:
        return
    proj_dir = core.display_path(os.path.dirname(project_file))
    root_norms = set(core.normalize_path(f) for f in (folders or []) if f)
    if not proj_dir or core.normalize_path(proj_dir) in root_norms:
        return
    base = os.path.basename(proj_dir).lower()
    if base == "project":
        parent = os.path.dirname(proj_dir)
        try:
            if os.path.isdir(proj_dir) and not os.listdir(proj_dir):
                os.rmdir(proj_dir)
            if os.path.basename(parent).lower() == ".sublime" and os.path.isdir(parent) and not os.listdir(parent):
                os.rmdir(parent)
        except OSError:
            pass
    elif base == ".sublime":
        try:
            if os.path.isdir(proj_dir) and not os.listdir(proj_dir):
                os.rmdir(proj_dir)
        except OSError:
            pass


def unregister_project(project_id):
    with _REGISTRY_LOCK:
        reg = load_registry()
        projects = reg.get("projects") or {}
        if project_id not in projects:
            return False
        projects.pop(project_id, None)
        mru = reg.get("mru_order") or []
        if project_id in mru:
            mru.remove(project_id)
        save_registry(reg)
        return True


def delete_project_files(project_id):
    """Delete ONLY .sublime-project and .sublime-workspace files (never source folders)."""
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return False
        pfile = entry.get("project_file", "")
        wfile = entry.get("workspace_file", "") or core.workspace_path_for_project(pfile)
        folders = list(entry.get("folders") or [])
        scope = entry.get("scope", "global")

        for path in (pfile, wfile):
            if path and os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError as exc:
                    print(f"[RapscallionProjects] Failed to remove {path}: {exc}")
                    return False

        if scope == "local":
            _cleanup_empty_local_dirs(pfile, folders)

        reg["projects"].pop(project_id, None)
        mru = reg.get("mru_order") or []
        if project_id in mru:
            mru.remove(project_id)
        save_registry(reg)
        return True


# ==============================================================================
# Local <-> Global Scope Migration
# ==============================================================================

def migrate_project_scope(
    project_id,
    target_scope,
    settings_dict=None,
    host_folder=None,
    remove_source=None,
    local_subfolder=None,
):
    """Convert a project between Local and Global scopes, rewriting folder paths cleanly."""
    cfg = settings_dict or get_settings_snapshot()
    eff_target = "local" if str(target_scope).lower() == "local" else "global"
    eff_remove = bool(cfg.get("migration_remove_source_files", True) if remove_source is None else remove_source)

    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return None, "Project entry not found."
        src_pfile = entry.get("project_file", "")
        if not src_pfile or not os.path.isfile(src_pfile):
            return None, "Source .sublime-project file is missing."

        src_data = read_json_safe(src_pfile, default={})
        folders, files = core.extract_project_folders_and_files(src_data, src_pfile)
        if not folders:
            folders = list(entry.get("folders") or [])
        if eff_target == "local" and not folders:
            return None, "Cannot migrate a folderless project to Local scope."

        eff_host = core.display_path(host_folder) if host_folder else (folders[0] if folders else "")
        if eff_target == "local" and eff_host:
            ordered = [eff_host] + [f for f in folders if core.normalize_path(f) != core.normalize_path(eff_host)]
        else:
            ordered = folders

        eff_sub = cfg.get("local_project_subfolder", core.DEFAULT_LOCAL_SUBFOLDER) if local_subfolder is None else local_subfolder
        dest_dir = _resolve_dest_dir(
            eff_target,
            ordered,
            entry.get("group", ""),
            eff_sub,
            cfg,
        )
        os.makedirs(dest_dir, exist_ok=True)
        existing_paths = [
            p for p in _all_registered_project_files(reg)
            if core.normalize_path(p) != core.normalize_path(src_pfile)
        ]
        dest_pfile = core.build_unique_project_filename(
            entry.get("name") or core.default_folder_display_name(eff_host),
            eff_host,
            existing_paths,
            dest_dir,
            scope=eff_target,
        )

        new_json = core.build_project_json(
            folders=ordered,
            project_dir=dest_dir,
            scope=eff_target,
            extra_files=files if files else None,
            existing_data=src_data,
            local_host_folder=eff_host,
            meta={
                "name": entry.get("name", ""),
                "scope": eff_target,
                "kind": entry.get("kind", "folder"),
                "group": entry.get("group", ""),
                "tags": list(entry.get("tags") or []),
            },
            source_project_file=src_pfile,
        )
        if not write_json_atomic(dest_pfile, new_json):
            return None, "Failed to write destination .sublime-project file."

        src_ws = entry.get("workspace_file") or core.workspace_path_for_project(src_pfile)
        dest_ws = core.workspace_path_for_project(dest_pfile)
        if src_ws and os.path.isfile(src_ws) and core.normalize_path(src_ws) != core.normalize_path(dest_ws):
            _copy_file_atomic(src_ws, dest_ws)

        old_scope = entry.get("scope", "global")
        entry["scope"] = eff_target
        entry["project_file"] = dest_pfile
        entry["workspace_file"] = dest_ws
        entry["folders"] = ordered
        entry["missing"] = False
        save_registry(reg)

        if eff_remove and core.normalize_path(src_pfile) != core.normalize_path(dest_pfile):
            for old_f in (src_pfile, src_ws):
                if old_f and os.path.isfile(old_f):
                    try:
                        os.remove(old_f)
                    except OSError:
                        pass
            if old_scope == "local":
                _cleanup_empty_local_dirs(src_pfile, folders)

        return entry, None


def reconcile_auto_projects_against_rules(settings_dict=None):
    """Migrate existing auto_created folder projects whose scope conflicts with explicit Whitelist rules."""
    cfg = settings_dict or get_settings_snapshot()
    migrated = []
    skipped = 0
    errors = []

    reg = load_registry()
    candidates = list((reg.get("projects") or {}).items())
    for pid, entry in candidates:
        if not isinstance(entry, dict):
            continue
        if entry.get("archived") or entry.get("missing") or not entry.get("auto_created"):
            skipped += 1
            continue
        if entry.get("kind", "folder") != "folder" or entry.get("is_loose_workspace"):
            skipped += 1
            continue
        folders = entry.get("folders") or []
        if not folders or not os.path.isdir(folders[0]):
            skipped += 1
            continue

        primary = folders[0]
        decision = core.evaluate_folder_policy(primary, cfg, has_git=bool(core.find_git_dir(primary)))
        if decision.get("list_type") not in ("local_whitelist", "global_whitelist"):
            continue
        target_scope = decision.get("action")
        if target_scope not in ("local", "global") or target_scope == entry.get("scope"):
            continue

        old_pf = entry.get("project_file", "")
        rule_sub = (decision.get("matched_rule") or {}).get("local_subfolder") or None
        updated_entry, err = migrate_project_scope(
            pid,
            target_scope,
            settings_dict=cfg,
            host_folder=primary,
            remove_source=True,
            local_subfolder=rule_sub,
        )
        if err:
            errors.append(f"{entry.get('name', pid)}: {err}")
        elif updated_entry:
            migrated.append((pid, old_pf, updated_entry))

    return {"migrated": migrated, "skipped": skipped, "errors": errors}


# ==============================================================================
# Discovery Scanner & Health Checks
# ==============================================================================

def _list_project_files_in_dir(dir_path):
    if not dir_path or not os.path.isdir(dir_path):
        return []
    found = []
    try:
        for name in sorted(os.listdir(dir_path)):
            if name.lower().endswith(".sublime-project"):
                full = os.path.join(dir_path, name)
                if os.path.isfile(full):
                    found.append(core.display_path(full))
    except OSError:
        pass
    return found


def find_existing_local_project(folder_path):
    """Search <folder>/.sublime/project/, <folder>/.sublime/, and <folder>/ for Local projects."""
    if not folder_path or not os.path.isdir(folder_path):
        return []
    matches = []
    seen = set()
    for sub in core.LOCAL_SEARCH_SUBFOLDERS:
        target_dir = os.path.join(folder_path, sub) if sub else folder_path
        for pfile in _list_project_files_in_dir(target_dir):
            np = core.normalize_path(pfile)
            if np not in seen:
                seen.add(np)
                matches.append(pfile)
    return matches


def find_ancestor_local_project(file_path, max_depth=4):
    """Walk upward from `file_path` up to `max_depth` looking for a Local .sublime-project."""
    if not file_path:
        return None
    cur = os.path.dirname(core.display_path(file_path))
    for _ in range(max(1, int(max_depth or 4))):
        if not cur or not os.path.isdir(cur):
            break
        found = find_existing_local_project(cur)
        if found:
            return found[0]
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def scan_and_verify_projects(settings_dict=None):
    """Scan global dir + discovery_roots, verify health, and update git branches."""
    cfg = settings_dict or get_settings_snapshot()
    global_dir = get_global_projects_dir(cfg)
    discovered = []

    if os.path.isdir(global_dir):
        for root_dir, _, filenames in os.walk(global_dir):
            for fn in sorted(filenames):
                if fn.lower().endswith(".sublime-project"):
                    discovered.append((core.display_path(os.path.join(root_dir, fn)), "global"))

    user_bl_cfg = dict(cfg, enable_builtin_blacklist=False)
    max_depth = max(1, int(cfg.get("discovery_max_depth", 3)))
    for raw_root in cfg.get("discovery_roots") or []:
        root_dir = core.display_path(raw_root)
        if not root_dir or not os.path.isdir(root_dir):
            continue
        base_depth = root_dir.rstrip("\\/").count(os.sep)
        for cur_root, dirnames, filenames in os.walk(root_dir):
            cur_depth = cur_root.rstrip("\\/").count(os.sep) - base_depth
            # Prune non-project system directories and explicit user-blacklisted dirs (keep .sublime!)
            dirnames[:] = [
                d for d in dirnames
                if d == ".sublime" or (
                    d not in (".git", "node_modules", "__pycache__", ".venv", "venv", "$RECYCLE.BIN")
                    and not core.is_path_blacklisted(os.path.join(cur_root, d), user_bl_cfg)[0]
                )
            ]
            for fn in sorted(filenames):
                if fn.lower().endswith(".sublime-project"):
                    discovered.append((core.display_path(os.path.join(cur_root, fn)), None))
            if cur_depth >= max_depth:
                dirnames[:] = []

    for pfile, hint_scope in discovered:
        pdata = read_json_safe(pfile, default={})
        folders, files = core.extract_project_folders_and_files(pdata, pfile)
        scope = hint_scope or infer_project_scope(pfile, folders, cfg)
        register_or_update_project(
            project_file=pfile,
            folders=folders,
            files=files,
            scope=scope,
            settings_dict=cfg,
        )

    show_git = bool(cfg.get("show_git_branch_in_manager", True))
    with _REGISTRY_LOCK:
        reg = load_registry()
        for pid, entry in (reg.get("projects") or {}).items():
            if not isinstance(entry, dict):
                continue
            pfile = entry.get("project_file", "")
            exists_pfile = bool(pfile and os.path.isfile(pfile))
            if exists_pfile:
                pdata = read_json_safe(pfile, default={})
                folders, files = core.extract_project_folders_and_files(pdata, pfile)
                if folders:
                    entry["folders"] = folders
                if files or entry.get("kind") == "files":
                    entry["files"] = files
            folders = entry.get("folders") or []
            files = entry.get("files") or []
            missing_folders = [f for f in folders if f and not os.path.isdir(f)]
            missing_files = [f for f in files if f and not os.path.isfile(f)]
            entry["missing_folders"] = missing_folders
            entry["missing_files"] = missing_files
            entry["missing"] = (not exists_pfile) or bool(missing_folders) or (
                entry.get("kind") == "files" and bool(missing_files)
            )
            if show_git and folders and os.path.isdir(folders[0]):
                entry["git_branch"] = core.read_git_branch(folders[0])
            else:
                entry["git_branch"] = ""
        save_registry(reg)
        return reg


def relocate_project_folder(project_id, old_folder, new_folder):
    """Replace `old_folder` with `new_folder` in a project and mark healthy if resolved."""
    new_clean = core.display_path(new_folder)
    if not new_clean or not os.path.isdir(new_clean):
        return False
    old_norm = core.normalize_path(old_folder)
    with _REGISTRY_LOCK:
        reg = load_registry()
        entry = (reg.get("projects") or {}).get(project_id)
        if not isinstance(entry, dict):
            return False
        folders = list(entry.get("folders") or [])
        replaced = []
        found = False
        for f in folders:
            if core.normalize_path(f) == old_norm:
                replaced.append(new_clean)
                found = True
            else:
                replaced.append(f)
        if not found:
            replaced.append(new_clean)
        ok = update_project_folders(project_id, replaced)
        if ok:
            reg2 = load_registry()
            e2 = (reg2.get("projects") or {}).get(project_id)
            if isinstance(e2, dict):
                e2["missing"] = not os.path.isfile(e2.get("project_file", ""))
                e2["missing_folders"] = [f for f in replaced if not os.path.isdir(f)]
                save_registry(reg2)
        return ok


def prune_missing_projects():
    """Remove all entries marked `missing` from registry.json (does not delete files)."""
    with _REGISTRY_LOCK:
        reg = load_registry()
        projects = reg.get("projects") or {}
        dead_ids = [
            pid for pid, e in projects.items()
            if isinstance(e, dict) and (e.get("missing") or not os.path.isfile(e.get("project_file", "")))
        ]
        for pid in dead_ids:
            projects.pop(pid, None)
            mru = reg.get("mru_order") or []
            if pid in mru:
                mru.remove(pid)
        if dead_ids:
            save_registry(reg)
        return len(dead_ids)


# ==============================================================================
# ST4 Window Switching & Tab-Preserving Helpers
# ==============================================================================

def _sync_open_window_project_data(project_file, project_data):
    norm_target = core.normalize_path(project_file)
    for win in sublime.windows():
        if not win.is_valid():
            continue
        wf = win.project_file_name() if hasattr(win, "project_file_name") else None
        if wf and core.normalize_path(wf) == norm_target:
            sublime.set_timeout(lambda w=win, d=project_data: w.is_valid() and w.set_project_data(d), 0)


def find_window_for_project(project_file):
    if not project_file:
        return None
    norm_target = core.normalize_path(project_file)
    for win in sublime.windows():
        if not win.is_valid():
            continue
        wf = win.project_file_name() if hasattr(win, "project_file_name") else None
        if wf and core.normalize_path(wf) == norm_target:
            return win
    return None


def snapshot_window_tabs(window):
    """Capture open file paths, active file, selections, and viewport positions."""
    if not window or not window.is_valid():
        return {"files": [], "active_file": None}
    active_v = window.active_view()
    active_path = active_v.file_name() if (active_v and active_v.is_valid()) else None
    files = []
    for v in window.views():
        if not v.is_valid():
            continue
        fn = v.file_name()
        if not fn:
            continue
        group, _ = window.get_view_index(v) if hasattr(window, "get_view_index") else (0, 0)
        files.append({
            "path": fn,
            "selections": [[s.a, s.b] for s in v.sel()],
            "viewport": list(v.viewport_position()),
            "group": group,
        })
    return {"files": files, "active_file": active_path}


def restore_window_tabs(window, snapshot, tracked_files=None):
    """Ensure snapshotted tabs or File-Set tracked files are open in `window`."""
    if not window or not window.is_valid():
        return
    existing = {}
    for v in window.views():
        fn = v.file_name()
        if fn:
            existing[core.normalize_path(fn)] = v

    items = list((snapshot or {}).get("files") or [])
    for tf in tracked_files or []:
        if tf and core.normalize_path(tf) not in existing:
            items.append({"path": tf, "selections": [], "viewport": None, "group": -1})

    active_file = (snapshot or {}).get("active_file")
    norm_active = core.normalize_path(active_file) if active_file else ""

    for item in items:
        fpath = item.get("path")
        if not fpath or not os.path.isfile(fpath):
            continue
        nf = core.normalize_path(fpath)
        if nf in existing:
            if nf == norm_active:
                window.focus_view(existing[nf])
            continue
        grp = item.get("group", -1)
        if isinstance(grp, int) and 0 <= grp < window.num_groups():
            view = window.open_file(fpath, group=grp)
        else:
            view = window.open_file(fpath)
        existing[nf] = view

        sels = item.get("selections") or []
        vp = item.get("viewport")
        is_target = nf == norm_active

        def _apply(v=view, selections=sels, viewport=vp, focus=is_target, retries=20):
            if not v or not v.is_valid():
                return
            if v.is_loading():
                if retries > 0:
                    sublime.set_timeout(lambda: _apply(v, selections, viewport, focus, retries - 1), 50)
                return
            if selections:
                v.sel().clear()
                for s in selections:
                    if isinstance(s, (list, tuple)) and len(s) == 2:
                        try:
                            v.sel().add(sublime.Region(int(s[0]), int(s[1])))
                        except (TypeError, ValueError):
                            pass
            if isinstance(viewport, (list, tuple)) and len(viewport) == 2:
                try:
                    v.set_viewport_position((float(viewport[0]), float(viewport[1])), animate=False)
                except (TypeError, ValueError):
                    pass
            if focus and window.is_valid():
                window.focus_view(v)

        sublime.set_timeout(_apply, 50)


def open_project_in_window(
    window,
    project_file,
    new_window=False,
    preserve_tabs=None,
    tracked_files=None,
    focus_existing=True,
):
    """Open or switch to `project_file` in Sublime Text 4, preserving tabs if requested."""
    if not project_file or not os.path.isfile(project_file):
        return False

    disp_file = core.display_path(project_file)
    if not new_window and focus_existing:
        existing_win = find_window_for_project(disp_file)
        if existing_win and existing_win.id() != (window.id() if window else -1):
            if hasattr(existing_win, "bring_to_front"):
                existing_win.bring_to_front()
            av = existing_win.active_view()
            if av and av.is_valid():
                existing_win.focus_view(av)
            if preserve_tabs or tracked_files:
                restore_window_tabs(existing_win, preserve_tabs, tracked_files=tracked_files)
            return True

    target_win = window if (window and window.is_valid()) else sublime.active_window()
    register_or_update_project(disp_file, bump_open=True)

    posix_file = core.posix_path(disp_file)
    if target_win and target_win.is_valid():
        target_win.run_command(
            "open_project_or_workspace",
            {"file": posix_file, "new_window": bool(new_window)},
        )

        def _after_open(retries=15):
            win_to_check = find_window_for_project(disp_file) or (
                target_win if (not new_window and target_win.is_valid()) else None
            )
            if win_to_check and win_to_check.is_valid():
                cur_pf = win_to_check.project_file_name() if hasattr(win_to_check, "project_file_name") else None
                if cur_pf and core.normalize_path(cur_pf) == core.normalize_path(disp_file):
                    if preserve_tabs or tracked_files:
                        restore_window_tabs(win_to_check, preserve_tabs, tracked_files=tracked_files)
                    return
            if retries > 0:
                sublime.set_timeout(lambda: _after_open(retries - 1), 80)
                return
            # Fallback to CLI --project if open_project_or_workspace did not attach
            _launch_via_cli(disp_file)

        sublime.set_timeout(_after_open, 100)
        return True

    return _launch_via_cli(disp_file)


def _launch_via_cli(project_file):
    try:
        exe = sublime.executable_path() if hasattr(sublime, "executable_path") else ""
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, "--project", project_file])
            return True
    except Exception as exc:
        print(f"[RapscallionProjects] CLI project launch failed: {exc}")
    return False

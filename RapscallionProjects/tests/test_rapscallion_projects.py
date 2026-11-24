# -*- coding: utf-8 -*-
"""Comprehensive unit tests for RapscallionProjects."""

import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from typing import Any, cast
from urllib.parse import quote


PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT_DIR = os.path.dirname(PKG_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)


class _FakeRegion:
    def __init__(self, a, b=None):
        self.a = int(a)
        self.b = int(a if b is None else b)


class _FakeSelection(list):
    def add(self, r):
        self.append(r)

    def clear(self):
        super().clear()


class _FakeSettings(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, val):
        self[key] = val

    def has(self, key):
        return key in self

    def erase(self, key):
        self.pop(key, None)


class _FakeSheet:
    _seq = 100

    def __init__(self, title="", contents="", group=0, transient=False):
        _FakeSheet._seq += 1
        self._id = _FakeSheet._seq
        self._title = title
        self._contents = contents
        self._group = group
        self._transient = transient
        self._closed = False

    def id(self):
        return self._id

    def set_contents(self, contents):
        self._contents = contents

    def is_transient(self):
        return self._transient

    def close(self):
        self._closed = True


class _FakeView:
    _seq = 1

    def __init__(self, file_name=None, scratch=False, window=None, transient=False):
        _FakeView._seq += 1
        self._id = _FakeView._seq
        self._file_name = file_name
        self._scratch = scratch
        self._window = window
        self._settings = _FakeSettings()
        self._sel = _FakeSelection([_FakeRegion(0, 0)])
        self._vp = (0.0, 0.0)
        self._statuses = {}
        self._sheet = _FakeSheet(transient=transient)
        self._dirty = False

    def id(self):
        return self._id

    def is_valid(self):
        return True

    def is_loading(self):
        return False

    def is_scratch(self):
        return self._scratch

    def is_dirty(self):
        return self._dirty

    def file_name(self):
        return self._file_name

    def window(self):
        return self._window

    def settings(self):
        return self._settings

    def sel(self):
        return self._sel

    def viewport_position(self):
        return self._vp

    def set_viewport_position(self, pos, animate=True):
        self._vp = pos

    def set_status(self, key, val):
        self._statuses[key] = val

    def erase_status(self, key):
        self._statuses.pop(key, None)

    def get_status(self, key):
        return self._statuses.get(key, "")

    def sheet(self):
        return self._sheet


class _FakeWindow:
    _seq = 10

    def __init__(self, wid=None, folders=None, project_file=None):
        _FakeWindow._seq += 1
        self._id = wid or _FakeWindow._seq
        self._folders = list(folders or [])
        self._project_file = project_file
        self._project_data = {"folders": [{"path": f} for f in self._folders]} if self._folders else {}
        self._views = []
        self._active_view = None
        self._settings = _FakeSettings()
        self._sheets = []
        self._layout = {"cols": [0.0, 1.0], "rows": [0.0, 1.0], "cells": [[0, 0, 1, 1]]}
        self._commands = []
        self._quick_panels = []
        self._inputs = []

    def id(self):
        return self._id

    def is_valid(self):
        return True

    def folders(self):
        return list(self._folders)

    def project_file_name(self):
        return self._project_file

    def project_data(self):
        return self._project_data

    def set_project_data(self, data):
        self._project_data = data

    def views(self):
        return list(self._views)

    def active_view(self):
        return self._active_view

    def focus_view(self, v):
        self._active_view = v

    def open_file(self, path, group=-1):
        v = _FakeView(file_name=path, window=self)
        self._views.append(v)
        self._active_view = v
        return v

    def settings(self):
        return self._settings

    def sheets(self):
        return [s for s in self._sheets if not s._closed]

    def new_html_sheet(self, name, contents, flags=0, group=-1):
        s = _FakeSheet(title=name, contents=contents, group=group)
        self._sheets.append(s)
        return s

    def layout(self):
        return dict(self._layout)

    def set_layout(self, layout):
        self._layout = layout

    def active_group(self):
        return 0

    def num_groups(self):
        return len(self._layout.get("cells", [[0, 0, 1, 1]]))

    def focus_group(self, g):
        pass

    def get_view_index(self, v):
        return (0, self._views.index(v) if v in self._views else 0)

    def bring_to_front(self):
        pass

    def run_command(self, cmd, args=None):
        self._commands.append((cmd, args))
        if cmd == "open_project_or_workspace" and isinstance(args, dict):
            self._project_file = args.get("file")

    def show_quick_panel(self, items, on_done, flags=0):
        self._quick_panels.append((items, on_done))

    def show_input_panel(self, caption, initial_text, on_done, on_change, on_cancel):
        self._inputs.append((caption, initial_text, on_done))


class _QuickPanelItem:
    def __init__(self, trigger, details="", annotation=""):
        self.trigger = trigger
        self.details = details
        self.annotation = annotation


def _install_stubs():
    sub: Any = types.ModuleType("sublime")
    sub._packages_dir = tempfile.mkdtemp(prefix="raps_pkgs_")
    sub._settings = _FakeSettings({
        "auto_create_enabled": True,
        "auto_attach_existing": True,
        "local_project_subfolder": ".sublime/project",
        "global_projects_dir": "",
        "global_group_subfolders": False,
        "unmatched_folder_policy": "global",
        "whitelist_strict_mode": False,
        "enable_builtin_blacklist": True,
        "local_whitelist": [],
        "global_whitelist": [],
        "blacklist_rules": [],
        "single_file_policy": "detect_or_loose_workspace",
        "single_file_known_project_action": "prompt",
        "single_file_ancestor_search_depth": 4,
        "loose_workspace_enabled": True,
        "loose_workspace_name": "Loose Files",
        "loose_workspace_reuse_existing_window": True,
        "loose_workspace_ignore_blacklisted": True,
        "auto_detect_template": True,
        "default_template": "default",
        "git_repo_prefer_global": True,
        "git_auto_exclude_local_files": "off",
        "show_git_branch_in_manager": True,
        "migration_remove_source_files": True,
        "discovery_roots": [],
        "discovery_max_depth": 3,
        "manager_display_mode": "side_panel",
        "panel_side": "right",
        "panel_width": 0.26,
        "min_panel_ratio": 0.14,
        "remember_panel_width": True,
        "show_status_bar_project": True,
        "status_bar_format": "Project: {name} [{scope}]",
        "status_bar_show_unbound": False,
    })
    sub._windows = []
    sub._active_window = None
    sub._status_messages = []
    sub._dialogs = []
    sub._timeouts = []

    sub.QuickPanelItem = _QuickPanelItem
    sub.Region = _FakeRegion
    sub.load_settings = lambda _n: sub._settings
    sub.save_settings = lambda _n: None
    sub.packages_path = lambda: sub._packages_dir
    sub.windows = lambda: list(sub._windows)
    sub.active_window = lambda: sub._active_window
    sub.status_message = lambda m: sub._status_messages.append(m)
    sub.error_message = lambda m: sub._dialogs.append(("error", m))
    sub.message_dialog = lambda m: sub._dialogs.append(("info", m))
    sub.ok_cancel_dialog = lambda m, ok_title="OK": True
    sub.set_timeout = lambda fn, ms=0: sub._timeouts.append((fn, ms))
    sub.executable_path = lambda: ""
    sub.command_url = lambda cmd, args=None: f"subl:{cmd} {quote(json.dumps(args or {}))}"

    sub_plugin: Any = types.ModuleType("sublime_plugin")
    sub_plugin.EventListener = object

    class _BaseCmd:
        def __init__(self, window=None):
            self.window = window

    sub_plugin.WindowCommand = _BaseCmd
    sub_plugin.ApplicationCommand = object
    sub_plugin.TextCommand = object

    sys.modules["sublime"] = sub
    sys.modules["sublime_plugin"] = sub_plugin
    return sub


_SUBLIME = _install_stubs()

from RapscallionProjects import project_core as core  # noqa: E402
from RapscallionProjects import project_storage as storage  # noqa: E402
from RapscallionProjects import project_auto as auto  # noqa: E402
from RapscallionProjects import project_ui as ui  # noqa: E402
from RapscallionProjects import project_commands as commands  # noqa: E402


class TestRapscallionProjects(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="raps_proj_test_")
        self.user_dir = os.path.join(self.tmp_dir, "pkgs")
        os.makedirs(self.user_dir, exist_ok=True)
        _SUBLIME._packages_dir = self.user_dir
        _SUBLIME._windows = []
        _SUBLIME._active_window = None
        _SUBLIME._status_messages = []
        _SUBLIME._dialogs = []
        _SUBLIME._timeouts = []
        _SUBLIME._settings["local_whitelist"] = []
        _SUBLIME._settings["global_whitelist"] = []
        _SUBLIME._settings["blacklist_rules"] = []
        _SUBLIME._settings["whitelist_strict_mode"] = False
        _SUBLIME._settings["unmatched_folder_policy"] = "global"
        _SUBLIME._settings["enable_builtin_blacklist"] = True
        _SUBLIME._settings["global_projects_dir"] = ""
        _SUBLIME._settings["discovery_roots"] = []
        _SUBLIME._settings["show_status_bar_project"] = True
        _SUBLIME._settings["status_bar_show_unbound"] = False
        ui._UI_STATE_BY_WINDOW.clear()
        ui._SAVED_LAYOUTS_BY_WINDOW.clear()
        ui._WATCHED_WINDOWS.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    @classmethod
    def tearDownClass(cls):
        if os.path.isdir(_SUBLIME._packages_dir):
            shutil.rmtree(_SUBLIME._packages_dir, ignore_errors=True)

    def test_rule_precedence_match_modes_and_patterns(self):
        work = os.path.join(self.tmp_dir, "Work")
        tickets = os.path.join(work, "Tickets")
        ticket_123 = os.path.join(tickets, "TKT-123")
        ticket_nested = os.path.join(ticket_123, "Logs")
        scratch = os.path.join(tickets, "Scratch")
        random_dir = os.path.join(self.tmp_dir, "RandomApp")
        for p in (work, tickets, ticket_123, ticket_nested, scratch, random_dir):
            os.makedirs(p, exist_ok=True)

        cfg = {
            "enable_builtin_blacklist": True,
            "whitelist_strict_mode": False,
            "unmatched_folder_policy": "global",
            "git_repo_prefer_global": True,
            "global_whitelist": [{"path": work, "match_mode": "any"}],
            "local_whitelist": [{"path": tickets, "match_mode": "children"}],
            "blacklist_rules": [
                {"path": scratch, "match_mode": "exact"},
                {"pattern": "*_ignore_me*"},
                {"pattern": "re:/temp_regex_[0-9]+$"},
            ],
        }

        # Parent container `Tickets` does NOT match `children` mode, so falls back to `Work` (global)
        self.assertEqual(core.evaluate_folder_policy(tickets, cfg)["action"], "global")
        # Child `TKT-123` matches `local_whitelist` (longer prefix than `Work`)
        self.assertEqual(core.evaluate_folder_policy(ticket_123, cfg)["action"], "local")
        # Deeper descendant also matches `children`
        self.assertEqual(core.evaluate_folder_policy(ticket_nested, cfg)["action"], "local")
        # `direct_children` matches depth 1 only
        dc_cfg = dict(cfg, local_whitelist=[{"path": tickets, "match_mode": "direct_children"}])
        self.assertEqual(core.evaluate_folder_policy(ticket_123, dc_cfg)["action"], "local")
        self.assertEqual(core.evaluate_folder_policy(ticket_nested, dc_cfg)["action"], "global")

        # Blacklist overrides whitelist at higher/equal specificity
        self.assertEqual(core.evaluate_folder_policy(scratch, cfg)["action"], "ignore")
        self.assertEqual(core.evaluate_folder_policy(os.path.join(tickets, "foo_ignore_me_bar"), cfg)["action"], "ignore")
        self.assertEqual(core.evaluate_folder_policy(os.path.join(tickets, "temp_regex_42"), cfg)["action"], "ignore")

        # Built-in blacklist catches system tempdir
        self.assertEqual(core.evaluate_folder_policy(tempfile.gettempdir(), cfg)["action"], "ignore")

        # Unmatched non-temp path falls back to global by default, or ignore under strict mode
        outside_random = os.path.join(os.path.abspath(os.sep), "SimulatedWorkspace", "RandomApp")
        self.assertEqual(core.evaluate_folder_policy(outside_random, cfg)["action"], "global")
        strict_cfg = dict(cfg, whitelist_strict_mode=True)
        self.assertEqual(core.evaluate_folder_policy(outside_random, strict_cfg)["action"], "ignore")

    def test_local_and_global_project_creation_paths_and_templates(self):
        repo_a = os.path.join(self.tmp_dir, "ClientA", "api")
        repo_b = os.path.join(self.tmp_dir, "ClientB", "api")
        os.makedirs(repo_a, exist_ok=True)
        os.makedirs(repo_b, exist_ok=True)
        with open(os.path.join(repo_a, "pyproject.toml"), "w", encoding="utf-8") as f:
            f.write("[project]\nname='api'\n")

        cfg = storage.get_settings_snapshot()

        # Local project writes into <folder>/.sublime/project/ with relative path "../.."
        entry_local, pf_local = storage.create_project(
            name="api", scope="local", folders=[repo_a], settings_dict=cfg
        )
        assert pf_local is not None and entry_local is not None
        self.assertIn(os.path.join(".sublime", "project"), pf_local)
        self.assertTrue(os.path.isfile(pf_local))
        pdata_local = storage.read_json_safe(pf_local)
        self.assertEqual(pdata_local["folders"][0]["path"], "../..")
        self.assertEqual(pdata_local["settings"]["tab_size"], 4)  # auto-detected python template
        self.assertNotIn(".sublime", pdata_local["folders"][0].get("folder_exclude_patterns", []))

        # Two Global projects with identical folder basename disambiguate cleanly
        _, pf_ga = storage.create_project(name="api", scope="global", folders=[repo_a], settings_dict=cfg)
        _, pf_gb = storage.create_project(name="api", scope="global", folders=[repo_b], settings_dict=cfg)
        assert pf_ga is not None and pf_gb is not None
        self.assertNotEqual(core.normalize_path(pf_ga), core.normalize_path(pf_gb))
        self.assertFalse(os.path.exists(os.path.join(repo_b, ".sublime")))
        pdata_gb = storage.read_json_safe(pf_gb)
        self.assertTrue(os.path.isabs(pdata_gb["folders"][0]["path"]))
        self.assertNotIn(".sublime", pdata_gb["folders"][0].get("folder_exclude_patterns", []))

    def test_multi_folder_global_filesets_clone_archive_and_safe_delete(self):
        dir1 = os.path.join(self.tmp_dir, "svc1")
        dir2 = os.path.join(self.tmp_dir, "svc2")
        os.makedirs(dir1, exist_ok=True)
        os.makedirs(dir2, exist_ok=True)
        loose_f1 = os.path.join(self.tmp_dir, "notes.log")
        loose_f2 = os.path.join(dir1, "cfg.ini")
        for p in (loose_f1, loose_f2):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("data\n")

        cfg = storage.get_settings_snapshot()
        e1, pf1 = storage.create_project(
            name="Backend Suite", scope="global", folders=[dir1, dir2], settings_dict=cfg, group="Work", tags=["api"]
        )
        assert e1 is not None and pf1 is not None
        self.assertEqual(len(e1["folders"]), 2)

        # Clone Global project
        e_clone, pf_clone = storage.clone_global_project(e1["id"], "Backend Lite", settings_dict=cfg)
        assert e_clone is not None and pf_clone is not None
        self.assertNotEqual(pf1, pf_clone)
        self.assertTrue(storage.update_project_folders(e_clone["id"], [dir1]))

        # File-Set Global project (folderless)
        e_fs, pf_fs = storage.create_project(
            name="Ops Configs", scope="global", folders=[], files=[loose_f1, loose_f2], kind="files", settings_dict=cfg
        )
        assert e_fs is not None and pf_fs is not None
        pdata_fs = storage.read_json_safe(pf_fs)
        self.assertEqual(pdata_fs["folders"], [])
        self.assertEqual(len(pdata_fs[core.RAPSCALLION_FILES_KEY]), 2)

        # Pin & Archive
        self.assertTrue(storage.toggle_pin(e1["id"]))
        self.assertTrue(storage.toggle_archive(e_clone["id"]))
        reg = storage.load_registry()
        active_list = core.filter_and_sort_projects(reg, scope_filter="all")
        archived_list = core.filter_and_sort_projects(reg, scope_filter="archived")
        self.assertEqual(len(archived_list), 1)
        self.assertEqual(archived_list[0]["id"], e_clone["id"])
        self.assertEqual(active_list[0]["id"], e1["id"])  # pinned sorts first

        # Safe delete removes only project files, never source folders or loose files
        self.assertTrue(storage.delete_project_files(e_fs["id"]))
        self.assertFalse(os.path.exists(pf_fs))
        self.assertTrue(os.path.isfile(loose_f1))
        self.assertTrue(os.path.isdir(dir1))

    def test_scope_migration_preserves_sibling_sublime_assets(self):
        proj_root = os.path.join(self.tmp_dir, "Ticket99")
        sublime_dir = os.path.join(proj_root, ".sublime")
        os.makedirs(sublime_dir, exist_ok=True)
        notes_file = os.path.join(sublime_dir, ".notes.md")
        with open(notes_file, "w", encoding="utf-8") as fh:
            fh.write("# Keep me!\n")

        cfg = storage.get_settings_snapshot()
        entry, local_pf = storage.create_project(
            name="Ticket99", scope="local", folders=[proj_root], settings_dict=cfg, group="Tickets"
        )
        assert entry is not None and local_pf is not None
        pid = entry["id"]

        # Local -> Global removes .sublime/project/ while preserving .sublime/.notes.md
        migrated_g, err = storage.migrate_project_scope(pid, "global", settings_dict=cfg, remove_source=True)
        self.assertIsNone(err)
        assert migrated_g is not None
        self.assertEqual(migrated_g["scope"], "global")
        self.assertFalse(os.path.exists(local_pf))
        self.assertFalse(os.path.exists(os.path.join(sublime_dir, "project")))
        self.assertTrue(os.path.isfile(notes_file))

        pdata_g = storage.read_json_safe(migrated_g["project_file"])
        self.assertTrue(os.path.isabs(pdata_g["folders"][0]["path"]))

        # Global -> Local moves back into .sublime/project/ with "../.."
        migrated_l, err2 = storage.migrate_project_scope(pid, "local", settings_dict=cfg, remove_source=True)
        self.assertIsNone(err2)
        assert migrated_l is not None
        self.assertEqual(migrated_l["scope"], "local")
        pdata_l = storage.read_json_safe(migrated_l["project_file"])
        self.assertEqual(pdata_l["folders"][0]["path"], "../..")

    def test_git_helpers_discovery_health_check_and_mru(self):
        repo = os.path.join(self.tmp_dir, "GitRepo")
        git_dir = os.path.join(repo, ".git")
        os.makedirs(git_dir, exist_ok=True)
        with open(os.path.join(git_dir, "HEAD"), "w", encoding="utf-8") as fh:
            fh.write("ref: refs/heads/feature/projects\n")

        self.assertEqual(core.read_git_branch(repo), "feature/projects")
        self.assertTrue(core.ensure_git_info_exclude(repo, [".sublime/project/"]))
        self.assertTrue(core.ensure_git_info_exclude(repo, [".sublime/project/"]))
        with open(os.path.join(git_dir, "info", "exclude"), "r", encoding="utf-8") as fh:
            lines = fh.read()
        self.assertEqual(lines.count(".sublime/project/"), 1)

        # Legacy .sublime/ Local project discovery + health check
        legacy_dir = os.path.join(self.tmp_dir, "LegacyProj")
        os.makedirs(os.path.join(legacy_dir, ".sublime"), exist_ok=True)
        legacy_pf = os.path.join(legacy_dir, ".sublime", "LegacyProj.sublime-project")
        storage.write_json_atomic(legacy_pf, {"folders": [{"path": ".."}]})

        cfg = storage.get_settings_snapshot()
        cfg["discovery_roots"] = [self.tmp_dir]
        reg = storage.scan_and_verify_projects(cfg)
        lid, lentry = core.find_entry_by_project_file(reg, legacy_pf)
        self.assertIsNotNone(lid)
        assert lentry is not None
        self.assertEqual(lentry["scope"], "local")
        self.assertFalse(lentry["missing"])

        # Missing folder detection + relocate + prune
        moved_dir = os.path.join(self.tmp_dir, "MovedLegacy")
        os.rename(legacy_dir, moved_dir)
        reg2 = storage.scan_and_verify_projects(cfg)
        _, missing_entry = core.find_entry_by_project_file(reg2, legacy_pf)
        # Project file moved too -> missing=True, prune removes it
        self.assertTrue(missing_entry["missing"])
        self.assertGreaterEqual(storage.prune_missing_projects(), 1)

        # Relocate folder on a Global project
        e_g, _ = storage.create_project("GitProj", "global", [repo], settings_dict=cfg)
        assert e_g is not None
        new_repo = os.path.join(self.tmp_dir, "GitRepoNew")
        os.rename(repo, new_repo)
        storage.scan_and_verify_projects(cfg)
        self.assertTrue(storage.relocate_project_folder(e_g["id"], repo, new_repo))
        reg3 = storage.load_registry()
        self.assertFalse(reg3["projects"][e_g["id"]]["missing"])

        # MRU previous-project check
        e_g2, _ = storage.create_project("SecondProj", "global", [moved_dir], settings_dict=cfg)
        assert e_g2 is not None
        storage.register_or_update_project(e_g["project_file"], bump_open=True, settings_dict=cfg)
        storage.register_or_update_project(e_g2["project_file"], bump_open=True, settings_dict=cfg)
        reg_mru = storage.load_registry()
        self.assertEqual(core.get_previous_project_id(reg_mru, e_g2["id"]), e_g["id"])

    def test_loose_workspace_single_file_guardrails_and_ui_html(self):
        cfg = storage.get_settings_snapshot()
        loose_entry, loose_pf = storage.ensure_loose_workspace(cfg)
        assert loose_entry is not None
        self.assertTrue(os.path.isfile(loose_pf))
        self.assertTrue(loose_entry["is_loose_workspace"])

        # Guardrails ignore transient, scratch, and virtual Rapscallion views
        win = _FakeWindow(wid=77)
        v_scratch = _FakeView(file_name="x.txt", scratch=True, window=win)
        v_transient = _FakeView(file_name="x.txt", window=win, transient=True)
        v_zip = _FakeView(file_name="x.txt", window=win)
        v_zip.settings().set("is_rapscallion_zip_view", True)
        self.assertTrue(auto._is_virtual_or_transient_view(v_scratch))
        self.assertTrue(auto._is_virtual_or_transient_view(v_transient))
        self.assertTrue(auto._is_virtual_or_transient_view(v_zip))

        # Status bar update & erase
        folder_p = os.path.join(self.tmp_dir, "Demo")
        os.makedirs(folder_p, exist_ok=True)
        _, demo_pf = storage.create_project("Demo", "global", [folder_p], settings_dict=cfg)
        win_proj = _FakeWindow(wid=88, folders=[folder_p], project_file=demo_pf)
        v_ok = _FakeView(file_name=os.path.join(folder_p, "main.py"), window=win_proj)
        win_proj._views.append(v_ok)
        win_proj._active_view = v_ok
        _SUBLIME._windows = [win_proj]
        auto.update_status_bar(win_proj, v_ok)
        self.assertIn("Demo", v_ok.get_status(auto.STATUS_BAR_KEY))
        self.assertIn("Global", v_ok.get_status(auto.STATUS_BAR_KEY))

        _SUBLIME._settings["show_status_bar_project"] = False
        auto.update_status_bar(win_proj, v_ok)
        self.assertEqual(v_ok.get_status(auto.STATUS_BAR_KEY), "")

        # HTML manager renders cleanly with ST4-native CSS (never color-mix()) and side panel coordination
        win_proj.settings().set(ui.ACTIVE_SIDE_PANEL_KEY, "bookmarks")
        ui.toggle_manager_panel(win_proj)
        self.assertEqual(win_proj.settings().get(ui.ACTIVE_SIDE_PANEL_KEY), "projects")
        self.assertTrue(any(c[0] == "rapscallion_toggle_side_panel" for c in win_proj._commands))
        sheet = ui.find_manager_sheet(win_proj)
        assert sheet is not None
        self.assertNotIn("color-mix(", sheet._contents)
        self.assertIn("rapscallion_projects_sheet_action", sheet._contents)
        self.assertIn("Demo", sheet._contents)

    def test_event_listener_exception_safety(self):
        listener = auto.RapscallionProjectsListener()
        listener.on_new_window(cast(Any, None))
        listener.on_load_async(cast(Any, None))
        listener.on_activated_async(cast(Any, None))
        listener.on_post_window_command(cast(Any, None), "open_dir", {})
        listener.on_pre_close_window(cast(Any, None))

    def test_policy_reconciliation_on_open_and_batch(self):
        auto._HANDLED_FOLDER_KEYS.clear()
        calls_dir = os.path.join(self.tmp_dir, "_Calls")
        child_auto = os.path.join(calls_dir, "93290")
        child_manual = os.path.join(calls_dir, "Manual99")
        blocked_dir = os.path.join(calls_dir, "BlockedSub")
        for p in (child_auto, child_manual, blocked_dir):
            os.makedirs(p, exist_ok=True)

        cfg = storage.get_settings_snapshot()
        # 1. Stale auto_created Global project for 93290 + manual Global project for Manual99 + stale auto for BlockedSub
        e_auto, pf_auto = storage.create_project(
            name="93290", scope="global", folders=[child_auto], settings_dict=cfg, auto_created=True
        )
        e_manual, pf_manual = storage.create_project(
            name="Manual99", scope="global", folders=[child_manual], settings_dict=cfg, auto_created=False
        )
        e_blocked, _ = storage.create_project(
            name="BlockedSub", scope="global", folders=[blocked_dir], settings_dict=cfg, auto_created=True
        )
        assert e_auto is not None and pf_auto is not None and e_manual is not None and pf_manual is not None and e_blocked is not None

        # 2. User adds Calls (children) to local_whitelist and BlockedSub to blacklist_rules
        cfg["local_whitelist"] = [{"path": calls_dir, "match_mode": "children"}]
        cfg["blacklist_rules"] = [{"path": blocked_dir, "match_mode": "any"}]
        cfg["reconcile_scope_on_rule_change"] = "auto_migrate"

        # Opening 93290 auto-migrates stale Global -> Local .sublime/project/ and attaches it
        win_auto = _FakeWindow(wid=201, folders=[child_auto])
        _SUBLIME._windows = [win_auto]
        _SUBLIME._timeouts = []
        auto._resolve_window_folders_worker(win_auto, [child_auto], {"files": [], "active_file": None}, None, cfg)
        while _SUBLIME._timeouts:
            fn, _ = _SUBLIME._timeouts.pop(0)
            fn()

        expected_local_dir = os.path.join(child_auto, ".sublime", "project")
        self.assertFalse(os.path.exists(pf_auto))
        self.assertTrue(os.path.isdir(expected_local_dir))
        self.assertIsNotNone(win_auto.project_file_name())
        self.assertTrue(core.is_path_within(win_auto.project_file_name(), expected_local_dir))

        # Blacklisted folder must NOT auto-attach stale auto_created project
        win_blk = _FakeWindow(wid=202, folders=[blocked_dir])
        _SUBLIME._timeouts = []
        auto._resolve_window_folders_worker(win_blk, [blocked_dir], {"files": [], "active_file": None}, None, cfg)
        while _SUBLIME._timeouts:
            fn, _ = _SUBLIME._timeouts.pop(0)
            fn()
        self.assertIsNone(win_blk.project_file_name())

        # Manual Global project must NOT be auto-migrated by batch reconcile or open
        res = storage.reconcile_auto_projects_against_rules(cfg)
        self.assertEqual(len(res["errors"]), 0)
        reg_after = storage.load_registry()
        self.assertEqual(reg_after["projects"][e_manual["id"]]["scope"], "global")
        self.assertTrue(os.path.isfile(pf_manual))

    def test_explorer_retry_and_startup_window_scan(self):
        auto._HANDLED_FOLDER_KEYS.clear()
        auto._FOLDER_CHECK_GEN.clear()
        win = _FakeWindow(wid=301, folders=[])
        _SUBLIME._windows = [win]
        _SUBLIME._timeouts = []

        # Schedule while folders are still empty (Explorer timing gap)
        auto._schedule_folder_check(win, delay_ms=250, retries=2)
        self.assertEqual(len(_SUBLIME._timeouts), 1)

        # First fire: still empty -> schedules retry instead of giving up
        fn1, _ = _SUBLIME._timeouts.pop(0)
        fn1()
        self.assertEqual(len(_SUBLIME._timeouts), 1)

        # Folder arrives before retry fires
        folder_late = os.path.join(self.tmp_dir, "LateExplorer")
        os.makedirs(folder_late, exist_ok=True)
        win._folders = [folder_late]
        _SUBLIME._settings["local_whitelist"] = [{"path": self.tmp_dir, "match_mode": "children"}]

        called = []
        orig_eval = auto._evaluate_window_folders
        auto._evaluate_window_folders = lambda w: called.append(w.id())
        try:
            fn2, _ = _SUBLIME._timeouts.pop(0)
            fn2()
            self.assertEqual(called, [301])
        finally:
            auto._evaluate_window_folders = orig_eval

        # plugin_loaded schedules startup window check for already-open windows
        _SUBLIME._timeouts = []
        auto.plugin_loaded()
        self.assertGreaterEqual(len(_SUBLIME._timeouts), 2)

    def test_local_to_global_migration_preserves_custom_folder_excludes(self):
        proj_dir = os.path.join(self.tmp_dir, "CustomLocal")
        os.makedirs(proj_dir, exist_ok=True)
        cfg = storage.get_settings_snapshot()
        entry, local_pf = storage.create_project(
            name="CustomLocal", scope="local", folders=[proj_dir], settings_dict=cfg
        )
        assert entry is not None and local_pf is not None

        pdata = storage.read_json_safe(local_pf)
        pdata["folders"][0]["file_exclude_patterns"] = ["*.bak", "*.custom_tmp"]
        storage.write_json_atomic(local_pf, pdata)

        migrated, err = storage.migrate_project_scope(entry["id"], "global", settings_dict=cfg, remove_source=True)
        self.assertIsNone(err)
        assert migrated is not None
        gdata = storage.read_json_safe(migrated["project_file"])
        self.assertEqual(gdata["folders"][0]["file_exclude_patterns"], ["*.bak", "*.custom_tmp"])


if __name__ == "__main__":
    unittest.main()

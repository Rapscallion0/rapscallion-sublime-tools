# -*- coding: utf-8 -*-
"""Sublime Text 4 WindowCommand and ApplicationCommand entry points for RapscallionProjects."""

import os
import threading

import sublime
import sublime_plugin

from . import project_core as core
from . import project_storage as storage
from . import project_ui as ui


class RapscallionProjectsSwitchCommand(sublime_plugin.WindowCommand):
    def run(self, include_archived=False):
        ui.show_project_switcher(self.window, new_window=False, include_archived=bool(include_archived))


class RapscallionProjectsOpenNewWindowCommand(sublime_plugin.WindowCommand):
    def run(self, include_archived=False):
        ui.show_project_switcher(self.window, new_window=True, include_archived=bool(include_archived))


class RapscallionProjectsToggleManagerCommand(sublime_plugin.WindowCommand):
    def run(self, mode=None):
        ui.toggle_manager_panel(self.window, force_open=False, mode_override=mode)


class RapscallionProjectsRefreshManagerCommand(sublime_plugin.WindowCommand):
    def run(self):
        ui.refresh_manager_panel(self.window)


class RapscallionProjectsSheetActionCommand(sublime_plugin.WindowCommand):
    def run(self, **kwargs):
        ui.handle_sheet_action(self.window, kwargs)


class RapscallionProjectsCreateCommand(sublime_plugin.WindowCommand):
    def run(self, scope=None, dirs=None):
        ui.prompt_create_project(self.window, default_scope=scope, dirs=dirs)

    def is_visible(self, scope=None, dirs=None):
        if dirs is not None:
            return len(dirs) > 0
        return True


class RapscallionProjectsCreateGlobalCommand(sublime_plugin.WindowCommand):
    def run(self, dirs=None):
        ui.prompt_create_global_project(self.window, dirs=dirs)

    def is_visible(self, dirs=None):
        if dirs is not None:
            return len(dirs) > 0
        return True


class RapscallionProjectsSaveFileSetCommand(sublime_plugin.WindowCommand):
    def run(self):
        ui.prompt_save_file_set(self.window)


class RapscallionProjectsPromoteFileFolderCommand(sublime_plugin.WindowCommand):
    def run(self):
        ui.prompt_promote_file_folder(self.window)


class RapscallionProjectsOpenLooseWorkspaceCommand(sublime_plugin.WindowCommand):
    def run(self, new_window=False):
        def _worker():
            cfg = storage.get_settings_snapshot()
            _, loose_pf = storage.ensure_loose_workspace(cfg)
            sublime.set_timeout(
                lambda: storage.open_project_in_window(
                    self.window,
                    loose_pf,
                    new_window=bool(new_window),
                    focus_existing=not new_window,
                ),
                0,
            )

        threading.Thread(target=_worker, daemon=True).start()


class RapscallionProjectsToggleLooseRoutingCommand(sublime_plugin.ApplicationCommand):
    def run(self):
        cur = bool(storage.get_setting("loose_workspace_enabled", True))
        new_val = not cur
        storage.save_setting("loose_workspace_enabled", new_val)
        state = "Enabled" if new_val else "Paused"
        sublime.status_message(f"RapscallionProjects: Loose Files auto-routing {state}.")


class RapscallionProjectsManageFoldersCommand(sublime_plugin.WindowCommand):
    def run(self, project_id=None, dirs=None):
        ui.prompt_manage_project_items(self.window, project_id=project_id, seed_dirs=dirs)

    def is_visible(self, project_id=None, dirs=None):
        if dirs is not None:
            return len(dirs) > 0
        return True


class RapscallionProjectsConvertScopeCommand(sublime_plugin.WindowCommand):
    def run(self, project_id=None):
        ui.prompt_convert_scope(self.window, project_id=project_id)


class RapscallionProjectsManageRulesCommand(sublime_plugin.WindowCommand):
    def run(self, list_type=None, dirs=None):
        ui.prompt_manage_rules(self.window, list_type=list_type, dirs=dirs)

    def is_visible(self, list_type=None, dirs=None):
        if dirs is not None:
            return len(dirs) > 0
        return True


class RapscallionProjectsSwitchPreviousCommand(sublime_plugin.WindowCommand):
    def run(self):
        reg = storage.load_registry()
        cur_pf = self.window.project_file_name() if hasattr(self.window, "project_file_name") else None
        cur_pid, _ = core.find_entry_by_project_file(reg, cur_pf) if cur_pf else (None, None)
        prev_id = core.get_previous_project_id(reg, current_project_id=cur_pid)
        if not prev_id:
            sublime.status_message("RapscallionProjects: No previous project in MRU history.")
            return
        entry = (reg.get("projects") or {}).get(prev_id)
        if not entry or not entry.get("project_file"):
            return
        tracked = entry.get("files") if entry.get("kind") == "files" else None
        storage.open_project_in_window(
            self.window,
            entry["project_file"],
            new_window=False,
            tracked_files=tracked,
            focus_existing=True,
        )


class RapscallionProjectsEditCurrentCommand(sublime_plugin.WindowCommand):
    def run(self):
        pf = self.window.project_file_name() if hasattr(self.window, "project_file_name") else None
        if not pf or not os.path.isfile(pf):
            sublime.status_message("RapscallionProjects: No active .sublime-project file in this window.")
            return
        self.window.open_file(pf)


class RapscallionProjectsExplainFolderCommand(sublime_plugin.WindowCommand):
    def run(self, folder_path=None):
        ui.show_explain_folder_dialog(self.window, folder_path=folder_path)


class RapscallionProjectsRescanCommand(sublime_plugin.WindowCommand):
    def run(self):
        sublime.status_message("RapscallionProjects: Scanning & verifying projects...")

        def _worker():
            cfg = storage.get_settings_snapshot()
            reg = storage.scan_and_verify_projects(cfg)
            total = len(reg.get("projects") or {})
            missing = sum(
                1 for e in (reg.get("projects") or {}).values()
                if isinstance(e, dict) and e.get("missing")
            )

            def _done():
                sublime.status_message(
                    f"RapscallionProjects: Verified {total} project(s)"
                    + (f" ({missing} missing)." if missing else ".")
                )
                ui.refresh_manager_panel(self.window)

            sublime.set_timeout(_done, 0)

        threading.Thread(target=_worker, daemon=True).start()


class RapscallionProjectsReconcileRulesCommand(sublime_plugin.WindowCommand):
    def run(self):
        sublime.status_message("RapscallionProjects: Applying rules to existing auto-created projects...")

        def _worker():
            cfg = storage.get_settings_snapshot()
            res = storage.reconcile_auto_projects_against_rules(cfg)
            migrated = res.get("migrated") or []
            errors = res.get("errors") or []

            def _done():
                for _, old_pf, updated_entry in migrated:
                    new_pf = updated_entry.get("project_file", "")
                    open_win = storage.find_window_for_project(old_pf)
                    if open_win and open_win.is_valid() and new_pf:
                        tabs = storage.snapshot_window_tabs(open_win)
                        storage.open_project_in_window(
                            open_win, new_pf, new_window=False, preserve_tabs=tabs, focus_existing=False
                        )
                ui.refresh_manager_panel(self.window)
                if errors:
                    sublime.status_message(
                        f"RapscallionProjects: Migrated {len(migrated)} project(s), {len(errors)} error(s)."
                    )
                else:
                    sublime.status_message(
                        f"RapscallionProjects: Applied rules ({len(migrated)} project(s) migrated)."
                    )

            sublime.set_timeout(_done, 0)

        threading.Thread(target=_worker, daemon=True).start()

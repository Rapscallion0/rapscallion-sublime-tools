# -*- coding: utf-8 -*-
"""Quick Panel switcher, theme-aware HTML Side Panel / Tab Dashboard, and interactive wizards."""

import html
import os
import threading

import sublime

from . import project_core as core
from . import project_storage as storage


PANEL_ID_KEY = "rapscallion_projects_sheet"
PANEL_MODE_KEY = "rapscallion_projects_panel_mode"
ACTIVE_SIDE_PANEL_KEY = "rapscallion_active_side_panel"

_SAVED_LAYOUTS_BY_WINDOW = {}
_WATCHED_WINDOWS = set()
_UI_STATE_BY_WINDOW = {}  # window_id -> {"scope": "all", "query": "", "group": "", "sort": "recent"}


def get_ui_state(window):
    wid = window.id() if (window and window.is_valid()) else 0
    if wid not in _UI_STATE_BY_WINDOW:
        _UI_STATE_BY_WINDOW[wid] = {
            "scope": "all",
            "query": "",
            "group": "",
            "sort": "recent",
        }
    return _UI_STATE_BY_WINDOW[wid]


def _make_qp_item(trigger, details="", annotation=""):
    if hasattr(sublime, "QuickPanelItem"):
        return sublime.QuickPanelItem(trigger, details=details, annotation=annotation)
    return [trigger, f"{details}  {annotation}".strip()]


def _get_open_project_files():
    paths = []
    for win in sublime.windows():
        if not win.is_valid():
            continue
        pf = win.project_file_name() if hasattr(win, "project_file_name") else None
        if pf:
            paths.append(pf)
    return paths


def _action_url(action, **kwargs):
    args = {"action": action}
    args.update(kwargs)
    return html.escape(sublime.command_url("rapscallion_projects_sheet_action", args))


def _scope_badge_text(entry):
    scope = str(entry.get("scope") or "global").lower()
    kind = str(entry.get("kind") or "folder").lower()
    if entry.get("is_loose_workspace") or kind == "loose":
        return "Loose Files"
    if kind == "files":
        return "Global · Files"
    return "Local" if scope == "local" else "Global"


# ==============================================================================
# Quick Panel Switcher
# ==============================================================================

def show_project_switcher(window, new_window=False, include_archived=False):
    if not window or not window.is_valid():
        return
    reg = storage.load_registry()
    open_files = _get_open_project_files()
    open_norms = set(core.normalize_path(p) for p in open_files)
    cur_pf = window.project_file_name() if hasattr(window, "project_file_name") else None
    cur_norm = core.normalize_path(cur_pf) if cur_pf else ""

    scope_filter = "archived" if include_archived else "all"
    entries = core.filter_and_sort_projects(
        reg,
        scope_filter=scope_filter,
        sort_by="recent",
        open_project_files=open_files,
    )
    if not entries:
        sublime.status_message("RapscallionProjects: No registered projects yet.")
        return

    items = []
    for e in entries:
        prefix_marks = []
        if e.get("pinned"):
            prefix_marks.append("★")
        pfile = e.get("project_file", "")
        pnorm = core.normalize_path(pfile)
        if pnorm == cur_norm:
            prefix_marks.append("◆")
        elif pnorm in open_norms:
            prefix_marks.append("●")
        trigger = (" ".join(prefix_marks) + " " if prefix_marks else "") + str(e.get("name") or "Project")

        folders = e.get("folders") or []
        files = e.get("files") or []
        if folders:
            det = folders[0]
            if len(folders) > 1:
                det += f" (+{len(folders) - 1} more)"
        elif files:
            det = f"{len(files)} tracked file(s)"
        else:
            det = pfile

        meta_bits = []
        if e.get("group"):
            meta_bits.append(f"#{e['group']}")
        if e.get("tags"):
            meta_bits.append(", ".join(e["tags"][:3]))
        if meta_bits:
            det = f"{det}  •  {' '.join(meta_bits)}"

        ann = f"[{_scope_badge_text(e)}]"
        if e.get("missing"):
            ann += " [Missing]"
        items.append(_make_qp_item(trigger, det, ann))

    def _on_done(idx):
        if idx < 0 or idx >= len(entries):
            return
        chosen = entries[idx]
        pf = chosen.get("project_file", "")
        if not pf or not os.path.isfile(pf):
            sublime.error_message(
                f"Project file not found on disk:\n{pf}\n\n"
                "Use the Project Manager to Relocate or Prune missing projects."
            )
            return
        tracked = chosen.get("files") if chosen.get("kind") == "files" else None
        storage.open_project_in_window(
            window,
            pf,
            new_window=bool(new_window),
            tracked_files=tracked,
            focus_existing=not new_window,
        )

    window.show_quick_panel(items, _on_done)


# ==============================================================================
# HTML Side Panel / Dashboard Manager
# ==============================================================================

def find_manager_sheet(window):
    if not window or not window.is_valid():
        return None
    target_id = window.settings().get(PANEL_ID_KEY)
    if not target_id:
        return None
    for s in window.sheets():
        if s.id() == target_id:
            return s
    return None


def _get_panel_groups(side=None):
    eff = str(side or storage.get_setting("panel_side", "right")).lower()
    return (0, 1) if eff == "left" else (1, 0)


def _save_current_panel_width(window):
    if not storage.get_setting("remember_panel_width", True):
        return
    if window.settings().get(PANEL_MODE_KEY) != "side_panel":
        return
    if not find_manager_sheet(window):
        return
    layout = window.layout()
    cols = layout.get("cols", [0.0, 1.0])
    if len(cols) != 3:
        return
    side = str(storage.get_setting("panel_side", "right")).lower()
    ratio = (cols[1] - cols[0]) if side == "left" else (cols[2] - cols[1])
    min_ratio = max(0.08, float(storage.get_setting("min_panel_ratio", 0.14)))
    if min_ratio <= ratio <= 0.80:
        storage.save_setting("panel_width", round(ratio, 4))


def _restore_layout(window):
    if not window or not window.is_valid():
        return
    saved = _SAVED_LAYOUTS_BY_WINDOW.pop(window.id(), None)
    if saved and isinstance(saved, dict) and "cols" in saved:
        window.set_layout(saved)
    else:
        window.set_layout({
            "cols": [0.0, 1.0],
            "rows": [0.0, 1.0],
            "cells": [[0, 0, 1, 1]],
        })


def _collapse_panel_state(window):
    if not window or not window.is_valid():
        return
    was_side = window.settings().get(PANEL_MODE_KEY) == "side_panel"
    window.settings().erase(PANEL_ID_KEY)
    window.settings().erase(PANEL_MODE_KEY)
    if window.settings().get(ACTIVE_SIDE_PANEL_KEY) == "projects":
        window.settings().erase(ACTIVE_SIDE_PANEL_KEY)
    if was_side:
        _restore_layout(window)


def _start_panel_watchdog(window):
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
        if find_manager_sheet(window) is None:
            _WATCHED_WINDOWS.discard(wid)
            _collapse_panel_state(window)
            return
        sublime.set_timeout(_tick, 250)

    sublime.set_timeout(_tick, 250)


def toggle_manager_panel(window, force_open=False, mode_override=None):
    if not window or not window.is_valid():
        return
    existing = find_manager_sheet(window)
    if existing and not force_open:
        _save_current_panel_width(window)
        _collapse_panel_state(window)
        existing.close()
        return

    mode = str(mode_override or storage.get_setting("manager_display_mode", "side_panel")).lower()
    if mode not in ("side_panel", "tab"):
        mode = "side_panel"

    if existing and force_open:
        existing.set_contents(build_manager_html(window))
        return

    if mode == "side_panel":
        competing = window.settings().get(ACTIVE_SIDE_PANEL_KEY)
        if competing == "bookmarks":
            window.run_command("rapscallion_toggle_side_panel")
        elif competing == "markdown":
            window.run_command("rapscallion_markdown_toggle_preview")

        side = str(storage.get_setting("panel_side", "right")).lower()
        width = max(0.10, min(0.80, float(storage.get_setting("panel_width", 0.26))))
        panel_group, editor_group = _get_panel_groups(side)
        _SAVED_LAYOUTS_BY_WINDOW[window.id()] = window.layout()
        if side == "left":
            layout = {"cols": [0.0, width, 1.0], "rows": [0.0, 1.0], "cells": [[0, 0, 1, 1], [1, 0, 2, 1]]}
        else:
            layout = {"cols": [0.0, 1.0 - width, 1.0], "rows": [0.0, 1.0], "cells": [[0, 0, 1, 1], [1, 0, 2, 1]]}
        window.set_layout(layout)
        sheet = window.new_html_sheet("Projects", build_manager_html(window), group=panel_group)
        window.settings().set(PANEL_ID_KEY, sheet.id())
        window.settings().set(PANEL_MODE_KEY, "side_panel")
        window.settings().set(ACTIVE_SIDE_PANEL_KEY, "projects")
        _start_panel_watchdog(window)
        window.focus_group(editor_group)
    else:
        sheet = window.new_html_sheet("Rapscallion Projects", build_manager_html(window), group=window.active_group())
        window.settings().set(PANEL_ID_KEY, sheet.id())
        window.settings().set(PANEL_MODE_KEY, "tab")
        _start_panel_watchdog(window)


def refresh_manager_panel(window):
    if not window or not window.is_valid():
        return
    sheet = find_manager_sheet(window)
    if sheet:
        sheet.set_contents(build_manager_html(window))


def build_manager_html(window):
    """Build theme-aware ST4 minihtml dashboard for both Local & Global projects."""
    reg = storage.load_registry()
    ui_state = get_ui_state(window)
    open_files = _get_open_project_files()
    open_norms = set(core.normalize_path(p) for p in open_files)
    cur_pf = window.project_file_name() if (window and window.is_valid() and hasattr(window, "project_file_name")) else None
    cur_norm = core.normalize_path(cur_pf) if cur_pf else ""
    cur_folders = list(window.folders() or []) if (window and window.is_valid()) else []

    entries = core.filter_and_sort_projects(
        reg,
        scope_filter=ui_state["scope"],
        query=ui_state["query"],
        group=ui_state["group"],
        sort_by=ui_state["sort"],
        open_project_files=open_files,
    )

    all_projects = list((reg.get("projects") or {}).values())
    missing_count = sum(1 for e in all_projects if isinstance(e, dict) and e.get("missing"))

    # Active window banner
    cur_pid, cur_entry = core.find_entry_by_project_file(reg, cur_pf) if cur_pf else (None, None)
    if cur_pf and cur_entry:
        branch_txt = f"  <span class=\"branch\">⎇ {html.escape(cur_entry['git_branch'])}</span>" if cur_entry.get("git_branch") else ""
        active_html = (
            f"<div class=\"active-card\">"
            f"<div class=\"active-title\">Active: <b>{html.escape(cur_entry.get('name', 'Project'))}</b> "
            f"<span class=\"badge badge-{html.escape(cur_entry.get('scope', 'global'))}\">{html.escape(_scope_badge_text(cur_entry))}</span>"
            f"{branch_txt}</div>"
            f"<div class=\"active-actions\">"
            f"<a class=\"btn\" href=\"{_action_url('manage_items', project_id=cur_pid)}\">Folders/Files</a> "
            f"<a class=\"btn\" href=\"{_action_url('migrate', project_id=cur_pid)}\">Convert Scope</a> "
            f"<a class=\"btn\" href=\"{_action_url('edit', project_id=cur_pid)}\">Edit JSON</a>"
            f"</div></div>"
        )
    elif cur_folders:
        active_html = (
            f"<div class=\"active-card unbound\">"
            f"<div class=\"active-title\">Unbound Folder: <code>{html.escape(os.path.basename(cur_folders[0]) or cur_folders[0])}</code></div>"
            f"<div class=\"active-actions\">"
            f"<a class=\"btn\" href=\"{_action_url('save_current_global')}\">Save Global</a> "
            f"<a class=\"btn\" href=\"{_action_url('save_current_local')}\">Save Local</a> "
            f"<a class=\"btn\" href=\"{_action_url('add_current_rule', list_type='local_whitelist')}\">+Local Rule</a> "
            f"<a class=\"btn\" href=\"{_action_url('add_current_rule', list_type='global_whitelist')}\">+Global Rule</a> "
            f"<a class=\"btn danger\" href=\"{_action_url('add_current_rule', list_type='blacklist_rules')}\">Blacklist</a>"
            f"</div></div>"
        )
    else:
        active_html = (
            f"<div class=\"active-card unbound\">"
            f"<div class=\"active-title\">No folder bound in active window</div>"
            f"<div class=\"active-actions\">"
            f"<a class=\"btn\" href=\"{_action_url('save_file_set')}\">Save Open Files as File-Set</a> "
            f"<a class=\"btn\" href=\"{_action_url('open_loose')}\">Open Loose Files</a>"
            f"</div></div>"
        )

    scope_pills = [
        ("all", "All"),
        ("local", "Local"),
        ("global", "Global"),
        ("files", "File-Sets"),
        ("pinned", "Pinned"),
        ("open", "Open"),
        ("archived", "Archived"),
        ("missing", f"Missing ({missing_count})" if missing_count else "Missing"),
    ]
    pills_html = " ".join(
        f"<a class=\"pill {'active' if ui_state['scope'] == k else ''}\" "
        f"href=\"{_action_url('filter_scope', scope=k)}\">{html.escape(lbl)}</a>"
        for k, lbl in scope_pills
    )

    sort_opts = [("recent", "Recent"), ("name", "Name"), ("most_used", "Most Used"), ("scope", "Scope")]
    sorts_html = " ".join(
        f"<a class=\"sort-link {'active' if ui_state['sort'] == k else ''}\" "
        f"href=\"{_action_url('sort', sort_by=k)}\">{lbl}</a>"
        for k, lbl in sort_opts
    )

    query_txt = ui_state["query"]
    query_btn = (
        f"<a class=\"pill active\" href=\"{_action_url('clear_query')}\">Filter: \"{html.escape(query_txt)}\" ✕</a>"
        if query_txt else
        f"<a class=\"pill\" href=\"{_action_url('filter_text')}\">Filter…</a>"
    )
    grp_txt = ui_state["group"]
    grp_btn = (
        f"<a class=\"pill active\" href=\"{_action_url('clear_group')}\">Group: {html.escape(grp_txt)} ✕</a>"
        if grp_txt else
        f"<a class=\"pill\" href=\"{_action_url('filter_group')}\">Group…</a>"
    )

    prune_html = (
        f" <a class=\"btn danger\" href=\"{_action_url('prune_missing')}\">Prune Missing ({missing_count})</a>"
        if missing_count > 0 else ""
    )

    cards = []
    for e in entries:
        pid = e.get("id", "")
        name = html.escape(str(e.get("name") or "Project"))
        scope = str(e.get("scope") or "global").lower()
        kind = str(e.get("kind") or "folder").lower()
        pfile = e.get("project_file", "")
        pnorm = core.normalize_path(pfile)
        is_cur = (pnorm == cur_norm)
        is_open = (pnorm in open_norms)
        is_pinned = bool(e.get("pinned"))
        is_archived = bool(e.get("archived"))
        is_missing = bool(e.get("missing"))

        folders = e.get("folders") or []
        files = e.get("files") or []
        if folders:
            subtitle = html.escape(folders[0])
            if len(folders) > 1:
                subtitle += f" <span class=\"muted\">(+{len(folders) - 1} folders)</span>"
        elif files:
            subtitle = f"{len(files)} tracked file(s)"
        else:
            subtitle = html.escape(pfile)

        tags_html = ""
        if e.get("group"):
            tags_html += f"<span class=\"tag\">#{html.escape(e['group'])}</span> "
        for t in (e.get("tags") or [])[:4]:
            tags_html += f"<span class=\"tag\">{html.escape(str(t))}</span> "
        if e.get("git_branch"):
            tags_html += f"<span class=\"branch\">⎇ {html.escape(e['git_branch'])}</span> "

        status_dot = "<span class=\"dot-cur\">●</span> " if is_cur else ("<span class=\"dot-open\">●</span> " if is_open else "")
        pin_char = "★" if is_pinned else "☆"
        arch_label = "Unarchive" if is_archived else "Archive"
        manage_lbl = "+Files" if kind == "files" else "+Dir"
        miss_badge = " <span class=\"badge badge-missing\">Missing</span>" if is_missing else ""
        relocate_link = f" <a class=\"act warn\" href=\"{_action_url('relocate', project_id=pid)}\">Relocate</a>" if is_missing else ""
        migrate_link = (
            "" if e.get("is_loose_workspace") or kind == "files"
            else f" <a class=\"act\" href=\"{_action_url('migrate', project_id=pid)}\" title=\"Convert Local/Global\">⇄</a>"
        )
        clone_link = (
            "" if e.get("is_loose_workspace")
            else f" <a class=\"act\" href=\"{_action_url('clone', project_id=pid)}\" title=\"Clone as Global\">Clone</a>"
        )

        card_cls = "card cur" if is_cur else ("card missing" if is_missing else "card")
        cards.append(
            f"<div class=\"{card_cls}\">"
            f"<div class=\"card-head\">"
            f"<a class=\"proj-title\" href=\"{_action_url('open', project_id=pid)}\">{status_dot}{name}</a> "
            f"<span class=\"badge badge-{html.escape(scope)}\">{html.escape(_scope_badge_text(e))}</span>"
            f"{miss_badge}"
            f"</div>"
            f"<div class=\"card-sub\">{subtitle}</div>"
            f"<div class=\"card-meta\">{tags_html}</div>"
            f"<div class=\"card-acts\">"
            f"<a class=\"act\" href=\"{_action_url('open_new', project_id=pid)}\" title=\"Open in New Window\">↗New</a> "
            f"<a class=\"act\" href=\"{_action_url('pin', project_id=pid)}\" title=\"Toggle Pin\">{pin_char}</a> "
            f"<a class=\"act\" href=\"{_action_url('manage_items', project_id=pid)}\" title=\"Manage Folders or Files\">{manage_lbl}</a>"
            f"{migrate_link}"
            f" <a class=\"act\" href=\"{_action_url('edit', project_id=pid)}\" title=\"Edit .sublime-project\">Edit</a> "
            f"<a class=\"act\" href=\"{_action_url('rename', project_id=pid)}\" title=\"Rename\">Ren</a>"
            f"{clone_link} "
            f"<a class=\"act\" href=\"{_action_url('reveal', project_id=pid)}\" title=\"Reveal in File Manager\">Reveal</a> "
            f"<a class=\"act\" href=\"{_action_url('archive', project_id=pid)}\">{arch_label}</a> "
            f"<a class=\"act danger\" href=\"{_action_url('delete', project_id=pid)}\" title=\"Remove or Delete\">✕</a>"
            f"{relocate_link}"
            f"</div>"
            f"</div>"
        )

    cards_html = "".join(cards) if cards else "<div class=\"empty\">No matching projects found.</div>"
    mode_lbl = "Tab" if window.settings().get(PANEL_MODE_KEY) == "side_panel" else "Side"

    return f"""<html>
<head>
<style>
body {{
    font-family: system-ui, sans-serif;
    font-size: 0.92rem;
    margin: 0;
    padding: 8px 10px;
    background-color: var(--background);
    color: var(--foreground);
}}
a {{
    text-decoration: none;
    color: var(--bluish);
}}
.toolbar {{
    padding-bottom: 6px;
    margin-bottom: 6px;
    border-bottom: 1px solid color(var(--foreground) alpha(0.15));
}}
.btn {{
    display: inline-block;
    padding: 2px 6px;
    margin: 2px 3px 2px 0;
    border-radius: 3px;
    background-color: color(var(--background) blend(var(--foreground) 88%));
    color: var(--foreground);
    font-size: 0.85rem;
}}
.btn.danger {{
    color: var(--redish);
}}
.active-card {{
    padding: 6px 8px;
    margin-bottom: 8px;
    border-radius: 4px;
    background-color: color(var(--background) blend(var(--bluish) 88%));
    border-left: 3px solid var(--bluish);
}}
.active-card.unbound {{
    background-color: color(var(--background) blend(var(--foreground) 94%));
    border-left: 3px solid var(--yellowish);
}}
.active-title {{
    margin-bottom: 4px;
}}
.filters {{
    margin-bottom: 6px;
}}
.pill {{
    display: inline-block;
    padding: 1px 6px;
    margin: 2px 2px 2px 0;
    border-radius: 3px;
    font-size: 0.82rem;
    color: color(var(--foreground) alpha(0.8));
    background-color: color(var(--background) blend(var(--foreground) 93%));
}}
.pill.active {{
    background-color: var(--bluish);
    color: var(--background);
    font-weight: bold;
}}
.sort-bar {{
    font-size: 0.80rem;
    margin-bottom: 8px;
    color: color(var(--foreground) alpha(0.65));
}}
.sort-link {{
    margin-right: 6px;
    color: color(var(--foreground) alpha(0.7));
}}
.sort-link.active {{
    color: var(--bluish);
    font-weight: bold;
}}
.card {{
    padding: 6px 8px;
    margin-bottom: 6px;
    border-radius: 4px;
    background-color: color(var(--background) blend(var(--foreground) 94%));
    border: 1px solid color(var(--foreground) alpha(0.10));
}}
.card.cur {{
    border-left: 3px solid var(--greenish);
    background-color: color(var(--background) blend(var(--greenish) 90%));
}}
.card.missing {{
    border-left: 3px solid var(--redish);
}}
.card-head {{
    margin-bottom: 2px;
}}
.proj-title {{
    font-weight: bold;
    color: var(--foreground);
}}
.card-sub {{
    font-size: 0.80rem;
    color: color(var(--foreground) alpha(0.7));
    margin-bottom: 3px;
}}
.card-meta {{
    font-size: 0.78rem;
    margin-bottom: 3px;
}}
.card-acts {{
    font-size: 0.80rem;
}}
.act {{
    margin-right: 5px;
    color: var(--bluish);
}}
.act.danger {{
    color: var(--redish);
}}
.act.warn {{
    color: var(--yellowish);
    font-weight: bold;
}}
.badge {{
    display: inline-block;
    padding: 0 5px;
    border-radius: 3px;
    font-size: 0.76rem;
    font-weight: bold;
}}
.badge-local {{
    background-color: color(var(--background) blend(var(--greenish) 80%));
    color: var(--greenish);
}}
.badge-global {{
    background-color: color(var(--background) blend(var(--bluish) 80%));
    color: var(--bluish);
}}
.badge-missing {{
    background-color: color(var(--background) blend(var(--redish) 80%));
    color: var(--redish);
}}
.tag {{
    color: var(--purplish);
    margin-right: 4px;
}}
.branch {{
    color: var(--cyanish);
}}
.dot-cur {{
    color: var(--greenish);
}}
.dot-open {{
    color: var(--bluish);
}}
.muted, .empty {{
    color: color(var(--foreground) alpha(0.6));
}}
.empty {{
    padding: 12px 4px;
}}
</style>
</head>
<body>
<div class="toolbar">
    <a class="btn" href="{_action_url('create_global')}">+ Global</a>
    <a class="btn" href="{_action_url('save_file_set')}">+ File-Set</a>
    <a class="btn" href="{_action_url('open_loose')}">Loose Files</a>
    <a class="btn" href="{_action_url('rules')}">Rules</a>
    <a class="btn" href="{_action_url('rescan')}">Rescan</a>
    <a class="btn" href="{_action_url('toggle_mode')}">{mode_lbl}</a>{prune_html}
</div>
{active_html}
<div class="filters">{pills_html} {query_btn} {grp_btn}</div>
<div class="sort-bar">Sort: {sorts_html} &nbsp;|&nbsp; Showing {len(entries)}</div>
{cards_html}
</body>
</html>"""


# ==============================================================================
# Interactive Creation, Multi-Folder, File-Set, Migration & Rule Wizards
# ==============================================================================

def prompt_create_project(window, default_scope=None, dirs=None):
    if not window or not window.is_valid():
        return
    folders = list(dirs) if dirs else list(window.folders() or [])
    if not folders:
        prompt_save_file_set(window)
        return
    default_name = core.default_folder_display_name(folders[0])
    cfg = storage.get_settings_snapshot()

    def _finish(name, scope, group, tpl_name):
        tabs = storage.snapshot_window_tabs(window)
        existing_pdata = window.project_data() if hasattr(window, "project_data") else None

        def _worker():
            entry, pfile = storage.create_project(
                name=name,
                scope=scope,
                folders=folders,
                settings_dict=cfg,
                kind="folder",
                group=group,
                template_name=tpl_name,
                auto_created=False,
                existing_project_data=existing_pdata,
            )
            if pfile:
                sublime.set_timeout(
                    lambda: storage.open_project_in_window(
                        window, pfile, new_window=False, preserve_tabs=tabs, focus_existing=False
                    ),
                    0,
                )
                sublime.set_timeout(lambda: refresh_manager_panel(window), 250)

        threading.Thread(target=_worker, daemon=True).start()

    def _pick_template(name, scope, group):
        tpls = list((cfg.get("templates") or core.DEFAULT_TEMPLATES).keys())
        auto_tpl = core.detect_template_for_folder(folders[0], cfg)
        if auto_tpl in tpls:
            tpls.remove(auto_tpl)
            tpls.insert(0, auto_tpl)
        items = [[t, "Auto-detected" if t == auto_tpl else "Template"] for t in tpls]

        def _on_tpl(idx):
            if idx < 0:
                return
            _finish(name, scope, group, tpls[idx])

        window.show_quick_panel(items, _on_tpl)

    def _pick_group(name, scope):
        window.show_input_panel(
            "Group / Category (optional):",
            "",
            lambda g: _pick_template(name, scope, g.strip()),
            None,
            None,
        )

    def _pick_scope(name):
        if default_scope in ("local", "global"):
            _pick_group(name, default_scope)
            return
        items = [
            ["Global Project", "Stored centrally in global projects dir (zero folder pollution)"],
            ["Local Project", f"Stored inside {folders[0]} / .sublime/project/"],
        ]

        def _on_scope(idx):
            if idx < 0:
                return
            _pick_group(name, "global" if idx == 0 else "local")

        window.show_quick_panel(items, _on_scope)

    window.show_input_panel("Project Name:", default_name, lambda n: _pick_scope(n.strip() or default_name), None, None)


def prompt_create_global_project(window, dirs=None):
    if not window or not window.is_valid():
        return
    seed_folders = list(dirs) if dirs else list(window.folders() or [])
    cfg = storage.get_settings_snapshot()

    def _ask_folders(name, group):
        default_str = "; ".join(seed_folders)
        window.show_input_panel(
            "Folder path(s) separated by ';' (leave blank for folderless):",
            default_str,
            lambda raw: _create_now(name, group, [p.strip() for p in raw.split(";") if p.strip()]),
            None,
            None,
        )

    def _create_now(name, group, folders_list):
        def _worker():
            entry, pfile = storage.create_project(
                name=name,
                scope="global",
                folders=folders_list,
                settings_dict=cfg,
                kind="folder" if folders_list else "files",
                group=group,
                auto_created=False,
            )
            if pfile:
                sublime.set_timeout(lambda: refresh_manager_panel(window), 0)

                def _ask_open():
                    if sublime.ok_cancel_dialog(f"Created Global project '{entry['name']}'. Open it now?", "Open Project"):
                        storage.open_project_in_window(window, pfile, new_window=False, focus_existing=False)

                sublime.set_timeout(_ask_open, 50)

        threading.Thread(target=_worker, daemon=True).start()

    default_name = core.default_folder_display_name(seed_folders[0]) if seed_folders else "New Global Project"
    window.show_input_panel(
        "New Global Project Name:",
        default_name,
        lambda n: window.show_input_panel(
            "Group / Category (optional):",
            "",
            lambda g: _ask_folders(n.strip() or default_name, g.strip()),
            None,
            None,
        ),
        None,
        None,
    )


def prompt_save_file_set(window):
    """Save open file views in `window` as a folderless File-Set Global project."""
    if not window or not window.is_valid():
        return
    open_files = []
    seen = set()
    for v in window.views():
        if not v.is_valid() or v.is_scratch():
            continue
        fn = v.file_name()
        if fn and os.path.isfile(fn):
            nf = core.normalize_path(fn)
            if nf not in seen:
                seen.add(nf)
                open_files.append(fn)

    if not open_files:
        sublime.status_message("RapscallionProjects: Open at least one saved file on disk to create a File-Set project.")
        return

    cfg = storage.get_settings_snapshot()
    default_name = os.path.splitext(os.path.basename(open_files[0]))[0] + " Files"

    def _on_name(raw_name):
        name = raw_name.strip() or default_name
        tabs = storage.snapshot_window_tabs(window)

        def _worker():
            entry, pfile = storage.create_project(
                name=name,
                scope="global",
                folders=[],
                settings_dict=cfg,
                kind="files",
                files=open_files,
                auto_created=False,
            )
            if pfile:
                sublime.set_timeout(
                    lambda: storage.open_project_in_window(
                        window, pfile, new_window=False, preserve_tabs=tabs, tracked_files=open_files, focus_existing=False
                    ),
                    0,
                )
                sublime.set_timeout(lambda: refresh_manager_panel(window), 250)

        threading.Thread(target=_worker, daemon=True).start()

    window.show_input_panel(f"File-Set Global Project Name ({len(open_files)} files):", default_name, _on_name, None, None)


def prompt_promote_file_folder(window):
    """Promote active file's parent directory to a Local or Global project."""
    if not window or not window.is_valid():
        return
    view = window.active_view()
    file_path = view.file_name() if (view and view.is_valid()) else None
    if not file_path or not os.path.isfile(file_path):
        sublime.status_message("RapscallionProjects: Active view must be a saved file on disk.")
        return

    parent_dir = core.display_path(os.path.dirname(file_path))
    cfg = storage.get_settings_snapshot()
    dec = core.evaluate_folder_policy(parent_dir, cfg, has_git=bool(core.find_git_dir(parent_dir)))
    rec_scope = "local" if dec.get("action") == "local" else "global"
    default_name = core.default_folder_display_name(parent_dir)

    items = [
        [f"Promote as {'Global' if rec_scope == 'global' else 'Local'} Project (Recommended)", parent_dir],
        ["Promote as Local Project (.sublime/project/)", parent_dir],
        ["Promote as Global Project (Zero Folder Pollution)", parent_dir],
    ]

    def _on_scope(idx):
        if idx < 0:
            return
        scope = rec_scope if idx == 0 else ("local" if idx == 1 else "global")
        window.show_input_panel(
            "Promoted Project Name:",
            default_name,
            lambda n: _do_promote(n.strip() or default_name, scope),
            None,
            None,
        )

    def _do_promote(name, scope):
        tabs = storage.snapshot_window_tabs(window)

        def _worker():
            entry, pfile = storage.create_project(
                name=name,
                scope=scope,
                folders=[parent_dir],
                settings_dict=cfg,
                kind="folder",
                auto_created=False,
            )
            if pfile:
                sublime.set_timeout(
                    lambda: storage.open_project_in_window(
                        window, pfile, new_window=False, preserve_tabs=tabs, focus_existing=False
                    ),
                    0,
                )
                sublime.set_timeout(lambda: refresh_manager_panel(window), 250)

        threading.Thread(target=_worker, daemon=True).start()

    window.show_quick_panel(items, _on_scope)


def prompt_manage_project_items(window, project_id=None, seed_dirs=None):
    """Manage folders or tracked files for a Global or Local project."""
    if not window or not window.is_valid():
        return
    reg = storage.load_registry()

    if seed_dirs:
        global_projects = [
            e for e in core.filter_and_sort_projects(reg, scope_filter="global")
            if not e.get("is_loose_workspace")
        ]
        if not global_projects:
            prompt_create_global_project(window, dirs=seed_dirs)
            return
        items = [[e.get("name", "Project"), f"{len(e.get('folders') or [])} folder(s)"] for e in global_projects]

        def _on_target(idx):
            if idx < 0:
                return
            target = global_projects[idx]
            merged = list(target.get("folders") or []) + list(seed_dirs)
            storage.update_project_folders(target["id"], merged)
            refresh_manager_panel(window)
            sublime.status_message(f"RapscallionProjects: Added folder(s) to '{target['name']}'.")

        window.show_quick_panel(items, _on_target)
        return

    if not project_id:
        cur_pf = window.project_file_name() if hasattr(window, "project_file_name") else None
        if cur_pf:
            project_id, _ = core.find_entry_by_project_file(reg, cur_pf)
    if not project_id:
        entries = core.filter_and_sort_projects(reg, scope_filter="all")
        if not entries:
            sublime.status_message("RapscallionProjects: No registered projects.")
            return
        items = [[e.get("name", "Project"), _scope_badge_text(e)] for e in entries]
        window.show_quick_panel(items, lambda idx: idx >= 0 and prompt_manage_project_items(window, entries[idx]["id"]))
        return

    entry = (reg.get("projects") or {}).get(project_id)
    if not isinstance(entry, dict):
        return

    kind = entry.get("kind", "folder")
    if kind == "files":
        cur_files = list(entry.get("files") or [])
        actions = [
            ["+ Add Active File to File-Set", "Add currently focused file"],
            ["+ Add File by Path…", "Enter file path manually"],
            ["Convert File-Set -> Folder Project", "Add unique parent directories as project folders"],
        ]
        for f in cur_files:
            actions.append([f"Remove: {os.path.basename(f)}", f])

        def _on_file_act(idx):
            if idx < 0:
                return
            if idx == 0:
                av = window.active_view()
                fn = av.file_name() if av else None
                if fn:
                    storage.update_project_files(project_id, cur_files + [fn])
                    refresh_manager_panel(window)
            elif idx == 1:
                window.show_input_panel(
                    "File Path to Track:",
                    "",
                    lambda p: p.strip() and (storage.update_project_files(project_id, cur_files + [p.strip()]), refresh_manager_panel(window)),
                    None,
                    None,
                )
            elif idx == 2:
                parents = [os.path.dirname(f) for f in cur_files if os.path.isfile(f)]
                if parents:
                    storage.update_project_folders(project_id, parents)
                    refresh_manager_panel(window)
            else:
                rem_idx = idx - 3
                updated = [f for i, f in enumerate(cur_files) if i != rem_idx]
                storage.update_project_files(project_id, updated)
                refresh_manager_panel(window)

        window.show_quick_panel(actions, _on_file_act)
        return

    cur_folders = list(entry.get("folders") or [])
    win_folders = list(window.folders() or [])
    actions = [
        ["+ Add Folder by Path…", "Enter folder path to add"],
        ["+ Add Active Window Folders", ", ".join(win_folders) if win_folders else "(no folders open)"],
        ["Set Group / Tags…", f"Group: {entry.get('group') or '(none)'} | Tags: {', '.join(entry.get('tags') or [])}"],
    ]
    for f in cur_folders:
        actions.append([f"Remove Folder: {os.path.basename(f) or f}", f])

    def _on_folder_act(idx):
        if idx < 0:
            return
        if idx == 0:
            window.show_input_panel(
                "Folder Path to Add:",
                "",
                lambda p: p.strip() and (storage.update_project_folders(project_id, cur_folders + [p.strip()]), refresh_manager_panel(window)),
                None,
                None,
            )
        elif idx == 1:
            if win_folders:
                storage.update_project_folders(project_id, cur_folders + win_folders)
                refresh_manager_panel(window)
        elif idx == 2:
            window.show_input_panel(
                "Group Name:",
                entry.get("group", ""),
                lambda g: window.show_input_panel(
                    "Tags (comma-separated):",
                    ", ".join(entry.get("tags") or []),
                    lambda t: (
                        storage.set_project_meta(project_id, group=g.strip(), tags=[x.strip() for x in t.split(",") if x.strip()]),
                        refresh_manager_panel(window),
                    ),
                    None,
                    None,
                ),
                None,
                None,
            )
        else:
            rem_idx = idx - 3
            updated = [f for i, f in enumerate(cur_folders) if i != rem_idx]
            storage.update_project_folders(project_id, updated)
            refresh_manager_panel(window)

    window.show_quick_panel(actions, _on_folder_act)


def prompt_convert_scope(window, project_id=None):
    """Convert a project between Local and Global scopes."""
    if not window or not window.is_valid():
        return
    reg = storage.load_registry()
    if not project_id:
        cur_pf = window.project_file_name() if hasattr(window, "project_file_name") else None
        if cur_pf:
            project_id, _ = core.find_entry_by_project_file(reg, cur_pf)
    if not project_id:
        entries = [e for e in core.filter_and_sort_projects(reg) if e.get("folders")]
        if not entries:
            sublime.status_message("RapscallionProjects: No folder-backed projects to convert.")
            return
        items = [[e.get("name", "Project"), f"[{e.get('scope', 'global').title()}] -> [{'Global' if e.get('scope') == 'local' else 'Local'}]"] for e in entries]
        window.show_quick_panel(items, lambda idx: idx >= 0 and prompt_convert_scope(window, entries[idx]["id"]))
        return

    entry = (reg.get("projects") or {}).get(project_id)
    if not isinstance(entry, dict):
        return
    cur_scope = str(entry.get("scope") or "global").lower()
    target_scope = "global" if cur_scope == "local" else "local"
    folders = list(entry.get("folders") or [])
    if target_scope == "local" and not folders:
        sublime.status_message("RapscallionProjects: Folderless projects cannot be converted to Local.")
        return

    def _run_migration(host_folder=None):
        cfg = storage.get_settings_snapshot()
        old_pf = entry.get("project_file", "")
        open_win = storage.find_window_for_project(old_pf)

        def _worker():
            updated_entry, err = storage.migrate_project_scope(
                project_id, target_scope, settings_dict=cfg, host_folder=host_folder
            )
            if err:
                sublime.set_timeout(lambda: sublime.error_message(f"Migration failed: {err}"), 0)
                return
            new_pf = updated_entry.get("project_file", "")
            sublime.set_timeout(lambda: sublime.status_message(f"RapscallionProjects: Converted '{updated_entry['name']}' to {target_scope.title()}."), 0)
            if open_win and open_win.is_valid() and new_pf:
                tabs = storage.snapshot_window_tabs(open_win)
                sublime.set_timeout(
                    lambda: storage.open_project_in_window(open_win, new_pf, new_window=False, preserve_tabs=tabs, focus_existing=False),
                    0,
                )
            sublime.set_timeout(lambda: refresh_manager_panel(window), 250)

        threading.Thread(target=_worker, daemon=True).start()

    if target_scope == "local" and len(folders) > 1:
        items = [[f"Host Local Project in: {os.path.basename(f) or f}", f] for f in folders]
        window.show_quick_panel(items, lambda idx: idx >= 0 and _run_migration(folders[idx]))
    else:
        if sublime.ok_cancel_dialog(
            f"Convert '{entry.get('name')}' from {cur_scope.title()} to {target_scope.title()}?",
            f"Convert to {target_scope.title()}",
        ):
            _run_migration(folders[0] if folders else None)


def prompt_manage_rules(window, list_type=None, dirs=None):
    """Interactive Whitelist / Blacklist Rule Manager."""
    if not window or not window.is_valid():
        return

    if list_type and dirs:
        target_dir = core.display_path(dirs[0])
        modes = [
            ["any", f"Match '{target_dir}' AND all subfolders"],
            ["children", f"Match subfolders INSIDE '{target_dir}' only"],
            ["direct_children", f"Match immediate 1-level child folders under '{target_dir}'"],
            ["exact", f"Match ONLY exact folder '{target_dir}'"],
        ]

        def _on_mode(idx):
            if idx < 0:
                return
            rules = list(storage.get_setting(list_type, []) or [])
            rules.append({"path": target_dir, "match_mode": modes[idx][0]})
            storage.save_setting(list_type, rules)
            sublime.status_message(f"RapscallionProjects: Added '{target_dir}' ({modes[idx][0]}) to {list_type}.")

        window.show_quick_panel(modes, _on_mode)
        return

    folders = list(window.folders() or [])
    cur_dir = folders[0] if folders else ""
    parent_dir = os.path.dirname(cur_dir) if cur_dir else ""

    menu = [
        ["+ Add Folder / Pattern to Local Whitelist…", "Auto-create Local (.sublime/project/) projects"],
        ["+ Add Folder / Pattern to Global Whitelist…", "Auto-create Global projects"],
        ["+ Add Folder / Pattern to Blacklist…", "Never auto-create projects"],
        ["View / Remove Configured Rules…", "Inspect & delete rules across all lists"],
        ["Explain Rule Match for Folder…", cur_dir or "Test any path against rules"],
    ]
    if cur_dir:
        menu.insert(0, [f"Quick-Add Current Folder to Blacklist", cur_dir])
        menu.insert(0, [f"Quick-Add Current Folder to Global Whitelist", cur_dir])
        menu.insert(0, [f"Quick-Add Current Folder to Local Whitelist", cur_dir])
        if parent_dir and parent_dir != cur_dir:
            menu.insert(3, [f"Quick-Add Parent Folder (children mode) to Local Whitelist", parent_dir])

    def _on_menu(idx):
        if idx < 0:
            return
        label = menu[idx][0]
        if label == "Quick-Add Current Folder to Local Whitelist":
            prompt_manage_rules(window, "local_whitelist", [cur_dir])
        elif label == "Quick-Add Current Folder to Global Whitelist":
            prompt_manage_rules(window, "global_whitelist", [cur_dir])
        elif label == "Quick-Add Current Folder to Blacklist":
            prompt_manage_rules(window, "blacklist_rules", [cur_dir])
        elif label == "Quick-Add Parent Folder (children mode) to Local Whitelist":
            rules = list(storage.get_setting("local_whitelist", []) or [])
            rules.append({"path": parent_dir, "match_mode": "children"})
            storage.save_setting("local_whitelist", rules)
            sublime.status_message(f"RapscallionProjects: Added '{parent_dir}' (children) to local_whitelist.")
        elif "Local Whitelist" in label:
            _input_new_rule(window, "local_whitelist")
        elif "Global Whitelist" in label:
            _input_new_rule(window, "global_whitelist")
        elif "Blacklist" in label:
            _input_new_rule(window, "blacklist_rules")
        elif "View / Remove" in label:
            _browse_and_remove_rules(window)
        elif "Explain Rule Match" in label:
            show_explain_folder_dialog(window, cur_dir)

    window.show_quick_panel(menu, _on_menu)


def _input_new_rule(window, list_type):
    window.show_input_panel(
        f"Path or Glob/re: Pattern for {list_type}:",
        "",
        lambda val: val.strip() and prompt_manage_rules(window, list_type, [val.strip()]) if not val.strip().startswith(("re:", "*")) else _add_pattern_rule(list_type, val.strip()),
        None,
        None,
    )


def _add_pattern_rule(list_type, pat):
    rules = list(storage.get_setting(list_type, []) or [])
    rules.append({"pattern": pat})
    storage.save_setting(list_type, rules)
    sublime.status_message(f"RapscallionProjects: Added pattern '{pat}' to {list_type}.")


def _browse_and_remove_rules(window):
    entries = []
    for lt, label in (("local_whitelist", "Local"), ("global_whitelist", "Global"), ("blacklist_rules", "Blacklist")):
        raw = storage.get_setting(lt, []) or []
        for idx, r in enumerate(raw):
            nr = core.normalize_rule(r, lt)
            if nr:
                target = nr.get("path") or nr.get("pattern")
                entries.append((lt, idx, f"[{label}] {target}", f"mode={nr.get('match_mode')}"))
    if not entries:
        sublime.status_message("RapscallionProjects: No user rules configured.")
        return
    items = [[e[2], f"{e[3]} — Select to delete"] for e in entries]

    def _on_del(idx):
        if idx < 0:
            return
        lt, raw_idx, desc, _ = entries[idx]
        if sublime.ok_cancel_dialog(f"Delete rule?\n\n{desc}", "Delete Rule"):
            raw = list(storage.get_setting(lt, []) or [])
            if 0 <= raw_idx < len(raw):
                raw.pop(raw_idx)
                storage.save_setting(lt, raw)
                sublime.status_message("RapscallionProjects: Rule deleted.")

    window.show_quick_panel(items, _on_del)


def show_explain_folder_dialog(window, folder_path=None):
    """Evaluate and display which Whitelist/Blacklist rule applies to a folder."""
    if not window or not window.is_valid():
        return
    folders = list(window.folders() or [])
    default_path = folder_path or (folders[0] if folders else "")

    def _explain(path_str):
        target = core.display_path(path_str)
        if not target:
            return
        cfg = storage.get_settings_snapshot()
        has_git = bool(core.find_git_dir(target))
        dec = core.evaluate_folder_policy(target, cfg, has_git=has_git)
        trace_lines = "\n".join(f"  - {line}" for line in (dec.get("trace") or ["(no rules matched)"]))
        msg = (
            f"Folder: {target}\n"
            f"Git Repo Detected: {has_git}\n"
            f"Resulting Action: {dec['action'].upper()}\n"
            f"Reason: {dec['reason']}\n\n"
            f"Evaluation Trace:\n{trace_lines}"
        )
        sublime.message_dialog(msg)

    if default_path and folder_path:
        _explain(default_path)
    else:
        window.show_input_panel("Folder Path to Explain:", default_path, lambda p: _explain(p), None, None)


# ==============================================================================
# Sheet Action Dispatcher & Layout Listener
# ==============================================================================

def handle_sheet_action(window, args):
    """Dispatch `subl:rapscallion_projects_sheet_action` links from the HTML sheet."""
    if not window or not window.is_valid() or not isinstance(args, dict):
        return
    action = str(args.get("action") or "").strip().lower()
    pid = args.get("project_id")

    if action == "open" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry and entry.get("project_file"):
            tracked = entry.get("files") if entry.get("kind") == "files" else None
            storage.open_project_in_window(window, entry["project_file"], new_window=False, tracked_files=tracked)
    elif action == "open_new" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry and entry.get("project_file"):
            tracked = entry.get("files") if entry.get("kind") == "files" else None
            storage.open_project_in_window(window, entry["project_file"], new_window=True, tracked_files=tracked)
    elif action == "pin" and pid:
        storage.toggle_pin(pid)
        refresh_manager_panel(window)
    elif action == "archive" and pid:
        storage.toggle_archive(pid)
        refresh_manager_panel(window)
    elif action == "manage_items" and pid:
        prompt_manage_project_items(window, project_id=pid)
    elif action == "migrate" and pid:
        prompt_convert_scope(window, project_id=pid)
    elif action == "edit" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry and entry.get("project_file") and os.path.isfile(entry["project_file"]):
            window.open_file(entry["project_file"])
    elif action == "rename" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry:
            window.show_input_panel(
                "Rename Project:",
                entry.get("name", ""),
                lambda n: n.strip() and (storage.rename_project(pid, n.strip()), refresh_manager_panel(window)),
                None,
                None,
            )
    elif action == "clone" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry:
            window.show_input_panel(
                "Clone as New Global Project Name:",
                f"{entry.get('name', 'Project')} Copy",
                lambda n: n.strip() and (storage.clone_global_project(pid, n.strip()), refresh_manager_panel(window)),
                None,
                None,
            )
    elif action == "reveal" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry:
            target = (entry.get("folders") or [None])[0] or entry.get("project_file")
            if target and os.path.exists(target):
                folder_dir = target if os.path.isdir(target) else os.path.dirname(target)
                window.run_command("open_dir", {"dir": folder_dir})
    elif action == "delete" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry:
            opts = [
                [f"Unregister '{entry.get('name')}' Only", "Remove from Project Manager list (keep files on disk)"],
                [f"Delete Project Files (.sublime-project / .sublime-workspace)", "Source code folders are NEVER deleted"],
            ]

            def _on_del(idx):
                if idx == 0:
                    storage.unregister_project(pid)
                    refresh_manager_panel(window)
                elif idx == 1:
                    if sublime.ok_cancel_dialog(
                        f"Delete project & workspace files for '{entry.get('name')}'?\n\n{entry.get('project_file')}\n\nSource folders will NOT be touched.",
                        "Delete Project Files",
                    ):
                        storage.delete_project_files(pid)
                        refresh_manager_panel(window)

            window.show_quick_panel(opts, _on_del)
    elif action == "relocate" and pid:
        reg = storage.load_registry()
        entry = (reg.get("projects") or {}).get(pid)
        if entry:
            missing_f = (entry.get("missing_folders") or entry.get("folders") or [""])[0]
            window.show_input_panel(
                "New Folder Path:",
                missing_f,
                lambda np: np.strip() and (storage.relocate_project_folder(pid, missing_f, np.strip()), refresh_manager_panel(window)),
                None,
                None,
            )
    elif action == "prune_missing":
        if sublime.ok_cancel_dialog("Remove all missing/broken entries from Project Manager registry?", "Prune Missing"):
            count = storage.prune_missing_projects()
            sublime.status_message(f"RapscallionProjects: Pruned {count} missing project(s).")
            refresh_manager_panel(window)
    elif action == "filter_scope":
        get_ui_state(window)["scope"] = str(args.get("scope") or "all")
        refresh_manager_panel(window)
    elif action == "sort":
        get_ui_state(window)["sort"] = str(args.get("sort_by") or "recent")
        refresh_manager_panel(window)
    elif action == "filter_text":
        st = get_ui_state(window)
        window.show_input_panel(
            "Filter Projects:",
            st["query"],
            lambda q: (st.__setitem__("query", q.strip()), refresh_manager_panel(window)),
            None,
            None,
        )
    elif action == "clear_query":
        get_ui_state(window)["query"] = ""
        refresh_manager_panel(window)
    elif action == "filter_group":
        reg = storage.load_registry()
        groups = sorted(set(
            str(e.get("group") or "").strip()
            for e in (reg.get("projects") or {}).values()
            if isinstance(e, dict) and str(e.get("group") or "").strip()
        ))
        if not groups:
            sublime.status_message("RapscallionProjects: No groups assigned yet.")
            return
        window.show_quick_panel(
            groups,
            lambda idx: idx >= 0 and (get_ui_state(window).__setitem__("group", groups[idx]), refresh_manager_panel(window)),
        )
    elif action == "clear_group":
        get_ui_state(window)["group"] = ""
        refresh_manager_panel(window)
    elif action == "toggle_mode":
        cur_mode = window.settings().get(PANEL_MODE_KEY) or "side_panel"
        new_mode = "tab" if cur_mode == "side_panel" else "side_panel"
        toggle_manager_panel(window, force_open=False)
        toggle_manager_panel(window, force_open=True, mode_override=new_mode)
    elif action == "create_global":
        prompt_create_global_project(window)
    elif action == "save_file_set":
        prompt_save_file_set(window)
    elif action == "open_loose":
        window.run_command("rapscallion_projects_open_loose_workspace")
    elif action == "rules":
        prompt_manage_rules(window)
    elif action == "rescan":
        window.run_command("rapscallion_projects_rescan")
    elif action == "save_current_local":
        prompt_create_project(window, default_scope="local")
    elif action == "save_current_global":
        prompt_create_project(window, default_scope="global")
    elif action == "add_current_rule":
        folders = list(window.folders() or [])
        lt = str(args.get("list_type") or "global_whitelist")
        if folders:
            prompt_manage_rules(window, list_type=lt, dirs=[folders[0]])

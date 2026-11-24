import os
import uuid

import sublime
import sublime_plugin

from .notes_manager import (
    DEFAULT_FALLBACK_TEMPLATE,
    SETTINGS_FILE,
    build_token_dict,
    ensure_rule_ids,
    get_safe_rules,
    get_setting,
    get_settings,
    normalize_path,
    render_template_safely,
)


TOKEN_STATUS_HINT = (
    "Tokens: ${folder_name} ${ticket_number} ${date} ${time} ${tac_name} ${user} ${workstation}  |  Ctrl+S Save"
)


def _find_rule_by_id_or_prefix(rules, target_id=None, target_prefix=None):
    if target_id:
        for idx, r in enumerate(rules):
            if r.get("id") == target_id:
                return idx, r
    if target_prefix:
        norm_target = normalize_path(target_prefix)
        for idx, r in enumerate(rules):
            if normalize_path(r.get("path_prefix", "")) == norm_target:
                return idx, r
    return None, None


class EditRapscallionTemplateCommand(sublime_plugin.WindowCommand):
    """Interactive manager for the default template and per-path CRUD rules."""

    def run(self):
        settings = get_settings()
        rules = get_safe_rules(settings)
        if ensure_rule_ids(rules):
            settings.set("notes_path_rules", rules)
            sublime.save_settings(SETTINGS_FILE)

        default_sub = str(get_setting("notes_subfolder", ".sublime") or "").strip()
        default_fn = str(get_setting("notes_default_filename", ".notes.md") or ".notes.md").strip()
        default_tmpl = get_setting("notes_default_template", DEFAULT_FALLBACK_TEMPLATE) or DEFAULT_FALLBACK_TEMPLATE

        self.options = [
            {
                "action": "edit_default",
                "type": "default",
                "title": "Default Template",
                "desc": f"Global fallback ({os.path.join(default_sub, default_fn) if default_sub else default_fn})",
                "template": default_tmpl,
            },
            {
                "action": "create",
                "title": "[+] Add New Path Rule",
                "desc": "Bind a directory path to a custom filename, subfolder, and template",
            },
        ]

        for idx, rule in enumerate(rules):
            prefix = rule.get("path_prefix", f"Rule #{idx + 1}")
            fn = str(rule.get("filename") or default_fn).strip()
            sub = str(rule.get("subfolder") if "subfolder" in rule else default_sub).strip()
            rel_path = f"{sub}/{fn}" if sub else fn
            self.options.append({
                "action": "rule_menu",
                "type": "rule",
                "rule_id": rule.get("id"),
                "path_prefix": prefix,
                "title": f"Rule: {prefix}",
                "desc": f"Note target: {rel_path}",
                "template": rule.get("template") or default_tmpl,
            })

        panel_items = [[opt["title"], opt["desc"]] for opt in self.options]
        self.window.show_quick_panel(panel_items, self.on_select)

    def on_select(self, index):
        if index < 0:
            return
        selected = self.options[index]

        if selected["action"] == "create":
            self.prompt_for_new_path()
        elif selected["action"] == "edit_default":
            self.open_template_buffer(selected)
        elif selected["action"] == "rule_menu":
            self.open_rule_crud_menu(selected)

    def open_rule_crud_menu(self, rule_opt):
        actions = [
            ["Edit Rule Template", "Open interactive Markdown template buffer"],
            ["Preview Rendered Template", "Preview substituted tokens using current workspace folder"],
            ["Edit Path Prefix", f"Current: {rule_opt['path_prefix']}"],
            ["Edit Filename", "Change target note filename for this rule"],
            ["Edit Subfolder", "Change subfolder (blank for folder root)"],
            ["Delete Rule", f"Remove path rule '{rule_opt['path_prefix']}'"],
        ]

        def _on_action(idx):
            if idx < 0:
                return
            if idx == 0:
                self.open_template_buffer(rule_opt)
            elif idx == 1:
                self.preview_rule_template(rule_opt)
            elif idx == 2:
                self.edit_rule_field(rule_opt, "path_prefix", "New Path Prefix:")
            elif idx == 3:
                self.edit_rule_field(rule_opt, "filename", "Note Filename:")
            elif idx == 4:
                self.edit_rule_field(rule_opt, "subfolder", "Note Subfolder (leave blank for root):")
            elif idx == 5:
                self.delete_rule(rule_opt)

        self.window.show_quick_panel(actions, _on_action)

    def preview_rule_template(self, rule_opt):
        folders = self.window.folders() or []
        sample_folder = folders[0] if folders else rule_opt["path_prefix"]
        tokens = build_token_dict(sample_folder)
        rendered = render_template_safely(rule_opt["template"], tokens)
        pv = self.window.new_file()
        pv.set_name(f"Preview: {rule_opt['title']}")
        pv.set_scratch(True)
        syntax = sublime.find_syntax_by_name("Markdown")
        if syntax:
            pv.assign_syntax(syntax[0])
        pv.run_command("append", {"characters": rendered})
        pv.set_read_only(True)

    def edit_rule_field(self, rule_opt, field, prompt):
        settings = get_settings()
        rules = get_safe_rules(settings)
        _, rule = _find_rule_by_id_or_prefix(rules, rule_opt.get("rule_id"), rule_opt.get("path_prefix"))
        if not rule:
            return
        initial = str(rule.get(field, "") or "")

        def _on_done(val):
            cleaned = val.strip()
            if field == "path_prefix":
                if not cleaned:
                    return
                new_norm = normalize_path(cleaned)
                for other in rules:
                    if other is not rule and normalize_path(other.get("path_prefix", "")) == new_norm:
                        sublime.error_message(f"[RapscallionNotes] A rule already exists for:\n{cleaned}")
                        return
            elif field == "filename" and not cleaned:
                return

            rule[field] = cleaned
            settings.set("notes_path_rules", rules)
            sublime.save_settings(SETTINGS_FILE)
            sublime.status_message(f"[RapscallionNotes] Updated rule {field}.")

        self.window.show_input_panel(prompt, initial, _on_done, None, None)

    def delete_rule(self, rule_opt):
        if not sublime.ok_cancel_dialog(f"Delete rule for '{rule_opt['path_prefix']}'?", "Delete Rule"):
            return
        settings = get_settings()
        rules = get_safe_rules(settings)
        idx, _ = _find_rule_by_id_or_prefix(rules, rule_opt.get("rule_id"), rule_opt.get("path_prefix"))
        if idx is not None:
            rules.pop(idx)
            settings.set("notes_path_rules", rules)
            sublime.save_settings(SETTINGS_FILE)
            sublime.status_message(f"[RapscallionNotes] Deleted rule '{rule_opt['path_prefix']}'.")

    def prompt_for_new_path(self):
        folders = self.window.folders()
        initial_path = folders[0] if folders else ""
        self.window.show_input_panel(
            "Folder Path Prefix (e.g. C:\\Projects or /work):",
            initial_path,
            self.on_path_entered,
            None,
            None,
        )

    def on_path_entered(self, path):
        path = path.strip()
        if not path:
            return
        rules = get_safe_rules()
        norm_new = normalize_path(path)
        for existing in rules:
            if normalize_path(existing.get("path_prefix", "")) == norm_new:
                sublime.error_message(f"[RapscallionNotes] A rule already exists for path:\n{path}")
                return

        self._new_rule_path = path
        default_fn = str(get_setting("notes_default_filename", ".notes.md") or ".notes.md").strip()

        self.window.show_input_panel(
            "Note Filename (e.g. .notes.md, NOTES.md):",
            default_fn,
            self.on_filename_entered,
            None,
            None,
        )

    def on_filename_entered(self, filename):
        default_fn = str(get_setting("notes_default_filename", ".notes.md") or ".notes.md").strip()
        self._new_rule_filename = filename.strip() or default_fn

        default_sub = str(get_setting("notes_subfolder", ".sublime") or "").strip()
        self.window.show_input_panel(
            "Note Subfolder (e.g. .sublime, docs, or leave blank for folder root):",
            default_sub,
            self.on_subfolder_entered,
            None,
            None,
        )

    def on_subfolder_entered(self, subfolder):
        settings = get_settings()
        rules = get_safe_rules(settings)
        ensure_rule_ids(rules)
        default_tmpl = get_setting("notes_default_template", DEFAULT_FALLBACK_TEMPLATE) or DEFAULT_FALLBACK_TEMPLATE

        new_rule = {
            "id": uuid.uuid4().hex[:12],
            "path_prefix": self._new_rule_path,
            "filename": self._new_rule_filename,
            "subfolder": subfolder.strip(),
            "template": default_tmpl,
        }
        rules.append(new_rule)
        settings.set("notes_path_rules", rules)
        sublime.save_settings(SETTINGS_FILE)

        self.open_template_buffer({
            "type": "rule",
            "rule_id": new_rule["id"],
            "path_prefix": new_rule["path_prefix"],
            "title": f"Rule: {self._new_rule_path}",
            "template": new_rule["template"],
        })

    def open_template_buffer(self, selected):
        target_name = f"Edit Template: {selected['title']}"
        for v in self.window.views():
            if v.settings().get("is_rapscallion_template_buffer"):
                if selected["type"] == "default" and v.settings().get("template_target_type") == "default":
                    self.window.focus_view(v)
                    return
                if (
                    selected["type"] == "rule"
                    and selected.get("rule_id")
                    and v.settings().get("template_target_rule_id") == selected["rule_id"]
                ):
                    self.window.focus_view(v)
                    return

        view = self.window.new_file()
        view.set_name(target_name)
        view.set_scratch(True)

        syntax = sublime.find_syntax_by_name("Markdown")
        if syntax:
            view.assign_syntax(syntax[0])

        view.settings().set("is_rapscallion_template_buffer", True)
        view.settings().set("template_target_type", selected["type"])
        if selected["type"] == "rule":
            view.settings().set("template_target_rule_id", selected.get("rule_id", ""))
            view.settings().set("template_target_prefix", selected.get("path_prefix", ""))

        view.set_status("rapscallion_notes_tokens", TOKEN_STATUS_HINT)
        view.settings().set("rapscallion_template_loading", True)
        view.run_command("append", {"characters": selected["template"]})
        view.settings().erase("rapscallion_template_loading")
        view.set_scratch(True)


class RapscallionNotesEditTemplateCommand(EditRapscallionTemplateCommand):
    """Normalized alias for edit_rapscallion_template."""
    pass


class SaveRapscallionTemplateListener(sublime_plugin.EventListener):
    def commit_template(self, view):
        try:
            settings = get_settings()
            content = view.substr(sublime.Region(0, view.size()))
            target_type = view.settings().get("template_target_type")

            if target_type == "default":
                settings.set("notes_default_template", content)
                sublime.save_settings(SETTINGS_FILE)
                sublime.status_message("[RapscallionNotes] Default template updated.")
                view.set_scratch(True)

            elif target_type == "rule":
                rule_id = view.settings().get("template_target_rule_id")
                rule_prefix = view.settings().get("template_target_prefix")
                rules = get_safe_rules(settings)
                _, target_rule = _find_rule_by_id_or_prefix(rules, rule_id, rule_prefix)
                if target_rule is not None:
                    target_rule["template"] = content
                    settings.set("notes_path_rules", rules)
                    sublime.save_settings(SETTINGS_FILE)
                    sublime.status_message("[RapscallionNotes] Rule template updated.")
                    view.set_scratch(True)
        except Exception as e:
            print(f"[RapscallionNotes] Failed to commit template: {e}")

    def on_modified(self, view):
        try:
            if view.settings().get("is_rapscallion_template_buffer") and not view.settings().get("rapscallion_template_loading"):
                view.set_scratch(False)
        except Exception as e:
            print(f"[RapscallionNotes] Error in on_modified: {e}")

    def on_text_command(self, view, command_name, args):
        try:
            if command_name == "save" and view.settings().get("is_rapscallion_template_buffer"):
                self.commit_template(view)
                return ("noop", None)
        except Exception as e:
            print(f"[RapscallionNotes] Error in on_text_command: {e}")
        return None

    def on_window_command(self, window, command_name, args):
        try:
            if command_name == "save_all":
                for v in window.views():
                    if v.settings().get("is_rapscallion_template_buffer"):
                        self.commit_template(v)
        except Exception as e:
            print(f"[RapscallionNotes] Error in on_window_command: {e}")
        return None

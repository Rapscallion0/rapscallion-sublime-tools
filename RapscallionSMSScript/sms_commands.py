"""Interactive authoring commands for RapscallionSMSScript."""

import re

try:
    import sublime
    import sublime_plugin
except ImportError:
    sublime = None
    sublime_plugin = None

try:
    from . import sms_registry
    from . import sms_completions
except ImportError:
    import sms_registry
    import sms_completions


_PREFIX_CYCLE = sms_registry.MACRO_PREFIX_CHARS  # ("@", "®", "©", "Ž")
_TOKEN_NEAR_RE = re.compile(r"([@®©Ž][A-Za-z0-9_]+(?:[+-][A-Za-z0-9_]+)?)")


def evaluate_expression_text(expr):
    """Evaluate a `@D...` token or `@FMT(spec, ...)` spec string for preview/testing."""
    raw = (expr or "").strip()
    if not raw:
        return None
    if raw[0].upper() == "D" and len(raw) >= 3:
        raw = "@" + raw
    decoded_date = sms_registry.decode_dynamic_date_token(raw)
    if decoded_date is not None:
        return {
            "kind": decoded_date["kind"],
            "token": decoded_date["token"],
            "output": sms_registry.evaluate_dynamic_date(decoded_date),
            "decoded": decoded_date,
        }
    decoded_fmt = sms_registry.decode_fmt_spec(raw)
    if decoded_fmt is not None:
        return {
            "kind": decoded_fmt["kind"],
            "token": decoded_fmt["spec"],
            "output": decoded_fmt["description"],
            "decoded": decoded_fmt,
        }
    return None


def cycle_macro_prefix_char(ch):
    """Return the next SMS deferred macro prefix (`@` -> `®` -> `©` -> `Ž` -> `@`)."""
    if ch in _PREFIX_CYCLE:
        return _PREFIX_CYCLE[(_PREFIX_CYCLE.index(ch) + 1) % len(_PREFIX_CYCLE)]
    return ch


if sublime_plugin is not None:

    class SmsTestExpressionCommand(sublime_plugin.WindowCommand):
        """Prompt for an @D... or @FMT spec and show live decoded & computed output."""

        def run(self):
            initial = "@DSWD"
            view = self.window.active_view()
            if view and view.sel():
                sel = view.sel()[0]
                if not sel.empty():
                    initial = view.substr(sel).strip()
                else:
                    line_reg = view.line(sel.begin())
                    line_txt = view.substr(line_reg)
                    col = sel.begin() - line_reg.begin()
                    for m in _TOKEN_NEAR_RE.finditer(line_txt):
                        if m.start() <= col <= m.end():
                            initial = m.group(1)
                            break

            def _on_done(text):
                res = evaluate_expression_text(text)
                if not res:
                    sublime.status_message("[RapscallionSMSScript] Unrecognized expression: {}".format(text))
                    return
                msg = "{} => {}".format(res["token"], res["output"])
                sublime.status_message(msg)
                active = self.window.active_view()
                if active and active.is_valid():
                    import html
                    popup = (
                        "<body style='padding:8px; font-family:system; background:var(--background); color:var(--foreground);'>"
                        "<div><strong><code>{}</code></strong></div>"
                        "<div style='margin-top:4px; color:var(--greenish);'>Output: <code>{}</code></div>"
                        "</body>"
                    ).format(html.escape(res["token"]), html.escape(res["output"]))
                    active.show_popup(popup, max_width=520)

            self.window.show_input_panel("Test SMS Date / FMT Expression:", initial, _on_done, None, None)

    class SmsCycleMacroPrefixCommand(sublime_plugin.TextCommand):
        """Cycle the leading prefix (`@` -> `®` -> `©` -> `Ž` -> `@`) on macro token(s)."""

        def run(self, edit):
            replacements = []
            for region in self.view.sel():
                pt = region.begin()
                line_reg = self.view.line(pt)
                line_text = self.view.substr(line_reg)
                col = pt - line_reg.begin()
                for m in _TOKEN_NEAR_RE.finditer(line_text):
                    if m.start() <= col <= m.end():
                        abs_start = line_reg.begin() + m.start()
                        old_ch = m.group(1)[0]
                        replacements.append((abs_start, cycle_macro_prefix_char(old_ch)))
                        break

            if not replacements:
                sublime.status_message("[RapscallionSMSScript] Place cursor on a macro token to cycle prefix.")
                return

            seen_pts = set()
            for abs_start, new_ch in sorted(replacements, key=lambda x: x[0], reverse=True):
                if abs_start in seen_pts:
                    continue
                seen_pts.add(abs_start)
                self.view.replace(edit, sublime.Region(abs_start, abs_start + 1), new_ch)

    class SmsGotoWizardVarDefinitionCommand(sublime_plugin.TextCommand):
        """Jump from `@WIZGET(VAR)` / `@WIZCLR(VAR)` / `@WIZEXIST(VAR)` to its assignment line."""

        def run(self, edit):
            sel = self.view.sel()
            if not sel:
                return
            pt = sel[0].begin()
            line_reg = self.view.line(pt)
            line_text = self.view.substr(line_reg)
            col = pt - line_reg.begin()

            target_var = None
            for m in re.finditer(r"[@®©Ž]WIZ(?:GET|CLR|EXIST|ISBLANK)\s*\(\s*([A-Za-z0-9_\[\]]+?)\s*\)", line_text, re.IGNORECASE):
                if m.start() <= col <= m.end():
                    target_var = m.group(1).strip()
                    break

            if not target_var and not sel[0].empty():
                target_var = self.view.substr(sel[0]).strip()

            if not target_var:
                sublime.status_message("[RapscallionSMSScript] Place cursor inside @WIZGET(VAR).")
                return

            buf_text = self.view.substr(sublime.Region(0, self.view.size()))
            matches = [
                (var_name, line_no, src_macro)
                for var_name, line_no, src_macro in sms_registry.scan_wizard_variables(buf_text)
                if var_name.upper() == target_var.upper()
            ]
            if not matches:
                sublime.status_message("[RapscallionSMSScript] No definition found for '{}'.".format(target_var))
                return

            def _jump(line_no):
                dest_pt = self.view.text_point(max(0, line_no - 1), 0)
                self.view.sel().clear()
                self.view.sel().add(sublime.Region(dest_pt, dest_pt))
                self.view.show_at_center(dest_pt)

            if len(matches) == 1:
                _jump(matches[0][1])
            else:
                win = self.view.window()
                if not win:
                    _jump(matches[0][1])
                    return
                items = [["{} (Line {})".format(src_m, ln), var_n] for var_n, ln, src_m in matches]
                win.show_quick_panel(items, lambda idx: _jump(matches[idx][1]) if idx >= 0 else None)

    class SmsLintBufferCommand(sublime_plugin.WindowCommand):
        """Lint the active SMS Script view and list findings in a Quick Panel."""

        def run(self):
            view = self.window.active_view()
            if not view or not view.is_valid():
                return
            sms_completions.apply_lint_to_view(view)
            text = view.substr(sublime.Region(0, view.size()))
            findings = sms_registry.lint_sms_script(text)
            if not findings:
                sublime.status_message("[RapscallionSMSScript] No SMS Script lint issues found.")
                return
            items = [["[{}] Line {}".format(sev.upper(), ln), msg] for ln, sev, msg in findings]

            def _on_select(idx):
                if idx < 0:
                    return
                line_no = findings[idx][0]
                pt = view.text_point(max(0, line_no - 1), 0)
                view.sel().clear()
                view.sel().add(sublime.Region(pt, pt))
                view.show_at_center(pt)

            self.window.show_quick_panel(items, _on_select)

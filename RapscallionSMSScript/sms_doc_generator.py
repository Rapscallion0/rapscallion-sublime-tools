import html
import os
import threading

try:
    import sublime
    import sublime_plugin
except ImportError:
    sublime = None
    sublime_plugin = None

try:
    from . import sms_registry
except ImportError:
    import sms_registry


def generate_markdown():
    """Generate full Markdown reference documentation from macros.json."""
    registry = sms_registry.get_registry()
    macros = registry.get("macros", [])
    tables = registry.get("tables", {})

    lines = [
        "# SMS Script Reference",
        "",
        "> Auto-generated from `RapscallionSMSScript/data/macros.json`.",
        "",
        "## Table of Contents",
        "",
    ]

    for macro in macros:
        name = macro.get("name", "")
        anchor = name.lstrip("@").lower()
        lines.append("- [`{}`](#{}) — {}".format(name, anchor, macro.get("summary", "")))

    lines.extend(["", "---", ""])

    for macro in macros:
        name = macro.get("name", "")
        status = macro.get("status", "draft")
        lines.append("## `{}`".format(name))
        lines.append("")
        lines.append("**Family:** `{}` | **Status:** `{}`".format(macro.get("family", ""), status))
        lines.append("")
        lines.append(macro.get("description", ""))
        lines.append("")

        for variant in macro.get("variants", []):
            lines.append("### Signature: `{}`".format(variant.get("signature", "")))
            lines.append("")
            if variant.get("summary"):
                lines.append(variant["summary"])
                lines.append("")
            params = variant.get("params", [])
            if params:
                lines.append("| Parameter | Required | Description |")
                lines.append("| :--- | :---: | :--- |")
                for p in params:
                    req = "Yes" if p.get("required") else "No"
                    lines.append(
                        "| `{}` | {} | {} |".format(
                            p.get("name", ""), req, p.get("description", "")
                        )
                    )
                lines.append("")
            if variant.get("returns"):
                lines.append("**Returns:** {}".format(variant["returns"]))
                lines.append("")

        examples = macro.get("examples", [])
        if examples:
            lines.append("### Examples")
            lines.append("")
            for ex in examples:
                lines.append("- `{}` — {}".format(ex.get("code", ""), ex.get("description", "")))
            lines.append("")

        notes = macro.get("notes", [])
        if notes:
            lines.append("### Notes")
            lines.append("")
            for note in notes:
                lines.append("- {}".format(note))
            lines.append("")

        see_also = macro.get("see_also", [])
        if see_also:
            lines.append("**See also:** {}".format(", ".join("`{}`".format(s) for s in see_also)))
            lines.append("")

        lines.extend(["---", ""])

    # Lookup tables section
    if tables:
        lines.append("## Reference Tables")
        lines.append("")
        table_titles = {
            "date_formats": "Dynamic Date Format Codes (`a`)",
            "date_periods": "Dynamic Date Period Codes (`b`)",
            "date_boundaries": "Dynamic Date Boundary Codes (`c` / `f`)",
            "date_units": "Dynamic Date Arithmetic Units (`d`)",
            "wizdetail_periods": "`@wizdetail` Period Codes (`DETAIL=`)",
            "fmt_codes": "`@fmt` Special & Character Conversion Codes",
            "fmt_patterns": "`@fmt` Pattern Specifiers",
        }
        for key, mapping in tables.items():
            title = table_titles.get(key, key)
            lines.append("### {}".format(title))
            lines.append("")
            lines.append("| Code | Meaning |")
            lines.append("| :--- | :--- |")
            for code, meaning in mapping.items():
                lines.append("| `{}` | {} |".format(code, meaning))
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_html_sheet():
    """Generate an interactive ST4 minihtml reference sheet from macros.json."""
    registry = sms_registry.get_registry()
    macros = registry.get("macros", [])
    tables = registry.get("tables", {})

    toc_links = []
    sections = []
    for idx, macro in enumerate(macros):
        name = macro.get("name", "")
        esc_name = html.escape(name)
        anchor = "macro_{}".format(idx)
        family = html.escape(macro.get("family", ""))
        status = html.escape(macro.get("status", "draft"))
        desc = html.escape(macro.get("description", ""))
        toc_links.append("<a class='toc-pill' href='#{}'><code>{}</code></a>".format(anchor, esc_name))

        variants_html = ""
        for v in macro.get("variants", []):
            sig = html.escape(v.get("signature", ""))
            param_rows = "".join(
                "<div class='param-row'><code>{}</code> <span class='req'>({})</span> — {}</div>".format(
                    html.escape(p.get("name", "")),
                    "Required" if p.get("required") else "Optional",
                    html.escape(p.get("description", "")),
                )
                for p in v.get("params", [])
            )
            ret_html = (
                "<div class='ret'><strong>Returns:</strong> {}</div>".format(html.escape(v["returns"]))
                if v.get("returns")
                else ""
            )
            variants_html += "<div class='variant'><div class='sig'><code>{}</code></div>{}{}</div>".format(
                sig, param_rows, ret_html
            )

        ex_html = ""
        if macro.get("examples"):
            items = "".join(
                "<li><code>{}</code> — {}</li>".format(
                    html.escape(e.get("code", "")), html.escape(e.get("description", ""))
                )
                for e in macro["examples"]
            )
            ex_html = "<h4>Examples</h4><ul>{}</ul>".format(items)

        notes_html = ""
        if macro.get("notes"):
            note_items = "".join("<li>{}</li>".format(html.escape(n)) for n in macro["notes"])
            notes_html = "<h4>Notes</h4><ul>{}</ul>".format(note_items)

        sections.append(
            "<div id='{}' class='card'>"
            "<h2><code>{}</code> <span class='badge'>{}</span> <span class='status'>{}</span></h2>"
            "<p>{}</p>{}{}{}"
            "</div>".format(anchor, esc_name, family, status, desc, variants_html, ex_html, notes_html)
        )

    table_blocks = []
    for key, mapping in tables.items():
        rows = "".join(
            "<div class='param-row'><code>{}</code> — {}</div>".format(
                html.escape(k), html.escape(v)
            )
            for k, v in mapping.items()
        )
        table_blocks.append(
            "<div class='card'><h3>{}</h3>{}</div>".format(
                html.escape(key.replace("_", " ").title()), rows
            )
        )

    return (
        "<html><head><style>"
        "body { font-family: system; background-color: var(--background); color: var(--foreground); padding: 16px; }"
        "h1 { color: var(--bluish); margin-top: 0; }"
        "h4 { color: var(--yellowish); margin: 8px 0 4px 0; }"
        ".toc { margin-bottom: 14px; line-height: 1.9; }"
        ".toc-pill { text-decoration: none; color: var(--bluish); "
        "background-color: color(var(--background) blend(var(--bluish) 85%)); "
        "padding: 2px 6px; border-radius: 3px; margin-right: 6px; }"
        ".card { background-color: color(var(--background) blend(var(--foreground) 94%)); "
        "border-radius: 6px; padding: 12px 16px; margin-bottom: 14px; }"
        ".badge { background-color: color(var(--background) blend(var(--bluish) 80%)); color: var(--bluish); "
        "padding: 2px 8px; border-radius: 4px; font-size: 0.8rem; }"
        ".status { background-color: color(var(--background) blend(var(--yellowish) 80%)); color: var(--yellowish); "
        "padding: 2px 8px; border-radius: 4px; font-size: 0.8rem; }"
        ".sig { margin: 8px 0 4px 0; font-size: 1.02rem; color: var(--greenish); }"
        ".param-row { margin: 3px 0 3px 10px; padding: 2px 0; }"
        ".req { color: color(var(--foreground) alpha(0.65)); font-size: 0.85em; }"
        ".ret { margin: 4px 0 6px 10px; font-size: 0.9em; color: var(--cyanish); }"
        "</style></head><body>"
        "<h1>SMS Script Reference</h1>"
        "<div class='toc'>" + "".join(toc_links) + "</div>"
        + "".join(sections)
        + "".join(table_blocks)
        + "</body></html>"
    )


def write_markdown_docs(base_dir):
    """Write Markdown docs to docs/ and docs/wiki/ under base_dir."""
    content = generate_markdown()
    rel_paths = [
        sms_registry.get_setting("docs_output_path", "docs/sms-script-reference.md"),
        sms_registry.get_setting("wiki_output_path", "docs/wiki/SMS-Script-Reference.md"),
    ]
    written = []
    for rel in rel_paths:
        target = rel if os.path.isabs(rel) else os.path.join(base_dir, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(content)
        written.append(target)
    return written


def _find_existing_doc_sheet(window):
    sheet_id = window.settings().get("sms_script_docs_sheet_id")
    if sheet_id:
        for sheet in window.sheets():
            if isinstance(sheet, sublime.HtmlSheet) and sheet.id() == sheet_id:
                return sheet
    return None


if sublime_plugin is not None:

    class SmsShowDocsCommand(sublime_plugin.WindowCommand):
        """Open or refresh the SMS Script HTML reference sheet (reusing existing sheet tab)."""

        def run(self):
            html_content = generate_html_sheet()
            existing = _find_existing_doc_sheet(self.window)
            if existing is not None:
                existing.set_contents(html_content)
                self.window.focus_sheet(existing)
                return
            sheet = self.window.new_html_sheet("SMS Script Reference", html_content)
            self.window.settings().set("sms_script_docs_sheet_id", sheet.id())

    class SmsGenerateDocsCommand(sublime_plugin.WindowCommand):
        """Generate Markdown SMS Script documentation into the workspace off the UI thread."""

        def run(self):
            folders = self.window.folders()
            pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            base_dir = folders[0] if folders else (pkg_parent if os.path.isdir(pkg_parent) else "")
            if not base_dir or not os.path.isdir(base_dir):
                sublime.error_message("[RapscallionSMSScript] Open a project folder first to write docs.")
                return

            if not folders:
                ok = sublime.ok_cancel_dialog(
                    "No folder is open. Generate SMS Script docs under:\n{}".format(base_dir),
                    "Generate",
                )
                if not ok:
                    return

            def _worker():
                try:
                    written = write_markdown_docs(base_dir)
                    sublime.set_timeout(
                        lambda: sublime.status_message(
                            "[RapscallionSMSScript] Generated {} doc file(s)".format(len(written))
                        ),
                        0,
                    )
                except Exception as exc:
                    err = str(exc)
                    sublime.set_timeout(
                        lambda: sublime.error_message("[RapscallionSMSScript] Doc generation failed:\n{}".format(err)),
                        0,
                    )

            threading.Thread(target=_worker, daemon=True).start()

    class SmsToggleViewCommand(sublime_plugin.TextCommand):
        """Toggle SMS Script IntelliSense explicitly on the active view."""

        def run(self, edit):
            current = sms_registry.is_sms_view(self.view)
            new_state = not current
            self.view.settings().set("sms_script_enabled", new_state)
            if new_state:
                self.view.set_status("sms_script_status", "SMS Script")
            else:
                self.view.erase_status("sms_script_status")
                self.view.erase_regions("sms_script_lint")
                self.view.settings().erase("sms_script_lint_msgs")
            sublime.status_message(
                "SMS Script IntelliSense {}".format("enabled" if new_state else "disabled")
            )


if __name__ == "__main__":
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in write_markdown_docs(repo_root):
        print("Wrote:", path)

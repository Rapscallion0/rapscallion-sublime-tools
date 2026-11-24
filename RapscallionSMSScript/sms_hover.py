import html
import re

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


_TOKEN_SCAN_RE = re.compile(r"(?<![A-Za-z0-9_.])[@®©Ž][A-Za-z0-9_]+(?:[+-][A-Za-z0-9_]+)?")
_FMT_CALL_SPEC_RE = re.compile(r"([@®©Ž]FMT)\s*\(\s*(['\"]?[^,\)\s'\"]+['\"]?)", re.IGNORECASE)
_DATE_CALL_HEAD_RE = re.compile(r"([@®©Ž]DATE)\s*\(", re.IGNORECASE)


def extract_token_at_offset(line_text, col):
    """Return the @/®/©/Ž macro token covering column index `col`, or None."""
    if not line_text or col < 0 or col > len(line_text):
        return None
    for match in _TOKEN_SCAN_RE.finditer(line_text):
        if match.start() <= col <= match.end():
            return match.group(0)
    return None


def _find_date_second_arg_spans(line_text):
    """
    Yield `(start_col, end_col, spec_text)` for the 2nd argument of `@DATE(arg1, spec)`
    while tolerating nested parentheses like `@DATE(@FMT(DWDD, @WIZGET(D)), DXDF)`.
    """
    n = len(line_text)
    for m in _DATE_CALL_HEAD_RE.finditer(line_text):
        open_idx = m.end() - 1
        depth = 1
        in_quote = None
        i = open_idx + 1
        first_comma = -1
        while i < n and depth > 0:
            ch = line_text[i]
            if in_quote is not None:
                if ch == in_quote:
                    in_quote = None
            else:
                if ch in ("'", '"'):
                    in_quote = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                elif ch == "," and depth == 1 and first_comma == -1:
                    first_comma = i
            i += 1

        if first_comma != -1:
            raw_arg2 = line_text[first_comma + 1:i]
            lead_ws = len(raw_arg2) - len(raw_arg2.lstrip())
            stripped = raw_arg2.strip().strip("'\"")
            if stripped and stripped[0].upper() == "D":
                token_start = first_comma + 1 + lead_ws
                if raw_arg2.lstrip()[:1] in ("'", '"'):
                    token_start += 1
                token_end = token_start + len(stripped)
                yield token_start, token_end, stripped


def _render_kv_rows_html(rows):
    return "".join(
        "<div class='kv-row'><span class='lbl'>{}:</span> <span class='val'>{}</span></div>".format(
            html.escape(k), html.escape(v)
        )
        for k, v in rows
    )


def render_fmt_spec_html(decoded_spec):
    """Render minihtml for a decoded @FMT first-argument format specifier."""
    spec = html.escape(decoded_spec["spec"])
    cat = html.escape(decoded_spec["category"])
    desc = html.escape(decoded_spec["description"])
    extra_html = ""
    if decoded_spec.get("date_info"):
        d = decoded_spec["date_info"]
        rows = [
            ("Source Format (a)", "{} - {}".format(d["format_code"], d["format_desc"])),
            ("Period (b)", "{} - {}".format(d["period_code"], d["period_desc"])),
            ("Boundary (c)", "{} - {}".format(d["boundary_code"], d["boundary_desc"])),
        ]
        if d.get("offset_desc"):
            rows.append(("Offset", "{} ({})".format(d["offset"], d["offset_desc"])))
        extra_html = "<div class='kv-box'>{}</div>".format(_render_kv_rows_html(rows))

    return _wrap_popup_html(
        "<div class='hdr'><code>@FMT({}, ...)</code> <span class='badge'>{}</span></div>"
        "<div class='desc'>{}</div>"
        "{}"
        "<div class='ftr'><a href='action:open_docs'>Open SMS Script Reference</a></div>".format(
            spec, cat, desc, extra_html
        )
    )


def render_dynamic_date_html(decoded, display_token=None, ref_date=None):
    """Render minihtml for a live-decoded @Dabc or @Dabcdef token with example output."""
    rows = [
        ("Format (a)", "{} - {}".format(decoded["format_code"], decoded["format_desc"])),
        ("Period (b)", "{} - {}".format(decoded["period_code"], decoded["period_desc"])),
    ]
    if decoded["kind"] == "@Dabc":
        rows.append(("Boundary (c)", "{} - {}".format(decoded["boundary_code"], decoded["boundary_desc"])))
        if decoded.get("offset_desc"):
            rows.append(("Offset", "{} ({})".format(decoded["offset"], decoded["offset_desc"])))
    else:
        rows.append(("Operation (c)", "+" if decoded["sign"] == "+" else "- (subtract)"))
        rows.append(("Unit (d)", "{} - {}".format(decoded["unit_code"], decoded["unit_desc"])))
        rows.append(("Count (e)", str(decoded["count"])))
        rows.append(("Boundary (f)", "{} - {}".format(decoded["boundary_code"], decoded["boundary_desc"])))

    example_out = sms_registry.evaluate_dynamic_date(decoded, ref_date=ref_date)
    if example_out:
        rows.append(("Example Output", example_out))

    title_tok = display_token if display_token is not None else decoded["token"]
    return _wrap_popup_html(
        "<div class='hdr'><code>{}</code> <span class='badge'>{}</span></div>"
        "<div class='kv-box'>{}</div>"
        "<div class='ftr'><a href='action:open_docs'>Open SMS Script Reference</a></div>".format(
            html.escape(title_tok),
            html.escape(decoded["kind"]),
            _render_kv_rows_html(rows),
        )
    )


def render_macro_html(macro):
    """Render minihtml for a standard macro definition from macros.json."""
    name = html.escape(macro.get("name", ""))
    family = html.escape(macro.get("family", ""))
    summary = html.escape(macro.get("summary", ""))
    description = html.escape(macro.get("description", ""))

    variants_html = ""
    for variant in macro.get("variants", []):
        sig = html.escape(variant.get("signature", ""))
        v_sum = variant.get("summary", "")
        v_sum_html = "<div class='desc'>{}</div>".format(html.escape(v_sum)) if v_sum else ""
        params_html = ""
        for p in variant.get("params", []):
            req = "required" if p.get("required") else "optional"
            params_html += "<li><code>{}</code> <em>({})</em>: {}</li>".format(
                html.escape(p.get("name", "")),
                req,
                html.escape(p.get("description", "")),
            )
        if params_html:
            params_html = "<ul class='params'>{}</ul>".format(params_html)
        variants_html += "<div class='sig'><code>{}</code>{}{}</div>".format(sig, v_sum_html, params_html)

    examples_html = ""
    examples = macro.get("examples", [])
    if examples:
        ex_items = "".join(
            "<li><code>{}</code> - {}</li>".format(
                html.escape(ex.get("code", "")),
                html.escape(ex.get("description", "")),
            )
            for ex in examples
        )
        examples_html = "<div class='sec'>Examples</div><ul class='params'>{}</ul>".format(ex_items)

    return _wrap_popup_html(
        "<div class='hdr'><code>{}</code> <span class='badge'>{}</span></div>"
        "<div class='sum'>{}</div>"
        "<div class='desc'>{}</div>"
        "{}{}"
        "<div class='ftr'><a href='action:open_docs'>Open SMS Script Reference</a></div>".format(
            name, family, summary, description, variants_html, examples_html
        )
    )


def _wrap_popup_html(body, lint_msgs=None):
    lint_html = ""
    if lint_msgs:
        items = "".join("<li>{}</li>".format(html.escape(m)) for m in lint_msgs)
        lint_html = "<div class='lint-box'><strong>Lint Notice:</strong><ul>{}</ul></div>".format(items)

    return (
        "<body id='rapscallion-sms-hover'>"
        "<style>"
        "body { font-family: system; margin: 0; padding: 8px 10px; "
        "background-color: var(--background); color: var(--foreground); font-size: 0.95rem; }"
        ".hdr { margin-bottom: 6px; font-weight: bold; }"
        ".hdr code { color: var(--bluish); font-size: 1.05rem; }"
        ".badge { background-color: color(var(--background) blend(var(--bluish) 78%)); "
        "color: var(--bluish); padding: 1px 6px; border-radius: 3px; font-size: 0.8rem; margin-left: 6px; }"
        ".sum { margin-bottom: 4px; font-weight: bold; }"
        ".desc { margin-bottom: 8px; color: color(var(--foreground) alpha(0.88)); }"
        ".sig { margin-bottom: 6px; padding: 4px 6px; "
        "background-color: color(var(--background) blend(var(--foreground) 93%)); border-radius: 3px; }"
        ".sec { font-weight: bold; margin-top: 6px; margin-bottom: 2px; color: var(--yellowish); }"
        ".params { margin: 4px 0 4px 16px; padding: 0; }"
        ".params li { margin-bottom: 2px; }"
        ".kv-box { margin: 4px 0; }"
        ".kv-row { margin: 2px 0; }"
        ".lbl { color: var(--yellowish); font-weight: bold; }"
        ".val { color: var(--foreground); }"
        ".lint-box { margin-top: 6px; padding: 4px 8px; border-left: 3px solid var(--yellowish); "
        "background-color: color(var(--background) blend(var(--yellowish) 88%)); font-size: 0.85rem; }"
        ".lint-box ul { margin: 2px 0 2px 16px; padding: 0; }"
        ".ftr { margin-top: 8px; border-top: 1px solid color(var(--foreground) alpha(0.18)); padding-top: 4px; font-size: 0.85rem; }"
        "a { color: var(--bluish); text-decoration: none; }"
        "</style>"
        + lint_html
        + body
        + "</body>"
    )


def build_hover_html_for_token(token, ref_date=None):
    """Return minihtml string for a token, or None if unknown."""
    if not token:
        return None
    decoded = sms_registry.decode_dynamic_date_token(token)
    if decoded is not None:
        return render_dynamic_date_html(decoded, ref_date=ref_date)
    macro = sms_registry.lookup_macro(token)
    if macro is not None:
        return render_macro_html(macro)
    return None


def build_hover_html_at_offset(line_text, col, ref_date=None):
    """
    Return minihtml string for the token or macro argument at `(line_text, col)`.
    Supports @/®/©/Ž tokens, nested `@DATE(@FMT(...), Dabc)`, and space/quote `@FMT( 'DXDD' , ...)`.
    """
    if not line_text or col < 0 or col > len(line_text):
        return None

    # 1. Check if cursor is on the 1st argument of @FMT(spec, ...)
    for m in _FMT_CALL_SPEC_RE.finditer(line_text):
        if m.start(2) <= col <= m.end(2):
            decoded_spec = sms_registry.decode_fmt_spec(m.group(2))
            if decoded_spec is not None:
                return render_fmt_spec_html(decoded_spec)

    # 2. Check if cursor is on the 2nd argument of @DATE(..., D<a><b><c>) (handles nested calls)
    for start_c, end_c, spec_str in _find_date_second_arg_spans(line_text):
        if start_c <= col <= end_c:
            decoded_date = sms_registry.decode_dynamic_date_token("@" + spec_str)
            if decoded_date is not None:
                return render_dynamic_date_html(
                    decoded_date, display_token=spec_str, ref_date=ref_date
                )

    # 3. Standard @/®/©/Ž macro token lookup
    token = extract_token_at_offset(line_text, col)
    if token:
        return build_hover_html_for_token(token, ref_date=ref_date)
    return None


if sublime_plugin is not None:

    class SmsScriptHoverListener(sublime_plugin.EventListener):
        def on_hover(self, view, point, hover_zone):
            try:
                if hover_zone != sublime.HOVER_TEXT:
                    return
                if not sms_registry.is_sms_view(view):
                    return
                if not sms_registry.get_setting("hover_enabled", True):
                    return

                line_region = view.line(point)
                line_text = view.substr(line_region)
                col = point - line_region.begin()
                line_no = view.rowcol(point)[0] + 1
                lint_map = view.settings().get("sms_script_lint_msgs") or {}
                lint_msgs = lint_map.get(str(line_no), [])

                popup_html = build_hover_html_at_offset(line_text, col)
                if not popup_html and lint_msgs:
                    popup_html = _wrap_popup_html(
                        "<div class='ftr'><a href='action:open_docs'>Open SMS Script Reference</a></div>",
                        lint_msgs=lint_msgs,
                    )
                elif popup_html and lint_msgs:
                    items = "".join("<li>{}</li>".format(html.escape(m)) for m in lint_msgs)
                    lint_div = "<div class='lint-box'><strong>Lint Notice:</strong><ul>{}</ul></div>".format(items)
                    popup_html = popup_html.replace("</style>", "</style>" + lint_div, 1)

                if not popup_html:
                    return

                def _on_navigate(href):
                    if href == "action:open_docs":
                        win = view.window()
                        if win:
                            win.run_command("sms_show_docs")

                view.show_popup(
                    popup_html,
                    flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
                    location=point,
                    max_width=640,
                    on_navigate=_on_navigate,
                )
            except Exception as exc:
                print("[RapscallionSMSScript] Error in on_hover: {}".format(exc))

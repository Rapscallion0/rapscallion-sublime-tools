import re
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


_AT_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.])([@®©Ž][A-Za-z0-9_+-]*)$")
_CALL_AT_POS_RE = re.compile(r"([@®©Ž])([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_CSS_AT_KEYWORDS = (
    "@media",
    "@import",
    "@keyframes",
    "@font-face",
    "@supports",
    "@charset",
    "@page",
    "@namespace",
    "@layer",
    "@container",
)

_LINT_LOCK = threading.Lock()
_LINT_TIMERS = {}
_LAST_VIEW_SIZES = {}


def extract_at_token_prefix(line_before_cursor):
    """Return the @token prefix immediately before the cursor, or None."""
    if not line_before_cursor:
        return None
    match = _AT_TOKEN_RE.search(line_before_cursor)
    if match:
        return match.group(1)
    return None


def extract_macro_call_context(text_before_cursor):
    """
    If the cursor is inside an unclosed @MACRO(...) call, return
    `(macro_name, arg_index, current_arg_text)`. Otherwise return `None`.

    Parses forward so unclosed quotes, nested macro calls, and multi-line SQL
    statements (e.g. CAST(x AS CHAR(10))) resolve accurately.
    """
    if not text_before_cursor:
        return None

    stack = []
    n = len(text_before_cursor)
    i = 0

    while i < n:
        ch = text_before_cursor[i]
        if ch in sms_registry.MACRO_PREFIX_CHARS:
            m = _CALL_AT_POS_RE.match(text_before_cursor, i)
            if m:
                stack.append({
                    "name": m.group(2),
                    "arg_idx": 0,
                    "arg_start": m.end(),
                    "paren_depth": 0,
                    "quote": None,
                })
                i = m.end()
                continue

        if stack:
            top = stack[-1]
            q = top["quote"]
            if q is not None:
                if ch == q:
                    # Handle SQL escaped '' inside single quotes
                    if i + 1 < n and text_before_cursor[i + 1] == q:
                        i += 2
                        continue
                    top["quote"] = None
            else:
                if ch in ("'", '"'):
                    top["quote"] = ch
                elif ch == "(":
                    top["paren_depth"] += 1
                elif ch == ")":
                    if top["paren_depth"] > 0:
                        top["paren_depth"] -= 1
                    else:
                        stack.pop()
                elif ch == "," and top["paren_depth"] == 0:
                    top["arg_idx"] += 1
                    top["arg_start"] = i + 1
        i += 1

    if not stack:
        return None

    top = stack[-1]
    current_arg = text_before_cursor[top["arg_start"]:].lstrip()
    return top["name"], top["arg_idx"], current_arg


def trim_completion_for_sublime(contents, full_segment, sublime_prefix):
    """
    Prevent prefix duplication after Sublime word-separator characters
    (`-`, `+`, `$`, `#`, `%`, `!`, `=`).

    `full_segment` is the token or argument substring before the cursor
    (without leading `@`), while `sublime_prefix` is the partial word ST4
    will overwrite. Characters in `full_segment` ahead of `sublime_prefix`
    remain in the buffer and must be stripped from `contents` if present.
    """
    if not contents or not full_segment:
        return contents
    keep_len = len(full_segment) - len(sublime_prefix or "")
    if keep_len <= 0:
        return contents
    kept = full_segment[:keep_len]

    # Snippet literals escape '$' as '\$'; unwrap when comparing leading currency separator
    if kept.startswith("$") and contents.startswith("\\$"):
        remainder = contents[2:]
        if keep_len > 1 and remainder.upper().startswith(kept[1:].upper()):
            return remainder[keep_len - 1:]
        return remainder

    if contents.upper().startswith(kept.upper()):
        return contents[keep_len:]
    return contents


def _build_dynamic_date_positional_items(d_body, include_at=False, prefix_char="@"):
    """
    Build positional completions for a D<a><b><c>[+/-...] body (without '@').
    `d_body` starts with 'D' or 'd' (e.g. 'D', 'DS', 'DSW', 'DSM-M1').
    """
    tables = sms_registry.get_tables()
    formats = tables.get("date_formats", {})
    periods = tables.get("date_periods", {})
    boundaries = tables.get("date_boundaries", {})
    units = tables.get("date_units", {})

    upper_body = d_body.upper()
    if not upper_body.startswith("D"):
        return []

    at_prefix = (prefix_char or "@") if include_at else ""
    suffix = upper_body[1:]  # characters after D
    items = []

    if len(suffix) == 0:
        # Position a: format code
        for code, desc in formats.items():
            items.append({
                "trigger": "{}D{} - {}".format(at_prefix, code, desc),
                "contents": "{}D{}".format(at_prefix, code),
                "annotation": "Format (a)",
                "details": "Date format: {}".format(desc),
                "kind": "snippet",
            })
        return items

    if suffix[0] not in formats:
        return []

    if len(suffix) == 1:
        # Position b: period code
        for code, desc in periods.items():
            items.append({
                "trigger": "{}{} - {}".format(at_prefix, upper_body + code, desc),
                "contents": "{}{}".format(at_prefix, upper_body + code),
                "annotation": "Period (b)",
                "details": "Reference period: {}".format(desc),
                "kind": "snippet",
            })
    elif len(suffix) == 2 and suffix[1] in periods:
        # Position c: boundary (D/F) or +/- arithmetic
        for code, desc in boundaries.items():
            items.append({
                "trigger": "{}{} - Boundary: {}".format(at_prefix, upper_body + code, desc),
                "contents": "{}{}".format(at_prefix, upper_body + code),
                "annotation": "Boundary (c)",
                "details": "Boundary: {}".format(desc),
                "kind": "snippet",
            })
        items.append({
            "trigger": "{}{}+ - Add period".format(at_prefix, upper_body),
            "contents": "{}{}+".format(at_prefix, upper_body),
            "annotation": "Add (c)",
            "details": "Add days/weeks/months/years",
            "kind": "snippet",
        })
        items.append({
            "trigger": "{}{}- - Subtract period".format(at_prefix, upper_body),
            "contents": "{}{}-".format(at_prefix, upper_body),
            "annotation": "Subtract (c)",
            "details": "Subtract days/weeks/months/years",
            "kind": "snippet",
        })
    elif len(suffix) == 3 and suffix[1] in periods and suffix[2] in boundaries:
        # @DSWD -> offer day offset signs
        for sign_ch, desc in (("+", "Add N days"), ("-", "Subtract N days")):
            items.append({
                "trigger": "{}{}{} - {}".format(at_prefix, upper_body, sign_ch, desc),
                "contents": "{}{}{}".format(at_prefix, upper_body, sign_ch),
                "annotation": "Offset",
                "details": desc,
                "kind": "snippet",
            })
    elif len(suffix) >= 4 and suffix[1] in periods and suffix[2] in boundaries and suffix[3] in ("+", "-"):
        # @DSWD+ / @DSWD- -> suggest common 3-digit day offsets
        typed_digits = suffix[4:]
        if not typed_digits or typed_digits.isdigit():
            for off in ("001", "007", "014", "030"):
                if not typed_digits or off.startswith(typed_digits):
                    full_tok = upper_body[:5] + off
                    items.append({
                        "trigger": "{}{} - {} day(s)".format(at_prefix, full_tok, suffix[3] + str(int(off))),
                        "contents": "{}{}".format(at_prefix, full_tok),
                        "annotation": "Day Offset",
                        "details": "Offset by {}{} day(s)".format(suffix[3], int(off)),
                        "kind": "snippet",
                    })
    elif len(suffix) >= 3 and suffix[1] in periods and suffix[2] in ("+", "-"):
        # Extended @Dabcdef: suggest period unit (d) if no unit yet, or boundary (f) after digits
        rest = suffix[3:]
        if rest and rest[0] in units and len(rest) > 1 and rest[1:].isdigit():
            for code, desc in boundaries.items():
                items.append({
                    "trigger": "{}{} - {}".format(at_prefix, upper_body + code, desc),
                    "contents": "{}{}".format(at_prefix, upper_body + code),
                    "annotation": "Boundary (f)",
                    "details": "Final boundary: {}".format(desc),
                    "kind": "snippet",
                })
        elif not rest:
            for code, desc in units.items():
                items.append({
                    "trigger": "{}{} - Period: {}".format(at_prefix, upper_body + code, desc),
                    "contents": "{}{}".format(at_prefix, upper_body + code),
                    "annotation": "Period (d)",
                    "details": "Arithmetic period: {}".format(desc),
                    "kind": "snippet",
                })

    return items


def build_completions_for_token(token_prefix, include_at=False):
    """
    Build completion dicts for a `@token`, `®token`, `©token`, or `Žtoken` prefix.
    Set `include_at=True` when Sublime's `prefix` includes the leading prefix symbol
    (so `@`, `®`, `©`, or `Ž` is preserved instead of stripped on insertion).
    """
    if not token_prefix or token_prefix[0] not in sms_registry.MACRO_PREFIX_CHARS:
        return []

    lead_char = token_prefix[0]
    normalized_prefix = "@" + token_prefix[1:]
    upper = normalized_prefix.upper()
    lower = normalized_prefix.lower()

    # Ignore CSS at-rules when fully or specifically matching them
    if len(lower) >= 4 and any(css_kw.startswith(lower) for css_kw in _CSS_AT_KEYWORDS):
        # Only skip if it does not match any real SMS macro
        if not any(
            n.lower().startswith(lower)
            for m in sms_registry.get_all_macros()
            for n in ([m.get("name", "")] + m.get("aliases", []))
        ):
            return []

    items = []

    # 1. Contextual positional completions for @D... dynamic date tokens
    # Only engage if character after @D is either empty (@D) or a valid date format code
    # AND does not match non-date macros like @DATE or @DBSELECT
    formats = sms_registry.get_tables().get("date_formats", {})
    if upper.startswith("@D") and not upper.startswith("@DA") and not upper.startswith("@DB") and not upper.startswith("@DE"):
        body_after_d = upper[2:]
        if not body_after_d or body_after_d[0] in formats:
            items.extend(
                _build_dynamic_date_positional_items(
                    token_prefix[1:], include_at=include_at, prefix_char=lead_char
                )
            )
            if len(token_prefix) >= 3:
                return items

    # 2. Macro-level completions from registry
    for macro in sms_registry.get_all_macros():
        name = macro.get("name", "")
        summary = macro.get("summary", "")
        variants = macro.get("variants", [])

        names_to_check = [name] + macro.get("aliases", [])
        if normalized_prefix == "@" or any(
            n.lower().startswith(lower) for n in names_to_check
        ):
            for variant in variants:
                snippet = variant.get("snippet", name)
                sig = variant.get("signature", name)
                raw_snippet = snippet[1:] if snippet and snippet[0] in sms_registry.MACRO_PREFIX_CHARS else snippet
                raw_sig = sig[1:] if sig and sig[0] in sms_registry.MACRO_PREFIX_CHARS else sig
                if include_at:
                    contents = lead_char + raw_snippet
                    trigger = lead_char + raw_sig
                else:
                    contents = raw_snippet
                    trigger = raw_sig
                items.append({
                    "trigger": trigger,
                    "contents": contents,
                    "annotation": variant.get("annotation") or macro.get("family", "SMS"),
                    "details": variant.get("summary") or summary,
                    "kind": "function",
                })

    return items


_FMT_PATTERN_COMPLETIONS = [
    ("D", "D<a><b><c> - Convert non-SQL source date to SQL date (e.g. DXDD, DWDD)", "D", "Date Format"),
    ("$", "$<w>:<d> - Currency amount (Windows setting, space-padded)", "\\$${1:10}:${2:2}", "Numeric"),
    ("#", "#<w>:<d> - Quantity (space-padded)", "#${1:10}:${2:2}", "Numeric"),
    ("%", "%<w>:<d> - Percentage (space-padded)", "%${1:10}:${2:2}", "Numeric"),
    ("!", "!<c>:<w>:<d> - Quantity padded with custom char", "!${1:*}:${2:10}:${3:0}", "Numeric"),
    ("L", "L<n> - First <n> characters from the left", "L${1:20}", "String"),
    ("R", "R<n> - Last <n> characters from the right", "R${1:10}", "String"),
    ("C", "C<n> - Center string in <n> characters", "C${1:20}", "String"),
    ("S", "S<start>:<len> - Substring from <start> for <len> chars", "S${1:2}:${2:6}", "String"),
    ("M", "M<1..4>:<len> - Word-wrap multiline label (line 1..4)", "M${1:1}:${2:20}", "Multi-Line"),
    ("L", "L<1..4>:<len> - Left-justified word-wrap multiline (line 1..4)", "L${1:1}:${2:20}", "Multi-Line"),
    ("R", "R<1..4>:<len> - Right-justified word-wrap multiline (line 1..4)", "R${1:1}:${2:20}", "Multi-Line"),
    ("C", "C<1..4>:<len> - Center-justified word-wrap multiline (line 1..4)", "C${1:1}:${2:20}", "Multi-Line"),
]


def _build_fmt_first_arg_completions(arg):
    """Build contextual completions for the first argument of @FMT(spec, ...)."""
    arg_clean = arg.lstrip("'\"")
    arg_upper = arg_clean.upper()

    if arg_upper.startswith("D"):
        date_items = _build_dynamic_date_positional_items(arg_clean, include_at=False, prefix_char="")
        if date_items:
            return date_items

    items = []
    for prefix_key, trigger, contents, category in _FMT_PATTERN_COMPLETIONS:
        if not arg_upper or prefix_key.startswith(arg_upper):
            items.append({
                "trigger": trigger,
                "contents": contents,
                "annotation": category,
                "details": trigger,
                "kind": "snippet",
            })

    fmt_codes = sms_registry.get_tables().get("fmt_codes", {})
    for code, desc in fmt_codes.items():
        if not arg_upper or code.upper().startswith(arg_upper):
            items.append({
                "trigger": "{} - {}".format(code, desc),
                "contents": code,
                "annotation": "FMT Code",
                "details": desc,
                "kind": "snippet",
            })

    return items


def build_completions_for_call_arg(macro_name, arg_index, current_arg, buffer_text=None):
    """
    Build completions when the cursor is inside `@MACRO(arg0, arg1, ...)`.
    Returns a list of completion dicts (or empty list).
    """
    macro_upper = (macro_name or "").upper()
    arg = current_arg.strip()
    arg_upper = arg.upper()

    if macro_upper == "FMT" and arg_index == 0:
        return _build_fmt_first_arg_completions(arg)

    if macro_upper == "DATE" and arg_index == 1:
        arg_clean = arg.lstrip("'\"")
        if not arg_clean:
            return [{
                "trigger": "D<a><b><c> - Dynamic date format (e.g. DXDF, DIDF)",
                "contents": "D",
                "annotation": "Format",
                "details": "Start a D<a><b><c>[+/-###] date format specification.",
                "kind": "snippet",
            }]
        if arg_clean.upper().startswith("D"):
            return _build_dynamic_date_positional_items(arg_clean, include_at=False, prefix_char="")

    elif macro_upper == "WIZDETAIL" and arg_index == 0:
        if arg_upper == "DETAIL=":
            periods = sms_registry.get_tables().get("wizdetail_periods", {})
            return [
                {
                    "trigger": "DETAIL={} - {}".format(code, desc),
                    "contents": code,
                    "annotation": "Period",
                    "details": "Wizard detail period: {}".format(desc),
                    "kind": "snippet",
                }
                for code, desc in periods.items()
            ]
        if not arg or ("DETAIL=".startswith(arg_upper) and arg_upper != "DETAIL="):
            return [{
                "trigger": "DETAIL= - Period selector",
                "contents": "DETAIL=",
                "annotation": "Param",
                "details": "Period code (D, W, M, Y, P, F)",
                "kind": "snippet",
            }]

    elif macro_upper == "WIZFIL":
        if arg_index == 0 and (not arg or "FRM".startswith(arg_upper)):
            return [{
                "trigger": "FRM - Configure selection form",
                "contents": "FRM",
                "annotation": "Mode",
                "details": "Configure label, field, and default for @wizfil",
                "kind": "snippet",
            }]
        if arg_index >= 1:
            frm_keys = [
                ("LABEL=", "Title/prompt label for the list"),
                ("FIELD=", "Column/field name to return"),
                ("DEFAULT=", "Default row index or selection"),
            ]
            return [
                {
                    "trigger": "{} - {}".format(k, desc),
                    "contents": k,
                    "annotation": "FRM Param",
                    "details": desc,
                    "kind": "snippet",
                }
                for k, desc in frm_keys
                if not arg_upper or k.startswith(arg_upper)
            ]

    elif macro_upper in ("WIZGET", "WIZCLR", "WIZEXIST", "WIZISBLANK") and arg_index == 0 and buffer_text:
        seen = set()
        var_items = []
        for var_name, line_no, src_macro in sms_registry.scan_wizard_variables(buffer_text):
            key = var_name.upper()
            if key in seen:
                continue
            seen.add(key)
            if not arg_upper or key.startswith(arg_upper):
                var_items.append({
                    "trigger": "{} - Defined by {} (L{})".format(var_name, src_macro, line_no),
                    "contents": var_name,
                    "annotation": "Wiz Var",
                    "details": "Defined at line {} via {}".format(line_no, src_macro),
                    "kind": "snippet",
                })
        return var_items

    return []


def apply_lint_to_view(view):
    """Run static linter on `view` and update regions + status message."""
    if view is None or not view.is_valid():
        return
    if not sms_registry.is_sms_view(view) or not sms_registry.get_setting("lint_enabled", True):
        view.erase_regions("sms_script_lint")
        view.settings().erase("sms_script_lint_msgs")
        return
    if view.size() > 512 * 1024:
        return

    text = view.substr(sublime.Region(0, view.size()))
    findings = sms_registry.lint_sms_script(text)

    regions = []
    msgs_by_line = {}
    for line_no, sev, msg in findings:
        pt = view.text_point(max(0, line_no - 1), 0)
        regions.append(view.line(pt))
        msgs_by_line.setdefault(str(line_no), []).append("[{}] {}".format(sev.upper(), msg))

    def _apply():
        if not view.is_valid():
            return
        if regions:
            view.add_regions(
                "sms_script_lint",
                regions,
                "region.yellowish",
                "dot",
                sublime.DRAW_SQUIGGLY_UNDERLINE | sublime.DRAW_NO_FILL | sublime.DRAW_NO_OUTLINE,
            )
            view.settings().set("sms_script_lint_msgs", msgs_by_line)
        else:
            view.erase_regions("sms_script_lint")
            view.settings().erase("sms_script_lint_msgs")

    sublime.set_timeout(_apply, 0)


def _schedule_lint(view):
    if view is None or not view.is_valid():
        return
    vid = view.id()
    with _LINT_LOCK:
        old = _LINT_TIMERS.pop(vid, None)
        if old is not None:
            old.cancel()

        def _run():
            with _LINT_LOCK:
                _LINT_TIMERS.pop(vid, None)
            sublime.set_timeout_async(lambda: apply_lint_to_view(view), 0)

        t = threading.Timer(0.45, _run)
        t.daemon = True
        _LINT_TIMERS[vid] = t
        t.start()


if sublime_plugin is not None:

    def plugin_loaded():
        try:
            sms_registry.reload_registry()
        except Exception as exc:
            print("[RapscallionSMSScript] Failed to load registry: {}".format(exc))

    class SmsScriptCompletionListener(sublime_plugin.EventListener):
        def _clear_view_state(self, view):
            view.erase_status("sms_script_status")
            view.erase_regions("sms_script_lint")
            view.settings().erase("sms_script_lint_msgs")

        def on_query_completions(self, view, prefix, locations):
            try:
                if not locations or not sms_registry.is_sms_view(view):
                    return None

                if not sms_registry.get_setting("completions_enabled", True):
                    return None

                pt = locations[0]
                if view.match_selector(pt, "source.css, text.html meta.tag style"):
                    return None

                line_region = view.line(pt)
                line_before = view.substr(sublime.Region(line_region.begin(), pt))

                # Skip T-SQL DECLARE/SET @LocalVar when it does not start an SMS prefix
                if re.search(r"\b(?:DECLARE|SET)\s+@[A-Za-z0-9_]*$", line_before, re.IGNORECASE):
                    tok_test = extract_at_token_prefix(line_before)
                    if tok_test and not sms_registry.lookup_macro(tok_test) and len(tok_test) > 2:
                        return None

                raw_items = []
                typed_segment = ""

                # 1. Check if typing an @/®/©/Ž token directly
                token_prefix = extract_at_token_prefix(line_before)
                if token_prefix:
                    include_at = bool(prefix and prefix[0] in sms_registry.MACRO_PREFIX_CHARS)
                    typed_segment = token_prefix if include_at else token_prefix[1:]
                    raw_items = build_completions_for_token(token_prefix, include_at=include_at)
                else:
                    # 2. Check macro call context across up to 2000 chars for multi-line calls
                    ctx_start = max(0, pt - 2000)
                    context_window = view.substr(sublime.Region(ctx_start, pt))
                    call_ctx = extract_macro_call_context(context_window)
                    if call_ctx:
                        macro_name, arg_index, current_arg = call_ctx
                        typed_segment = current_arg.strip()
                        buf_text = None
                        if macro_name.upper() in ("WIZGET", "WIZCLR", "WIZEXIST", "WIZISBLANK") and view.size() <= 250000:
                            buf_text = view.substr(sublime.Region(0, view.size()))
                        raw_items = build_completions_for_call_arg(
                            macro_name, arg_index, current_arg, buffer_text=buf_text
                        )

                if not raw_items:
                    return None

                completion_items = []
                for entry in raw_items:
                    kind = (
                        sublime.KIND_SNIPPET
                        if entry.get("kind") == "snippet"
                        else sublime.KIND_FUNCTION
                    )
                    comp_str = trim_completion_for_sublime(entry["contents"], typed_segment, prefix)
                    completion_items.append(
                        sublime.CompletionItem(
                            trigger=entry["trigger"],
                            annotation=entry.get("annotation", ""),
                            completion=comp_str,
                            completion_format=sublime.COMPLETION_FORMAT_SNIPPET,
                            kind=kind,
                            details=entry.get("details", ""),
                        )
                    )

                flags = sublime.DYNAMIC_COMPLETIONS
                if sms_registry.get_setting("inhibit_word_completions_in_macro", False):
                    flags |= sublime.INHIBIT_WORD_COMPLETIONS | sublime.INHIBIT_EXPLICIT_COMPLETIONS

                return sublime.CompletionList(completion_items, flags)
            except Exception as exc:
                print("[RapscallionSMSScript] Error in on_query_completions: {}".format(exc))
                return None

        def on_activated_async(self, view):
            try:
                if not view or not view.is_valid():
                    return
                if sms_registry.is_sms_view(view):
                    view.set_status("sms_script_status", "SMS Script")
                    _LAST_VIEW_SIZES[view.id()] = view.size()
                    apply_lint_to_view(view)
                else:
                    self._clear_view_state(view)
            except Exception as exc:
                print("[RapscallionSMSScript] Error in on_activated_async: {}".format(exc))

        def on_close(self, view):
            try:
                vid = view.id()
                _LAST_VIEW_SIZES.pop(vid, None)
                with _LINT_LOCK:
                    t = _LINT_TIMERS.pop(vid, None)
                    if t is not None:
                        t.cancel()
            except Exception as exc:
                print("[RapscallionSMSScript] Error in on_close: {}".format(exc))

        def on_modified_async(self, view):
            try:
                if not view or not view.is_valid():
                    return
                if not sms_registry.is_sms_view(view):
                    self._clear_view_state(view)
                    return

                vid = view.id()
                cur_size = view.size()
                prev_size = _LAST_VIEW_SIZES.get(vid)
                _LAST_VIEW_SIZES[vid] = cur_size

                _schedule_lint(view)

                # Skip auto-popup on Backspace/Delete or non-insertions
                if prev_size is not None and cur_size < prev_size:
                    return

                if not sms_registry.get_setting("completions_enabled", True):
                    return
                sel = view.sel()
                if len(sel) != 1 or not sel[0].empty():
                    return
                pt = sel[0].begin()
                if pt <= 0:
                    return
                ch = view.substr(pt - 1)
                line_region = view.line(pt)
                line_before = view.substr(sublime.Region(line_region.begin(), pt))

                # Ignore email prefixes or CSS selectors
                if ch in sms_registry.MACRO_PREFIX_CHARS:
                    if pt >= 2 and (view.substr(pt - 2).isalnum() or view.substr(pt - 2) in ("_", ".")):
                        return
                    should_trigger = True
                elif ch == "(":
                    ctx = extract_macro_call_context(line_before)
                    should_trigger = bool(
                        ctx and ctx[0].upper() in ("FMT", "WIZDETAIL", "WIZFIL", "WIZGET", "WIZCLR", "WIZEXIST", "WIZISBLANK")
                    )
                elif ch in (",", "="):
                    ctx = extract_macro_call_context(line_before)
                    if ctx:
                        m_up = ctx[0].upper()
                        should_trigger = (
                            (m_up == "DATE" and ctx[1] == 1)
                            or (m_up == "FMT" and ctx[1] == 0)
                            or m_up in ("WIZDETAIL", "WIZFIL")
                        )
                    else:
                        should_trigger = False
                elif ch in "+-":
                    tok = extract_at_token_prefix(line_before)
                    should_trigger = bool(tok and tok[1:].upper().startswith("D") and len(tok) >= 4)
                elif ch.isalnum():
                    tok = extract_at_token_prefix(line_before)
                    if tok and len(tok) >= 2 and tok[1].upper() == "D" and not tok[1:3].upper() in ("DA", "DB", "DE"):
                        should_trigger = True
                    else:
                        ctx = extract_macro_call_context(line_before)
                        should_trigger = bool(
                            ctx and (
                                (ctx[0].upper() == "DATE" and ctx[1] == 1)
                                or (ctx[0].upper() == "FMT" and ctx[1] == 0)
                            )
                        )
                else:
                    should_trigger = False

                if should_trigger and not view.is_auto_complete_visible():
                    def _show_ac():
                        if view.is_valid() and not view.is_auto_complete_visible():
                            view.run_command("auto_complete", {
                                "disable_auto_insert": True,
                                "api_completions_only": False,
                                "next_completion_if_showing": False,
                            })
                    sublime.set_timeout(_show_ac, 0)
            except Exception as exc:
                print("[RapscallionSMSScript] Error in on_modified_async: {}".format(exc))

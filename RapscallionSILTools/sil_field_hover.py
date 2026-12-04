import sublime
import sublime_plugin
import re
import html
import csv

COLUMN_SCOPES = [
    "markup.rainbow1.sil",
    "markup.rainbow2.sil",
    "markup.rainbow3.sil",
    "markup.rainbow4.sil",
    "markup.rainbow5.sil",
    "markup.rainbow6.sil",
    "markup.rainbow7.sil",
    "markup.rainbow8.sil",
    "markup.rainbow9.sil",
    "markup.rainbow10.sil",
]

FALLBACK_COLORS = [
    "#FF5370",  # 1: Coral Red
    "#FFD700",  # 2: Bright Gold / Yellow
    "#50FA7B",  # 3: Emerald Green
    "#38BDF8",  # 4: Sky Blue
    "#BD93F9",  # 5: Electric Purple
    "#FF9800",  # 6: Tangerine Orange
    "#00E5FF",  # 7: Bright Cyan
    "#FF79C6",  # 8: Hot Pink / Magenta
    "#A3E635",  # 9: Lime Green
    "#E2E8F0",  # 10: Platinum Silver
]

CACHE_HEADERS = {}
CACHE_CSV_HEADERS = {}


def is_sil_or_csv_view(view):
    """Returns True only if view contains SIL data, .sil/.csv/.tsv file, or SIL/CSV results tab."""
    if not view or not view.is_valid():
        return False
    if view.settings().get("is_rapscallion_zip_view", False):
        return False
    if view.settings().get("is_sil_scratchpad", False) or view.settings().get("is_sil_query_bar", False):
        return False

    # 1. Scope check (fastest)
    if (
        view.score_selector(0, "text.rainbow.sil") > 0
        or view.score_selector(0, "text.rainbow.csv") > 0
        or view.score_selector(0, "text.rainbow.tsv") > 0
    ):
        return True

    # 2. Syntax path check
    syntax = view.settings().get("syntax", "")
    if "SIL" in syntax or "CSV" in syntax or "TSV" in syntax:
        return True

    # 3. File name check
    file_name = view.file_name() or ""
    if file_name.lower().endswith((".sil", ".csv", ".tsv")):
        return True

    # 4. Tab name check
    tab_name = view.name() or ""
    if (
        "Results.csv" in tab_name
        or "Results.tsv" in tab_name
        or "Frequency.csv" in tab_name
        or "Frequency.tsv" in tab_name
    ):
        return True

    # 5. Sample text check
    sample = view.substr(sublime.Region(0, min(view.size(), 256))).lstrip()
    if sample.upper().startswith("@CREATE(") or "CREATE VIEW" in sample.upper():
        return True

    return False


def get_column_color(view, col_index):
    cycle_idx = col_index % 10
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    custom_colors = settings.get("rainbow_column_colors")
    if custom_colors and len(custom_colors) > cycle_idx:
        return custom_colors[cycle_idx]

    scope = COLUMN_SCOPES[cycle_idx]
    if hasattr(view, "style_for_scope"):
        try:
            style = view.style_for_scope(scope)
            fg_color = style.get("foreground") if isinstance(style, dict) else None
            if fg_color:
                return fg_color
        except Exception:
            pass
    return FALLBACK_COLORS[cycle_idx]


def _extract_select_fields(raw_select_cols):
    raw_cols = raw_select_cols.split(',')
    fields = [re.sub(r'["\'\[\]\s]', '', f) for f in raw_cols if f.strip()]
    return fields if fields else None


def get_header_fields(view, point=None):
    view_id = view.id()
    change_count = view.change_count()
    cached = CACHE_HEADERS.get(view_id)

    if cached and cached[0] == change_count:
        headers_list = cached[1]
    else:
        headers_list = []
        pattern = r'(?is)SELECT\s+([^;]+?)\s+FROM\b'
        if view.size() <= 2 * 1024 * 1024:
            for region in view.find_all(pattern):
                full_match = view.substr(region)
                match = re.search(r'(?is)SELECT\s+(.*?)\s+FROM\b', full_match)
                if match:
                    fields = _extract_select_fields(match.group(1))
                    if fields:
                        headers_list.append((region.begin(), fields))
        else:
            # Avoid scanning multi-megabyte buffers on the UI/plugin_host thread
            head_text = view.substr(sublime.Region(0, min(view.size(), 256 * 1024)))
            for match in re.finditer(pattern, head_text):
                fields = _extract_select_fields(match.group(1))
                if fields:
                    headers_list.append((match.start(), fields))

        CACHE_HEADERS[view_id] = (change_count, headers_list)

    if not headers_list:
        return None

    chosen_fields = headers_list[0][1]
    if point is not None:
        for begin, fields in headers_list:
            if begin <= point:
                chosen_fields = fields
            else:
                break
    return chosen_fields


def parse_row_at_point(view, point):
    line = view.line(point)
    line_str = view.substr(line).strip()

    if not line_str.startswith('('):
        return None, None, None

    fields = get_header_fields(view, point=point)
    if not fields:
        return None, None, None

    line_full = view.substr(line)
    open_paren_idx = line_full.find('(')
    close_paren_idx = line_full.rfind(')')

    rel_point = point - line.begin()
    if rel_point < open_paren_idx or (close_paren_idx != -1 and rel_point > close_paren_idx):
        return None, None, None

    row_content_start = open_paren_idx + 1
    row_content_end = close_paren_idx if close_paren_idx != -1 else len(line_full)
    inside_row = line_full[row_content_start:row_content_end]
    rel_point_inside = rel_point - row_content_start

    tokens = []
    token_start = 0
    in_squote = False
    in_dquote = False

    for idx, char in enumerate(inside_row):
        if char == "'" and not in_dquote:
            in_squote = not in_squote
        elif char == '"' and not in_squote:
            in_dquote = not in_dquote
        elif char == ',' and not in_squote and not in_dquote:
            tokens.append((token_start, idx, inside_row[token_start:idx]))
            token_start = idx + 1

    tokens.append((token_start, len(inside_row), inside_row[token_start:]))

    col_index = 0
    matched_token = None
    for i, token in enumerate(tokens):
        t_start, t_end, _ = token
        if t_start <= rel_point_inside <= t_end:
            col_index = i
            matched_token = token
            break
    else:
        col_index = len(tokens) - 1
        matched_token = tokens[-1] if tokens else (0, 0, "")

    field_name = fields[col_index] if col_index < len(fields) else ("Col " + str(col_index + 1))
    return col_index, field_name, matched_token


def _is_csv_comment_or_blank(line_str):
    stripped = line_str.strip()
    return not stripped or stripped.startswith("#") or stripped.startswith("--")


def find_csv_header_line_region(view):
    """Finds the first non-comment, non-blank line region in a CSV view."""
    size = view.size()
    pt = 0
    while pt < size:
        line_reg = view.line(pt)
        line_txt = view.substr(line_reg)
        if not _is_csv_comment_or_blank(line_txt):
            return line_reg
        pt = line_reg.end() + 1
    return view.line(0)


def normalize_csv_sql_column_names(raw_headers):
    """Normalize CSV/TSV headers using the exact SQLite rules used by `_ingest_csv_stream`."""
    seen_counts = {}
    cols = []
    for i, h in enumerate(raw_headers):
        raw_name = (h or "").strip().strip('"').strip("'")
        if not raw_name:
            raw_name = f"COL_{i + 1}"
        cleaned = re.sub(r"[^\w]", "_", raw_name)
        if not cleaned or cleaned[0].isdigit():
            cleaned = f"COL_{cleaned}"

        if cleaned in seen_counts:
            seen_counts[cleaned] += 1
            final_name = f"{cleaned}_{seen_counts[cleaned]}"
        else:
            seen_counts[cleaned] = 1
            final_name = cleaned
        cols.append(final_name.upper())
    return cols


def _count_unquoted_delimiter(line_str, delim):
    in_q = False
    cnt = 0
    i = 0
    n = len(line_str)
    while i < n:
        ch = line_str[i]
        if ch == '"':
            if in_q and i + 1 < n and line_str[i + 1] == '"':
                i += 2
                continue
            in_q = not in_q
        elif ch == delim and not in_q:
            cnt += 1
        i += 1
    return cnt


def detect_csv_delimiter(view, sample_lines=None):
    """Detect delimiter (`,`, `\\t`, `;`, `|`) for a CSV/TSV view or sample lines."""
    if view and view.is_valid():
        fname = (view.file_name() or "").lower()
        tab_name = view.name() or ""
        syntax = view.settings().get("syntax", "") or ""
        if fname.endswith(".tsv") or "Results.tsv" in tab_name or "Frequency.tsv" in tab_name or "TSV" in syntax:
            return "\t"

    lines = []
    if sample_lines is not None:
        lines = [ln for ln in sample_lines if not _is_csv_comment_or_blank(ln)][:6]
    elif view and view.is_valid():
        size = min(view.size(), 32768)
        pt = 0
        while pt < size and len(lines) < 6:
            reg = view.line(pt)
            txt = view.substr(reg)
            if not _is_csv_comment_or_blank(txt):
                lines.append(txt)
            pt = reg.end() + 1

    if not lines:
        return ","

    best_delim = ","
    best_score = (-1, -1)
    for delim in (",", "\t", ";", "|"):
        counts = [_count_unquoted_delimiter(ln, delim) for ln in lines]
        min_cnt = min(counts)
        total_cnt = sum(counts)
        if total_cnt <= 0:
            continue
        score = (1 if min_cnt > 0 else 0, total_cnt)
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


def parse_csv_row_tokens(line_str, delimiter=","):
    """Parse one delimited line into `[(start, end, raw_token, unescaped_value, was_quoted), ...]`."""
    tokens = []
    n = len(line_str)
    if n > 0 and line_str.endswith("\r"):
        n -= 1

    tok_start = 0
    i = 0
    in_q = False
    was_q = False

    def _emit(end_pos):
        raw = line_str[tok_start:end_pos].strip()
        if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
            val = raw[1:-1].replace('""', '"')
            q_flag = True
        else:
            val = raw
            q_flag = was_q
        tokens.append((tok_start, end_pos, raw, val, q_flag))

    while i < n:
        ch = line_str[i]
        if ch == '"':
            if in_q and i + 1 < n and line_str[i + 1] == '"':
                i += 2
                continue
            in_q = not in_q
            if in_q:
                was_q = True
            i += 1
        elif ch == delimiter and not in_q:
            _emit(i)
            tok_start = i + 1
            was_q = False
            i += 1
        else:
            i += 1

    _emit(n)
    return tokens


def get_csv_header_info(view):
    """Return cached CSV/TSV header metadata `{begin, end, delimiter, headers, sql_headers}` for `view`."""
    if not view or not view.is_valid():
        return None
    vid = view.id()
    cc = view.change_count()
    cached = CACHE_CSV_HEADERS.get(vid)
    if cached and cached[0] == cc:
        return cached[1]

    header_reg = find_csv_header_line_region(view)
    header_line = view.substr(header_reg) if header_reg else ""
    if _is_csv_comment_or_blank(header_line):
        CACHE_CSV_HEADERS[vid] = (cc, None)
        return None

    delimiter = detect_csv_delimiter(view)
    tokens = parse_csv_row_tokens(header_line, delimiter=delimiter)
    if not tokens:
        CACHE_CSV_HEADERS[vid] = (cc, None)
        return None

    # For generic untagged buffers without SIL/CSV syntax, require at least 2 delimited header columns
    fname = (view.file_name() or "").lower()
    tab_name = view.name() or ""
    syntax = view.settings().get("syntax", "") or ""
    explicit_csv = (
        fname.endswith((".csv", ".tsv"))
        or "CSV" in syntax
        or "TSV" in syntax
        or "Results.csv" in tab_name
        or "Results.tsv" in tab_name
        or "Frequency.csv" in tab_name
        or "Frequency.tsv" in tab_name
        or view.score_selector(0, "text.rainbow.csv") > 0
        or view.score_selector(0, "text.rainbow.tsv") > 0
    )
    if not explicit_csv and len(tokens) < 2:
        CACHE_CSV_HEADERS[vid] = (cc, None)
        return None

    raw_headers = []
    for idx, (_, _, _, val, _) in enumerate(tokens):
        clean_h = val.strip()
        raw_headers.append(clean_h if clean_h else f"Col {idx + 1}")
    sql_headers = normalize_csv_sql_column_names(raw_headers)

    info = {
        "begin": header_reg.begin(),
        "end": header_reg.end(),
        "delimiter": delimiter,
        "headers": raw_headers,
        "sql_headers": sql_headers,
    }
    CACHE_CSV_HEADERS[vid] = (cc, info)
    return info


def parse_csv_cell_at_point(view, point):
    """Return `(col_index, display_header, sql_col_name, raw_val, is_header_row)` at `point` in CSV/TSV view."""
    try:
        line = view.line(point)
        line_str = view.substr(line)
        if _is_csv_comment_or_blank(line_str):
            return None, None, None, None, False

        info = get_csv_header_info(view)
        if not info:
            return None, None, None, None, False

        delimiter = info["delimiter"]
        tokens = parse_csv_row_tokens(line_str, delimiter=delimiter)
        if not tokens:
            return None, None, None, None, False

        rel_pt = point - line.begin()
        col_idx = len(tokens) - 1
        raw_tok = tokens[-1][2]
        for idx, (t_start, t_end, r_tok, _, _) in enumerate(tokens):
            if t_start <= rel_pt <= t_end:
                col_idx = idx
                raw_tok = r_tok
                break

        headers = info["headers"]
        sql_headers = info["sql_headers"]
        disp_name = headers[col_idx] if col_idx < len(headers) else f"Col {col_idx + 1}"
        sql_name = sql_headers[col_idx] if col_idx < len(sql_headers) else normalize_csv_sql_column_names([disp_name])[0]
        is_header = (line.begin() == info["begin"])
        return col_idx, disp_name, sql_name, raw_tok, is_header
    except Exception:
        return None, None, None, None, False


def parse_csv_column_at_point(view, point):
    """Detects `(col_index, field_name)` at point in a CSV/TSV view (skipping #/-- comment lines)."""
    col_idx, disp_name, _, _, _ = parse_csv_cell_at_point(view, point)
    return col_idx, disp_name


def get_table_name_at_point(view, point=None):
    """Detects the active SQLite table name at `point` for a SIL or CSV view."""
    if not view or not view.is_valid():
        return "DATA"

    pattern = r'(?is)CREATE\s+VIEW\s+(\w+)\s+AS\s+SELECT\b'
    tables = []
    if view.size() <= 2 * 1024 * 1024:
        for reg in view.find_all(pattern):
            m = re.match(pattern, view.substr(reg))
            if m:
                tables.append((reg.begin(), m.group(1).strip()))
    else:
        head_text = view.substr(sublime.Region(0, min(view.size(), 256 * 1024)))
        for m in re.finditer(pattern, head_text):
            tables.append((m.start(), m.group(1).strip()))

    if tables:
        chosen = tables[0][1]
        if point is not None:
            for begin, tname in tables:
                if begin <= point:
                    chosen = tname
                else:
                    break
        return chosen

    tab_name = view.name() or ""
    if "Results." in tab_name:
        base_name = re.sub(r'\s+Results\.(csv|md|tsv|json|sil)$', '', tab_name, flags=re.IGNORECASE).strip()
        return (base_name + "_SUB") if base_name else "DATA"
    return "DATA"


def _format_ident(name):
    if name and re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
        return name
    return '"' + str(name).replace('"', '""') + '"'


def build_hover_filter_sql(table_name, field_name, clean_val, has_quotes, negate=False):
    """Builds a safe SQLite SELECT filter query from a hovered SIL/CSV cell value."""
    tbl_ident = _format_ident(table_name or "DATA")
    col_escaped = str(field_name).replace('"', '""')
    col_ident = f'"{col_escaped}"'

    if not clean_val and not has_quotes:
        cond = f"{col_ident} IS NOT NULL AND {col_ident} <> ''" if negate else f"({col_ident} IS NULL OR {col_ident} = '')"
    elif not has_quotes and re.match(r'^-?\d+(?:\.\d+)?$', clean_val):
        op = "<>" if negate else "="
        cond = f"{col_ident} {op} {clean_val}"
    else:
        op = "<>" if negate else "="
        val_escaped = clean_val.replace("'", "''")
        cond = f"{col_ident} {op} '{val_escaped}'"

    return f"SELECT * FROM {tbl_ident} WHERE {cond};"


def show_field_popup(view, point, col_index, field_name, raw_val, sql_field_name=None, is_header=False):
    """Renders the styled field context card tooltip at the specified point."""
    try:
        val_trimmed = raw_val.strip() if raw_val else ""
        target_sql_col = sql_field_name or field_name

        if val_trimmed.startswith("'") and val_trimmed.endswith("'") and len(val_trimmed) >= 2:
            has_quotes = True
            clean_val = val_trimmed[1:-1].replace("''", "'")
        elif val_trimmed.startswith('"') and val_trimmed.endswith('"') and len(val_trimmed) >= 2:
            has_quotes = True
            clean_val = val_trimmed[1:-1].replace('""', '"')
        else:
            has_quotes = False
            clean_val = val_trimmed

        if is_header:
            clean_val = field_name

        safe_col = str(col_index + 1)
        safe_field = html.escape(field_name)
        column_color = get_column_color(view, col_index)

        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        show_val = settings.get("hover_show_value", True)
        max_len = settings.get("hover_max_value_length", 80)
        show_actions = bool(settings.get("hover_show_actions", True))

        if show_val and not is_header:
            display_val = clean_val if clean_val else "(empty)"
            if max_len > 0 and len(display_val) > max_len:
                display_val = display_val[:max_len] + "..."
            val_style = f"color: {column_color};" if clean_val else "color: #7f848e; font-style: italic;"
            val_html = f'<div class="val" style="{val_style}">{html.escape(display_val)}</div>'
        else:
            val_html = ""

        header_badge = ' <span class="hdr-badge">(Header)</span>' if is_header else ""

        actions_html = ""
        if show_actions:
            if is_header:
                actions_html = (
                    '<div class="actions">'
                    '<a class="act" href="action:freq">Freq</a>'
                    ' <span class="sep">|</span> '
                    '<a class="act-copy" href="action:copy">Copy</a>'
                    '</div>'
                )
            else:
                actions_html = (
                    '<div class="actions">'
                    '<a class="act" href="action:filter_eq">Filter =</a>'
                    ' <span class="sep">|</span> '
                    '<a class="act" href="action:filter_ne">Filter !=</a>'
                    ' <span class="sep">|</span> '
                    '<a class="act" href="action:freq">Freq</a>'
                    ' <span class="sep">|</span> '
                    '<a class="act-copy" href="action:copy">Copy</a>'
                    '</div>'
                )

        popup_html = f"""
        <body id="sil-hover">
            <style>
                div.card {{
                    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, monospace;
                    padding: 5px 9px;
                    background-color: color(var(--background) blend(var(--foreground) 94%));
                    border: 1px solid color(var(--foreground) alpha(0.22));
                    border-radius: 4px;
                    font-size: 11px;
                }}
                .header {{
                    margin-bottom: 2px;
                }}
                b.col-title {{
                    color: {column_color};
                    margin-right: 4px;
                }}
                span.field-name {{
                    color: var(--foreground);
                    font-weight: 500;
                }}
                span.hdr-badge {{
                    color: var(--yellowish);
                    font-size: 10px;
                    font-weight: bold;
                }}
                div.val {{
                    font-weight: bold;
                    margin-top: 3px;
                }}
                div.actions {{
                    margin-top: 5px;
                    padding-top: 4px;
                    border-top: 1px solid color(var(--foreground) alpha(0.15));
                    font-size: 10px;
                }}
                a.act {{
                    color: var(--bluish);
                    text-decoration: none;
                    font-weight: bold;
                }}
                a.act-copy {{
                    color: var(--greenish);
                    text-decoration: none;
                    font-weight: bold;
                }}
                span.sep {{
                    color: color(var(--foreground) alpha(0.35));
                }}
            </style>
            <div class="card">
                <div class="header">
                    <b class="col-title">Col {safe_col}:</b><span class="field-name">{safe_field}</span>{header_badge}
                </div>
                {val_html}
                {actions_html}
            </div>
        </body>
        """

        def _on_navigate(href):
            try:
                view.hide_popup()
                if href == "action:copy":
                    sublime.set_clipboard(clean_val)
                    sublime.status_message(f"Rapscallion Tools: SIL - Copied {field_name} value.")
                elif href == "action:freq":
                    view.run_command("sil_column_frequency", {"column_name": target_sql_col})
                elif href in ("action:filter_eq", "action:filter_ne") and not is_header:
                    negate = href == "action:filter_ne"
                    tbl_name = get_table_name_at_point(view, point)
                    sql = build_hover_filter_sql(tbl_name, target_sql_col, clean_val, has_quotes, negate=negate)
                    s = sublime.load_settings("RapscallionSILTools.sublime-settings")
                    auto_run = bool(s.get("hover_filter_auto_run", True))
                    view.run_command("sil_sqlite_query", {
                        "initial_query": sql,
                        "table_name": tbl_name,
                        "auto_run": auto_run,
                    })
            except Exception as nav_err:
                print(f"[Rapscallion Tools: SIL] Error in hover action: {nav_err}")

        view.show_popup(
            popup_html,
            location=point,
            flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY,
            max_width=480,
            on_navigate=_on_navigate if show_actions else None,
        )
    except Exception as e:
        print(f"[Rapscallion Tools: SIL] Error in show_field_popup: {e}")


class SilFieldHoverListener(sublime_plugin.EventListener):
    def on_close(self, view):
        try:
            vid = view.id()
            CACHE_HEADERS.pop(vid, None)
            CACHE_CSV_HEADERS.pop(vid, None)
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_close: {e}")

    def on_post_save(self, view):
        try:
            vid = view.id()
            CACHE_HEADERS.pop(vid, None)
            CACHE_CSV_HEADERS.pop(vid, None)
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_post_save: {e}")

    def on_modified(self, view):
        try:
            vid = view.id()
            CACHE_HEADERS.pop(vid, None)
            CACHE_CSV_HEADERS.pop(vid, None)
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_modified: {e}")

    def on_selection_modified_async(self, view):
        try:
            if not is_sil_or_csv_view(view):
                view.erase_status("sil_col_indicator")
                return

            settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
            if not settings.get("status_bar_column_info", True):
                view.erase_status("sil_col_indicator")
                return

            sel = view.sel()
            if not sel or len(sel) == 0:
                view.erase_status("sil_col_indicator")
                return

            pt = sel[0].b
            col_idx, field_name, _ = parse_row_at_point(view, pt)
            if col_idx is not None:
                view.set_status("sil_col_indicator", f"Col {col_idx + 1}: {field_name}")
            else:
                c_idx, c_name, _, _, is_hdr = parse_csv_cell_at_point(view, pt)
                if c_idx is not None:
                    suffix = " (Header)" if is_hdr else ""
                    view.set_status("sil_col_indicator", f"Col {c_idx + 1}: {c_name}{suffix}")
                    return
                view.erase_status("sil_col_indicator")
        except (IndexError, Exception):
            try:
                view.erase_status("sil_col_indicator")
            except Exception:
                pass

    def on_hover(self, view, point, hover_zone):
        try:
            if hover_zone != sublime.HOVER_TEXT:
                return

            if not is_sil_or_csv_view(view):
                return

            settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
            if not settings.get("hover_enabled", True):
                return

            col_index, field_name, matched_token = parse_row_at_point(view, point)
            if col_index is not None:
                _, _, raw_val = matched_token
                show_field_popup(view, point, col_index, field_name, raw_val)
                return

            c_idx, c_name, sql_name, raw_val, is_hdr = parse_csv_cell_at_point(view, point)
            if c_idx is not None:
                show_field_popup(
                    view,
                    point,
                    c_idx,
                    c_name,
                    raw_val,
                    sql_field_name=sql_name,
                    is_header=is_hdr,
                )
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_hover: {e}")


class SilToggleHoverCommand(sublime_plugin.TextCommand):
    """Toggles hover tooltip display on or off"""
    def is_visible(self):
        return is_sil_or_csv_view(self.view)

    def is_enabled(self):
        return is_sil_or_csv_view(self.view)

    def run(self, edit):
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
        current_state = settings.get("hover_enabled", True)
        new_state = not current_state
        settings.set("hover_enabled", new_state)
        sublime.save_settings("RapscallionSILTools.sublime-settings")
        status = "enabled" if new_state else "disabled"
        sublime.status_message(f"Rapscallion Tools: SIL - Field hover {status}.")
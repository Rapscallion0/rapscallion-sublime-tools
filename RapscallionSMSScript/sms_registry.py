import calendar
import datetime
import json
import os
import re
import threading

try:
    import sublime
except ImportError:
    sublime = None


_PACKAGE_NAME = "RapscallionSMSScript"
_SETTINGS_FILE = "RapscallionSMSScript.sublime-settings"
_RESOURCE_PATH = "Packages/{}/data/macros.json".format(_PACKAGE_NAME)

_CACHE_LOCK = threading.Lock()
_CACHED_DATA = None
_CACHED_BY_NAME = None
_CACHED_MTIME = None
_CACHED_FROM_RESOURCE = False
_LOCAL_JSON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "macros.json")

MACRO_PREFIX_CHARS = ("@", "®", "©", "Ž")

# Pattern for @Dabc[+/-###] (e.g. @DSWD, @DSWD-001, @DJWD+010, @DSD+001)
_DABC_RE = re.compile(
    r"^[@®©Ž]D([SJIDMYW653AF2XPL])([DWMYCS])(?:([DF])(?:([+-])(\d+))?|([+-])(\d+))$",
    re.IGNORECASE,
)

# Pattern for @Dabcdef (e.g. @DSM-M1D)
# Format: @D <a> <b> <+|-> <d:period D|W|M|Y> <e:digits> <f:D|F>
_DABCDEF_RE = re.compile(
    r"^[@®©Ž]D([SJIDMYW653AF2XPL])([DWMYCS])([+-])([DWMY])(\d+)([DF])$",
    re.IGNORECASE,
)

# Suspicious @D... token that looks like a broken @D dynamic date token (not @DATE/@DB*/@DEPLOY)
_SUSPECT_D_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_.])([@®©Ž]D[SJIDMYW653AF2XPL][DWMYCS][+-]\d+[A-Za-z]+[A-Za-z0-9_]*)",
    re.IGNORECASE,
)

_FMT_NUMERIC_RE = re.compile(r"^([\$#%])(\d+):(\d+)$")
_FMT_PAD_NUM_RE = re.compile(r"^!(.)\:(\d+):(\d+)$")
_FMT_SLICE_SINGLE_RE = re.compile(r"^([LRC])(\d+)$", re.IGNORECASE)
_FMT_SUBSTR_RE = re.compile(r"^S(\d+):(\d+)$", re.IGNORECASE)
_FMT_MULTILINE_RE = re.compile(r"^([MLRC])([1-4]):(\d+)$", re.IGNORECASE)

_WIZ_SET_RE = re.compile(
    r"[@®©Ž]WIZ(?:SET|RPL)\s*\(\s*([A-Za-z0-9_\[\]]+?)\s*=",
    re.IGNORECASE,
)
_WIZ_UI_RE = re.compile(
    r"[@®©Ž]WIZ(?:DATE|EDIT|MENU)\s*\(\s*([A-Za-z0-9_\[\]]+?)(?:\s*[=,)])",
    re.IGNORECASE,
)
_WIZ_FIL_RE = re.compile(
    r"[@®©Ž]WIZFIL\s*\(\s*([A-Za-z0-9_\[\]]+)\s*(?:,\s*([A-Za-z0-9_\[\]]*)\s*,|\))",
    re.IGNORECASE,
)
_WIZ_READ_RE = re.compile(
    r"[@®©Ž]WIZ(?:GET|EXIST)\s*\(\s*([A-Za-z0-9_\[\]]+?)\s*\)",
    re.IGNORECASE,
)
_WIZINIT_RE = re.compile(r"[@®©Ž]WIZINIT\b", re.IGNORECASE)
_WIZDISPLAY_RE = re.compile(r"[@®©Ž]WIZDISPLAY\b", re.IGNORECASE)
_MACRO_CALL_HEAD_RE = re.compile(r"([@®©Ž])([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def get_settings():
    """Return Sublime settings object or empty dict outside Sublime."""
    if sublime is None:
        return {}
    return sublime.load_settings(_SETTINGS_FILE)


def get_setting(key, default=None):
    """Return a single setting value with safe fallback."""
    settings = get_settings()
    if hasattr(settings, "get"):
        return settings.get(key, default)
    return default


def is_sms_view(view):
    """Return True if SMS Script IntelliSense should be active for this view."""
    if view is None:
        return False

    settings = view.settings()
    if settings.get("is_widget"):
        return False

    # Per-view explicit override takes precedence
    view_override = settings.get("sms_script_enabled")
    if view_override is not None:
        return bool(view_override)

    if not get_setting("enabled", True):
        return False

    syntax = settings.get("syntax") or ""
    if "SMS Script" in syntax or "LOC.sublime-syntax" in syntax:
        return True

    file_name = view.file_name()
    if file_name:
        _, ext = os.path.splitext(file_name)
        ext = ext.lstrip(".").lower()
        allowed = [str(e).lstrip(".").lower() for e in get_setting("file_extensions", [])]
        if ext in allowed:
            return True

    return False


def _get_json_mtime():
    try:
        return os.path.getmtime(_LOCAL_JSON_PATH)
    except OSError:
        return None


def _load_raw_json():
    if os.path.isfile(_LOCAL_JSON_PATH):
        with open(_LOCAL_JSON_PATH, "r", encoding="utf-8") as handle:
            return json.load(handle), False

    if sublime is not None:
        try:
            text = sublime.load_resource(_RESOURCE_PATH)
            return json.loads(text), True
        except Exception:
            pass

    with open(_LOCAL_JSON_PATH, "r", encoding="utf-8") as handle:
        return json.load(handle), False


def reload_registry():
    """Force reload of macros.json into the thread-safe cache."""
    global _CACHED_DATA, _CACHED_BY_NAME, _CACHED_MTIME, _CACHED_FROM_RESOURCE
    mtime = _get_json_mtime()
    data, from_res = _load_raw_json()
    by_name = {}
    for macro in data.get("macros", []):
        canonical = macro.get("name", "")
        if canonical:
            by_name[canonical.lower()] = macro
        for alias in macro.get("aliases", []):
            if alias:
                by_name[alias.lower()] = macro

    with _CACHE_LOCK:
        _CACHED_DATA = data
        _CACHED_BY_NAME = by_name
        _CACHED_MTIME = mtime
        _CACHED_FROM_RESOURCE = from_res
    return data


def get_registry():
    """Return the parsed macros.json dictionary (auto-reloading when modified on disk)."""
    with _CACHE_LOCK:
        cached = _CACHED_DATA
        cached_mtime = _CACHED_MTIME
        from_res = _CACHED_FROM_RESOURCE
    if cached is not None:
        if from_res:
            return cached
        mtime = _get_json_mtime()
        if mtime == cached_mtime:
            return cached
    return reload_registry()


def get_all_macros():
    return get_registry().get("macros", [])


def get_tables():
    return get_registry().get("tables", {})


def lookup_macro(name):
    """Look up a macro definition by exact name or alias (case-insensitive, supporting @, ®, ©, Ž)."""
    if not name:
        return None
    if name[0] in MACRO_PREFIX_CHARS:
        name = "@" + name[1:]
    else:
        name = "@" + name
    get_registry()
    with _CACHE_LOCK:
        by_name = _CACHED_BY_NAME
    return by_name.get(name.lower()) if by_name else None


def decode_dynamic_date_token(token):
    """
    Decode an @Dabc[+/-###] or @Dabcdef token (with @, ®, ©, or Ž prefix) into a structured dict,
    or return None if the token does not match a dynamic date macro.
    """
    if not token or len(token) < 3 or token[0] not in MACRO_PREFIX_CHARS or token[1].upper() != "D":
        return None

    tables = get_tables()
    formats = tables.get("date_formats", {})
    periods = tables.get("date_periods", {})
    boundaries = tables.get("date_boundaries", {})
    units = tables.get("date_units", {})

    match = _DABC_RE.match(token)
    if match:
        a, b, c, sign1, offset1, sign2, offset2 = match.groups()
        sign = sign1 or sign2
        offset = offset1 or offset2
        a_u, b_u = a.upper(), b.upper()
        c_u = c.upper() if c else "D"
        result = {
            "kind": "@Dabc",
            "token": token,
            "format_code": a_u,
            "format_desc": formats.get(a_u, "Unknown"),
            "period_code": b_u,
            "period_desc": periods.get(b_u, "Unknown"),
            "boundary_code": c_u,
            "boundary_desc": boundaries.get(c_u, "Unknown"),
            "offset": "{}{}".format(sign, offset) if sign and offset else None,
            "offset_desc": "{}{} day(s)".format(sign, int(offset)) if sign and offset else None,
        }
        return result

    match = _DABCDEF_RE.match(token)
    if match:
        a, b, sign, unit, count, f = match.groups()
        a_u, b_u, unit_u, f_u = a.upper(), b.upper(), unit.upper(), f.upper()
        return {
            "kind": "@Dabcdef",
            "token": token,
            "format_code": a_u,
            "format_desc": formats.get(a_u, "Unknown"),
            "period_code": b_u,
            "period_desc": periods.get(b_u, "Unknown"),
            "sign": sign,
            "unit_code": unit_u,
            "unit_desc": units.get(unit_u, "Unknown"),
            "count": int(count),
            "boundary_code": f_u,
            "boundary_desc": boundaries.get(f_u, "Unknown"),
        }

    return None


def _snap_period(base_date, period_code, boundary_code):
    """Snap `base_date` to the start ('D') or finish ('F') of `period_code`."""
    p = (period_code or "D").upper()
    b = (boundary_code or "D").upper()

    if p in ("D", "S"):
        return base_date
    if p == "W":
        # US retail SMS week: Sunday (start) .. Saturday (finish)
        days_since_sunday = (base_date.weekday() + 1) % 7
        start = base_date - datetime.timedelta(days=days_since_sunday)
        return start if b == "D" else start + datetime.timedelta(days=6)
    if p == "M":
        if b == "D":
            return datetime.date(base_date.year, base_date.month, 1)
        last_day = calendar.monthrange(base_date.year, base_date.month)[1]
        return datetime.date(base_date.year, base_date.month, last_day)
    if p == "Y":
        return datetime.date(base_date.year, 1, 1) if b == "D" else datetime.date(base_date.year, 12, 31)
    if p == "C":
        cent_start = (base_date.year // 100) * 100
        return datetime.date(cent_start, 1, 1) if b == "D" else datetime.date(cent_start + 99, 12, 31)
    return base_date


def _add_calendar_months(dt, months):
    """Shift a date by `months` calendar months, clamping to month length."""
    month_index = (dt.year * 12 + (dt.month - 1)) + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    year = max(1, min(9999, year))
    max_day = calendar.monthrange(year, month)[1]
    return datetime.date(year, month, min(dt.day, max_day))


def _format_sms_date(dt, format_code):
    """Format a `datetime.date` using SMS dynamic date format code `a`."""
    fc = (format_code or "S").upper()
    year_short_1 = str(dt.year % 10)
    if fc in ("S", "W"):
        return dt.strftime("%m/%d/%Y")
    if fc == "J":
        return dt.strftime("%Y%j")
    if fc == "I":
        return dt.strftime("%Y%m%d")
    if fc == "D":
        return dt.strftime("%d")
    if fc == "M":
        return dt.strftime("%m")
    if fc == "Y":
        return dt.strftime("%Y")
    if fc == "6":
        return dt.strftime("%y%m%d")
    if fc == "5":
        return "{}{}".format(year_short_1, dt.strftime("%m%d"))
    if fc == "3":
        return "{}{}".format(year_short_1, dt.strftime("%m"))
    if fc in ("A", "P"):
        return dt.strftime("%m%d%Y")
    if fc == "F":
        return dt.strftime("%d%m%Y")
    if fc == "2":
        return dt.strftime("%y")
    if fc == "X":
        return dt.strftime("%Y-%m-%d")
    if fc == "L":
        return dt.strftime("%B %d, %Y").replace(" 0", " ")
    return dt.strftime("%m/%d/%Y")


def evaluate_dynamic_date(decoded, ref_date=None):
    """Evaluate a decoded @Dabc / @Dabcdef dict and return a formatted date string."""
    if not decoded or not isinstance(decoded, dict):
        return ""

    if isinstance(ref_date, datetime.datetime):
        base = ref_date.date()
    elif isinstance(ref_date, datetime.date):
        base = ref_date
    else:
        base = datetime.date.today()

    kind = decoded.get("kind")
    period = decoded.get("period_code", "D")
    boundary = decoded.get("boundary_code", "D")

    if kind == "@Dabc":
        target = _snap_period(base, period, boundary)
        offset = decoded.get("offset")
        if offset:
            target = target + datetime.timedelta(days=int(offset))
        return _format_sms_date(target, decoded.get("format_code", "S"))

    if kind == "@Dabcdef":
        delta_sign = -1 if decoded.get("sign") == "-" else 1
        count = int(decoded.get("count", 0)) * delta_sign
        unit = (decoded.get("unit_code") or "D").upper()
        shifted = base
        if unit == "D":
            shifted = base + datetime.timedelta(days=count)
        elif unit == "W":
            shifted = base + datetime.timedelta(weeks=count)
        elif unit == "M":
            shifted = _add_calendar_months(base, count)
        elif unit == "Y":
            shifted = _add_calendar_months(base, count * 12)
        target = _snap_period(shifted, period, boundary)
        return _format_sms_date(target, decoded.get("format_code", "S"))

    return ""


def decode_fmt_spec(spec):
    """
    Decode the first argument (format specifier) of an @FMT(spec, ...) call.
    Returns a structured dict describing the format operation, or None if unrecognized.
    """
    if not spec:
        return None
    raw = spec.strip().strip("'\"")
    if not raw:
        return None
    upper = raw.upper()

    tables = get_tables()
    fmt_codes = tables.get("fmt_codes", {})

    # 1. Exact fixed code (CMP, POS, CHR, 2HTML, Z#, TRIMZERO, etc.)
    if upper in fmt_codes:
        return {
            "kind": "code",
            "spec": upper,
            "category": "Format Code",
            "description": fmt_codes[upper],
        }

    # 2. Source date format D<a><b><c>[+/-...] (without leading @)
    if upper.startswith("D"):
        date_decoded = decode_dynamic_date_token("@" + raw)
        if date_decoded is not None:
            return {
                "kind": "date",
                "spec": upper,
                "category": "Source Date Format -> SQL Date",
                "description": "Convert non-SQL date from {} ({}) to SQL format (MM/DD/YYYY).".format(
                    upper, date_decoded["format_desc"]
                ),
                "date_info": date_decoded,
            }

    # 3. Numeric formatting ($w:d, #w:d, %w:d)
    m_num = _FMT_NUMERIC_RE.match(raw)
    if m_num:
        sym, width, dec = m_num.groups()
        kind_map = {
            "$": "Currency amount (Windows setting)",
            "#": "Quantity",
            "%": "Percentage",
        }
        return {
            "kind": "numeric",
            "spec": raw,
            "category": "Numeric Formatting",
            "description": "{}: space-padded to {} character(s), {} decimal digit(s).".format(
                kind_map.get(sym, "Numeric"), int(width), int(dec)
            ),
        }

    # 4. Custom-padded numeric (!c:w:d)
    m_pad = _FMT_PAD_NUM_RE.match(raw)
    if m_pad:
        pad_ch, width, dec = m_pad.groups()
        return {
            "kind": "numeric_pad",
            "spec": raw,
            "category": "Padded Numeric Formatting",
            "description": "Quantity padded with '{}' to {} character(s), {} decimal digit(s).".format(
                pad_ch, int(width), int(dec)
            ),
        }

    # 5. Substring S<start>:<len>
    m_sub = _FMT_SUBSTR_RE.match(raw)
    if m_sub:
        start, length = m_sub.groups()
        return {
            "kind": "substring",
            "spec": upper,
            "category": "Substring Slice",
            "description": "Start at character {} (1-based) and take {} character(s).".format(
                int(start), int(length)
            ),
        }

    # 6. Multi-line word-wrap (M|L|R|C)<1..4>:<len>
    m_ml = _FMT_MULTILINE_RE.match(raw)
    if m_ml:
        align, line_no, max_len = m_ml.groups()
        align_u = align.upper()
        align_map = {
            "M": "Default word-wrap",
            "L": "Left-justified word-wrap",
            "R": "Right-justified word-wrap",
            "C": "Center-justified word-wrap",
        }
        return {
            "kind": "multiline",
            "spec": upper,
            "category": "Multi-Line Label Formatting",
            "description": "{} - Line {} of up to 4, max length {} character(s) without cutting words.".format(
                align_map.get(align_u, "Word-wrap"), int(line_no), int(max_len)
            ),
        }

    # 7. Single-line string slice / alignment (L<n>, R<n>, C<n>)
    m_slice = _FMT_SLICE_SINGLE_RE.match(raw)
    if m_slice:
        mode, count = m_slice.groups()
        mode_u = mode.upper()
        mode_map = {
            "L": "Take first {} character(s) from the left.",
            "R": "Take last {} character(s) from the right.",
            "C": "Center string in {} character(s).",
        }
        return {
            "kind": "slice",
            "spec": upper,
            "category": "Alphanumeric Formatting",
            "description": mode_map[mode_u].format(int(count)),
        }

    return None


def scan_wizard_variables(text):
    """
    Scan SMS Script text for declared wizard variables.
    Returns list of `(var_name, line_no_1based, source_macro)` tuples.
    """
    if not text:
        return []
    found = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for m in _WIZ_SET_RE.finditer(line):
            var = m.group(1).strip()
            if var:
                macro = m.group(0).split("(")[0].strip()
                found.append((var, line_no, macro))
        for m in _WIZ_UI_RE.finditer(line):
            var = m.group(1).strip()
            if var and var.upper() != "DETAIL":
                macro = m.group(0).split("(")[0].strip()
                found.append((var, line_no, macro))
        for m in _WIZ_FIL_RE.finditer(line):
            macro = m.group(0).split("(")[0].strip()
            v1 = (m.group(1) or "").strip()
            v2 = (m.group(2) or "").strip()
            if v1 and v1.upper() != "FRM":
                found.append((v1, line_no, macro))
            if v2:
                found.append((v2, line_no, macro))
    return found


def lint_sms_script(text):
    """
    Run static SMS Script checks on `text`.
    Returns a sorted list of `(line_no_1based, severity, message)` tuples.
    """
    if not text:
        return []

    findings = []
    lines = text.splitlines()

    # 1. Wizard variable definitions and undefined @WIZGET/@WIZEXIST reads
    defined_vars = {var.upper() for var, _, _ in scan_wizard_variables(text)}
    for line_no, line in enumerate(lines, start=1):
        for m in _WIZ_READ_RE.finditer(line):
            var_name = m.group(1).strip()
            if var_name and var_name.upper() not in defined_vars:
                findings.append((
                    line_no,
                    "warning",
                    "Wizard variable '{}' is read before/without assignment in this file.".format(var_name),
                ))

    # 2. Unclosed @WIZINIT without @WIZDISPLAY
    init_lines = []
    display_count = 0
    for line_no, line in enumerate(lines, start=1):
        if _WIZINIT_RE.search(line):
            init_lines.append(line_no)
        if _WIZDISPLAY_RE.search(line):
            display_count += len(_WIZDISPLAY_RE.findall(line))
    if len(init_lines) > display_count:
        findings.append((
            init_lines[-1],
            "warning",
            "@WIZINIT block has no matching @WIZDISPLAY.",
        ))

    # 3. Malformed @D... date tokens (e.g. @DSM-1MD)
    for line_no, line in enumerate(lines, start=1):
        for m in _SUSPECT_D_TOKEN_RE.finditer(line):
            tok = m.group(1)
            if decode_dynamic_date_token(tok) is None:
                findings.append((
                    line_no,
                    "warning",
                    "Malformed dynamic date token '{}' (expected format @D<a><b><+|->unit+count+D|F).".format(tok),
                ))

    # 4. Macro call paren balance + @FMT(CMP, ...) unescaped '@' in true/false branches
    n = len(text)
    line_starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            line_starts.append(idx + 1)

    def _offset_to_line(offset):
        lo, hi = 0, len(line_starts) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if line_starts[mid] <= offset:
                lo = mid + 1
            else:
                hi = mid - 1
        return hi + 1

    for match in _MACRO_CALL_HEAD_RE.finditer(text):
        macro_name = match.group(2).upper()
        if not lookup_macro("@" + macro_name):
            continue
        open_idx = match.end() - 1
        depth = 1
        j = open_idx + 1
        arg_parts = []
        arg_start = j
        closed = False
        while j < n:
            ch = text[j]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    arg_parts.append(text[arg_start:j])
                    closed = True
                    break
            elif ch == "," and depth == 1:
                arg_parts.append(text[arg_start:j])
                arg_start = j + 1
            j += 1

        call_line = _offset_to_line(match.start())
        if not closed:
            findings.append((
                call_line,
                "error",
                "Unclosed macro call '{}{}(' is missing a closing ')'.".format(
                    match.group(1), match.group(2)
                ),
            ))
        elif macro_name == "FMT" and len(arg_parts) >= 3 and arg_parts[0].strip().strip("'\"").upper() == "CMP":
            for b_idx, branch_text in enumerate(arg_parts[2:4], start=1):
                if re.search(r"@[A-Za-z_]", branch_text):
                    findings.append((
                        call_line,
                        "info",
                        "Unescaped '@' in @FMT(CMP, ...) branch {}; consider '®' or '©' for deferred evaluation.".format(
                            b_idx
                        ),
                    ))

    # Sort deterministically by line number and message
    findings.sort(key=lambda item: (item[0], item[2]))
    return findings

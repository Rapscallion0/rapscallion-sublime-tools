import fnmatch
import os
import re

import sublime
import sublime_plugin

SETTINGS_FILE = "RapscallionSyntax.sublime-settings"
LOC_SYNTAX = "Packages/RapscallionSyntax/LOC.sublime-syntax"

_LOC_DIRECTIVE_RE = re.compile(
    r"(?i)(?:^|[\s'\"(])(?:[Ž®©]@?|@)(?:WIZINIT|WIZSET|WIZGET|WIZRPL|WIZEDIT|WIZDATE|WIZDETAIL|WIZDISPLAY|WIZMENU|WIZFIL|WIZCLR|DBSELECT|DBGEN|DBHOT|DBROW|DBVIEW|DBTABLE|MACSIL|IMPORT_SIL|FMT\()",
    re.MULTILINE,
)

_MANUAL_SQL_SYNTAX_SKIP = set()


def _starts_with_sil_create(sample_text):
    for raw_line in (sample_text or "").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("--") or stripped.startswith("#"):
            continue
        return stripped.upper().startswith("@CREATE(")
    return False


def _matches_path_pattern(file_path, patterns):
    if not file_path or not patterns:
        return False
    norm = os.path.abspath(file_path).replace("\\", "/")
    norm_lower = norm.lower()
    for pat in patterns:
        if not isinstance(pat, str) or not pat.strip():
            continue
        pat_norm = pat.strip().replace("\\", "/").lower()
        if fnmatch.fnmatch(norm_lower, pat_norm):
            return True
        if pat_norm.startswith("**/") and fnmatch.fnmatch(norm_lower, "*/" + pat_norm[3:]):
            return True
    return False


def should_assign_loc_syntax(file_path, sample_text, settings):
    if not settings or not settings.get("loc_sql_auto_detect", True):
        return False
    if _starts_with_sil_create(sample_text):
        return False

    is_sql = bool(file_path and file_path.lower().endswith(".sql"))
    if not is_sql:
        return False

    patterns = settings.get("loc_sql_path_patterns", ["**/Office/**/*.sql"])
    if isinstance(patterns, list) and _matches_path_pattern(file_path, patterns):
        return True

    if settings.get("loc_sql_detect_directives", True) and sample_text:
        if _LOC_DIRECTIVE_RE.search(sample_text):
            return True

    return False


class LocSyntaxDetectorListener(sublime_plugin.EventListener):
    """Assigns LOC syntax to matching .sql scripts without hijacking standard SQL or SIL."""

    def _maybe_assign(self, view):
        if not view or not view.is_valid():
            return
        if view.id() in _MANUAL_SQL_SYNTAX_SKIP:
            return
        cur_syntax = str(view.settings().get("syntax", ""))
        if cur_syntax == LOC_SYNTAX:
            return
        if "SIL" in cur_syntax:
            return

        file_path = view.file_name()
        if not file_path or not file_path.lower().endswith(".sql"):
            return

        settings = sublime.load_settings(SETTINGS_FILE)
        sample = view.substr(sublime.Region(0, min(view.size(), 4096)))
        if should_assign_loc_syntax(file_path, sample, settings):
            if sublime.find_resources("LOC.sublime-syntax"):
                view.assign_syntax(LOC_SYNTAX)

    def on_load(self, view):
        try:
            self._maybe_assign(view)
        except Exception as e:
            print("[RapscallionSyntax] Error in on_load: {0}".format(e))

    def on_post_save(self, view):
        try:
            self._maybe_assign(view)
        except Exception as e:
            print("[RapscallionSyntax] Error in on_post_save: {0}".format(e))

    def on_close(self, view):
        try:
            _MANUAL_SQL_SYNTAX_SKIP.discard(view.id())
        except Exception:
            pass

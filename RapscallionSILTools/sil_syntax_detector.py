import sublime
import sublime_plugin

SIL_SYNTAX = "Packages/RapscallionSILTools/SIL (Rainbow).sublime-syntax"
CSV_SYNTAX = "Packages/RapscallionSILTools/CSV (Rainbow).sublime-syntax"
TSV_SYNTAX = "Packages/RapscallionSILTools/TSV (Rainbow).sublime-syntax"
LEGACY_SYNTAX = "Packages/SILTools/SIL (Rainbow).sublime-syntax"


def _starts_with_sil_create(text):
    """Return True if the first non-blank, non-comment (`--`/`#`) line starts with `@CREATE(`."""
    if not text:
        return False
    for raw_line in text.splitlines()[:50]:
        s = raw_line.strip()
        if not s:
            continue
        if s.startswith("--") or s.startswith("#"):
            continue
        return s.upper().startswith("@CREATE(")
    return False


def _resolve_target_syntax(view, settings=None):
    """Determine the appropriate Rainbow syntax path for SIL, CSV, or TSV views."""
    if not view or not view.is_valid():
        return None
    if view.settings().get("is_rapscallion_zip_view", False):
        return None
    if view.settings().get("is_sil_scratchpad", False) or view.settings().get("is_sil_query_bar", False):
        return None

    fname = (view.file_name() or "").lower()
    if fname.endswith(".sil"):
        return SIL_SYNTAX

    sample = view.substr(sublime.Region(0, min(view.size(), 4096)))
    if _starts_with_sil_create(sample):
        return SIL_SYNTAX

    if settings is None:
        settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    if not bool(settings.get("auto_assign_csv_rainbow_syntax", True)):
        return None

    tab_name = view.name() or ""
    if fname.endswith(".tsv") or "Results.tsv" in tab_name or "Frequency.tsv" in tab_name:
        return TSV_SYNTAX

    if fname.endswith(".csv") or "Results.csv" in tab_name or "Frequency.csv" in tab_name:
        preferred = str(settings.get("preferred_csv_syntax", "") or "").strip()
        return preferred if preferred else CSV_SYNTAX

    return None


def _assign_if_needed(view, force=False, settings=None):
    if not view or not view.is_valid():
        return
    cur_syntax = view.settings().get("syntax")
    if cur_syntax == LEGACY_SYNTAX:
        view.assign_syntax(SIL_SYNTAX)
        view.settings().set("sil_syntax_auto_checked", True)
        return

    if not force and view.settings().get("sil_syntax_auto_checked"):
        return

    target = _resolve_target_syntax(view, settings=settings)
    view.settings().set("sil_syntax_auto_checked", True)
    if target and cur_syntax != target:
        view.assign_syntax(target)


def plugin_loaded():
    """Migrates legacy syntax paths and applies Rainbow syntaxes to open SIL/CSV/TSV tabs."""
    settings = sublime.load_settings("RapscallionSILTools.sublime-settings")
    for window in sublime.windows():
        for view in window.views():
            try:
                _assign_if_needed(view, force=False, settings=settings)
            except Exception as e:
                print(f"[Rapscallion Tools: SIL] Error in plugin_loaded: {e}")


class AutoSilSyntaxDetector(sublime_plugin.EventListener):
    """Automatically assigns Rainbow syntaxes for .sil, .csv, .tsv files, @CREATE( buffers, and Results tabs."""

    def on_load(self, view):
        try:
            self.check_and_assign(view, force=True)
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_load: {e}")

    def on_post_save(self, view):
        try:
            self.check_and_assign(view, force=True)
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_post_save: {e}")

    def on_activated(self, view):
        try:
            self.check_and_assign(view, force=False)
        except Exception as e:
            print(f"[Rapscallion Tools: SIL] Error in on_activated: {e}")

    def check_and_assign(self, view, force=False):
        _assign_if_needed(view, force=force)


class SilShowDocsCommand(sublime_plugin.WindowCommand):
    """Opens the package README directly inside Sublime Text."""

    def run(self):
        self.window.run_command("open_file", {
            "file": "${packages}/RapscallionSILTools/README.md"
        })

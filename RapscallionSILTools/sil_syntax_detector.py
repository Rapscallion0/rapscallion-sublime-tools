import sublime
import sublime_plugin

SIL_SYNTAX = "Packages/RapscallionSILTools/SIL (Rainbow).sublime-syntax"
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


def plugin_loaded():
    """Migrates any open buffers still pointing to the legacy SILTools syntax path."""
    for window in sublime.windows():
        for view in window.views():
            try:
                cur_syntax = view.settings().get("syntax")
                if cur_syntax == LEGACY_SYNTAX:
                    view.assign_syntax(SIL_SYNTAX)
                elif cur_syntax != SIL_SYNTAX and not view.settings().get("sil_syntax_auto_checked"):
                    sample = view.substr(sublime.Region(0, min(view.size(), 4096)))
                    view.settings().set("sil_syntax_auto_checked", True)
                    if _starts_with_sil_create(sample):
                        view.assign_syntax(SIL_SYNTAX)
            except Exception as e:
                print(f"[Rapscallion Tools: SIL] Error in plugin_loaded: {e}")


class AutoSilSyntaxDetector(sublime_plugin.EventListener):
    """Automatically assigns SIL (Rainbow) syntax for .sil files or @CREATE( buffers."""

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
        if not view or not view.is_valid():
            return

        cur_syntax = view.settings().get("syntax")
        if cur_syntax == LEGACY_SYNTAX:
            view.assign_syntax(SIL_SYNTAX)
            view.settings().set("sil_syntax_auto_checked", True)
            return

        if cur_syntax == SIL_SYNTAX:
            view.settings().set("sil_syntax_auto_checked", True)
            return

        if not force and view.settings().get("sil_syntax_auto_checked"):
            return

        view.settings().set("sil_syntax_auto_checked", True)

        fname = view.file_name()
        if fname and fname.lower().endswith(".sil"):
            view.assign_syntax(SIL_SYNTAX)
            return

        sample = view.substr(sublime.Region(0, min(view.size(), 4096)))
        if _starts_with_sil_create(sample):
            view.assign_syntax(SIL_SYNTAX)


class SilShowDocsCommand(sublime_plugin.WindowCommand):
    """Opens the package README directly inside Sublime Text."""

    def run(self):
        self.window.run_command("open_file", {
            "file": "${packages}/RapscallionSILTools/README.md"
        })

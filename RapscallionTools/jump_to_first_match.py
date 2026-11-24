import sublime
import sublime_plugin


class JumpToFirstMatchCommand(sublime_plugin.WindowCommand):
    """Jump to the first match of the active find pattern, preserving cursor if no match exists."""

    def run(self):
        view = self.window.active_view()
        if not view:
            return

        self.window.focus_view(view)
        orig_sel = [sublime.Region(r.a, r.b) for r in view.sel()]
        orig_vp = view.viewport_position()

        view.sel().clear()
        view.sel().add(sublime.Region(0, 0))
        view.run_command("find_next")

        new_sel = list(view.sel())
        if len(new_sel) == 1 and new_sel[0].empty() and new_sel[0].begin() == 0:
            view.sel().clear()
            for r in orig_sel:
                view.sel().add(r)
            view.set_viewport_position(orig_vp, False)
            sublime.status_message("[RapscallionTools] Jump to First Match: No match found.")

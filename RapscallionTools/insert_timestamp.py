from datetime import datetime, timezone
import sublime
import sublime_plugin


def _is_utc_format(fmt, explicit_utc=False):
    if explicit_utc or "%Z" in (fmt or ""):
        return True
    cleaned = (fmt or "").strip().rstrip("])}> ")
    return cleaned.endswith("Z")


class InsertTimestampCommand(sublime_plugin.TextCommand):
    """Insert a formatted local or UTC timestamp across all cursors safely."""

    def run(self, edit, format="%Y-%m-%d %H:%M:%S", utc=False):
        try:
            now = datetime.now(timezone.utc) if _is_utc_format(format, utc) else datetime.now()
            stamp = now.strftime(format)
        except ValueError as e:
            sublime.status_message(f"[RapscallionTools] Invalid timestamp format: {e}")
            return

        for region in reversed(list(self.view.sel())):
            if region.empty():
                self.view.insert(edit, region.b, stamp)
            else:
                self.view.replace(edit, region, stamp)

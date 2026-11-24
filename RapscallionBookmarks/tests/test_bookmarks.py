"""Unit tests for RapscallionBookmarks with mocked Sublime Text 4 API."""

import json
import os
import sys
import tempfile
from typing import Any, cast
import types
import unittest


def _install_sublime_mocks():
    sublime: Any = types.ModuleType("sublime")
    sublime.Region = lambda a, b=None: types.SimpleNamespace(
        begin=lambda: min(a, a if b is None else b),
        end=lambda: max(a, a if b is None else b),
        empty=lambda: (b is None or a == b),
        a=a,
        b=a if b is None else b,
    )
    sublime.HIDE_ON_MOUSE_MOVE_AWAY = 1
    sublime.MONOSPACE_FONT = 1
    sublime.ENCODED_POSITION = 2
    sublime.TRANSIENT = 4
    sublime.PERSISTENT = 8
    sublime.HIDDEN = 16
    sublime.DRAW_NO_FILL = 32
    sublime.DRAW_NO_OUTLINE = 64
    sublime.KIND_ID_MARKUP = 1
    sublime.load_settings = lambda name: {}
    sublime.save_settings = lambda name: None
    sublime.status_message = lambda msg: None
    sublime.set_timeout = lambda fn, ms=0: None
    sublime.packages_path = lambda: tempfile.gettempdir()

    sublime_plugin: Any = types.ModuleType("sublime_plugin")
    sublime_plugin.TextCommand = type("TextCommand", (), {"__init__": lambda self, view=None: setattr(self, "view", view)})
    sublime_plugin.WindowCommand = type("WindowCommand", (), {"__init__": lambda self, window=None: setattr(self, "window", window)})
    sublime_plugin.EventListener = type("EventListener", (), {})

    sys.modules["sublime"] = sublime
    sys.modules["sublime_plugin"] = sublime_plugin


WORKSPACE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

_install_sublime_mocks()
from RapscallionBookmarks import rapscallion_bookmarks as rb  # noqa: E402


class _FakeSettings:
    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def get(self, k, d=None):
        return self.data.get(k, d)

    def set(self, k, v):
        self.data[k] = v

    def has(self, k):
        return k in self.data

    def erase(self, k):
        self.data.pop(k, None)


class _FakeBufferView:
    def __init__(self, text, window=None, file_name=None, settings=None):
        self.lines = text.splitlines()
        self.text = text
        self._window = window
        self._file_name = file_name
        self._settings = _FakeSettings(settings)
        self._regions = {}
        self.statuses = {}
        self._sel = [rb.sublime.Region(0, 0)]

    def is_valid(self):
        return True

    def window(self):
        return self._window

    def file_name(self):
        return self._file_name

    def settings(self):
        return self._settings

    def sel(self):
        return self._sel

    def text_point(self, row, col):
        offset = sum(len(ln) + 1 for ln in self.lines[:row]) + col
        return min(offset, len(self.text))

    def rowcol(self, pt):
        rem = pt
        for r, ln in enumerate(self.lines):
            if rem <= len(ln):
                return r, rem
            rem -= len(ln) + 1
        return max(0, len(self.lines) - 1), 0

    def line(self, pt):
        r, _ = self.rowcol(pt)
        start = sum(len(ln) + 1 for ln in self.lines[:r])
        end = start + len(self.lines[r]) if r < len(self.lines) else start
        return rb.sublime.Region(start, end)

    def substr(self, reg):
        return self.text[reg.begin():reg.end()]

    def get_regions(self, key):
        return self._regions.get(key, [])

    def set_regions(self, key, regs):
        self._regions[key] = regs

    def set_status(self, k, v):
        self.statuses[k] = v

    def erase_status(self, k):
        self.statuses.pop(k, None)

    def viewport_extent(self):
        return (1000.0, 600.0)


class _FakeWindow:
    def __init__(self, folders=None):
        self._id = 99
        self._folders = list(folders or [])
        self._settings = _FakeSettings()
        self._views = []

    def id(self):
        return self._id

    def is_valid(self):
        return True

    def folders(self):
        return self._folders

    def settings(self):
        return self._settings

    def views(self):
        return self._views

    def views_in_group(self, g):
        return self._views

    def sheets(self):
        return []

    def layout(self):
        return {"cols": [0.0, 1.0], "rows": [0.0, 1.0], "cells": [[0, 0, 1, 1]]}

    def active_view(self):
        return self._views[0] if self._views else None

    def active_panel(self):
        return None


class TestRapscallionBookmarks(unittest.TestCase):
    def setUp(self):
        rb.BookmarkStorage.clear_cache()

    def test_storage_cache_atomic_save_and_corrupt_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            win = _FakeWindow([tmpdir])
            sample_file = os.path.join(tmpdir, "src", "app.py")
            os.makedirs(os.path.dirname(sample_file), exist_ok=True)
            with open(sample_file, "w", encoding="utf-8") as f:
                f.write("print('hi')\n")

            data = {
                "src/app.py": [
                    {"name": "Entry", "line": 0, "col": -2, "len": 0, "preview": "print('hi')", "category": "todo"}
                ]
            }
            rb.BookmarkStorage.save(win, data)
            loaded = rb.BookmarkStorage.load(win)
            self.assertIn("src/app.py", loaded)
            b = loaded["src/app.py"][0]
            self.assertEqual(b["line"], 1)  # clamped >= 1
            self.assertEqual(b["col"], 1)   # clamped >= 1
            self.assertTrue(bool(b["id"]))  # UUID backfilled

            # Non-dict JSON fails safely
            sp = rb.get_storage_path(win)
            assert sp is not None
            with open(sp, "w", encoding="utf-8") as f:
                json.dump(["invalid-top-level"], f)
            rb.BookmarkStorage.clear_cache()
            self.assertEqual(rb.BookmarkStorage.load(win), {})

    def test_multi_root_posix_paths_and_normcase(self):
        with tempfile.TemporaryDirectory() as root1, tempfile.TemporaryDirectory() as root2:
            f2 = os.path.join(root2, "sub", "mod.py")
            os.makedirs(os.path.dirname(f2), exist_ok=True)
            with open(f2, "w", encoding="utf-8") as fp:
                fp.write("# mod\n")

            rel = rb.safe_relpath(f2, [root1, root2])
            self.assertEqual(rel, "sub/mod.py")
            resolved = rb.resolve_target_path(rel, [root1, root2])
            assert resolved is not None
            self.assertEqual(os.path.normcase(resolved), os.path.normcase(f2))

    def test_panel_cursor_parser_handles_missing_and_trailing_colons(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            win = _FakeWindow([tmpdir])
            rb.BookmarkStorage.save(win, {
                "pkg/mod.py": [
                    {"id": "abc123", "name": "FuncDef", "line": 12, "col": 5, "preview": "def foo():", "category": "bug"}
                ]
            })
            panel_text = (
                "pkg/mod.py [MISSING]:\n"
                "  12:5      [bug] FuncDef\n"
                "        def foo():\n"
            )
            pview = _FakeBufferView(
                panel_text,
                window=win,
                settings={"rapscallion_bookmarks_panel": True},
            )
            # Place cursor directly on the indented preview line ending with ':'
            pt = pview.text_point(2, 10)
            pview._sel = [rb.sublime.Region(pt, pt)]
            parsed = rb.get_bookmark_from_panel_cursor(pview)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed[0], "pkg/mod.py")
            self.assertEqual(parsed[1], 12)
            self.assertEqual(parsed[2], 5)
            self.assertEqual(parsed[3]["id"], "abc123")

    def test_uuid_drift_sync_on_delete_and_reorder(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            win = _FakeWindow([tmpdir])
            fpath = os.path.join(tmpdir, "demo.py")
            src = "line one\nsecond kept item\n"
            with open(fpath, "w", encoding="utf-8") as fp:
                fp.write(src)

            rb.BookmarkStorage.save(win, {
                "demo.py": [
                    {"id": "id1", "name": "DeletedBm", "line": 1, "col": 1, "preview": "old", "category": ""},
                    {"id": "id2", "name": "SecondBm", "line": 10, "col": 1, "preview": "stale", "category": "todo"},
                ]
            })

            view = _FakeBufferView(src, window=win, file_name=fpath)
            pt2 = view.text_point(1, 0)
            # Simulate deleted first bookmark region and moved second bookmark region
            view.set_regions(f"{rb.TRACK_KEY_PREFIX}id2", [rb.sublime.Region(pt2, pt2)])

            listener = rb.RapscallionBookmarksListener()
            listener.on_pre_save(cast(Any, view))

            updated = rb.BookmarkStorage.load(win)["demo.py"]
            b2 = next(b for b in updated if b["id"] == "id2")
            self.assertEqual(b2["name"], "SecondBm")
            self.assertEqual(b2["line"], 2)
            self.assertEqual(b2["preview"], "second kept item")

    def test_side_sheet_html_uses_theme_vars_and_category_filter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            win = _FakeWindow([tmpdir])
            rb.BookmarkStorage.save(win, {
                "a.py": [
                    {"id": "b1", "name": "Fix <tag> & bug", "line": 3, "col": 1, "preview": "if x < 1:", "category": "bug"},
                    {"id": "b2", "name": "Check todo", "line": 8, "col": 1, "preview": "pass", "category": "todo"},
                ]
            })
            html_out = rb.build_panel_html(win)
            self.assertIn("var(--bluish)", html_out)
            self.assertNotIn("#61afef", html_out)
            self.assertNotIn("color-mix(", html_out)
            self.assertIn("rapscallion_tag_from_sheet", html_out)
            self.assertIn("[MISSING]", html_out)
            self.assertIn("Fix &lt;tag&gt; &amp; bug", html_out)

            # Category filter active
            rb.SHEET_FILTER_BY_WINDOW[win.id()] = "bug"
            filtered_html = rb.build_panel_html(win)
            self.assertIn("Fix &lt;tag&gt; &amp; bug", filtered_html)
            self.assertNotIn("Check todo", filtered_html)


if __name__ == "__main__":
    unittest.main()

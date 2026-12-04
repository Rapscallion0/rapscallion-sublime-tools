"""Unit tests for RapscallionSILTools."""

import html
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, cast
import types
import unittest


PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT_DIR = os.path.dirname(PKG_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)


# ---------------------------------------------------------------------------
# Unified Minimal Sublime Text 4 API Mock Harness
# ---------------------------------------------------------------------------

class FakeRegion:
    def __init__(self, a, b=None):
        self.a = int(a)
        self.b = int(a if b is None else b)

    def begin(self):
        return self.a if self.a <= self.b else self.b

    def end(self):
        return self.b if self.a <= self.b else self.a

    def size(self):
        return abs(self.b - self.a)

    def empty(self):
        return self.a == self.b

    def contains(self, x):
        if isinstance(x, FakeRegion):
            return self.begin() <= x.begin() and x.end() <= self.end()
        return self.begin() <= int(x) <= self.end()

    def intersects(self, x):
        return max(self.begin(), x.begin()) <= min(self.end(), x.end())

    def __eq__(self, other):
        return isinstance(other, FakeRegion) and (self.a, self.b) == (other.a, other.b)

    def __repr__(self):
        return "Region({}, {})".format(self.a, self.b)


class FakePhantom:
    def __init__(self, region, content, layout, on_navigate=None):
        self.region = region
        self.content = content
        self.layout = layout
        self.on_navigate = on_navigate


class FakePhantomSet:
    def __init__(self, view, key=""):
        self.view = view
        self.key = key
        self.phantoms = []

    def update(self, phantoms):
        self.phantoms = list(phantoms)


class FakeSelection(list):
    def add(self, region_or_point):
        if isinstance(region_or_point, FakeRegion):
            self.append(region_or_point)
        else:
            p = int(region_or_point)
            self.append(FakeRegion(p, p))

    def clear(self):
        super().clear()


class FakeSettings:
    def __init__(self, initial=None):
        self._data = dict(initial or {})

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value

    def has(self, key):
        return key in self._data

    def erase(self, key):
        self._data.pop(key, None)


class FakeSyntax:
    def __init__(self, path):
        self.path = path
        base = os.path.basename(path)
        self.name = os.path.splitext(base)[0] if base else "Plain Text"


class FakeCompletionItem:
    def __init__(self, trigger, annotation="", completion="", completion_format=0, kind=(0, "", ""), details=""):
        self.trigger = trigger
        self.annotation = annotation
        self.completion = completion or trigger
        self.completion_format = completion_format
        self.kind = kind
        self.details = details

    @classmethod
    def snippet_completion(cls, trigger, snippet, annotation="", kind=(0, "", ""), details=""):
        return cls(
            trigger=trigger,
            annotation=annotation,
            completion=snippet,
            completion_format=1,
            kind=kind,
            details=details,
        )


class FakeCompletionList:
    def __init__(self, completions=None, flags=0):
        self.completions = list(completions or [])
        self.flags = flags


class FakeView:
    _next_id = 1000

    def __init__(
        self,
        text="",
        file_name=None,
        name="",
        syntax="Packages/Text/Plain text.tmLanguage",
        view_id=None,
        dirty=False,
        virtual_size=None,
        window=None,
    ):
        if view_id is not None:
            self._id = view_id
        else:
            FakeView._next_id += 1
            self._id = FakeView._next_id
        self._text = text
        self._name = name
        self._file_name = file_name
        self._window = window
        self._syntax = syntax
        self._change_count = 1
        self._dirty = dirty
        self._virtual_size = virtual_size
        self._scratch = False
        self._read_only = False
        self._valid = True
        self._settings = FakeSettings({"syntax": syntax})
        self._sel = FakeSelection([FakeRegion(0, 0)])
        self._status = {}
        self._commands = []
        self._last_popup = None
        self._popup_visible = False
        self._match_selector_fn = None
        self._scope_name_fn = None
        self.find_all_calls = 0

    def id(self):
        return self._id

    def size(self):
        return self._virtual_size if self._virtual_size is not None else len(self._text)

    def substr(self, target):
        if isinstance(target, FakeRegion):
            return self._text[target.begin():target.end()]
        idx = int(target)
        return self._text[idx:idx + 1]

    def line(self, point_or_region):
        pos = point_or_region.begin() if isinstance(point_or_region, FakeRegion) else int(point_or_region)
        pos = max(0, min(pos, len(self._text)))
        start = self._text.rfind("\n", 0, pos)
        start = 0 if start == -1 else start + 1
        end = self._text.find("\n", pos)
        if end == -1:
            end = len(self._text)
        if isinstance(point_or_region, FakeRegion) and point_or_region.end() > pos:
            end_pos = max(0, min(point_or_region.end(), len(self._text)))
            end2 = self._text.find("\n", end_pos)
            end = len(self._text) if end2 == -1 else end2
        return FakeRegion(start, end)

    def full_line(self, point_or_region):
        r = self.line(point_or_region)
        end = r.end()
        if end < len(self._text) and self._text[end] == "\n":
            end += 1
        return FakeRegion(r.begin(), end)

    def lines(self, region):
        res = []
        pos = region.begin()
        limit = region.end()
        while True:
            lr = self.line(pos)
            res.append(lr)
            if lr.end() >= limit or lr.end() >= len(self._text):
                break
            pos = lr.end() + 1
        return res

    def rowcol(self, point):
        p = max(0, min(int(point), len(self._text)))
        before = self._text[:p]
        row = before.count("\n")
        last_nl = before.rfind("\n")
        col = p if last_nl == -1 else p - last_nl - 1
        return (row, col)

    def text_point(self, row, col):
        lines = self._text.split("\n")
        if row <= 0:
            line_text = lines[0] if lines else ""
            return min(max(0, col), len(line_text))
        if row >= len(lines):
            return len(self._text)
        offset = sum(len(l) + 1 for l in lines[:row])
        return offset + min(max(0, col), len(lines[row]))

    def insert(self, edit, point, text):
        p = max(0, min(int(point), len(self._text)))
        self._text = self._text[:p] + text + self._text[p:]
        self._change_count += 1
        return len(text)

    def replace(self, edit, region, text):
        a, b = region.begin(), region.end()
        self._text = self._text[:a] + text + self._text[b:]
        self._change_count += 1

    def erase(self, edit, region):
        self.replace(edit, region, "")

    def bump_change_count(self):
        self._change_count += 1

    def find_all(self, pattern, flags=0):
        self.find_all_calls += 1
        return [FakeRegion(m.start(), m.end()) for m in re.finditer(pattern, self._text, flags)]

    def word(self, point):
        p = max(0, min(int(point), len(self._text)))
        m_left = re.search(r"[A-Za-z0-9_]+$", self._text[:p])
        m_right = re.match(r"[A-Za-z0-9_]+", self._text[p:])
        start = m_left.start() if m_left else p
        end = p + (m_right.end() if m_right else 0)
        return FakeRegion(start, end)

    def assign_syntax(self, path):
        self._syntax = path
        self._settings.set("syntax", path)

    def set_syntax_file(self, path):
        self._syntax = path
        self._settings.set("syntax", path)

    def syntax(self):
        return FakeSyntax(self._syntax) if self._syntax else None

    def set_name(self, name):
        self._name = name

    def name(self):
        return self._name

    def file_name(self):
        return self._file_name

    def set_scratch(self, flag):
        self._scratch = bool(flag)

    def is_scratch(self):
        return self._scratch

    def set_read_only(self, flag):
        self._read_only = bool(flag)

    def is_read_only(self):
        return self._read_only

    def change_count(self):
        return self._change_count

    def is_valid(self):
        return self._valid

    def is_dirty(self):
        return self._dirty

    def settings(self):
        return self._settings

    def sel(self):
        return self._sel

    def window(self):
        return self._window

    def set_status(self, key, value):
        self._status[key] = value

    def erase_status(self, key):
        self._status.pop(key, None)

    def show(self, pt, show_surrounds=True):
        pass

    def show_at_center(self, pt):
        pass

    def set_viewport_position(self, xy, animate=True):
        pass

    def match_selector(self, point, selector):
        if self._match_selector_fn:
            return self._match_selector_fn(point, selector)
        return False

    def score_selector(self, point, selector):
        if self._match_selector_fn:
            return 1 if self._match_selector_fn(point, selector) else 0
        return 1 if ("SIL" in str(self._settings.get("syntax", "")) and selector == "text.rainbow.sil") else 0

    def scope_name(self, point):
        if self._scope_name_fn:
            return self._scope_name_fn(point)
        return "source.sil"

    def style_for_scope(self, scope):
        return {}

    def show_popup(self, content, flags=0, location=-1, max_width=800, max_height=600, on_navigate=None, on_hide=None):
        self._popup_visible = True
        self._last_popup = {
            "content": content,
            "flags": flags,
            "location": location,
            "on_navigate": on_navigate,
            "on_hide": on_hide,
        }

    def update_popup(self, content):
        if self._last_popup is not None:
            self._last_popup["content"] = content

    def visible_region(self):
        return FakeRegion(0, len(self._text))

    def hide_popup(self):
        self._popup_visible = False

    def is_popup_visible(self):
        return self._popup_visible

    def run_command(self, cmd, args=None):
        args = args or {}
        self._commands.append((cmd, args))
        if cmd == "append":
            self.insert(None, self.size(), args.get("characters", ""))
        elif cmd == "insert":
            chars = args.get("characters", "")
            pt = self._sel[0].end() if self._sel else 0
            self.insert(None, pt, chars)
            self._sel.clear()
            self._sel.add(FakeRegion(pt + len(chars), pt + len(chars)))
        elif cmd == "sil_query_bar_ensure_header":
            sil_sqlite_query.SilQueryBarEnsureHeaderCommand(cast(Any, self)).run(None)
        elif cmd == "sil_query_bar_select_all":
            sil_sqlite_query.SilQueryBarSelectAllCommand(cast(Any, self)).run(None)
        elif cmd == "sil_replace_buffer_content":
            if hasattr(sil_sqlite_query, "SilReplaceBufferContentCommand"):
                sil_sqlite_query.SilReplaceBufferContentCommand(cast(Any, self)).run(None, **args)
            else:
                self._text = args.get("content", "")
                self._change_count += 1
        elif cmd == "sil_apply_updates":
            sil_sqlite_query.SilApplyUpdatesCommand(cast(Any, self)).run(None, **args)
        elif cmd == "sil_preview_updates":
            sil_sqlite_query.SilPreviewUpdatesCommand(cast(Any, self)).run(None)
        elif cmd == "sil_export_updated_copy":
            sil_sqlite_query.SilExportUpdatedCopyCommand(cast(Any, self)).run(None)
        elif cmd == "sil_undo_last_update":
            sil_sqlite_query.SilUndoLastUpdateCommand(cast(Any, self)).run(None)
        elif cmd == "sil_discard_updates":
            sil_sqlite_query.SilDiscardUpdatesCommand(cast(Any, self)).run(None, **args)


class FakeWindow:
    _next_id = 10

    def __init__(self):
        FakeWindow._next_id += 1
        self._id = FakeWindow._next_id
        self._views = []
        self._active_view = None
        self._panels = {}
        self._active_panel = None
        self._commands = []
        self._status_messages = []
        self._last_quick_panel = None
        self._last_input_panel = None

    def id(self):
        return self._id

    def is_valid(self):
        return True

    def add_view(self, view, activate=True):
        view._window = self
        self._views.append(view)
        if activate or self._active_view is None:
            self._active_view = view
        return view

    def views(self):
        return list(self._views)

    def active_view(self):
        return self._active_view

    def focus_view(self, view):
        if view in self._views:
            self._active_view = view

    def new_file(self, flags=0, syntax=""):
        v = FakeView(window=self)
        self._views.append(v)
        self._active_view = v
        return v

    def create_output_panel(self, name, unlisted=False):
        v = FakeView(window=self)
        self._panels[name] = v
        return v

    def find_output_panel(self, name):
        return self._panels.get(name)

    def active_panel(self):
        return self._active_panel

    def run_command(self, cmd, args=None):
        args = args or {}
        self._commands.append((cmd, args))
        if cmd == "show_panel":
            self._active_panel = args.get("panel")
        elif cmd == "hide_panel":
            self._active_panel = None
        elif cmd == "sil_sqlite_query" and self._active_view:
            sil_sqlite_query.SilSqliteQueryCommand(self._active_view).run(None, **args)
        elif cmd == "sil_column_frequency" and self._active_view:
            sil_sqlite_query.SilColumnFrequencyCommand(self._active_view).run(None, **args)

    def show_quick_panel(self, items, on_select, flags=0, selected_index=-1, on_highlight=None):
        self._last_quick_panel = (items, on_select, flags)

    def show_input_panel(self, caption, initial_text, on_done, on_change, on_cancel):
        self._last_input_panel = (caption, initial_text, on_done, on_change, on_cancel)

    def status_message(self, msg):
        self._status_messages.append(msg)

    def extract_variables(self):
        return {}


class FakeSublimeModule(types.ModuleType):
    def __init__(self, packages_dir):
        super().__init__("sublime")
        self.LAYOUT_INLINE = 1
        self.LAYOUT_BELOW = 2
        self.LAYOUT_BLOCK = 4
        self.HOVER_TEXT = 1
        self.HIDE_ON_MOUSE_MOVE_AWAY = 1
        self.HTML = 1
        self.MONOSPACE_FONT = 1
        self.COOPERATE_WITH_AUTO_COMPLETE = 2
        self.INHIBIT_WORD_COMPLETIONS = 8
        self.INHIBIT_EXPLICIT_COMPLETIONS = 16
        self.OP_EQUAL = 0
        self.OP_NOT_EQUAL = 1
        self.OP_REGEX_MATCH = 2
        self.OP_NOT_REGEX_MATCH = 3
        self.OP_REGEX_CONTAINS = 4
        self.OP_NOT_REGEX_CONTAINS = 5
        self.KIND_VARIABLE = (1, "v", "Variable")
        self.KIND_SNIPPET = (2, "s", "Snippet")
        self.KIND_KEYWORD = (3, "k", "Keyword")
        self.KIND_TYPE = (4, "t", "Type")
        self.KIND_FUNCTION = (5, "f", "Function")
        self.KIND_AMBIGUOUS = (0, "?", "")
        self.Region = FakeRegion
        self.Phantom = FakePhantom
        self.PhantomSet = FakePhantomSet
        self.CompletionItem = FakeCompletionItem
        self.CompletionList = FakeCompletionList
        self._packages_dir = packages_dir
        self._windows = []
        self._settings_map = {}
        self._clipboard = ""
        self._errors = []
        self._messages = []
        self._timers = []

    def reset(self, packages_dir):
        self._packages_dir = packages_dir
        self._windows = []
        self._settings_map = {
            "RapscallionSILTools.sublime-settings": FakeSettings({
                "hover_enabled": True,
                "hover_show_value": True,
                "hover_max_value_length": 80,
                "hover_show_actions": True,
                "hover_filter_auto_run": True,
                "async_ingestion": False,
                "cache_sqlite_ingestion": True,
                "cache_max_views": 5,
                "default_result_format": "csv",
                "query_output_placement": "header",
                "query_output_include_metadata": True,
                "keep_query_panel_open": True,
                "reuse_results_tab": True,
                "persist_query_history": True,
                "query_history_max": 50,
                "max_result_rows": 50000,
                "respect_explicit_sql_limit": True,
            })
        }
        self._clipboard = ""
        self._errors = []
        self._messages = []

    def packages_path(self):
        return self._packages_dir

    def cache_path(self):
        return self._packages_dir

    def find_resources(self, pattern):
        return []

    def load_settings(self, name):
        if name not in self._settings_map:
            self._settings_map[name] = FakeSettings()
        return self._settings_map[name]

    def save_settings(self, name):
        pass

    def windows(self):
        return list(self._windows)

    def active_window(self):
        return self._windows[0] if self._windows else None

    def set_clipboard(self, text):
        self._clipboard = text

    def get_clipboard(self):
        return self._clipboard

    def error_message(self, msg):
        self._errors.append(msg)

    def message_dialog(self, msg):
        self._messages.append(msg)

    def ok_cancel_dialog(self, msg, ok_title=""):
        self._messages.append(("OK_CANCEL", msg, ok_title))
        return getattr(self, "_next_ok_cancel", True)

    def status_message(self, msg):
        if self._windows:
            self._windows[0].status_message(msg)

    def set_timeout(self, callback, delay_ms=0):
        if delay_ms and delay_ms > 0:
            t = threading.Timer(delay_ms / 1000.0, callback)
            t.daemon = True
            self._timers.append(t)
            t.start()
        else:
            callback()

    def set_timeout_async(self, callback, delay_ms=0):
        t = threading.Timer(max(0, delay_ms) / 1000.0, callback)
        t.daemon = True
        self._timers.append(t)
        t.start()

    def cancel_timers(self):
        for t in self._timers:
            t.cancel()
        self._timers.clear()

    def version(self):
        return "4180"

    def platform(self):
        return "windows"


class FakeSublimePluginModule(types.ModuleType):
    def __init__(self):
        super().__init__("sublime_plugin")

        class _TextCommand:
            def __init__(self, view):
                self.view = view

            def is_enabled(self):
                return True

        class _WindowCommand:
            def __init__(self, window):
                self.window = window

            def is_enabled(self):
                return True

        class _ApplicationCommand:
            pass

        class _EventListener:
            pass

        class _ViewEventListener:
            def __init__(self, view):
                self.view = view

        self.TextCommand = _TextCommand
        self.WindowCommand = _WindowCommand
        self.ApplicationCommand = _ApplicationCommand
        self.EventListener = _EventListener
        self.ViewEventListener = _ViewEventListener


_TEMP_PKGS = tempfile.mkdtemp(prefix="sil_tools_pkgs_")
os.makedirs(os.path.join(_TEMP_PKGS, "User"), exist_ok=True)
FAKE_SUBLIME = FakeSublimeModule(_TEMP_PKGS)
FAKE_SUBLIME_PLUGIN = FakeSublimePluginModule()

sys.modules["sublime"] = FAKE_SUBLIME
sys.modules["sublime_plugin"] = FAKE_SUBLIME_PLUGIN

from RapscallionSILTools import sil_field_hover  # noqa: E402
from RapscallionSILTools import sil_sqlite_query  # noqa: E402
from RapscallionSILTools import sil_syntax_detector  # noqa: E402
from RapscallionSILTools import sil_table_align  # noqa: E402


# ---------------------------------------------------------------------------
# Sample Fixtures
# ---------------------------------------------------------------------------

SAMPLE_SIL = """@CREATE(CREATE VIEW Rpt_Fin_Load AS SELECT
  DocNo,
  Customer,
  Amount,
  Note
FROM Rpt_Fin_Load VALUES
  ('1001', 'Alice', 250.50, 'OK'),
  ('1002', 'O''Brien', 100.00, 'Split line'),
  ('1003', 'Bob', NULL, '')
);

@CREATE(CREATE VIEW Lookup_Code AS SELECT
  Code,
  Label
FROM Lookup_Code VALUES
  ('OK', 'Healthy'),
  ('ERR', 'Error')
);
"""


# ---------------------------------------------------------------------------
# Pre-Existing Regression Suites
# ---------------------------------------------------------------------------

class TestSilFieldHover(unittest.TestCase):
    def setUp(self):
        sil_field_hover.CACHE_HEADERS.clear()

    def test_get_header_fields_caches_with_point_and_invalidates_on_change(self):
        text = (
            "@CREATE(TBL1)\n"
            "CREATE VIEW TBL1 AS SELECT ID, NAME, AMOUNT FROM DUAL VALUES\n"
            "(1, 'Alpha', 10.50),\n"
            "(2, 'Beta', 20.00);\n"
        )
        view = FakeView(text, file_name="test.sil", view_id=101)
        pt = text.index("(2,") + 4

        fields1 = sil_field_hover.get_header_fields(view, point=pt)
        self.assertEqual(fields1, ["ID", "NAME", "AMOUNT"])
        self.assertEqual(view.find_all_calls, 1)

        # Second call with point should hit cache without scanning again
        fields2 = sil_field_hover.get_header_fields(view, point=pt + 5)
        self.assertEqual(fields2, ["ID", "NAME", "AMOUNT"])
        self.assertEqual(view.find_all_calls, 1)

        # Modifying the buffer invalidates via change_count
        view.bump_change_count()
        fields3 = sil_field_hover.get_header_fields(view, point=pt)
        self.assertEqual(fields3, ["ID", "NAME", "AMOUNT"])
        self.assertEqual(view.find_all_calls, 2)

    def test_get_header_fields_multi_table_selection_by_point(self):
        text = (
            "CREATE VIEW T1 AS SELECT A, B FROM DUAL VALUES\n"
            "(1, 'x');\n"
            "CREATE VIEW T2 AS SELECT C, D, E FROM DUAL VALUES\n"
            "(2, 'y', 'z');\n"
        )
        view = FakeView(text, file_name="multi.sil", view_id=102)
        pt1 = text.index("(1,")
        pt2 = text.index("(2,")

        self.assertEqual(sil_field_hover.get_header_fields(view, point=pt1), ["A", "B"])
        self.assertEqual(sil_field_hover.get_header_fields(view, point=pt2), ["C", "D", "E"])
        self.assertEqual(view.find_all_calls, 1)

    def test_get_header_fields_skips_find_all_on_large_files(self):
        text = "CREATE VIEW BIG AS SELECT COL1, COL2 FROM DUAL VALUES\n(1, 'ok');\n"
        view = FakeView(text, file_name="big.sql", view_id=103, virtual_size=5 * 1024 * 1024)

        fields = sil_field_hover.get_header_fields(view, point=len(text) - 5)
        self.assertEqual(fields, ["COL1", "COL2"])
        self.assertEqual(view.find_all_calls, 0)

    def test_parse_row_at_point_quotes_and_commas(self):
        text = (
            "CREATE VIEW T AS SELECT ID, DESC, QTY FROM DUAL VALUES\n"
            "(42, 'Apples, Red', 7);\n"
        )
        view = FakeView(text, file_name="row.sil", view_id=104)
        pt = text.index("Red")
        col_idx, field_name, token = sil_field_hover.parse_row_at_point(view, pt)
        self.assertEqual(col_idx, 1)
        self.assertEqual(field_name, "DESC")
        assert token is not None
        self.assertEqual(token[2].strip(), "'Apples, Red'")


class TestSilSqliteQuery(unittest.TestCase):
    def test_parse_sil_tuples_handles_escapes_commas_and_nulls(self):
        chunk = "(1, 'O''Reilly, Inc.', , NULL, 3.14),\n(2, 'Plain', 'x', 'y', '');\n"
        rows = list(sil_sqlite_query.parse_sil_tuples(chunk, 5))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ["1", "O'Reilly, Inc.", None, None, "3.14"])
        self.assertEqual(rows[1], ["2", "Plain", "x", "y", ""])

    def test_ingest_view_data_sil_in_memory(self):
        text = (
            "@CREATE(ITEMS)\n"
            "CREATE VIEW ITEMS AS SELECT ID, NAME, PRICE FROM DUAL VALUES\n"
            "(1, 'Milk', 3.50),\n"
            "(2, 'Bread', 2.25),\n"
            "(3, '', NULL);\n"
        )
        view = FakeView(text, file_name="items.sil", syntax="SIL (Rainbow)", view_id=201)
        settings = {"type_inference_sample_size": 100, "ingestion_batch_size": 2, "multi_table_behavior": "prompt"}
        conn, tables, is_sil = sil_sqlite_query.ingest_view_data(view, settings)
        assert conn is not None
        self.assertTrue(is_sil)
        self.assertEqual(tables, {"ITEMS": ["ID", "NAME", "PRICE"]})

        rows = conn.execute('SELECT ID, NAME, PRICE FROM "ITEMS" ORDER BY ID').fetchall()
        self.assertEqual(rows, [(1, "Milk", 3.5), (2, "Bread", 2.25), (3, None, None)])
        conn.close()

    def test_ingest_view_data_csv(self):
        text = "id,label,amount\n10,Alpha,1.5\n20,Beta,2.5\n"
        view = FakeView(text, file_name="data.csv", syntax="CSV", view_id=202)
        settings = {"type_inference_sample_size": 100, "ingestion_batch_size": 5000}
        conn, tables, is_sil = sil_sqlite_query.ingest_view_data(view, settings)
        assert conn is not None
        self.assertFalse(is_sil)
        self.assertEqual(tables, {"DATA": ["ID", "LABEL", "AMOUNT"]})

        rows = conn.execute('SELECT ID, LABEL, AMOUNT FROM "DATA" ORDER BY ID').fetchall()
        self.assertEqual(rows, [(10, "Alpha", 1.5), (20, "Beta", 2.5)])
        conn.close()

    def test_ingest_view_data_streams_large_clean_file_from_disk(self):
        with tempfile.NamedTemporaryFile("w", suffix=".sil", delete=False, encoding="utf-8") as tmp:
            tmp.write("@CREATE(BIG)\nCREATE VIEW BIG AS SELECT ID, VAL FROM DUAL VALUES\n")
            for i in range(1, 201):
                sep = ";" if i == 200 else ","
                tmp.write(f"({i}, 'row_{i}'){sep}\n")
            tmp_path = tmp.name

        try:
            # virtual_size > 5 MB triggers disk-streaming path while view._text only has the header sample
            sample_only = "@CREATE(BIG)\nCREATE VIEW BIG AS SELECT ID, VAL FROM DUAL VALUES\n"
            view = FakeView(
                sample_only,
                file_name=tmp_path,
                syntax="SIL (Rainbow)",
                view_id=203,
                dirty=False,
                virtual_size=6 * 1024 * 1024,
            )
            settings = {"type_inference_sample_size": 50, "ingestion_batch_size": 60, "multi_table_behavior": "prompt"}
            conn, tables, is_sil = sil_sqlite_query.ingest_view_data(view, settings)
            assert conn is not None
            self.assertTrue(is_sil)
            self.assertEqual(tables, {"BIG": ["ID", "VAL"]})
            count = conn.execute('SELECT COUNT(*) FROM "BIG"').fetchone()[0]
            self.assertEqual(count, 200)
            conn.close()
        finally:
            os.remove(tmp_path)

    def test_extract_headers_fast_sil_and_csv(self):
        sil_text = "@CREATE(HUGE)\nCREATE VIEW HUGE AS SELECT \"ID\", [NAME], PRICE FROM DUAL VALUES\n(1, 'A', 2.0);\n"
        sil_view = FakeView(sil_text, file_name="huge.sil", syntax="SIL (Rainbow)", view_id=204, virtual_size=90 * 1024 * 1024)
        self.assertEqual(sil_sqlite_query.extract_headers_fast(sil_view), {"HUGE": ["ID", "NAME", "PRICE"]})

        csv_view = FakeView("col a,col b\n1,2\n", file_name="huge.csv", syntax="CSV", view_id=205)
        self.assertEqual(sil_sqlite_query.extract_headers_fast(csv_view), {"DATA": ["COL_A", "COL_B"]})

    def test_parse_sil_tuples_double_quotes_and_unterminated(self):
        chunk = '(1, "say ""hi""", \'plain\');\n'
        rows = list(sil_sqlite_query.parse_sil_tuples(chunk, 3))
        self.assertEqual(rows, [["1", 'say "hi"', "plain"]])

    def test_format_sql_identifier(self):
        self.assertEqual(sil_sqlite_query.format_sql_identifier("Rpt_Fin_Load"), "Rpt_Fin_Load")
        self.assertEqual(sil_sqlite_query.format_sql_identifier("My Table"), '"My Table"')
        self.assertEqual(sil_sqlite_query.format_sql_identifier('Weird"Name'), '"Weird""Name"')


# ---------------------------------------------------------------------------
# New Feature & Workflow Tests
# ---------------------------------------------------------------------------

class SilToolsTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="sil_tools_test_")
        os.makedirs(os.path.join(self.tmp_dir, "User"), exist_ok=True)
        FAKE_SUBLIME.reset(self.tmp_dir)
        self.window = FakeWindow()
        FAKE_SUBLIME._windows = [self.window]
        sil_sqlite_query.clear_all_sessions()
        sil_sqlite_query.QUERY_BAR_STATE.clear()
        sil_sqlite_query.QUERY_BAR_PHANTOMS.clear()
        sil_sqlite_query.SIL_PROGRESS_PHANTOMS.clear()
        sil_sqlite_query.QUERY_HISTORY.clear()
        sil_sqlite_query.SAVED_QUERIES.clear()

    def tearDown(self):
        FAKE_SUBLIME.cancel_timers()
        sil_sqlite_query.clear_all_sessions()
        sil_sqlite_query.QUERY_BAR_STATE.clear()
        sil_sqlite_query.QUERY_BAR_PHANTOMS.clear()
        sil_sqlite_query.SIL_PROGRESS_PHANTOMS.clear()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _make_view(self, text, name="test.sil", file_name=None, syntax="Packages/RapscallionSMSScript/SIL.sublime-syntax"):
        v = FakeView(text=text, file_name=file_name, name=name, syntax=syntax)
        self.window.add_view(v, activate=True)
        return v

    # 1. Ingestion Caching, LRU Eviction, .tsv & Comment-Safe CSV
    def test_ingestion_cache_invalidation_and_lru_eviction(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        settings.set("cache_max_views", 2)

        v1 = self._make_view(SAMPLE_SIL, name="v1.sil")
        v2 = self._make_view(SAMPLE_SIL, name="v2.sil")
        v3 = self._make_view(SAMPLE_SIL, name="v3.sil")

        sess1, cached1 = sil_sqlite_query.acquire_or_ingest_session(v1, settings)
        self.assertFalse(cached1)
        self.assertIsNotNone(sess1)

        sess1_again, cached1_again = sil_sqlite_query.acquire_or_ingest_session(v1, settings)
        self.assertTrue(cached1_again)
        self.assertIs(sess1_again, sess1)

        # Modify v1 -> change_count invalidates cache
        v1.insert(None, v1.size(), "\n")
        sess1_reingested, cached_after_edit = sil_sqlite_query.acquire_or_ingest_session(v1, settings)
        self.assertFalse(cached_after_edit)
        self.assertIsNot(sess1_reingested, sess1)

        # Acquire v2 and v3 with cache_max_views=2 -> v1 gets evicted
        sil_sqlite_query.acquire_or_ingest_session(v2, settings)
        sil_sqlite_query.acquire_or_ingest_session(v3, settings)
        self.assertNotIn(v1.id(), sil_sqlite_query.SIL_DB_CACHE)
        self.assertIn(v2.id(), sil_sqlite_query.SIL_DB_CACHE)
        self.assertIn(v3.id(), sil_sqlite_query.SIL_DB_CACHE)

        # Explicit eviction removes session
        sil_sqlite_query.evict_view_session(v2.id())
        self.assertNotIn(v2.id(), sil_sqlite_query.SIL_DB_CACHE)

    def test_tsv_and_comment_safe_csv_ingestion(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")

        tsv_text = "ID\tName\tScore\n1\tAlice\t95\n2\tBob\t88\n"
        v_tsv = self._make_view(tsv_text, name="data.tsv", file_name="data.tsv", syntax="Packages/Text/Plain text.tmLanguage")
        sess_tsv, _ = sil_sqlite_query.acquire_or_ingest_session(v_tsv, settings)
        cur = sess_tsv["conn"].cursor()
        tbl_name = list(sess_tsv["tables"].keys())[0]
        rows = cur.execute("SELECT ID, Name, Score FROM {} ORDER BY ID".format(tbl_name)).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][1], "Alice")

        csv_commented = (
            "-- Table: Exported\n"
            "# Generated note\n"
            "ColA,ColB\n"
            "10,Alpha\n"
            "20,Beta\n"
        )
        v_csv = self._make_view(csv_commented, name="Results.csv", file_name="Results.csv", syntax="Packages/Text/Plain text.tmLanguage")
        sess_csv, _ = sil_sqlite_query.acquire_or_ingest_session(v_csv, settings)
        cur2 = sess_csv["conn"].cursor()
        tbl2 = list(sess_csv["tables"].keys())[0]
        self.assertEqual(tbl2, "DATA")
        cols2 = [c[1] for c in cur2.execute('PRAGMA table_info("{}")'.format(tbl2)).fetchall()]
        self.assertEqual(cols2, ["COLA", "COLB"])
        cnt2 = cur2.execute('SELECT COUNT(*) FROM "{}"'.format(tbl2)).fetchone()[0]
        self.assertEqual(cnt2, 2)

        v_sub = self._make_view(csv_commented, name="Orders Results.csv", syntax="Packages/Text/Plain text.tmLanguage")
        sess_sub, _ = sil_sqlite_query.acquire_or_ingest_session(v_sub, settings)
        self.assertEqual(list(sess_sub["tables"].keys())[0], "Orders_SUB")

    # 2. Top-Pinned Query Bar Header, Cursor/Delete Guards & History Cycling
    def test_query_bar_top_header_guards_and_history(self):
        sil_view = self._make_view(SAMPLE_SIL, name="orders.sil")
        cmd = sil_sqlite_query.SilSqliteQueryCommand(cast(Any, sil_view))
        cmd.run(None, initial_query="SELECT * FROM Rpt_Fin_Load", table_name="Rpt_Fin_Load", auto_run=False)

        panel = self.window.find_output_panel(sil_sqlite_query.QUERY_BAR_PANEL_NAME)
        self.assertIsNotNone(panel)
        assert panel is not None
        self.assertTrue(panel._text.startswith("\n"))
        self.assertTrue(sil_sqlite_query._has_query_bar_header(panel))
        self.assertEqual(sil_sqlite_query._get_query_bar_sql(panel), "SELECT * FROM Rpt_Fin_Load")

        # Line-0 phantom header exists
        pset = sil_sqlite_query.QUERY_BAR_PHANTOMS.get(panel.id())
        self.assertIsNotNone(pset)
        assert pset is not None
        self.assertEqual(len(pset.phantoms), 1)
        self.assertEqual(pset.phantoms[0].layout, FAKE_SUBLIME.LAYOUT_INLINE)
        self.assertEqual(pset.phantoms[0].region, FakeRegion(0, 0))
        self.assertIn('class="sep"', pset.phantoms[0].content)
        self.assertNotIn("color-mix(", pset.phantoms[0].content)

        # Select All skips index 0
        sil_sqlite_query.SilQueryBarSelectAllCommand(cast(Any, panel)).run(None)
        self.assertEqual(panel.sel()[0], FakeRegion(1, panel.size()))

        # Listener protects offset 0: blocks left_delete at (1, 1) and clamps cursor 0 -> 1
        listener = sil_sqlite_query.SilScratchpadLifecycleListener()
        panel.sel().clear()
        panel.sel().add(FakeRegion(1, 1))
        intercepted = listener.on_text_command(cast(Any, panel), "left_delete", {})
        self.assertEqual(intercepted, ("noop", None))

        panel.sel().clear()
        panel.sel().add(FakeRegion(0, 0))
        listener.on_selection_modified(cast(Any, panel))
        self.assertEqual(panel.sel()[0].begin(), 1)

        # EnsureHeader restores leading newline if missing
        panel._text = "SELECT 1"
        sil_sqlite_query.SilQueryBarEnsureHeaderCommand(cast(Any, panel)).run(None)
        self.assertTrue(panel._text.startswith("\n"))
        self.assertEqual(sil_sqlite_query._get_query_bar_sql(panel), "SELECT 1")

        # Up/Down history cycling
        store_file = os.path.join(self.tmp_dir, "queries.json")
        sil_sqlite_query.record_query_history("SELECT 111", async_save=False, store_path=store_file)
        sil_sqlite_query.record_query_history("SELECT 222", async_save=False, store_path=store_file)
        panel.sel().clear()
        panel.sel().add(FakeRegion(1, 1))
        sil_sqlite_query.SilQueryBarHistoryCommand(cast(Any, panel)).run(None, direction="prev")
        self.assertEqual(sil_sqlite_query._get_query_bar_sql(panel), "SELECT 222")
        sil_sqlite_query.SilQueryBarHistoryCommand(cast(Any, panel)).run(None, direction="prev")
        self.assertEqual(sil_sqlite_query._get_query_bar_sql(panel), "SELECT 111")
        sil_sqlite_query.SilQueryBarHistoryCommand(cast(Any, panel)).run(None, direction="next")
        self.assertEqual(sil_sqlite_query._get_query_bar_sql(panel), "SELECT 222")

    # 3. Persistent Query History & Starred Named Queries
    def test_persistent_query_store_save_load_delete(self):
        store_path = os.path.join(self.tmp_dir, "RapscallionSILTools_queries.json")
        ok = sil_sqlite_query.save_named_query("High Value", "SELECT * FROM Rpt_Fin_Load WHERE Amount > 100", store_path=store_path)
        self.assertTrue(ok)
        sil_sqlite_query.record_query_history("SELECT COUNT(*) FROM Rpt_Fin_Load", async_save=False, store_path=store_path)
        self.assertTrue(os.path.exists(store_path))

        # Wipe memory and reload from disk
        sil_sqlite_query.QUERY_HISTORY.clear()
        sil_sqlite_query.SAVED_QUERIES.clear()
        sil_sqlite_query._ensure_query_store_loaded(force=True, store_path=store_path)

        self.assertEqual(len(sil_sqlite_query.SAVED_QUERIES), 1)
        self.assertEqual(sil_sqlite_query.SAVED_QUERIES[0]["name"], "High Value")
        self.assertIn("SELECT COUNT(*) FROM Rpt_Fin_Load", sil_sqlite_query.QUERY_HISTORY)

        self.assertTrue(sil_sqlite_query.delete_named_query("High Value", store_path=store_path))
        self.assertFalse(sil_sqlite_query.delete_named_query("Does Not Exist", store_path=store_path))
        sil_sqlite_query.SAVED_QUERIES.clear()
        sil_sqlite_query._ensure_query_store_loaded(force=True, store_path=store_path)
        self.assertEqual(sil_sqlite_query.SAVED_QUERIES, [])

    # 4. Export Formats (CSV, MD, TSV, JSON, SIL Round-Trip) & Results Tab Reuse
    def test_export_formats_and_results_tab_reuse(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        headers = ["DocNo", "Customer", "Amount"]
        rows = [("1001", "Alice", 250.5), ("1002", "O'Brien", None)]
        sql = "SELECT DocNo, Customer, Amount FROM Rpt_Fin_Load"

        # Markdown
        md = sil_sqlite_query.format_as_markdown_table(headers, rows)
        self.assertIn("| DocNo | Customer | Amount |", md)
        self.assertIn("| 1002  | O'Brien  |        |", md)

        # JSON array (include_query=False, include_meta=False) vs object
        json_arr_str = sil_sqlite_query.format_as_json("Rpt_Fin_Load", headers, rows, 0.012, query=sql, include_query=False, include_meta=False)
        parsed_arr = json.loads(json_arr_str)
        self.assertIsInstance(parsed_arr, list)
        self.assertEqual(len(parsed_arr), 2)
        self.assertEqual(parsed_arr[1]["Customer"], "O'Brien")

        json_q_str = sil_sqlite_query.format_as_json("Rpt_Fin_Load", headers, rows, 0.012, query=sql, include_query=True, include_meta=False)
        parsed_q = json.loads(json_q_str)
        self.assertIsInstance(parsed_q, dict)
        self.assertEqual(parsed_q["query"], sql)
        self.assertEqual(len(parsed_q["rows"]), 2)

        json_obj_str = sil_sqlite_query.format_as_json("Rpt_Fin_Load", headers, rows, 0.012, query=sql, include_query=True, include_meta=True, truncated=True)
        parsed_obj = json.loads(json_obj_str)
        self.assertIsInstance(parsed_obj, dict)
        self.assertTrue(parsed_obj["truncated"])
        self.assertEqual(parsed_obj["row_count"], 2)
        self.assertEqual(len(parsed_obj["rows"]), 2)

        # SIL subset dump + round-trip ingestion
        sil_dump = sil_sqlite_query.format_as_sil_dump("Subset_Tbl", headers, rows)
        self.assertTrue(sil_dump.startswith("@CREATE(CREATE VIEW Subset_Tbl"))
        roundtrip_view = self._make_view(sil_dump, name="Subset.sil")
        rt_sess, _ = sil_sqlite_query.acquire_or_ingest_session(roundtrip_view, settings)
        rt_rows = rt_sess["conn"].execute("SELECT DocNo, Customer, Amount FROM Subset_Tbl ORDER BY DocNo").fetchall()
        self.assertEqual(len(rt_rows), 2)
        self.assertEqual(rt_rows[1][1], "O'Brien")
        self.assertIsNone(rt_rows[1][2])

        # Results tab reuse
        src = self._make_view(SAMPLE_SIL, name="src.sil")
        settings.set("default_result_format", "tsv")
        settings.set("reuse_results_tab", True)
        v_out1 = sil_sqlite_query.export_query_results(
            self.window, "Rpt_Fin_Load", headers, rows, 0.01, source_view_id=src.id(), query=sql
        )
        v_out2 = sil_sqlite_query.export_query_results(
            self.window, "Rpt_Fin_Load", headers, rows[:1], 0.01, source_view_id=src.id(), query=sql
        )
        self.assertIs(v_out1, v_out2)
        self.assertIn("1001\tAlice\t250.5", v_out2._text)

        # reuse_tab=False creates a distinct tab
        v_out3 = sil_sqlite_query.export_query_results(
            self.window, "Rpt_Fin_Load", headers, rows, 0.01, source_view_id=src.id(), query=sql, reuse_tab=False
        )
        self.assertIsNot(v_out3, v_out2)

    # 5. Bounded Fetching, Query Cancellation & Column Indexing
    def test_bounded_fetch_cancel_query_and_column_index(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        settings.set("max_result_rows", 3)

        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.execute("CREATE TABLE T (id INTEGER, code TEXT)")
        conn.executemany("INSERT INTO T VALUES (?, ?)", [(i, "C{}".format(i % 2)) for i in range(5)])

        rows_trunc, was_trunc = sil_sqlite_query._fetch_rows_bounded(conn.execute("SELECT * FROM T"), settings)
        self.assertTrue(was_trunc)
        self.assertEqual(len(rows_trunc), 3)

        rows_full, was_trunc2 = sil_sqlite_query._fetch_rows_bounded(conn.execute("SELECT * FROM T WHERE id < 2"), settings)
        self.assertFalse(was_trunc2)
        self.assertEqual(len(rows_full), 2)

        # SilCancelQueryCommand calls conn.interrupt()
        class SpyConn:
            def __init__(self):
                self.interrupted = False

            def interrupt(self):
                self.interrupted = True

        sil_view = self._make_view(SAMPLE_SIL, name="idx_test.sil")
        spy = SpyConn()
        sil_sqlite_query.QUERY_BAR_STATE[self.window.id()] = {
            "source_view_id": sil_view.id(),
            "running": True,
            "running_conn": spy,
        }
        cancel_cmd = sil_sqlite_query.SilCancelQueryCommand(cast(Any, sil_view))
        self.assertTrue(cancel_cmd.is_enabled())
        cancel_cmd.run(None)
        self.assertTrue(spy.interrupted)

        # Column indexing creates an index in sqlite_master
        sess, _ = sil_sqlite_query.acquire_or_ingest_session(sil_view, settings)
        idx_cmd = sil_sqlite_query.SilCreateIndexCommand(cast(Any, sil_view))
        idx_cmd._build_index(sess, "Rpt_Fin_Load", "Customer")
        idx_names = [
            r[0] for r in sess["conn"].execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        ]
        self.assertTrue(any("Rpt_Fin_Load" in n and "Customer" in n for n in idx_names))
        conn.close()

    # 6. Table Profile (Populated + 0-Row Edge Case)
    def test_build_table_profile_populated_and_empty(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE Metrics (Id INTEGER, Tag TEXT, Amount REAL)")
        conn.execute("INSERT INTO Metrics VALUES (1, 'A', 10.5)")
        conn.execute("INSERT INTO Metrics VALUES (2, NULL, 20.5)")
        conn.execute("INSERT INTO Metrics VALUES (3, 'B', 10.5)")
        conn.execute("CREATE TABLE EmptyTbl (A TEXT, B INTEGER)")

        total, headers, rows = sil_sqlite_query.build_table_profile(conn, "Metrics")
        self.assertEqual(total, 3)
        self.assertEqual(headers, ["#", "Column", "Type", "Non-Null", "% Null", "Distinct", "Min", "Max", "Sample"])
        self.assertEqual(len(rows), 3)
        tag_row = rows[1]
        self.assertEqual(tag_row[1], "Tag")
        self.assertEqual(tag_row[3], "2")
        self.assertEqual(tag_row[4], "33.3%")
        self.assertEqual(tag_row[5], "2")

        total_empty, _, rows_empty = sil_sqlite_query.build_table_profile(conn, "EmptyTbl")
        self.assertEqual(total_empty, 0)
        self.assertEqual(len(rows_empty), 2)
        self.assertEqual(rows_empty[0][3], "0")
        self.assertEqual(rows_empty[0][4], "0.0%")
        conn.close()

    # 7. Interactive Field Hover Guards & Filter SQL Construction
    def test_hover_view_guards_and_filter_sql(self):
        sil_v = self._make_view(SAMPLE_SIL, name="main.sil")
        self.assertTrue(sil_field_hover.is_sil_or_csv_view(sil_v))

        tsv_v = self._make_view("a\tb\n1\t2\n", name="extract.tsv", file_name="extract.tsv", syntax="Packages/Text/Plain text.tmLanguage")
        self.assertTrue(sil_field_hover.is_sil_or_csv_view(tsv_v))

        qbar_v = self._make_view("\nSELECT 1", name="", syntax="Packages/RapscallionSILTools/SIL SQL.sublime-syntax")
        qbar_v.settings().set("is_sil_query_bar", True)
        self.assertFalse(sil_field_hover.is_sil_or_csv_view(qbar_v))

        scratch_v = self._make_view("SELECT 1", name="SQL Scratchpad", syntax="Packages/RapscallionSILTools/SIL SQL.sublime-syntax")
        scratch_v.settings().set("is_sil_scratchpad", True)
        self.assertFalse(sil_field_hover.is_sil_or_csv_view(scratch_v))

        pt = SAMPLE_SIL.index("'Alice'") + 2
        self.assertEqual(sil_field_hover.get_table_name_at_point(sil_v, pt), "Rpt_Fin_Load")

        sql_eq = sil_field_hover.build_hover_filter_sql("Rpt_Fin_Load", "Customer", "O'Brien", has_quotes=True, negate=False)
        self.assertIn("FROM Rpt_Fin_Load", sql_eq)
        self.assertIn('WHERE "Customer" = \'O\'\'Brien\'', sql_eq)

        sql_neq_num = sil_field_hover.build_hover_filter_sql("Rpt_Fin_Load", "Amount", "250.50", has_quotes=False, negate=True)
        self.assertIn('WHERE "Amount" <> 250.50', sql_neq_num)

        sql_empty = sil_field_hover.build_hover_filter_sql("Rpt_Fin_Load", "Note", "", has_quotes=True, negate=False)
        self.assertIn('"Note" = \'\'', sql_empty)

    # 8. Alt+A Comment-Safe CSV Alignment
    def test_comment_safe_csv_alignment(self):
        self.assertTrue(sil_table_align._is_comment_line("# Table: Rpt_Fin_Load"))
        self.assertTrue(sil_table_align._is_comment_line("   -- Query: SELECT 1"))
        self.assertFalse(sil_table_align._is_comment_line("DocNo,Name,Amount"))

        # Contiguous auto-expansion stops at comment lines above CSV block
        text_auto = "-- Table: T\n# Query: SELECT *\na,b\n1000,x\n"
        v_auto = self._make_view(text_auto, name="Results.csv", file_name="Results.csv", syntax="Packages/Text/Plain text.tmLanguage")
        v_auto.sel().clear()
        v_auto.sel().add(FakeRegion(text_auto.index("1000")))
        sil_table_align.SilAlignColumnsCommand(cast(Any, v_auto)).run(None)
        self.assertTrue(v_auto._text.startswith("-- Table: T\n# Query: SELECT *\n"))
        self.assertIn("a   , b", v_auto._text)

        # Explicit selection preserves comment lines verbatim while aligning CSV rows
        text_sel = "a,b\n# Keep me,unaligned,comment\n1000,x\n"
        v_sel = self._make_view(text_sel, name="sel.csv", file_name="sel.csv", syntax="Packages/Text/Plain text.tmLanguage")
        v_sel.sel().clear()
        v_sel.sel().add(FakeRegion(0, len(text_sel) - 1))
        sil_table_align.SilAlignColumnsCommand(cast(Any, v_sel)).run(None)
        lines = v_sel._text.splitlines()
        self.assertEqual(lines[1], "# Keep me,unaligned,comment")
        self.assertIn("a   , b", lines[0])

    # 9. Multi-Table & Type-Annotated SQL Completions (+ Comment Scope Suppression)
    def test_multi_table_typed_sql_completions(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        src_view = self._make_view(SAMPLE_SIL, name="multi.sil")
        sil_sqlite_query.acquire_or_ingest_session(src_view, settings)

        qbar = FakeView(text="\nSELECT D", window=self.window, syntax="Packages/RapscallionSILTools/SIL SQL.sublime-syntax")
        qbar.settings().set("is_sil_sql_panel", True)
        qbar.settings().set("is_sil_query_bar", True)
        qbar.settings().set("sil_source_view_id", src_view.id())
        qbar.settings().set("sil_table_name", "Rpt_Fin_Load")
        qbar.sel().clear()
        qbar.sel().add(FakeRegion(qbar.size(), qbar.size()))

        listener = sil_sqlite_query.SilSqliteCompletionListener()
        comp_list = listener.on_query_completions(cast(Any, qbar), "D", [qbar.size()])
        self.assertIsNotNone(comp_list)
        items: Any = getattr(comp_list, "completions", comp_list)

        pairs = ["{} | {}".format(it.trigger, it.annotation) for it in items]
        joined = "\n".join(pairs)
        self.assertIn("DOCNO | Col (", joined)
        self.assertIn("AMOUNT | Col (REAL)", joined)
        self.assertIn("Lookup_Code.CODE | Lookup_Code (", joined)

        # Verify on_modified_async triggers auto_complete normally, and suppresses inside comment scope
        qbar._commands.clear()
        listener.on_modified_async(cast(Any, qbar))
        self.assertTrue(any(c[0] == "auto_complete" for c in qbar._commands))

        qbar._commands.clear()
        qbar._match_selector_fn = lambda pt, sel: sel == "comment"
        listener.on_modified_async(cast(Any, qbar))
        self.assertFalse(any(c[0] == "auto_complete" for c in qbar._commands))

    # 10. Markdown Table Narrow-Column Alignment
    def test_markdown_table_narrow_column_alignment(self):
        md = sil_sqlite_query.format_as_markdown_table(
            ["#", "ID", "Column"],
            [(1, "A", "F1031"), (10, "BB", "F254")],
        )
        lines = md.strip().splitlines()
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0], "| #   | ID  | Column |")
        self.assertEqual(lines[1], "| --- | --- | ------ |")
        self.assertEqual(lines[2], "| 1   | A   | F1031  |")
        self.assertEqual(lines[3], "| 10  | BB  | F254   |")

        lengths = {len(line) for line in lines}
        self.assertEqual(len(lengths), 1)
        pipe_positions = [[i for i, ch in enumerate(line) if ch == "|"] for line in lines]
        self.assertTrue(all(pos == pipe_positions[0] for pos in pipe_positions))

    # 11. Comment-Header SIL Auto-Detection & Manual Override Respect
    def test_comment_header_sil_autodetect_and_override_respect(self):
        detector_cls = sys.modules["RapscallionSILTools.sil_syntax_detector"].AutoSilSyntaxDetector
        det = detector_cls()

        v = self._make_view(
            "-- Exported SIL Dump\n# Date: 2026-11-23\n\n@CREATE(TEST_TAB,F01,F02);\n",
            file_name="export.txt",
            syntax="Packages/Text/Plain text.tmLanguage",
        )
        det.on_load(cast(Any, v))
        self.assertEqual(v.settings().get("syntax"), sil_syntax_detector.SIL_SYNTAX)
        self.assertTrue(v.settings().get("sil_syntax_auto_checked"))

        # User manually switches syntax; subsequent on_activated must NOT revert it
        v.assign_syntax("Packages/SQL/SQL.sublime-syntax")
        det.on_activated(cast(Any, v))
        self.assertEqual(v.settings().get("syntax"), "Packages/SQL/SQL.sublime-syntax")

    # 12. High-Visibility Progress Indicator (Banner, Popup, Panel, Flicker Guard & Completion Toast)
    def test_progress_indicator_banner_flicker_guard_and_completion_toast(self):
        v = self._make_view(SAMPLE_SIL, name="progress.sil")
        settings = FakeSettings({
            "progress_display_mode": "banner",
            "progress_show_delay_ms": 500,
            "progress_completion_toast_ms": 40,
        })
        prog = sil_sqlite_query.SilProgressIndicator(cast(Any, v), "Ingesting SIL Data", settings=settings)
        prog.is_running = True
        prog.update(table="Rpt_Fin_Load", rows=12500, pct=64)

        # Before delay_ms: status bar updates, but NO Phantom banner mounted yet (flicker guard)
        prog._animate()
        self.assertIn("12,500 rows", v._status.get("sil_query_progress", ""))
        self.assertIn("64%", v._status.get("sil_query_progress", ""))
        self.assertNotIn(v.id(), sil_sqlite_query.SIL_PROGRESS_PHANTOMS)

        # Past delay_ms: Phantom banner mounts with ST4-native CSS (no color-mix) and [Cancel] link
        prog._start_time -= 1.0
        prog._animate()
        pset = sil_sqlite_query.SIL_PROGRESS_PHANTOMS.get(v.id())
        self.assertIsNotNone(pset)
        assert pset is not None
        self.assertEqual(len(pset.phantoms), 1)
        banner_html = pset.phantoms[0].content
        self.assertNotIn("color-mix(", banner_html)
        self.assertIn("Rpt_Fin_Load", banner_html)
        self.assertIn("12,500 rows", banner_html)
        self.assertIn('href="cancel"', banner_html)

        # Stopping shows green Ready completion toast, then auto-clears after completion_toast_ms
        prog.stop(summary="25,000 rows in 0.8s")
        self.assertNotIn("sil_query_progress", v._status)
        self.assertEqual(len(pset.phantoms), 1)
        self.assertIn("SIL Ready", pset.phantoms[0].content)
        self.assertIn("25,000 rows in 0.8s", pset.phantoms[0].content)
        time.sleep(0.12)
        self.assertEqual(len(pset.phantoms), 0)

    def test_progress_indicator_popup_and_panel_modes(self):
        v = self._make_view(SAMPLE_SIL, name="modes.sil")
        # Popup mode
        pop_settings = FakeSettings({
            "progress_display_mode": "popup",
            "progress_show_delay_ms": 0,
            "progress_completion_toast_ms": 0,
        })
        p_pop = sil_sqlite_query.SilProgressIndicator(cast(Any, v), "Analyzing", settings=pop_settings)
        p_pop.is_running = True
        p_pop.update(table="DATA", rows=500, pct=50)
        p_pop._animate()
        self.assertTrue(v.is_popup_visible())
        self.assertIn("500 rows", v._last_popup["content"])
        p_pop.stop()
        self.assertFalse(v.is_popup_visible())

        # Panel mode (styled minihtml Phantom card in bottom output panel + auto-hide)
        pan_settings = FakeSettings({
            "progress_display_mode": "panel",
            "progress_show_delay_ms": 0,
            "progress_completion_toast_ms": 40,
        })
        p_pan = sil_sqlite_query.SilProgressIndicator(cast(Any, v), "Indexing", settings=pan_settings)
        p_pan.is_running = True
        p_pan.update(table="ITEMS", rows=1000, pct=75)
        p_pan._animate()
        out_panel = self.window.find_output_panel(sil_sqlite_query.SIL_PROGRESS_PANEL_NAME)
        self.assertIsNotNone(out_panel)
        assert out_panel is not None
        self.assertEqual(self.window.active_panel(), f"output.{sil_sqlite_query.SIL_PROGRESS_PANEL_NAME}")
        panel_pset = sil_sqlite_query.SIL_PROGRESS_PHANTOMS.get(out_panel.id())
        self.assertIsNotNone(panel_pset)
        assert panel_pset is not None
        self.assertEqual(len(panel_pset.phantoms), 1)
        panel_html = panel_pset.phantoms[0].content
        self.assertNotIn("color-mix(", panel_html)
        self.assertIn("bar-fill", panel_html)
        self.assertIn("1,000 rows", panel_html)
        self.assertIn('href="cancel"', panel_html)

        # Completion flash renders SIL Ready inside the panel, then auto-hides sil_progress
        p_pan.stop(summary="1,000 rows in 0.5s")
        self.assertEqual(len(panel_pset.phantoms), 1)
        self.assertIn("SIL Ready", panel_pset.phantoms[0].content)
        time.sleep(0.12)
        self.assertEqual(len(panel_pset.phantoms), 0)
        self.assertIsNone(self.window.active_panel())

        # Guard: if Query Bar is open when auto-dismiss runs, do not hide the Query Bar
        p_pan2 = sil_sqlite_query.SilProgressIndicator(cast(Any, v), "Indexing", settings=pan_settings)
        p_pan2._panel_view = out_panel
        self.window.run_command("show_panel", {"panel": f"output.{sil_sqlite_query.QUERY_BAR_PANEL_NAME}"})
        p_pan2._clear_visual()
        self.assertEqual(self.window.active_panel(), f"output.{sil_sqlite_query.QUERY_BAR_PANEL_NAME}")

    # 13. Ingestion Live Telemetry, Cooperative Cancellation & Cache Status Bar Badge
    def test_ingestion_live_telemetry_cancel_and_cache_status_badge(self):
        rows_txt = "\n".join(f"({i}, 'Item {i}', {i * 1.5})" for i in range(1, 26))
        sil_txt = (
            "@CREATE(ITEMS)\n"
            "CREATE VIEW ITEMS AS SELECT ID, NAME, PRICE FROM DUAL VALUES\n"
            + rows_txt + ";\n"
        )
        v = self._make_view(sil_txt, file_name="telemetry.sil")
        settings = FakeSettings({
            "type_inference_sample_size": 5,
            "ingestion_batch_size": 5,
            "cache_sqlite_ingestion": True,
            "cache_max_views": 5,
            "status_bar_cache_indicator": True,
            "progress_display_mode": "status_bar",
        })

        prog = sil_sqlite_query.SilProgressIndicator(cast(Any, v), "Ingesting SIL Data", settings=settings)
        sess, was_cached = sil_sqlite_query.acquire_or_ingest_session(cast(Any, v), settings, prog)
        self.assertFalse(was_cached)
        assert sess is not None
        self.assertEqual(sess["total_rows"], 25)
        self.assertEqual(prog.table, "ITEMS")
        self.assertEqual(prog.rows, 25)
        self.assertIsNotNone(prog.pct)

        # Persistent cached status badge
        sil_sqlite_query.update_cache_status_indicator(cast(Any, v), settings)
        self.assertEqual(v._status.get(sil_sqlite_query.SIL_CACHE_STATUS_KEY), "SIL Ready: 25 rows")

        # Editing the buffer makes the cache stale and erases the badge immediately
        v._change_count += 1
        listener = sil_sqlite_query.SilScratchpadLifecycleListener()
        listener.on_modified_async(cast(Any, v))
        self.assertNotIn(sil_sqlite_query.SIL_CACHE_STATUS_KEY, v._status)

        # Cooperative cancellation cleans up SQLite connection and leaves no partial cache entry
        v2 = self._make_view(sil_txt, file_name="cancel.sil")
        prog_cancel = sil_sqlite_query.SilProgressIndicator(cast(Any, v2), "Ingesting SIL Data", settings=settings)
        prog_cancel.cancel()
        with self.assertRaises(sil_sqlite_query.SilIngestionCancelled):
            sil_sqlite_query.acquire_or_ingest_session(cast(Any, v2), settings, prog_cancel)
        self.assertNotIn(v2.id(), sil_sqlite_query.SIL_DB_CACHE)

    # 14. Top-level SQL LIMIT Detection, Max Label Formatting & Bounded Fetch Overrides
    def test_top_level_limit_detection_and_bounded_fetch_overrides(self):
        self.assertEqual(sil_sqlite_query._format_max_rows_label(0), "∞")
        self.assertEqual(sil_sqlite_query._format_max_rows_label(-1), "∞")
        self.assertEqual(sil_sqlite_query._format_max_rows_label(50000), "50k")
        self.assertEqual(sil_sqlite_query._format_max_rows_label(1000000), "1M")
        self.assertEqual(sil_sqlite_query._format_max_rows_label(2500), "2,500")

        self.assertTrue(sil_sqlite_query._has_explicit_top_level_limit("SELECT * FROM DATA LIMIT 100"))
        self.assertTrue(sil_sqlite_query._has_explicit_top_level_limit("SELECT * FROM DATA LIMIT 25 OFFSET 10;"))
        self.assertFalse(sil_sqlite_query._has_explicit_top_level_limit(
            "WITH top5 AS (SELECT * FROM DATA LIMIT 5) SELECT * FROM top5"
        ))
        self.assertFalse(sil_sqlite_query._has_explicit_top_level_limit(
            "SELECT * FROM (SELECT * FROM DATA LIMIT 5)"
        ))
        self.assertFalse(sil_sqlite_query._has_explicit_top_level_limit(
            "SELECT 'LIMIT 5' AS txt, \"LIMIT\" FROM DATA -- LIMIT 10\n/* LIMIT 20 */"
        ))

        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE TABLE T (n INTEGER)")
            conn.executemany("INSERT INTO T VALUES (?)", [(i,) for i in range(10)])

            settings_cap = FakeSettings({"max_result_rows": 3, "respect_explicit_sql_limit": True})

            # Explicit top-level LIMIT bypasses max_result_rows when enabled
            cur = conn.execute("SELECT n FROM T LIMIT 6")
            rows, trunc = sil_sqlite_query._fetch_rows_bounded(cur, settings_cap, query="SELECT n FROM T LIMIT 6")
            self.assertEqual(len(rows), 6)
            self.assertFalse(trunc)

            # Respect disabled -> still truncates to 3
            settings_no_bypass = FakeSettings({"max_result_rows": 3, "respect_explicit_sql_limit": False})
            cur = conn.execute("SELECT n FROM T LIMIT 6")
            rows, trunc = sil_sqlite_query._fetch_rows_bounded(cur, settings_no_bypass, query="SELECT n FROM T LIMIT 6")
            self.assertEqual(len(rows), 3)
            self.assertTrue(trunc)

            # Subquery LIMIT does not bypass outer cap
            sub_sql = "SELECT * FROM (SELECT n FROM T LIMIT 6)"
            cur = conn.execute(sub_sql)
            rows, trunc = sil_sqlite_query._fetch_rows_bounded(cur, settings_cap, query=sub_sql)
            self.assertEqual(len(rows), 3)
            self.assertTrue(trunc)

            # Explicit max_rows_override=0 fetches all rows even when max_result_rows=3
            cur = conn.execute("SELECT n FROM T")
            rows, trunc = sil_sqlite_query._fetch_rows_bounded(cur, settings_cap, query="SELECT n FROM T", max_rows_override=0)
            self.assertEqual(len(rows), 10)
            self.assertFalse(trunc)

            # Explicit max_rows_override=4 caps strictly at 4
            cur = conn.execute("SELECT n FROM T LIMIT 8")
            rows, trunc = sil_sqlite_query._fetch_rows_bounded(cur, settings_cap, query="SELECT n FROM T LIMIT 8", max_rows_override=4)
            self.assertEqual(len(rows), 4)
            self.assertTrue(trunc)
        finally:
            conn.close()

    # 15. Query Bar Max Pill, Contextual Truncation Links & Results Tab Metadata
    def test_query_bar_max_pill_truncation_links_and_results_metadata(self):
        panel = self._make_view("\nSELECT * FROM ITEMS", name="qbar")
        panel.settings().set("is_sil_query_bar", True)
        sil_sqlite_query.QUERY_BAR_STATE[self.window.id()] = {
            "source_view_id": 1,
            "table_name": "ITEMS",
            "session": None,
            "history_idx": -1,
            "draft_query": "SELECT * FROM ITEMS",
            "last_status": "✓ 50,000 row(s) in 12.3 ms (Truncated at 50,000)",
            "is_error": False,
            "was_truncated": True,
            "running": False,
            "running_conn": None,
        }

        # Truncated state shows Max: 50k pill plus [Fetch All] and [Change Max…] links
        sil_sqlite_query._render_query_bar_toolbar(
            cast(Any, self.window),
            cast(Any, panel),
            "ITEMS",
            status_text="✓ 50,000 row(s) in 12.3 ms (Truncated at 50,000)",
            is_error=False,
            was_truncated=True,
        )
        pset = sil_sqlite_query.QUERY_BAR_PHANTOMS[panel.id()]
        self.assertEqual(len(pset.phantoms), 1)
        ph = pset.phantoms[0]
        self.assertNotIn("color-mix(", ph.content)
        self.assertIn("Max: 50k", ph.content)
        self.assertIn('href="action:set_max_rows"', ph.content)
        self.assertIn('href="action:fetch_all"', ph.content)
        self.assertIn("[Fetch All]", ph.content)
        self.assertIn("[Change Max…]", ph.content)

        # Navigation callbacks dispatch exact commands
        panel._commands.clear()
        ph.on_navigate("action:fetch_all")
        self.assertIn(("sil_execute_query_bar", {"max_rows_override": 0}), panel._commands)
        ph.on_navigate("action:set_max_rows")
        self.assertIn(("sil_set_max_result_rows", {}), panel._commands)

        # Non-truncated state hides [Fetch All] / [Change Max…] and shows Max: ∞ when 0
        FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings").set("max_result_rows", 0)
        sil_sqlite_query._render_query_bar_toolbar(
            cast(Any, self.window),
            cast(Any, panel),
            "ITEMS",
            status_text="✓ 10 row(s) in 1.2 ms",
            is_error=False,
            was_truncated=False,
        )
        ph2 = sil_sqlite_query.QUERY_BAR_PHANTOMS[panel.id()].phantoms[0]
        self.assertIn("Max: ∞", ph2.content)
        self.assertNotIn('href="action:fetch_all"', ph2.content)
        self.assertNotIn("[Fetch All]", ph2.content)

        # export_query_results persists metadata on both new and reused Results tabs
        res_view = sil_sqlite_query.export_query_results(
            cast(Any, self.window),
            "ITEMS",
            ["ID"],
            [(1,)],
            2.5,
            query="SELECT ID FROM ITEMS",
            source_view_id=42,
            reuse_tab=True,
            truncated=True,
        )
        self.assertEqual(res_view.settings().get("sil_results_last_query"), "SELECT ID FROM ITEMS")
        self.assertEqual(res_view.settings().get("sil_results_table_name"), "ITEMS")
        self.assertTrue(res_view.settings().get("sil_results_truncated"))

        res_view2 = sil_sqlite_query.export_query_results(
            cast(Any, self.window),
            "ITEMS",
            ["ID"],
            [(1,), (2,)],
            1.8,
            query="SELECT ID FROM ITEMS",
            source_view_id=42,
            reuse_tab=True,
            truncated=False,
        )
        self.assertEqual(res_view.id(), res_view2.id())
        self.assertFalse(res_view2.settings().get("sil_results_truncated"))

    # 16. SilSetMaxResultRowsCommand (Presets, Custom Input, Re-run Once vs Save Default)
    def test_set_max_result_rows_command_scopes_and_validation(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        settings.set("max_result_rows", 50000)

        # No active query context: saves directly
        plain = self._make_view("hello", name="plain.txt")
        sil_sqlite_query.SilSetMaxResultRowsCommand(cast(Any, plain)).run(None)
        self.assertIsNotNone(self.window._last_quick_panel)
        items, on_pick, _ = cast(Any, self.window._last_quick_panel)
        # Pick 100,000 rows (index 3)
        self.assertIn("100,000", items[3][0])
        on_pick(3)
        self.assertEqual(settings.get("max_result_rows"), 100000)

        # Query Bar context: Re-run Once leaves saved default untouched
        panel = self._make_view("\nSELECT * FROM ITEMS", name="qbar")
        panel.settings().set("is_sil_query_bar", True)
        sil_sqlite_query.SilSetMaxResultRowsCommand(cast(Any, panel)).run(None)
        items, on_pick, _ = cast(Any, self.window._last_quick_panel)
        # Pick Custom value… (last item)
        on_pick(len(items) - 1)
        self.assertIsNotNone(self.window._last_input_panel)
        _, _, on_custom, _, _ = cast(Any, self.window._last_input_panel)

        # Reject negative or non-numeric custom input
        self.window._status_messages.clear()
        on_custom("-5")
        self.assertTrue(any("Invalid" in m for m in self.window._status_messages))
        self.assertEqual(settings.get("max_result_rows"), 100000)

        # Accept comma-formatted custom input -> Step 2 scope picker opens
        on_custom("75,000")
        scope_items, on_scope, _ = cast(Any, self.window._last_quick_panel)
        self.assertEqual(len(scope_items), 3)
        self.assertIn("Re-run Once", scope_items[0][0])
        self.assertIn("Save as Default", scope_items[1][0])

        # Choose Re-run Once (index 0): executes with override 75000, setting stays 100000
        panel._commands.clear()
        on_scope(0)
        self.assertIn(("sil_execute_query_bar", {"max_rows_override": 75000}), panel._commands)
        self.assertEqual(settings.get("max_result_rows"), 100000)

        # Choose Save as Default & Re-run (index 1): saves 75000 AND dispatches re-run
        panel._commands.clear()
        on_scope(1)
        self.assertEqual(settings.get("max_result_rows"), 75000)
        self.assertIn(("sil_execute_query_bar", {"max_rows_override": 75000}), panel._commands)

        # Scratchpad context detection & Re-run Once
        scratch = self._make_view("SELECT * FROM ITEMS;", name="scratch.sql")
        scratch.settings().set("is_sil_scratchpad", True)
        sil_sqlite_query.SilSetMaxResultRowsCommand(cast(Any, scratch)).run(None)
        items_s, on_pick_s, _ = cast(Any, self.window._last_quick_panel)
        # Pick Unlimited (0) at index 6
        self.assertIn("Unlimited", items_s[6][0])
        on_pick_s(6)
        _, on_scope_s, _ = cast(Any, self.window._last_quick_panel)
        scratch._commands.clear()
        on_scope_s(0)
        self.assertIn(("sil_execute_scratchpad", {"max_rows_override": 0}), scratch._commands)
        self.assertEqual(settings.get("max_result_rows"), 75000)

    # 17. Leading-Zero Preservation in infer_column_types
    def test_leading_zero_preserved_as_text_in_type_inference(self):
        cols = ["UPC", "DEPT", "ZERO", "COUNT", "PRICE"]
        rows = [
            ["00123", "01", "0", "42", "1.25"],
            ["00456", "-05", "0", "7", "0.50"],
        ]
        inferred = sil_sqlite_query.infer_column_types(cols, rows)
        self.assertEqual(inferred, ["TEXT", "TEXT", "INTEGER", "INTEGER", "REAL"])

    # 18. DML & CTE Classification, Unfiltered WHERE Guard, and Multi-Statement Splitter
    def test_sql_classification_cte_unfiltered_guard_and_splitter(self):
        self.assertEqual(
            sil_sqlite_query.classify_sql_statement("-- comment\n/* block */ SELECT * FROM ITEMS"),
            "SELECT",
        )
        self.assertEqual(
            sil_sqlite_query.classify_sql_statement("WITH targets AS (SELECT 1) UPDATE ITEMS SET AMOUNT = 5 WHERE DOCNO = '1';"),
            "UPDATE",
        )
        self.assertEqual(
            sil_sqlite_query.classify_sql_statement("WITH d AS (SELECT 1) DELETE FROM ITEMS WHERE DOCNO = '1'"),
            "DELETE",
        )
        self.assertTrue(
            sil_sqlite_query.is_mutating_sql("WITH x AS (SELECT 'a;b') UPDATE ITEMS SET NOTE = 'done' WHERE DOCNO = '1'")
        )
        self.assertFalse(sil_sqlite_query.is_mutating_sql("SELECT * FROM ITEMS; -- clean"))

        # Unfiltered WHERE detection must ignore 'WHERE' in comments/strings/CTEs
        self.assertEqual(
            sil_sqlite_query.is_unfiltered_dml("UPDATE ITEMS SET NOTE = 'WHERE x=1' /* WHERE y=2 */"),
            "UPDATE",
        )
        self.assertEqual(
            sil_sqlite_query.is_unfiltered_dml("WITH c AS (SELECT * FROM T WHERE id = 1) DELETE FROM ITEMS"),
            "DELETE",
        )
        self.assertIsNone(
            sil_sqlite_query.is_unfiltered_dml("UPDATE ITEMS SET NOTE = 'ok' WHERE DOCNO = '1001'")
        )

        # Quote- and comment-aware script splitting
        script = "UPDATE ITEMS SET NOTE = 'a;b' /* ; */ WHERE DOCNO = '1';\n-- mid comment;\nSELECT * FROM ITEMS;"
        stmts = sil_sqlite_query.split_sql_statements(script)
        self.assertEqual(len(stmts), 2)
        self.assertTrue(stmts[0].startswith("UPDATE ITEMS"))
        self.assertTrue(stmts[1].endswith("SELECT * FROM ITEMS"))

    # 19. Lazy Change Tracking, Atomic Multi-Statement Script, Undo & Discard
    def test_lazy_change_tracking_undo_discard_and_atomic_script(self):
        sil_view = self._make_view(SAMPLE_SIL, name="multi_script.sil", file_name=None)
        sil_view.assign_syntax("Packages/RapscallionSILTools/SIL (Rainbow).sublime-syntax")
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        sess, _ = sil_sqlite_query.acquire_or_ingest_session(sil_view, settings)

        # Read-only query should NOT attach change tracking triggers yet
        res_sel = sil_sqlite_query.execute_sql_with_tracking(sess, "SELECT * FROM Rpt_Fin_Load;", settings)
        self.assertFalse(res_sel["is_dml"])
        self.assertFalse(sess.get("tracking_ready"))

        # Multi-statement UPDATE + SELECT
        res_u = sil_sqlite_query.execute_sql_with_tracking(
            sess,
            "UPDATE Rpt_Fin_Load SET AMOUNT = 999.99 WHERE DOCNO = '1001'; "
            "SELECT AMOUNT FROM Rpt_Fin_Load WHERE DOCNO = '1001';",
            settings,
        )
        self.assertTrue(sess.get("tracking_ready"))
        self.assertTrue(res_u["is_dml"])
        self.assertTrue(res_u["has_result_set"])
        self.assertEqual(res_u["affected_rows"], 1)
        self.assertEqual(res_u["rows"], [(999.99,)])
        self.assertTrue(sess["has_pending_updates"])

        # Atomic rollback when second statement in script fails
        with self.assertRaises(sqlite3.Error):
            sil_sqlite_query.execute_sql_with_tracking(
                sess,
                "DELETE FROM Rpt_Fin_Load WHERE DOCNO = '1002'; SELECT * FROM NO_SUCH_TABLE;",
                settings,
            )
        cnt_after_err = sess["conn"].execute("SELECT COUNT(*) FROM Rpt_Fin_Load;").fetchone()[0]
        self.assertEqual(cnt_after_err, 3)

        # INSERT + DELETE, then Undo Last Update
        sil_sqlite_query.execute_sql_with_tracking(
            sess,
            "INSERT INTO Rpt_Fin_Load (DOCNO, CUSTOMER, AMOUNT, NOTE) VALUES ('1004', 'Zoe', 12.34, 'New');",
            settings,
        )
        self.assertEqual(sess["pending_counts"], {"inserted": 1, "updated": 1, "deleted": 0})
        undone = sil_sqlite_query.undo_last_update(sess)
        self.assertIsNotNone(undone)
        self.assertEqual(sess["pending_counts"], {"inserted": 0, "updated": 1, "deleted": 0})

        # Discard all remaining pending updates -> clean restored state
        sil_sqlite_query.discard_all_updates(sess)
        self.assertFalse(sess["has_pending_updates"])
        orig_amt = sess["conn"].execute("SELECT AMOUNT FROM Rpt_Fin_Load WHERE DOCNO = '1001'").fetchone()[0]
        self.assertEqual(orig_amt, 250.5)

    # 20. Surgical SIL Write-Back Fidelity Across Update / Delete / Insert & Consecutive Applies
    def test_surgical_sil_writeback_preserves_formatting_and_multi_table(self):
        raw_sil = (
            "@SET_FLAG(1);\n"
            "-- Leading file comment\n"
            "@CREATE(CREATE VIEW Items AS SELECT\n"
            "  Code,\n"
            "  Qty,\n"
            "  Note\n"
            "FROM Items VALUES\n"
            "  ('00123',   10,  'Keep  Spaces'),\n"
            "  -- mid comment inside table\n"
            "  ('00456',   20,  'Untouched row'),\n"
            "  ('00789',   30,  'Will delete last')\n"
            ");\n\n"
            "@CREATE(CREATE VIEW OtherTbl AS SELECT K, V FROM OtherTbl VALUES\n"
            "  ('A', 1));\n"
        )
        sil_view = self._make_view(raw_sil, name="surgical.sil", file_name=None)
        sil_view.assign_syntax("Packages/RapscallionSILTools/SIL (Rainbow).sublime-syntax")
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        sess, _ = sil_sqlite_query.acquire_or_ingest_session(sil_view, settings)

        # Round 1: Update col 2 of row 1 (leaving '00123' and 'Keep  Spaces' untouched), delete final row 3
        sil_sqlite_query.execute_sql_with_tracking(
            sess,
            "UPDATE Items SET QTY = 99 WHERE CODE = '00123'; DELETE FROM Items WHERE CODE = '00789';",
            settings,
        )
        sil_view.run_command("sil_apply_updates")
        round1 = sil_view.substr(FakeRegion(0, sil_view.size()))
        self.assertIn("@SET_FLAG(1);", round1)
        self.assertIn("-- mid comment inside table", round1)
        # Untouched columns on updated row keep exact spacing
        self.assertIn("('00123',   99,  'Keep  Spaces'),", round1)
        # New last tuple had its comma stripped cleanly because '00789' was deleted
        self.assertIn("('00456',   20,  'Untouched row')\n);", round1)
        # Second table completely untouched
        self.assertIn("@CREATE(CREATE VIEW OtherTbl AS SELECT K, V FROM OtherTbl VALUES\n  ('A', 1));", round1)
        self.assertFalse(sess["has_pending_updates"])

        # Round 2: Insert a new row after previous Apply, and update row 2
        sil_sqlite_query.execute_sql_with_tracking(
            sess,
            "UPDATE Items SET NOTE = 'Edited 2' WHERE CODE = '00456'; "
            "INSERT INTO Items (CODE, QTY, NOTE) VALUES ('00999', 5, 'Inserted');",
            settings,
        )
        sil_view.run_command("sil_apply_updates")
        round2 = sil_view.substr(FakeRegion(0, sil_view.size()))
        self.assertIn("('00456',   20,  'Edited 2'),\n  ('00999', 5, 'Inserted')\n);", round2)

    # 21. Surgical CSV / TSV Write-Back Preserving Comment Headers & Untouched Rows
    def test_surgical_csv_and_tsv_writeback_preserves_comments(self):
        raw_csv = "# Source Header Comment\n-- Second comment\nID,CODE,AMOUNT\n1,0010,12.50\n2,0020,25.00\n3,0030,37.50\n"
        csv_view = self._make_view(raw_csv, name="data.csv", file_name=None)
        csv_view.assign_syntax("Packages/Text/CSV.sublime-syntax")
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        sess, _ = sil_sqlite_query.acquire_or_ingest_session(csv_view, settings)

        sil_sqlite_query.execute_sql_with_tracking(
            sess,
            "UPDATE DATA SET AMOUNT = 99.0 WHERE ID = 2; DELETE FROM DATA WHERE ID = 1; "
            "INSERT INTO DATA (ID, CODE, AMOUNT) VALUES (4, '0040', 50.25);",
            settings,
        )
        patched, counts, _ = sil_sqlite_query.build_patched_source_text(raw_csv, sess, settings)
        self.assertEqual(counts, {"inserted": 1, "updated": 1, "deleted": 1})
        self.assertTrue(patched.startswith("# Source Header Comment\n-- Second comment\nID,CODE,AMOUNT\n"))
        self.assertNotIn("1,0010,12.50", patched)
        self.assertIn("2,0020,99.0\n", patched)
        self.assertIn("3,0030,37.50\n", patched)
        self.assertIn("4,0040,50.25\n", patched)

    # 22. DML Queries Do Not Clobber Results Tab & End-to-End Query Bar Commands
    def test_dml_does_not_clobber_results_tab_and_updates_toolbar(self):
        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        settings.set("update_apply_mode", "staged")
        settings.set("confirm_unfiltered_updates", True)
        settings.set("keep_query_panel_open", True)

        sil_view = self._make_view(SAMPLE_SIL, name="qbar_dml.sil", file_name=None)
        sil_view.assign_syntax("Packages/RapscallionSILTools/SIL (Rainbow).sublime-syntax")

        # Simulate existing Results tab that must NOT be wiped by UPDATE
        res_view = self._make_view("EXISTING_RESULT\nkeep_me\n", name="Rpt_Fin_Load Results.csv")
        res_view.set_scratch(True)
        res_view.settings().set("sil_results_source_id", sil_view.id())
        res_view.settings().set("is_sil_results_view", True)

        panel = self.window.create_output_panel(sil_sqlite_query.QUERY_BAR_PANEL_NAME)
        panel.settings().set("is_sil_query_bar", True)
        panel.settings().set("sil_source_view_id", sil_view.id())
        panel.settings().set("sil_table_name", "Rpt_Fin_Load")
        panel._text = "-- Press Enter to execute SQL on [Rpt_Fin_Load]\nUPDATE Rpt_Fin_Load SET AMOUNT = 777.0 WHERE DOCNO = '1001'"

        cmd = sil_sqlite_query.SilExecuteQueryBarCommand(cast(Any, panel))
        cmd.run(None)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            st_cur = sil_sqlite_query.QUERY_BAR_STATE.get(self.window.id(), {})
            if not st_cur.get("running", False) and "Updated 1 row" in st_cur.get("last_status", ""):
                break
            time.sleep(0.02)
        st_cur = sil_sqlite_query.QUERY_BAR_STATE.get(self.window.id(), {})
        self.assertIn("Updated 1 row", st_cur.get("last_status", ""))

        # Toolbar phantom shows [Diff], [Apply], [Export Copy], [Undo]
        pset = sil_sqlite_query.QUERY_BAR_PHANTOMS.get(panel.id())
        self.assertIsNotNone(pset)
        self.assertIn("action:preview_updates", pset.phantoms[0].content)
        self.assertIn("action:apply_updates", pset.phantoms[0].content)
        self.assertIn("action:export_updated", pset.phantoms[0].content)
        self.assertIn("action:undo_update", pset.phantoms[0].content)

        # Results tab preserved verbatim!
        self.assertEqual(res_view.substr(FakeRegion(0, res_view.size())), "EXISTING_RESULT\nkeep_me\n")
        self.assertIn("SIL Updated:", sil_view._status.get(sil_sqlite_query.SIL_CACHE_STATUS_KEY, ""))

        # Preview diff command opens diff tab
        views_before = len(self.window.views())
        sil_view.run_command("sil_preview_updates")
        self.assertEqual(len(self.window.views()), views_before + 1)
        diff_view = self.window.views()[-1]
        self.assertIn("777", diff_view.substr(FakeRegion(0, diff_view.size())))

        # Export Copy opens new tab without modifying source
        sil_view.run_command("sil_export_updated_copy")
        copy_view = self.window.views()[-1]
        self.assertIn("777.0", copy_view.substr(FakeRegion(0, copy_view.size())))
        self.assertNotIn("777.0", sil_view.substr(FakeRegion(0, sil_view.size())))

        # Apply patches source view and clears dirty indicator
        sil_view.run_command("sil_apply_updates")
        self.assertIn("777.0", sil_view.substr(FakeRegion(0, sil_view.size())))
        self.assertTrue(sil_view._status.get(sil_sqlite_query.SIL_CACHE_STATUS_KEY, "").startswith("SIL Ready:"))

    # 23. Bundled CSV & TSV Rainbow Syntax Files and Auto-Detection
    def test_csv_and_tsv_rainbow_syntax_files_and_auto_detection(self):
        csv_syn_path = os.path.join(PKG_DIR, "CSV (Rainbow).sublime-syntax")
        tsv_syn_path = os.path.join(PKG_DIR, "TSV (Rainbow).sublime-syntax")
        self.assertTrue(os.path.isfile(csv_syn_path))
        self.assertTrue(os.path.isfile(tsv_syn_path))

        with open(csv_syn_path, "r", encoding="utf-8") as fh:
            csv_yaml = fh.read()
        with open(tsv_syn_path, "r", encoding="utf-8") as fh:
            tsv_yaml = fh.read()
        self.assertIn("scope: text.rainbow.csv", csv_yaml)
        self.assertIn("scope: text.rainbow.tsv", tsv_yaml)
        self.assertIn("markup.rainbow10", csv_yaml)
        self.assertIn("markup.rainbow10", tsv_yaml)

        settings = FAKE_SUBLIME.load_settings("RapscallionSILTools.sublime-settings")
        settings.set("auto_assign_csv_rainbow_syntax", True)
        settings.set("preferred_csv_syntax", "")

        detector = sil_syntax_detector.AutoSilSyntaxDetector()
        csv_view = self._make_view("ID,NAME\n1,Alice\n", name="sample.csv", file_name="C:\\tmp\\sample.csv")
        tsv_view = self._make_view("ID\tNAME\n1\tAlice\n", name="sample.tsv", file_name="C:\\tmp\\sample.tsv")
        detector.on_load(csv_view)
        detector.on_load(tsv_view)
        self.assertEqual(csv_view.settings().get("syntax"), sil_syntax_detector.CSV_SYNTAX)
        self.assertEqual(tsv_view.settings().get("syntax"), sil_syntax_detector.TSV_SYNTAX)

        # preferred_csv_syntax overrides CSV (Rainbow) when non-empty
        settings.set("preferred_csv_syntax", "Packages/Custom/MyCSV.sublime-syntax")
        csv_custom = self._make_view("A,B\n1,2\n", name="custom.csv", file_name="C:\\tmp\\custom.csv")
        detector.on_load(csv_custom)
        self.assertEqual(csv_custom.settings().get("syntax"), "Packages/Custom/MyCSV.sublime-syntax")

        # auto_assign_csv_rainbow_syntax=False leaves non-SIL syntax untouched
        settings.set("preferred_csv_syntax", "")
        settings.set("auto_assign_csv_rainbow_syntax", False)
        csv_plain = self._make_view("A,B\n1,2\n", name="plain.csv", file_name="C:\\tmp\\plain.csv")
        csv_plain.assign_syntax("Packages/Text/Plain text.tmLanguage")
        detector.on_load(csv_plain)
        self.assertEqual(csv_plain.settings().get("syntax"), "Packages/Text/Plain text.tmLanguage")
        settings.set("auto_assign_csv_rainbow_syntax", True)

        # export_query_results assigns built-in CSV/TSV Rainbow syntax cleanly
        settings.set("default_result_format", "csv")
        out_csv = sil_sqlite_query.export_query_results(self.window, "TBL", ["A", "B"], [(1, "x")], 1.0)
        self.assertEqual(out_csv.settings().get("syntax"), sil_syntax_detector.CSV_SYNTAX)
        settings.set("default_result_format", "tsv")
        out_tsv = sil_sqlite_query.export_query_results(self.window, "TBL2", ["A", "B"], [(1, "x")], 1.0)
        self.assertEqual(out_tsv.settings().get("syntax"), sil_syntax_detector.TSV_SYNTAX)
        settings.set("default_result_format", "csv")

    # 24. CSV / TSV / Semicolon / Pipe Hover Popups on Data and Header Rows
    def test_csv_tsv_hover_popup_data_and_header_rows(self):
        listener = sil_field_hover.SilFieldHoverListener()
        csv_text = '# comment line\nID,"Full Name","Amount"\n1,"Smith, ""Bob""",42.50\n'
        csv_view = self._make_view(csv_text, name="hover.csv", file_name="C:\\tmp\\hover.csv")
        csv_view.assign_syntax(sil_syntax_detector.CSV_SYNTAX)

        # Data row hover on second quoted column ("Smith, ""Bob""")
        pt_data_col2 = csv_text.index('"Smith') + 3
        listener.on_hover(csv_view, pt_data_col2, FAKE_SUBLIME.HOVER_TEXT)
        self.assertIsNotNone(csv_view._last_popup)
        pop_html = csv_view._last_popup["content"]
        self.assertIn("Col 2:", pop_html)
        self.assertIn("Full Name", pop_html)
        self.assertIn('Smith, "Bob"', html.unescape(pop_html))
        self.assertIn("Filter =", pop_html)
        self.assertNotIn("color-mix(", pop_html)

        # Header row hover: shows Freq/Copy + (Header) badge without Filter =
        csv_view._last_popup = None
        pt_hdr_col2 = csv_text.index('"Full Name"') + 2
        listener.on_hover(csv_view, pt_hdr_col2, FAKE_SUBLIME.HOVER_TEXT)
        self.assertIsNotNone(csv_view._last_popup)
        hdr_html = csv_view._last_popup["content"]
        self.assertIn("(Header)", hdr_html)
        self.assertIn("action:freq", hdr_html)
        self.assertNotIn("action:filter_eq", hdr_html)

        # TSV hover
        tsv_text = "CODE\tQTY\n00123\t15\n"
        tsv_view = self._make_view(tsv_text, name="hover.tsv", file_name="C:\\tmp\\hover.tsv")
        tsv_view.assign_syntax(sil_syntax_detector.TSV_SYNTAX)
        listener.on_hover(tsv_view, tsv_text.index("15"), FAKE_SUBLIME.HOVER_TEXT)
        self.assertIn("Col 2:", tsv_view._last_popup["content"])
        self.assertIn("QTY", tsv_view._last_popup["content"])
        self.assertIn("15", tsv_view._last_popup["content"])

        # Pipe-delimited hover auto-detection
        pipe_text = "DEPT|DESC|ACTIVE\n10|DAIRY|Y\n"
        pipe_view = self._make_view(pipe_text, name="pipe.csv", file_name="C:\\tmp\\pipe.csv")
        listener.on_hover(pipe_view, pipe_text.index("DAIRY") + 1, FAKE_SUBLIME.HOVER_TEXT)
        self.assertIn("Col 2:", pipe_view._last_popup["content"])
        self.assertIn("DESC", pipe_view._last_popup["content"])
        self.assertIn("DAIRY", pipe_view._last_popup["content"])

    # 25. CSV Hover SQL Actions Normalize Headers & Status Bar Tracks TSV/Results
    def test_csv_hover_sql_actions_normalize_headers_and_status_bar(self):
        listener = sil_field_hover.SilFieldHoverListener()
        csv_text = '"Order Date","1st Dept"\n2026-12-01,Bakery\n'
        csv_view = self._make_view(csv_text, name="orders.csv", file_name="C:\\tmp\\orders.csv")
        csv_view.assign_syntax(sil_syntax_detector.CSV_SYNTAX)

        pt = csv_text.index("2026-12-01") + 2
        listener.on_hover(csv_view, pt, FAKE_SUBLIME.HOVER_TEXT)
        csv_view._commands.clear()
        csv_view._last_popup["on_navigate"]("action:filter_eq")

        q_calls = [args for cmd, args in csv_view._commands if cmd == "sil_sqlite_query"]
        self.assertEqual(len(q_calls), 1)
        self.assertIn('"ORDER_DATE"', q_calls[0]["initial_query"])
        self.assertIn("2026-12-01", q_calls[0]["initial_query"])

        # Status bar indicator updates across .csv, .tsv, and Frequency.csv
        csv_view.sel().clear()
        csv_view.sel().add(FakeRegion(csv_text.index("Bakery") + 1))
        listener.on_selection_modified_async(csv_view)
        self.assertEqual(csv_view._status.get("sil_col_indicator"), "Col 2: 1st Dept")

        tsv_text = "SKU\tPRICE\nA1\t9.99\n"
        tsv_view = self._make_view(tsv_text, name="Results.tsv", file_name=None)
        tsv_view.sel().clear()
        tsv_view.sel().add(FakeRegion(tsv_text.index("9.99") + 1))
        listener.on_selection_modified_async(tsv_view)
        self.assertEqual(tsv_view._status.get("sil_col_indicator"), "Col 2: PRICE")

    # 26. Alt+G Go to Column Works on TSV Files
    def test_goto_column_works_on_tsv_files(self):
        tsv_text = "UPC\tITEM_DESC\tQTY\n00123\tWhole Milk\t4\n"
        tsv_view = self._make_view(tsv_text, name="stock.tsv", file_name="C:\\tmp\\stock.tsv")
        tsv_view.assign_syntax(sil_syntax_detector.TSV_SYNTAX)
        tsv_view.sel().clear()
        tsv_view.sel().add(FakeRegion(tsv_text.index("00123")))

        sil_sqlite_query.SilGotoColumnCommand(cast(Any, tsv_view)).run(None)
        items, on_pick, _ = cast(Any, self.window._last_quick_panel)
        self.assertEqual(len(items), 3)
        self.assertIn("Col 2: ITEM_DESC", items[1][0])
        self.assertIn("Whole Milk", items[1][1])
        on_pick(1)
        selected = tsv_view.substr(tsv_view.sel()[0])
        self.assertEqual(selected, "Whole Milk")


if __name__ == "__main__":
    unittest.main()

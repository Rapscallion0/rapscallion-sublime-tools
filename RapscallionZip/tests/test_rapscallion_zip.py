"""Unit tests for RapscallionZip."""

import io
import os
import re
import shutil
import sys
import tempfile
import threading
from typing import Any, cast
import types
import unittest
from unittest import mock
import zipfile


PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT_DIR = os.path.dirname(PKG_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)


class _FakeRegion:
    def __init__(self, a, b=None):
        self.a = int(a)
        self.b = int(a if b is None else b)

    def begin(self):
        return min(self.a, self.b)

    def end(self):
        return max(self.a, self.b)


class _FakeSettings(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, val):
        self[key] = val


class _FakeSelection(list):
    def add(self, region):
        self.append(region)

    def clear(self):
        super().clear()


class _FakeView:
    _seq = 100

    def __init__(self, file_name=None, window=None):
        _FakeView._seq += 1
        self._id = _FakeView._seq
        self._file_name = file_name
        self._window = window
        self._name = ""
        self._text = ""
        self._settings = _FakeSettings()
        self._sel = _FakeSelection([_FakeRegion(0, 0)])
        self._read_only = False
        self._scratch = False
        self._closed = False
        self._valid = True
        self._regions = {}
        self._syntax = ""
        self._commands = []

    def id(self):
        return self._id

    def file_name(self):
        return self._file_name

    def window(self):
        return self._window

    def set_name(self, n):
        self._name = n

    def name(self):
        return self._name

    def size(self):
        return len(self._text)

    def is_valid(self):
        return self._valid and not self._closed

    def is_loading(self):
        return False

    def set_scratch(self, b):
        self._scratch = bool(b)

    def set_read_only(self, b):
        self._read_only = bool(b)

    def assign_syntax(self, s):
        self._syntax = s

    def settings(self):
        return self._settings

    def sel(self):
        return self._sel

    def close(self):
        self._closed = True
        if self._window and self in self._window._views:
            self._window._views.remove(self)

    def text_point(self, row, col):
        lines = self._text.split("\n")
        if row <= 0:
            return 0
        if row >= len(lines):
            return len(self._text)
        return sum(len(l) + 1 for l in lines[:row]) + col

    def rowcol(self, pt):
        before = self._text[:max(0, min(pt, len(self._text)))]
        row = before.count("\n")
        last_nl = before.rfind("\n")
        col = pt if last_nl == -1 else pt - last_nl - 1
        return (row, col)

    def line(self, pt):
        start = self._text.rfind("\n", 0, pt) + 1
        end = self._text.find("\n", pt)
        if end == -1:
            end = len(self._text)
        return _FakeRegion(start, end)

    def replace(self, edit, region, text):
        self._text = self._text[:region.begin()] + text + self._text[region.end():]

    def add_regions(self, key, regions, scope="", icon="", flags=0):
        self._regions[key] = list(regions)

    def viewport_position(self):
        return (0.0, 0.0)

    def show(self, pt):
        pass

    def set_viewport_position(self, pos, animate=True):
        pass

    def run_command(self, cmd, args=None):
        self._commands.append((cmd, args or {}))


class _FakeWindow:
    def __init__(self, wid=1):
        self._id = wid
        self._views = []
        self._active_view = None

    def id(self):
        return self._id

    def is_valid(self):
        return True

    def views(self):
        return list(self._views)

    def active_view(self):
        return self._active_view

    def focus_view(self, view):
        self._active_view = view

    def new_file(self):
        v = _FakeView(window=self)
        self._views.append(v)
        self._active_view = v
        return v

    def open_file(self, path):
        v = _FakeView(file_name=path, window=self)
        self._views.append(v)
        self._active_view = v
        return v


def _install_stubs():
    sub: Any = types.ModuleType("sublime")
    sub.DRAW_SOLID_UNDERLINE = 1
    sub.DRAW_NO_FILL = 2
    sub.DRAW_NO_OUTLINE = 4
    sub.Region = _FakeRegion
    sub._settings = _FakeSettings({
        "auto_intercept_archives": True,
        "archive_extensions": [".zip", ".jar", ".war", ".nupkg", ".whl", ".epub", ".apk", ".sublime-package"],
        "archive_ignored_patterns": ["__MACOSX/*", "*.DS_Store", "Thumbs.db"],
        "max_extract_size_mb": 100,
        "max_total_extract_size_mb": 500,
    })
    sub.load_settings = lambda _n: sub._settings
    sub.find_resources = lambda _p: []
    sub.find_syntax_by_name = lambda _n: ["Packages/Text/Plain text.tmLanguage"]
    sub.active_window = lambda: None
    sub.status_message = lambda _m: None
    sub.error_message = lambda _m: None
    sub.set_timeout = lambda cb, _ms=0: cb()
    sys.modules["sublime"] = sub

    sp: Any = types.ModuleType("sublime_plugin")

    class _Base:
        def __init__(self, obj=None):
            self.view = obj
            self.window = obj

    sp.TextCommand = _Base
    sp.WindowCommand = _Base
    sp.ApplicationCommand = object
    sp.EventListener = object
    sys.modules["sublime_plugin"] = sp


_install_stubs()
from RapscallionZip import rapscallion_zip  # noqa: E402


class TestRapscallionZip(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="rapscallion_zip_test_")
        rapscallion_zip.ACTIVE_ZIP_VIEWS.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        rapscallion_zip.ACTIVE_ZIP_VIEWS.clear()

    def test_is_ignored_matches_nested_macosx(self):
        pats = ["__MACOSX/*", "*.DS_Store", "Thumbs.db"]
        self.assertTrue(rapscallion_zip.is_ignored("sub/__MACOSX/._file", pats))
        self.assertTrue(rapscallion_zip.is_ignored("__MACOSX/foo.txt", pats))
        self.assertTrue(rapscallion_zip.is_ignored("a\\b\\.DS_Store", pats))
        self.assertFalse(rapscallion_zip.is_ignored("src/main.py", pats))

    def test_tree_node_handles_backslashes_and_file_before_dir(self):
        root = rapscallion_zip.TreeNode("root", is_dir=True)
        info_file = zipfile.ZipInfo("foo")
        info_nested = zipfile.ZipInfo("foo\\bar.txt")

        root.add_child(["foo"], info_file, full_path="foo")
        self.assertFalse(root.children["foo"].is_dir)
        root.add_child(["foo", "bar.txt"], info_nested, full_path="foo\\bar.txt")
        self.assertTrue(root.children["foo"].is_dir)
        self.assertIn("bar.txt", root.children["foo"].children)

    def test_resolve_safe_extract_path_blocks_traversal_and_absolute(self):
        for bad in ("../evil.txt", "a/../../evil.txt", "/etc/passwd", "\\Windows\\win.ini", "C:\\temp\\a.txt"):
            with self.assertRaises(ValueError):
                rapscallion_zip._resolve_safe_extract_path(self.tmp_dir, bad)

        good = rapscallion_zip._resolve_safe_extract_path(self.tmp_dir, "nested\\dir/ok.txt")
        self.assertTrue(good.endswith(os.path.join("nested", "dir", "ok.txt")))

    def test_stream_extract_member_enforces_decompressed_limit(self):
        zip_path = os.path.join(self.tmp_dir, "bomb.zip")
        payload = b"A" * 4096
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("big.txt", payload)

        with zipfile.ZipFile(zip_path, "r") as zf:
            info = zf.getinfo("big.txt")
            out_path = os.path.join(self.tmp_dir, "out", "big.txt")
            with self.assertRaises(ValueError):
                rapscallion_zip._stream_extract_member(zf, info, out_path, max_file_bytes=1024)
            self.assertFalse(os.path.exists(out_path))

            # Also verify total archive budget ceiling across members
            with self.assertRaises(ValueError):
                rapscallion_zip._stream_extract_member(zf, info, out_path, max_file_bytes=0, remaining_total_bytes=2048)
            self.assertFalse(os.path.exists(out_path))

    def test_build_zip_tree_data_header_has_no_trailing_spaces(self):
        zip_path = os.path.join(self.tmp_dir, "sample.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("folder/hello.txt", "hello")

        content, _hm, lm, dlm = rapscallion_zip._build_zip_tree_data(zip_path, {"folder/"}, "", [])
        lines = content.splitlines()
        header_line = lines[7]
        self.assertTrue(header_line.endswith("Date"))
        self.assertRegex(header_line, r"^(Name)\s+(Size)\s+(Compressed)\s+(Date)\s*$")
        self.assertIn("folder/", dlm.values())
        self.assertIn("folder/hello.txt", lm.values())

    def test_extract_zip_command_visible_for_active_zip_view(self):
        zip_path = os.path.join(self.tmp_dir, "pkg.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("a.txt", "123")

        win = _FakeWindow()
        v = win.new_file()
        v.settings().set("is_rapscallion_zip_view", True)
        v.settings().set("zip_archive_path", zip_path)

        cmd = rapscallion_zip.RapscallionExtractZipCommand(cast(Any, win))
        self.assertTrue(cmd.is_visible(None))
        self.assertFalse(cmd.is_visible([os.path.join(self.tmp_dir, "missing.txt")]))

    def test_create_detached_zip_view_closes_binary_view(self):
        zip_path = os.path.join(self.tmp_dir, "arch.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("a.txt", "abc")

        win = _FakeWindow()
        orig = win.open_file(zip_path)
        rapscallion_zip._create_detached_zip_view(win, zip_path, orig)

        self.assertTrue(orig._closed)
        self.assertEqual(len(win.views()), 1)
        tree_view = win.views()[0]
        self.assertIsNone(tree_view.file_name())
        self.assertTrue(tree_view._scratch)
        self.assertTrue(tree_view._read_only)
        self.assertTrue(tree_view.settings().get("is_rapscallion_zip_view"))
        self.assertEqual(tree_view.settings().get("zip_archive_path"), zip_path)

    def test_encrypted_badge_extensions_and_parent_dir_navigation(self):
        exts = rapscallion_zip.get_archive_extensions()
        self.assertIn(".whl", exts)
        self.assertIn(".sublime-package", exts)
        self.assertIn(".whl", rapscallion_zip.DEFAULT_ARCHIVE_EXTENSIONS)
        self.assertIn(".sublime-package", rapscallion_zip.DEFAULT_ARCHIVE_EXTENSIONS)

        zip_path = os.path.join(self.tmp_dir, "ux.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("dir/sub/secret.txt", "secret")

        orig_zipfile = rapscallion_zip.zipfile.ZipFile

        class _FlagPatchedZip(orig_zipfile):
            def infolist(self):
                infos = super().infolist()
                for info in infos:
                    info.flag_bits |= 0x1
                return infos

        with mock.patch.object(rapscallion_zip.zipfile, "ZipFile", _FlagPatchedZip):
            content, _hm, lm, dlm = rapscallion_zip._build_zip_tree_data(zip_path, {"dir/", "dir/sub/"}, "", [])
        self.assertIn("🔒", content)
        self.assertEqual(rapscallion_zip._collect_all_dir_paths(zip_path, []), ["dir/", "dir/sub/"])

        win = _FakeWindow()
        v = win.new_file()
        v._text = content
        v.settings().set("is_rapscallion_zip_view", True)
        v.settings().set("zip_dir_line_map", dlm)
        v.settings().set("zip_line_map", lm)
        v.settings().set("zip_expanded_dirs", ["dir/", "dir/sub/"])
        v.settings().set("zip_filter_query", "secret")

        # Left-arrow on file jumps cursor up to parent folder row
        file_row = int(next(k for k, path in lm.items() if path == "dir/sub/secret.txt"))
        sub_row = int(next(k for k, path in dlm.items() if path == "dir/sub/"))
        pt = v.text_point(file_row, 0)
        v.sel().clear()
        v.sel().add(_FakeRegion(pt, pt))
        rapscallion_zip.RapscallionZipExpandCollapseCommand(cast(Any, v)).run(None, action="collapse")
        self.assertEqual(v.rowcol(v.sel()[0].b)[0], sub_row)

        # ClearFilter clears filter query and triggers re-render
        rapscallion_zip.RapscallionZipClearFilterCommand(cast(Any, win)).run()
        self.assertEqual(v.settings().get("zip_filter_query"), "")
        self.assertTrue(any(c[0] == "rapscallion_render_zip_tree" for c in v._commands))


if __name__ == "__main__":
    unittest.main()

"""Unit tests for RapscallionTools and tools/decode_hex.py."""

import os
import shutil
import sys
import tempfile
from typing import Any, cast
import types
import unittest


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

    def empty(self):
        return self.a == self.b

    def size(self):
        return abs(self.b - self.a)


class _FakeSettings(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, val):
        self[key] = val

    def clear_on_change(self, _k):
        pass

    def add_on_change(self, _k, _cb):
        pass


class _FakeSelection(list):
    def add(self, r):
        self.append(r)

    def clear(self):
        super().clear()


class _FakePhantom:
    def __init__(self, region, content, layout, on_navigate=None):
        self.region = region
        self.content = content
        self.layout = layout
        self.on_navigate = on_navigate


class _FakePhantomSet:
    def __init__(self, view, key=""):
        self.view = view
        self.key = key
        self.phantoms = []

    def update(self, phantoms):
        self.phantoms = list(phantoms)


class _FakeView:
    _seq = 1

    def __init__(self, text="", file_name=None, name="", read_only=False, line_endings="Windows", window=None):
        _FakeView._seq += 1
        self._id = _FakeView._seq
        self._text = text
        self._file_name = file_name
        self._name = name
        self._read_only = read_only
        self._eol = line_endings
        self._window = window
        self._settings = _FakeSettings()
        self._sel = _FakeSelection([_FakeRegion(0, 0)])
        self._change_count = 1
        self._scratch = False
        self._closed = False
        self._dirty = False

    def id(self):
        return self._id

    def size(self):
        return len(self._text)

    def substr(self, region):
        return self._text[region.begin():region.end()]

    def replace(self, edit, region, text):
        self._text = self._text[:region.begin()] + text + self._text[region.end():]
        self._change_count += 1
        self._dirty = True

    def insert(self, edit, pt, text):
        self._text = self._text[:pt] + text + self._text[pt:]
        self._change_count += 1
        self._dirty = True

    def sel(self):
        return self._sel

    def file_name(self):
        return self._file_name

    def name(self):
        return self._name

    def set_name(self, name):
        self._name = name

    def set_scratch(self, b):
        self._scratch = bool(b)

    def set_read_only(self, b):
        self._read_only = bool(b)

    def is_read_only(self):
        return self._read_only

    def is_valid(self):
        return not self._closed

    def is_loading(self):
        return False

    def line_endings(self):
        return self._eol

    def encoding(self):
        return "UTF-8"

    def rowcol(self, pt):
        before = self._text[:pt]
        row = before.count("\n")
        last_nl = before.rfind("\n")
        col = pt if last_nl == -1 else pt - last_nl - 1
        return (row, col)

    def settings(self):
        return self._settings

    def window(self):
        return self._window

    def assign_syntax(self, s):
        self._settings.set("syntax", s)

    def change_count(self):
        return self._change_count

    def viewport_position(self):
        return (0.0, 0.0)

    def set_viewport_position(self, pos, animate=False):
        pass

    def close(self):
        self._closed = True
        if self._window and self in self._window._views:
            self._window._views.remove(self)

    def set_status(self, k, v):
        pass

    def erase_status(self, k):
        pass

    def run_command(self, cmd, args=None):
        if cmd == "append":
            self._text += (args or {}).get("characters", "")


class _FakeWindow:
    def __init__(self, wid=1, folders=None):
        self._id = wid
        self._folders = list(folders or [])
        self._views = []
        self._active_view = None
        self._settings = _FakeSettings()
        self._transient = None
        self._project_file = None

    def project_file_name(self):
        return self._project_file

    def id(self):
        return self._id

    def is_valid(self):
        return True

    def folders(self):
        return list(self._folders)

    def views(self):
        return list(self._views)

    def active_view(self):
        return self._active_view

    def focus_view(self, v):
        self._active_view = v

    def settings(self):
        return self._settings

    def active_group(self):
        return 0

    def transient_view_in_group(self, _g):
        return self._transient

    def num_groups(self):
        return 1

    def get_view_index(self, v):
        return (0, self._views.index(v) if v in self._views else 0)

    def new_file(self):
        v = _FakeView(window=self)
        self._views.append(v)
        self._active_view = v
        return v

    def open_file(self, path, group=-1):
        v = _FakeView(file_name=path, window=self)
        self._views.append(v)
        self._active_view = v
        return v


def _install_stubs():
    sub: Any = types.ModuleType("sublime")
    sub.HIDE_ON_MOUSE_MOVE_AWAY = 1
    sub.LAYOUT_BLOCK = 4
    sub.Region = _FakeRegion
    sub.Phantom = _FakePhantom
    sub.PhantomSet = _FakePhantomSet
    sub._cache_dir = tempfile.mkdtemp(prefix="st_cache_")
    sub._settings = _FakeSettings({
        "show_status_bar_info": True,
        "status_bar_use_labels": True,
        "status_bar_date_format": "%Y-%m-%d %H:%M",
        "status_bar_items": {"read_only": True, "encoding": True, "line_endings": True, "size": True, "permissions": True, "modified": True, "total_lines": True},
        "open_external_media_enabled": True,
        "ignore_transient_media_previews": True,
        "external_app_overrides": {},
        "external_media_extensions": [".pdf", ".mp4"],
        "folder_session_enabled": True,
        "folder_session_storage": "cache",
        "hex_decode_default_pattern": "brace",
    })
    sub.load_settings = lambda _n: sub._settings
    sub.save_settings = lambda _n: None
    sub.cache_path = lambda: sub._cache_dir
    sub.windows = lambda: []
    sub.active_window = lambda: None
    sub.status_message = lambda _m: None
    sub.set_clipboard = lambda _t: None
    sub.set_timeout = lambda cb, _ms=0: cb()
    sub.set_timeout_async = lambda cb, _ms=0: None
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
    return sub


_SUBLIME = _install_stubs()
from RapscallionTools import decode_hex as pkg_decode_hex  # noqa: E402
from RapscallionTools import insert_timestamp as pkg_insert_ts  # noqa: E402
from RapscallionTools import jump_to_first_match as pkg_jump_match  # noqa: E402
from RapscallionTools import jump_xml_tag as pkg_jump_xml  # noqa: E402
from RapscallionTools import status_bar_info  # noqa: E402
from RapscallionTools import open_external_media  # noqa: E402
from RapscallionTools import folder_session_manager  # noqa: E402
from tools import decode_hex as cli_decode_hex  # noqa: E402


class TestRapscallionTools(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="rapscallion_tools_test_")
        _SUBLIME._cache_dir = os.path.join(self.tmp_dir, "cache")
        _SUBLIME._settings["folder_session_storage"] = "cache"
        _SUBLIME._settings["folder_session_enabled"] = True
        _SUBLIME._settings["hex_decode_default_pattern"] = "brace"
        open_external_media.plugin_unloaded()
        folder_session_manager.RESTORED_WINDOWS.clear()
        status_bar_info.CACHE_FILE_STATS.clear()
        status_bar_info.CACHE_TOTAL_LINES.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_hex_decode_single_pass_and_partial_utf8(self):
        for fn in (pkg_decode_hex.decode_hex_text, cli_decode_hex.decode_hex_text):
            # Must not double-decode "{25}20" -> "%20" -> " "
            dec1, cnt1 = fn("{25}20", "all")
            self.assertEqual((dec1, cnt1), ("%20", 1))

            dec2, cnt2 = fn("{5C}x41", "all")
            self.assertEqual((dec2, cnt2), ("\\x41", 1))

            # Byte-by-byte UTF-8 recovery with Latin-1 fallback on invalid byte 0xFF
            dec3, cnt3 = fn("{FF}{C3}{A9}", "brace")
            self.assertEqual((dec3, cnt3), ("ÿé", 3))

            # Mixed adjacent formats decoded together as one UTF-8 character
            dec4, cnt4 = fn("{C3}%A9", "all")
            self.assertEqual((dec4, cnt4), ("é", 2))

    def test_decode_hex_command_guards_and_default_pattern(self):
        ro_view = _FakeView(text="{3A}", read_only=True)
        ro_cmd = pkg_decode_hex.RapscallionDecodeHexCommand(cast(Any, ro_view))
        self.assertFalse(ro_cmd.is_enabled(to_new_tab=False))
        self.assertTrue(ro_cmd.is_enabled(to_new_tab=True))

        # No tokens -> buffer stays clean (no replace)
        clean_view = _FakeView(text="plain text")
        pkg_decode_hex.RapscallionDecodeHexCommand(cast(Any, clean_view)).run(None, to_new_tab=False, pattern="brace")
        self.assertFalse(clean_view._dirty)

        # Default pattern comes from settings when pattern=None, tab uses basename
        _SUBLIME._settings["hex_decode_default_pattern"] = "percent"
        win = _FakeWindow()
        src = _FakeView(text="hello%20world", file_name=r"C:\logs\nested\app.log", window=win)
        win._views.append(src)
        pkg_decode_hex.RapscallionDecodeHexCommand(cast(Any, src)).run(None, to_new_tab=True, pattern=None)
        tab = win.active_view()
        assert tab is not None
        self.assertEqual(tab.name(), "Decoded - app.log")
        self.assertEqual(tab._text, "hello world")

    def test_status_bar_eol_size_date_and_minihtml(self):
        self.assertEqual(status_bar_info.map_line_endings("Windows"), ("CRLF", "Windows (CRLF)"))
        self.assertEqual(status_bar_info.map_line_endings("Unix"), ("LF", "Unix (LF)"))
        self.assertEqual(status_bar_info.map_line_endings("CR"), ("CR", "Classic Mac (CR)"))
        self.assertEqual(status_bar_info.format_byte_size(2 * 1073741824), "2.00 GB")

        sample_file = os.path.join(self.tmp_dir, "sample.txt")
        with open(sample_file, "w", encoding="utf-8") as fh:
            fh.write("abc")
        v = _FakeView(text="abc", file_name=sample_file, line_endings="Windows")
        _SUBLIME._settings["status_bar_date_format"] = "%INVALID%"
        metrics = status_bar_info.collect_file_metrics(v, force_stat=True, include_all=True)
        eol_m = next(m for m in metrics if m["key"] == "EOL")
        self.assertEqual((eol_m["val"], eol_m["desc"]), ("CRLF", "Windows (CRLF)"))

        popup_html = status_bar_info.build_status_details_html(metrics)
        self.assertNotIn("<table", popup_html)
        self.assertNotIn("color-mix", popup_html)

    def test_open_external_media_html_and_windows_reg_mock(self):
        html_out = open_external_media.build_card_html(r"C:\tmp\doc.pdf", "SumatraPDF", "1.5 MB", "2026-01-01")
        self.assertNotIn("color-mix", html_out)
        self.assertNotIn("word-break", html_out)
        self.assertIn("1.5 MB", html_out)

        self.assertTrue(open_external_media._matches_media_extension("file.PDF", [".pdf"]))
        self.assertFalse(open_external_media._matches_media_extension("readme.txt", ["", ".pdf"]))

        # Mock winreg where QueryValue returns plain string (NOT a tuple)
        fake_winreg: Any = types.ModuleType("winreg")
        fake_winreg.HKEY_CURRENT_USER = 1
        fake_winreg.HKEY_CLASSES_ROOT = 2

        class _Ctx:
            def __init__(self, subkey):
                self.subkey = subkey

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_winreg.OpenKey = lambda root, path: _Ctx(path)
        fake_winreg.QueryValueEx = lambda key, val: (_ for _ in ()).throw(OSError("no UserChoice"))
        fake_winreg.QueryValue = lambda key, val: "MyPdfApp.Document" if key.subkey == ".pdf" else '"C:\\Tools\\SumatraPDF.exe" "%1"'

        prev_winreg = sys.modules.get("winreg")
        sys.modules["winreg"] = fake_winreg
        try:
            self.assertEqual(open_external_media.get_windows_app_name(".pdf"), "Sumatrapdf")
        finally:
            if prev_winreg is None:
                sys.modules.pop("winreg", None)
            else:
                sys.modules["winreg"] = prev_winreg

    def test_folder_session_storage_modes_and_restore(self):
        project_dir = os.path.join(self.tmp_dir, "repo")
        os.makedirs(project_dir, exist_ok=True)
        win = _FakeWindow(wid=55, folders=[project_dir])

        # Default storage is cache dir (keeps repo clean)
        s_dir, s_file = folder_session_manager.get_session_file(win)
        assert s_file is not None
        self.assertTrue(os.path.abspath(s_file).startswith(os.path.abspath(_SUBLIME._cache_dir)))
        self.assertFalse(os.path.exists(os.path.join(project_dir, ".sublime")))

        # Project storage opt-in uses .sublime/folder-session.json
        _SUBLIME._settings["folder_session_storage"] = "project"
        p_dir, p_file = folder_session_manager.get_session_file(win)
        assert p_dir is not None and p_file is not None
        self.assertEqual(p_file, os.path.join(project_dir, ".sublime", "folder-session.json"))

        # Atomic write & restore + non-persisted window tracking
        f1 = os.path.join(project_dir, "a.txt")
        with open(f1, "w", encoding="utf-8") as fh:
            fh.write("hello world")
        data = {"files": [{"path": f1, "selections": [[1, 4]], "viewport": [0.0, 12.0], "group": 0}], "active_file": f1}
        folder_session_manager._write_session_atomic(p_dir, p_file, data)
        self.assertTrue(os.path.exists(p_file))

        folder_session_manager._apply_restored_session(win, data)
        self.assertEqual(len(win.views()), 1)
        self.assertEqual(win.views()[0].sel()[0].a, 1)
        self.assertNotIn("folder_session_checked", win.settings())

        # Skip folder session when an active .sublime-project is bound
        _SUBLIME._settings["folder_session_skip_when_project_active"] = True
        win._project_file = os.path.join(project_dir, ".sublime", "project", "repo.sublime-project")
        self.assertIsNone(folder_session_manager.get_session_file(win))
        _SUBLIME._settings["folder_session_skip_when_project_active"] = False
        self.assertIsNotNone(folder_session_manager.get_session_file(win))

    def test_xml_jump_first_match_and_timestamp_utc_multicursor(self):
        xml = '<!-- comment <ignored> -->\n<item attr="a>b">\n  <empty />\n  text\n</item>'
        # Cursor inside <item attr="a>b"> jumps to closing </item>
        open_pt = xml.index("<item") + 2
        close_offset = pkg_jump_xml.find_matching_xml_tag_offset(xml, open_pt)
        assert close_offset is not None
        self.assertEqual(close_offset, xml.index("</item>") + 2)
        # Cursor inside closing </item> jumps back to opening <item>
        self.assertEqual(pkg_jump_xml.find_matching_xml_tag_offset(xml, close_offset), xml.index("<item") + 1)
        # Self-closing tag stays on opening
        self_pt = xml.index("<empty") + 4
        self.assertEqual(pkg_jump_xml.find_matching_xml_tag_offset(xml, self_pt), xml.index("<empty") + 1)

        # UTC format detection with trailing Z or %Z
        self.assertTrue(pkg_insert_ts._is_utc_format("%Y-%m-%dT%H:%M:%SZ"))
        self.assertTrue(pkg_insert_ts._is_utc_format("[%H:%M:%S %Z] "))
        self.assertFalse(pkg_insert_ts._is_utc_format("[%Y-%m-%d %H:%M:%S] "))

        # Multi-cursor insert goes in reverse order without corrupting offsets
        mv = _FakeView(text="AAA\nBBB\n")
        mv.sel().clear()
        mv.sel().add(_FakeRegion(3, 3))
        mv.sel().add(_FakeRegion(7, 7))
        pkg_insert_ts.InsertTimestampCommand(cast(Any, mv)).run(None, format="[UTC]", utc=True)
        self.assertEqual(mv._text, "AAA[UTC]\nBBB[UTC]\n")

        # JumpToFirstMatch preserves original selection & viewport when no match exists
        win = _FakeWindow()
        jv = _FakeView(text="hello world", window=win)
        jv.sel().clear()
        jv.sel().add(_FakeRegion(6, 11))
        win._views.append(jv)
        win._active_view = jv
        setattr(
            jv,
            "run_command",
            lambda cmd, args=None: (
                jv.sel().clear() or jv.sel().add(_FakeRegion(0, 0)) if cmd == "find_next" else None
            ),
        )
        pkg_jump_match.JumpToFirstMatchCommand(cast(Any, win)).run()
        self.assertEqual(jv.sel()[0].a, 6)
        self.assertEqual(jv.sel()[0].b, 11)


if __name__ == "__main__":
    unittest.main()

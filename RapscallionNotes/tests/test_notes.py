"""Unit tests for RapscallionNotes with mocked Sublime Text 4 API."""

import datetime
import os
import sys
import tempfile
from typing import Any
import types
import unittest


def _install_sublime_mocks(fake_settings=None):
    sublime: Any = types.ModuleType("sublime")
    sublime.Region = lambda a, b=None: types.SimpleNamespace(a=a, b=a if b is None else b)
    sublime.load_settings = lambda name: fake_settings if fake_settings is not None else {}
    sublime.save_settings = lambda name: None
    sublime.status_message = lambda msg: None
    sublime.error_message = lambda msg: None
    sublime.ok_cancel_dialog = lambda msg, ok="OK": True
    sublime.set_timeout = lambda fn, ms=0: None
    sublime.find_syntax_by_name = lambda name: []

    sublime_plugin: Any = types.ModuleType("sublime_plugin")
    sublime_plugin.TextCommand = type("TextCommand", (), {"__init__": lambda self, view=None: setattr(self, "view", view)})
    sublime_plugin.WindowCommand = type("WindowCommand", (), {"__init__": lambda self, window=None: setattr(self, "window", window)})
    sublime_plugin.EventListener = type("EventListener", (), {})

    sys.modules["sublime"] = sublime
    sys.modules["sublime_plugin"] = sublime_plugin


class _DictSettings(dict):
    def set(self, k, v):
        self[k] = v

    def erase(self, k):
        self.pop(k, None)

    def has(self, k):
        return k in self


_SETTINGS = _DictSettings({
    "notes_auto_open": True,
    "notes_auto_create_outside_rules": False,
    "notes_subfolder": ".sublime",
    "notes_default_filename": ".notes.md",
    "notes_path_rules": [],
})
_install_sublime_mocks(_SETTINGS)

WORKSPACE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from RapscallionNotes import notes_manager as nm  # noqa: E402
from RapscallionNotes import template_editor as te  # noqa: E402


class TestRapscallionNotes(unittest.TestCase):
    def setUp(self):
        _SETTINGS.clear()
        _SETTINGS.update({
            "notes_auto_open": True,
            "notes_auto_create_outside_rules": False,
            "notes_subfolder": ".sublime",
            "notes_default_filename": ".notes.md",
            "notes_path_rules": [],
        })

    def test_drive_root_matching_and_token_folder_name(self):
        if sys.platform.startswith("win"):
            drive_root = os.path.splitdrive(os.getcwd())[0] + os.sep
            sub = os.path.join(drive_root, "Projects", "Ticket123")
            self.assertTrue(nm.is_path_within(sub, drive_root))
            tokens = nm.build_token_dict(drive_root)
            self.assertTrue(bool(tokens["folder_name"]))
        else:
            self.assertTrue(nm.is_path_within("/tmp/work", "/"))
            self.assertEqual(nm.build_token_dict("/")["folder_name"], "Root")

    def test_null_and_malformed_settings_handled_gracefully(self):
        _SETTINGS["notes_path_rules"] = None
        _SETTINGS["notes_subfolder"] = None
        _SETTINGS["default_tac_name"] = None
        self.assertEqual(nm.get_safe_rules(), [])
        self.assertEqual(nm.get_configured_note_filenames(), {".notes.md", "notes.md"})
        with tempfile.TemporaryDirectory() as tmpdir:
            tokens = nm.build_token_dict(tmpdir)
            self.assertTrue(bool(tokens["folder_name"]))
            self.assertEqual(nm.find_matching_rule(tmpdir), None)

    def test_atomic_exclusive_note_creation_is_nondestructive(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            note_dir = os.path.join(tmpdir, ".sublime")
            note_file = os.path.join(note_dir, ".notes.md")
            created1 = nm.create_note_atomically(note_file, note_dir, "Initial Content")
            created2 = nm.create_note_atomically(note_file, note_dir, "Overwrite Attempt")
            self.assertTrue(created1)
            self.assertFalse(created2)
            with open(note_file, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "Initial Content")

    def test_rule_uuid_lookup_template_and_quick_append(self):
        rules = [
            {"id": "r1", "path_prefix": "/work/alpha", "filename": "NOTES.md", "subfolder": ""},
            {"path_prefix": "/work/beta", "filename": ".notes.md"},
        ]
        changed = nm.ensure_rule_ids(rules)
        self.assertTrue(changed)
        self.assertTrue(bool(rules[1]["id"]))

        idx, found = te._find_rule_by_id_or_prefix(rules, target_id="r1")
        self.assertEqual(idx, 0)
        assert found is not None
        self.assertEqual(found["filename"], "NOTES.md")

        rendered = nm.render_template_safely("# ${folder_name} ($unknown)", {"folder_name": "Demo"})
        self.assertIn("# Demo", rendered)
        self.assertIn("$unknown", rendered)

        entry = nm.format_quick_append_entry("Investigated POS timeout", when=datetime.datetime(2026, 11, 23, 20, 5))
        self.assertEqual(entry, "\n## 2026-11-23 20:05\n\nInvestigated POS timeout\n")


if __name__ == "__main__":
    unittest.main()

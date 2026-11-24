"""Unit tests for RapscallionSyntax."""

import os
import sys
import types
from typing import Any
import unittest
import xml.etree.ElementTree as ET


PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT_DIR = os.path.dirname(PKG_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)


def _install_stubs():
    if "sublime" not in sys.modules:
        sub: Any = types.ModuleType("sublime")
        sub.Region = lambda a, b=None: (a, a if b is None else b)
        sub.load_settings = lambda _n: {}
        sub.find_resources = lambda _p: []
        sys.modules["sublime"] = sub
    if "sublime_plugin" not in sys.modules:
        sp: Any = types.ModuleType("sublime_plugin")
        sp.EventListener = object
        sys.modules["sublime_plugin"] = sp


_install_stubs()
from RapscallionSyntax import loc_syntax_detector  # noqa: E402


class TestRapscallionSyntax(unittest.TestCase):
    def test_loc_syntax_does_not_hijack_sql_globally(self):
        syntax_path = os.path.join(PKG_DIR, "LOC.sublime-syntax")
        with open(syntax_path, "r", encoding="utf-8") as fh:
            raw = fh.read()
        self.assertNotIn("file_include_patterns", raw)
        header = raw.split("contexts:", 1)[0]
        self.assertIn("- sqi", header)
        self.assertIn("- sqm", header)
        self.assertNotIn("- sql", header)
        self.assertIn("--.*$", raw)

    def test_comments_tm_preferences_valid_xml(self):
        pref_path = os.path.join(PKG_DIR, "Comments (LOC).tmPreferences")
        tree = ET.parse(pref_path)
        root = tree.getroot()
        self.assertEqual(root.tag, "plist")
        with open(pref_path, "r", encoding="utf-8") as fh:
            raw = fh.read()
        self.assertIn("source.sq", raw)
        self.assertIn("-- ", raw)

    def test_should_assign_loc_syntax(self):
        settings = {
            "loc_sql_auto_detect": True,
            "loc_sql_path_patterns": ["**/Office/**/*.sql"],
            "loc_sql_detect_directives": True,
        }
        self.assertTrue(
            loc_syntax_detector.should_assign_loc_syntax(r"C:\Projects\Office\Reports\daily.sql", "SELECT 1;", settings)
        )
        self.assertFalse(
            loc_syntax_detector.should_assign_loc_syntax(r"C:\Projects\App\query.sql", "SELECT * FROM users;", settings)
        )
        self.assertTrue(
            loc_syntax_detector.should_assign_loc_syntax(r"C:\Projects\App\wizard.sql", "@WIZINIT()\n@WIZSET(A=1)", settings)
        )
        self.assertFalse(
            loc_syntax_detector.should_assign_loc_syntax(
                r"C:\Projects\Office\dump.sql", "-- Table: T\n@CREATE(CREATE VIEW T AS SELECT A FROM T VALUES ('1'));", settings
            )
        )


if __name__ == "__main__":
    unittest.main()

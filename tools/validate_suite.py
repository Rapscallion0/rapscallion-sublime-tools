#!/usr/bin/env python3
"""Suite-wide CI and local validator for Rapscallion Sublime Text 4 packages.

Checks:
  1. Python 3.8 AST compatibility + py_compile across all Python source files.
  2. Comment-stripped JSONC validation across all .sublime-* config files & color schemes.
  3. XML well-formedness across all .tmPreferences files.
  4. EventListener AST check ensuring every on_* hook wraps logic in try/except.
  5. Strict LF (`3.8\n`) check on all package .python-version files.
  6. Discovers and executes all 10 package unittest suites cleanly.
"""

import ast
import glob
import json
import os
import py_compile
import re
import subprocess
import sys
import xml.etree.ElementTree as ET


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_PACKAGES = (
    "RapscallionBookmarks",
    "RapscallionEWicParser",
    "RapscallionMarkdown",
    "RapscallionNotes",
    "RapscallionProjects",
    "RapscallionSILTools",
    "RapscallionSMSScript",
    "RapscallionSyntax",
    "RapscallionTools",
    "RapscallionZip",
)

_JSONC_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\])*")|(/\*[\s\S]*?\*/)|(//[^\r\n]*)')
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def strip_json_comments(text):
    cleaned = _JSONC_COMMENT_RE.sub(lambda m: m.group(1) if m.group(1) else "", text)
    return _TRAILING_COMMA_RE.sub(r"\1", cleaned)


def validate_python_files():
    py_files = sorted(
        glob.glob(os.path.join(ROOT, "Rapscallion*", "**", "*.py"), recursive=True)
        + glob.glob(os.path.join(ROOT, "tools", "*.py"))
    )
    for path in py_files:
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        ast.parse(src, filename=path, feature_version=(3, 8))
        py_compile.compile(path, doraise=True)
    print(f"[OK] Python 3.8 AST & py_compile verified ({len(py_files)} files)")
    return py_files


def validate_sublime_configs():
    json_exts = (
        "*.sublime-settings",
        "*.sublime-commands",
        "*.sublime-keymap",
        "*.sublime-menu",
        "*.sublime-mousemap",
        "*.sublime-color-scheme",
    )
    cfg_files = []
    for ext in json_exts:
        cfg_files.extend(glob.glob(os.path.join(ROOT, "Rapscallion*", ext)))
    cfg_files = sorted(cfg_files)
    for path in cfg_files:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        try:
            json.loads(strip_json_comments(raw))
        except Exception as exc:
            raise AssertionError(f"Invalid Sublime JSONC in {os.path.relpath(path, ROOT)}: {exc}") from exc

    xml_files = sorted(glob.glob(os.path.join(ROOT, "Rapscallion*", "*.tmPreferences")))
    for path in xml_files:
        ET.parse(path)
    print(f"[OK] Sublime configs validated ({len(cfg_files)} JSONC + {len(xml_files)} XML)")


def validate_event_listeners():
    checked = 0
    unguarded = []
    for pkg in EXPECTED_PACKAGES:
        for path in sorted(glob.glob(os.path.join(ROOT, pkg, "*.py"))):
            with open(path, "r", encoding="utf-8") as f:
                tree = ast.parse(f.read(), filename=path)
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                is_listener = any(
                    (isinstance(b, ast.Attribute) and b.attr == "EventListener")
                    or (isinstance(b, ast.Name) and "EventListener" in b.id)
                    for b in node.bases
                )
                if not is_listener:
                    continue
                for fn in node.body:
                    if isinstance(fn, ast.FunctionDef) and fn.name.startswith("on_"):
                        checked += 1
                        if not any(isinstance(st, ast.Try) for st in fn.body):
                            unguarded.append(f"{os.path.relpath(path, ROOT)}::{node.name}.{fn.name}")
    if unguarded:
        raise AssertionError("Unguarded EventListener hooks: " + ", ".join(unguarded))
    print(f"[OK] EventListener try/except guards verified ({checked} hooks)")


def validate_python_version_files():
    for pkg in EXPECTED_PACKAGES:
        pv = os.path.join(ROOT, pkg, ".python-version")
        if not os.path.isfile(pv):
            raise AssertionError(f"Missing .python-version in {pkg}")
        with open(pv, "rb") as f:
            raw = f.read()
        if raw != b"3.8\n":
            raise AssertionError(f"Expected LF '3.8\\n' in {pkg}/.python-version, got {raw!r}")
    print(f"[OK] All {len(EXPECTED_PACKAGES)} .python-version files use strict LF '3.8\\n'")


def run_all_unit_tests():
    total_tests = 0
    for pkg in EXPECTED_PACKAGES:
        tests_dir = os.path.join(ROOT, pkg, "tests")
        if not os.path.isdir(tests_dir):
            raise AssertionError(f"Missing tests directory in {pkg}")
        test_scripts = sorted(glob.glob(os.path.join(tests_dir, "test_*.py")))
        if not test_scripts:
            raise AssertionError(f"No test_*.py found in {pkg}/tests")
        for script in test_scripts:
            rel = os.path.relpath(script, ROOT)
            res = subprocess.run(
                [sys.executable, "-W", "default", script],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            out = (res.stdout or "") + (res.stderr or "")
            m = re.search(r"Ran (\d+) tests? in", out)
            count = int(m.group(1)) if m else 0
            total_tests += count
            has_warning = any(w in out for w in ("Warning:", "ResourceWarning", "DeprecationWarning"))
            if res.returncode != 0 or has_warning:
                print(out)
                raise AssertionError(f"Test suite failed or emitted warning: {rel} (rc={res.returncode})")
            print(f"  [PASS] {rel}: {count} test(s)")
    print(f"[OK] All {len(EXPECTED_PACKAGES)} package suites passed ({total_tests} total tests)")


def main():
    validate_python_files()
    validate_sublime_configs()
    validate_event_listeners()
    validate_python_version_files()
    run_all_unit_tests()
    print("\nALL SUITE CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

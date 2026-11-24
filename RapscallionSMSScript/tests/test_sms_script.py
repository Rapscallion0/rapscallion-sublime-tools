import datetime
import os
import re
import sys
import types
import unittest

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKSPACE_DIR = os.path.dirname(PACKAGE_DIR)
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from RapscallionSMSScript import (  # noqa: E402
    sms_commands,
    sms_completions,
    sms_doc_generator,
    sms_hover,
    sms_registry,
)


class _FakeSettings:
    def __init__(self, data=None):
        self._data = dict(data or {})

    def get(self, key, default=None):
        return self._data.get(key, default)


class _FakeView:
    def __init__(self, syntax="", file_name="", is_widget=False, override=None):
        data = {"syntax": syntax, "is_widget": is_widget}
        if override is not None:
            data["sms_script_enabled"] = override
        self._settings = _FakeSettings(data)
        self._file_name = file_name

    def settings(self):
        return self._settings

    def file_name(self):
        return self._file_name


class TestSmsRegistryAndDateDecoding(unittest.TestCase):
    def setUp(self):
        sms_registry.reload_registry()

    def test_lookup_date_macro_case_insensitive_and_prefixes(self):
        for name in ("@date", "@DATE", "®DATE", "©date", "ŽDATE", "@dbSelect", "@MACSIL", "@DEPLOY", "@SIL_DEPLOY"):
            macro = sms_registry.lookup_macro(name)
            self.assertIsNotNone(macro, "Missing macro: {}".format(name))

    def test_no_vscode_choice_placeholders(self):
        choice_re = re.compile(r"\$\{\d+\|[^}]+\|\}")
        with open(os.path.join(PACKAGE_DIR, "data", "macros.json"), "r", encoding="utf-8") as f:
            self.assertIsNone(choice_re.search(f.read()))
        with open(os.path.join(PACKAGE_DIR, "sms_completions.py"), "r", encoding="utf-8") as f:
            self.assertIsNone(choice_re.search(f.read()))

    def test_is_sms_view_recognizes_loc_and_skips_widgets(self):
        loc_view = _FakeView(syntax="Packages/RapscallionSyntax/LOC.sublime-syntax", file_name="C:/Office/test.sql")
        self.assertTrue(sms_registry.is_sms_view(loc_view))

        widget_view = _FakeView(syntax="Packages/RapscallionSyntax/LOC.sublime-syntax", is_widget=True)
        self.assertFalse(sms_registry.is_sms_view(widget_view))

    def test_decode_dabc_and_evaluate(self):
        ref = datetime.date(2026, 11, 18)  # Wednesday
        decoded = sms_registry.decode_dynamic_date_token("@DSWD")
        self.assertIsNotNone(decoded)
        self.assertEqual(sms_registry.evaluate_dynamic_date(decoded, ref_date=ref), "11/15/2026")

        d_jul = sms_registry.decode_dynamic_date_token("ŽDJWD+010")
        self.assertIsNotNone(d_jul)
        self.assertEqual(sms_registry.evaluate_dynamic_date(d_jul, ref_date=ref), "2026329")

        d_prev_month = sms_registry.decode_dynamic_date_token("@DSM-M1D")
        self.assertEqual(sms_registry.evaluate_dynamic_date(d_prev_month, ref_date=ref), "10/01/2026")

        # Invalid digits-first order should not match
        self.assertIsNone(sms_registry.decode_dynamic_date_token("@DSM-1MD"))

    def test_wizard_scan_and_linter(self):
        script = (
            "@WIZINIT;\n"
            "@WIZRPL(BATCH=100);\n"
            "SELECT * FROM TAB WHERE B = '@WIZGET(BATCH)' AND X = '@WIZGET(MISSING_VAR)';\n"
            "@FMT(CMP, 'a=b', '@WIZGET(BATCH)', '');\n"
            "@DSM-1MD\n"
        )
        vars_found = sms_registry.scan_wizard_variables(script)
        self.assertEqual([v[0] for v in vars_found], ["BATCH"])

        findings = sms_registry.lint_sms_script(script)
        msgs = "\n".join(m for _, _, m in findings)
        self.assertIn("MISSING_VAR", msgs)
        self.assertIn("@WIZINIT", msgs)
        self.assertIn("@DSM-1MD", msgs)
        self.assertIn("CMP", msgs)

        unclosed = sms_registry.lint_sms_script("@WIZRPL(A=1\nSELECT 1;\n")
        self.assertTrue(any(sev == "error" for _, sev, _ in unclosed))


class TestSmsCompletions(unittest.TestCase):
    def test_extract_at_token_prefix_blocks_emails(self):
        self.assertEqual(sms_completions.extract_at_token_prefix("WHERE dt = @"), "@")
        self.assertEqual(sms_completions.extract_at_token_prefix("SELECT @DSW"), "@DSW")
        self.assertEqual(sms_completions.extract_at_token_prefix("SELECT ŽDATE"), "ŽDATE")
        self.assertIsNone(sms_completions.extract_at_token_prefix("user@"))
        self.assertIsNone(sms_completions.extract_at_token_prefix("mail=foo@example.com"))
        self.assertIsNone(sms_completions.extract_at_token_prefix("SELECT col "))

    def test_db_prefix_not_hijacked_by_dynamic_date(self):
        items = sms_completions.build_completions_for_token("@dbS")
        triggers = [i["trigger"] for i in items]
        self.assertTrue(any("dbSELECT" in t for t in triggers))
        self.assertFalse(any("Period (b)" in i["annotation"] for i in items))

    def test_separator_trimming_prevents_duplication(self):
        self.assertEqual(sms_completions.trim_completion_for_sublime("DSW-M", "DSW-", ""), "M")
        self.assertEqual(sms_completions.trim_completion_for_sublime("DSWD+001", "DSWD+", ""), "001")
        self.assertEqual(sms_completions.trim_completion_for_sublime("\\$${1:10}:${2:2}", "$", ""), "${1:10}:${2:2}")
        self.assertEqual(sms_completions.trim_completion_for_sublime("D", "DETAIL=", ""), "D")

    def test_unclosed_quote_and_multiline_call_context(self):
        ctx = sms_completions.extract_macro_call_context("@FMT(CMP, 'abc, still quoted")
        self.assertEqual(ctx, ("FMT", 1, "'abc, still quoted"))

        multi = "@DATE(\n  @FMT(DXDD, '2026-01-01'),\n  DX"
        ctx_m = sms_completions.extract_macro_call_context(multi)
        self.assertEqual(ctx_m, ("DATE", 1, "DX"))

    def test_positional_dynamic_date_and_offsets(self):
        self.assertTrue(any(i["contents"] == "DS" for i in sms_completions.build_completions_for_token("@D")))
        self.assertTrue(any(i["contents"] == "DSW" for i in sms_completions.build_completions_for_token("@DS")))

        bnd_items = sms_completions.build_completions_for_token("@DSW")
        self.assertIn("DSWD", [i["contents"] for i in bnd_items])
        self.assertIn("DSWF", [i["contents"] for i in bnd_items])

        off_items = sms_completions.build_completions_for_token("@DSWD+")
        self.assertIn("DSWD+001", [i["contents"] for i in off_items])

    def test_wizdetail_stops_resuggesting_after_period_and_wizget_vars(self):
        self.assertEqual(
            [i["contents"] for i in sms_completions.build_completions_for_call_arg("WIZDETAIL", 0, "DETAIL=")],
            ["D", "W", "M", "Y", "P", "F"],
        )
        self.assertEqual(
            sms_completions.build_completions_for_call_arg("WIZDETAIL", 0, "DETAIL=D"),
            [],
        )

        var_items = sms_completions.build_completions_for_call_arg(
            "WIZGET", 0, "BA", buffer_text="@WIZSET(BATCH=1);\n@WIZGET(BA"
        )
        self.assertEqual([i["contents"] for i in var_items], ["BATCH"])

    def test_fmt_first_arg_and_prefix_preservation(self):
        ctx = sms_completions.extract_macro_call_context("@FMT(")
        assert ctx is not None
        contents = [i["contents"] for i in sms_completions.build_completions_for_call_arg(*ctx)]
        self.assertIn("CMP", contents)
        self.assertIn("2HTML", contents)

        reg_items = sms_completions.build_completions_for_token("®wizrpl", include_at=True)
        self.assertTrue(any(i["contents"].startswith("®WIZRPL(") for i in reg_items))


class TestSmsHoverDocsAndCommands(unittest.TestCase):
    def test_nested_date_hover_and_live_example_and_css(self):
        ref = datetime.date(2026, 11, 18)
        line_nested = "@DATE(@FMT(DWDD, @WIZGET(LAST_DATE)), DXDF)"
        col_dxdf = line_nested.index("DXDF") + 1
        hover_nested = sms_hover.build_hover_html_at_offset(line_nested, col_dxdf, ref_date=ref)
        self.assertIsNotNone(hover_nested)
        assert hover_nested is not None
        self.assertIn("<code>DXDF</code>", hover_nested)
        self.assertNotIn("<code>@DXDF</code>", hover_nested)
        self.assertIn("2026-11-18", hover_nested)
        self.assertNotIn("color-mix(", hover_nested)

        line_quoted = "@FMT( 'DXDD' , '2026-11-18' )"
        hover_q = sms_hover.build_hover_html_at_offset(line_quoted, line_quoted.index("DXDD") + 1)
        self.assertIsNotNone(hover_q)
        assert hover_q is not None
        self.assertIn("XML", hover_q)

    def test_prefix_cycle_and_expression_eval(self):
        self.assertEqual(sms_commands.cycle_macro_prefix_char("@"), "®")
        self.assertEqual(sms_commands.cycle_macro_prefix_char("®"), "©")
        self.assertEqual(sms_commands.cycle_macro_prefix_char("©"), "Ž")
        self.assertEqual(sms_commands.cycle_macro_prefix_char("Ž"), "@")

        res = sms_commands.evaluate_expression_text("@DSWD")
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["kind"], "@Dabc")

    def test_generate_markdown_and_html_sheet(self):
        md = sms_doc_generator.generate_markdown()
        self.assertIn("# SMS Script Reference", md)
        self.assertIn("## `@dbSelect`", md)
        self.assertIn("## `@DEPLOY`", md)

        sheet = sms_doc_generator.generate_html_sheet()
        self.assertIn("SMS Script Reference", sheet)
        self.assertIn("toc-pill", sheet)
        self.assertIn("Returns:", sheet)
        self.assertNotIn("color-mix(", sheet)
        self.assertNotIn("<table", sheet)


if __name__ == "__main__":
    unittest.main()

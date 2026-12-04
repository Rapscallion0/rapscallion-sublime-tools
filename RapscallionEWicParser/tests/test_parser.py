"""Automated Test Suite for RapscallionEWicParser.

Includes both portable synthetic CI tests covering V3/V4 protocols, state resolution,
declines/voids/partial approvals, TLV hardening, APL lookups, HTML rendering, and CSV/JSON exports,
plus optional full validation against local sample POS log fixtures when present.
"""

import csv
import io
import json
import os
import sys
import tempfile
import unittest

# Add parent directory to path so package modules can be imported
PKG_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WORKSPACE_DIR = os.path.abspath(os.path.join(PKG_DIR, ".."))
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from RapscallionEWicParser.usda_fallback import resolve_category, format_balance
from RapscallionEWicParser.apl_parser import APLDatabase
from RapscallionEWicParser.ewic_core import (
    EWICTransactionCycle,
    LogAuditScanner,
    detect_log_version,
    extract_timestamp,
    is_ewic_balance_line,
    parse_tlv_string,
    render_csv_report,
    render_json_report,
    render_markdown_report,
)
from RapscallionEWicParser.report_renderer import (
    _build_browser_file_uri,
    _format_inline,
    markdown_to_standalone_html,
)

SAMPLE_SLS = r"C:\Users\KevinSommers\.gemini\antigravity\brain\0ab05394-4268-435a-ad85-c2a9e2cf9ec0\.user_uploaded\media_1793220481813_6efb5e1d.sls"
SAMPLE_SLS_RBS = r"C:\Users\KevinSommers\.gemini\antigravity\brain\0ab05394-4268-435a-ad85-c2a9e2cf9ec0\.user_uploaded\media_1793225892119_e81df161.sls"
SAMPLE_SLS_WINEPS = r"C:\Users\KevinSommers\.gemini\antigravity\brain\0ab05394-4268-435a-ad85-c2a9e2cf9ec0\.user_uploaded\media_1793227722748_dca3377c.sls"
SAMPLE_APL = r"C:\Users\KevinSommers\.gemini\antigravity\brain\0ab05394-4268-435a-ad85-c2a9e2cf9ec0\.user_uploaded\media_1793220481914_8b3792d8.apl"

SAMPLE_V4_BUYPASS = r"D:\eWIC\V4\BuyPassIP\2023-04-24_ApiBuypassIP_001901.sl4"
SAMPLE_V4_WINEPS = r"D:\eWIC\V4\WinEPS\2024-08-05_ApiWinEps_001001.sl4"
SAMPLE_V4_WORLDPAY = r"D:\eWIC\V4\WorldPayISO\2023-11-20_ApiPayWorldpayISO_001901.sl4"


def test_tlv_parsing():
    print("[*] Testing TLV Parsing...")
    raw = 'dat="EA01414200500003600EA01414201900005300EA01414205000206400EF00820261031"'
    bals, exp, st = parse_tlv_string(raw, "NZ")

    assert exp == "2026-10-31", f"Expected 2026-10-31, got {exp}"
    assert ("05", "000") in bals, "Missing Adult Cereal (05, 000)"
    assert bals[("05", "000")] == 36.00, f"Expected 36.00, got {bals[('05', '000')]}"
    assert ("19", "000") in bals, "Missing Produce (19, 000)"
    assert bals[("19", "000")] == 53.00, f"Expected 53.00, got {bals[('19', '000')]}"
    assert ("50", "002") in bals, "Missing Yogurt (50, 002)"
    assert bals[("50", "002")] == 64.00, f"Expected 64.00, got {bals[('50', '002')]}"
    print("    [+] TLV Parsing PASSED")


def test_apl_loading():
    print("[*] Testing APL Loading & UPC Lookups...")
    if not os.path.exists(SAMPLE_APL):
        print(f"    [-] Sample APL not found at {SAMPLE_APL}, skipping APL test.")
        return None

    db = APLDatabase(SAMPLE_APL)
    print(f"    [+] APL Loaded: {db.unique_upc_count} unique UPC entries, {len(db.cat_map)} Category entries")
    assert db.agency_code == "5634NZ", f"Expected agency 5634NZ, got {db.agency_code!r}"
    assert db.state_code == "NZ", f"Expected state NZ, got {db.state_code!r}"

    cereal = db.lookup_upc("00000884912014269")
    assert cereal is not None, "Post Honey Bunches of Oats not found"
    assert "HNY" in cereal["description"].upper(), f"Unexpected desc: {cereal['description']}"
    assert cereal["cat"] == "05", f"Expected cat 05, got {cereal['cat']}"
    assert cereal["uom"] == "OZ", f"Expected UOM OZ, got {cereal['uom']}"
    assert cereal.get("effective_date"), "Expected D4 effective_date"

    avo = db.lookup_upc("00000000000042253")
    assert avo is not None, "Avocados PLU not found"
    assert "AVOCADO" in avo["description"].upper(), f"Unexpected desc: {avo['description']}"
    assert avo["cat"] == "19", f"Expected cat 19, got {avo['cat']}"
    assert len(db.search_items("AVOCADO")) >= 1

    print("    [+] APL Lookups PASSED")
    return db


def test_log_audit(apl_db=None):
    print("[*] Testing SLS Log Auditing...")
    if not os.path.exists(SAMPLE_SLS):
        print(f"    [-] Sample SLS not found at {SAMPLE_SLS}, skipping SLS test.")
        return

    with open(SAMPLE_SLS, "r", encoding="latin1") as f:
        lines = f.readlines()

    scanner = LogAuditScanner(lines, default_state="NZ")
    cycles = scanner.scan()
    print(f"    [+] Discovered {len(cycles)} E-WIC transactions in log file")
    assert len(cycles) >= 2, f"Expected at least 2 E-WIC cycles, found {len(cycles)}"

    c9486 = next((c for c in cycles if c.invoice_id == "9486"), None)
    assert c9486 is not None, "Invoice 9486 not found in audit"
    c9486.reconcile(apl_db)

    assert c9486.auth_id == "578350", f"Expected auth 578350, got {c9486.auth_id}"
    assert c9486.wic_amount == 6.33, f"Expected 6.33 paid, got {c9486.wic_amount}"
    assert len(c9486.items) == 1, f"Expected 1 item, got {len(c9486.items)}"
    assert c9486.items[0].log_line == 670, f"Expected log_line 670, got {c9486.items[0].log_line}"
    assert len(c9486.events) >= 6, f"Expected at least 6 events, got {len(c9486.events)}"

    cereal_row = next((r for r in c9486.reconciled_rows if r["cat"] == "05"), None)
    assert cereal_row is not None, "Cereal row not found in reconciliation"
    assert cereal_row["initial"] == 36.00
    assert cereal_row["deducted"] == 18.00
    assert cereal_row["remaining"] == 18.00

    c9519 = next((c for c in cycles if c.invoice_id == "9519"), None)
    assert c9519 is not None, "Invoice 9519 not found in audit"
    c9519.reconcile(apl_db)

    assert c9519.auth_id == "581410"
    assert c9519.wic_amount == 7.55
    assert len(c9519.items) == 3
    assert c9519.items[0].log_line == 4625

    produce_row = next((r for r in c9519.reconciled_rows if r["cat"] == "19"), None)
    assert produce_row is not None
    assert produce_row["initial"] == 34.91
    assert produce_row["deducted"] == 7.55
    assert produce_row["remaining"] == 27.36

    report, clip_table = render_markdown_report([c9486, c9519], log_path=SAMPLE_SLS, apl_name="Test APL")
    assert "E-WIC Transaction Audit Report" in report
    assert "Buypass / FIS" in report
    assert "Invoice #9486" in report
    assert "Invoice #9519" in report
    assert "`670`" in report
    assert len(clip_table) > 100

    standalone = markdown_to_standalone_html(report, title="Audit Report")
    assert "<table" in standalone
    assert "action-btn" in standalone
    assert "Adult Cereal" in standalone
    print("    [+] Buypass / FIS Log Audit PASSED")


def test_rbs_audit(apl_db=None):
    print("[*] Testing RBSLynk ISO Log Auditing...")
    if not os.path.exists(SAMPLE_SLS_RBS):
        print(f"    [-] Sample RBS SLS not found at {SAMPLE_SLS_RBS}, skipping RBS test.")
        return

    with open(SAMPLE_SLS_RBS, "r", encoding="latin1") as f:
        lines = f.readlines()

    scanner = LogAuditScanner(lines, default_state="NZ")
    assert scanner.bank_name == "RBSLynk ISO"

    cycles = scanner.scan()
    assert len(cycles) == 6, f"Expected 6 cycles, got {len(cycles)}"

    for c in cycles:
        c.reconcile(apl_db)

    c1 = next((c for c in cycles if c.invoice_id == "669571"), None)
    assert c1 is not None
    assert c1.auth_id == "345390"
    assert c1.preauth_id == "345374"
    assert c1.inquiry_sequence_no == "052229"
    assert c1.sequence_no == "052230"
    assert c1.wic_amount == 9.29
    assert c1.items[0].log_line == 614

    report, _ = render_markdown_report(cycles, log_path=SAMPLE_SLS_RBS, apl_name="Test APL")
    assert "# RBSLynk ISO E-WIC Transaction Audit Report" in report
    assert "Bank / Processor**: `RBSLynk ISO`" in report
    assert "Pre-Auth ID / Sequence**: `345374` / `052230` (Inq Seq: `052229`)" in report
    print("    [+] RBSLynk ISO Log Audit PASSED")


def test_wineps_audit(apl_db=None):
    print("[*] Testing WinEPS Log Auditing...")
    if not os.path.exists(SAMPLE_SLS_WINEPS):
        print(f"    [-] Sample WinEPS SLS not found at {SAMPLE_SLS_WINEPS}, skipping WinEPS test.")
        return

    with open(SAMPLE_SLS_WINEPS, "r", encoding="latin1") as f:
        lines = f.readlines()

    scanner = LogAuditScanner(lines, default_state="NZ")
    assert scanner.bank_name == "WinEPS"

    cycles = scanner.scan()
    assert len(cycles) == 1

    c = cycles[0]
    assert c.is_inquiry_only is True
    assert c.sequence_no == "035248"
    assert c.auth_id == "515935"
    assert c.state == "MI"
    assert c.exp_date == "2026-09-16"
    assert len(c.inquiry_balances) == 9

    c.reconcile(apl_db)
    cvv_row = next((r for r in c.reconciled_rows if r["cat_sub"].startswith("19")), None)
    assert cvv_row is not None
    assert cvv_row["initial"] == 50.98
    assert cvv_row["deducted"] == 0.0
    assert cvv_row["remaining"] == 50.98

    seq_cycles = scanner.scan(target_invoice="035248")
    assert len(seq_cycles) == 1
    auth_cycles = scanner.scan(target_invoice="515935")
    assert len(auth_cycles) == 1
    print("    [+] WinEPS Log Audit PASSED")


def test_buypass_v4_audit(apl_db=None):
    if not os.path.exists(SAMPLE_V4_BUYPASS):
        return
    with open(SAMPLE_V4_BUYPASS, "r", encoding="latin1") as f:
        lines = f.readlines()
    scanner = LogAuditScanner(lines, default_state="NZ")
    assert scanner.bank_name == "Buypass / FIS"
    assert scanner.log_version == "V4"
    cycles = scanner.scan()
    assert len(cycles) == 45, f"Expected 45 cycles, got {len(cycles)}"
    assert sum(1 for c in cycles if not c.is_inquiry_only) == 44
    c185 = next((c for c in cycles if c.invoice_id == "185"), None)
    assert c185 is not None
    c185.reconcile(apl_db)
    assert c185.auth_id == "250155"
    assert c185.wic_amount == 3.00
    assert len(c185.items) == 2
    assert c185.events[0].timestamp != "", "Expected V4 timestamps to be extracted"


def test_wineps_v4_audit(apl_db=None):
    if not os.path.exists(SAMPLE_V4_WINEPS):
        return
    with open(SAMPLE_V4_WINEPS, "r", encoding="latin1") as f:
        lines = f.readlines()
    scanner = LogAuditScanner(lines, default_state="NZ")
    assert scanner.bank_name == "WinEPS"
    assert scanner.log_version == "V4"
    cycles = scanner.scan()
    assert len(cycles) == 17, f"Expected 17 cycles, got {len(cycles)}"
    assert sum(1 for c in cycles if not c.is_inquiry_only) == 9
    c152 = next((c for c in cycles if c.invoice_id == "152"), None)
    assert c152 is not None
    c152.reconcile(apl_db)
    assert c152.auth_id == "324515"
    assert c152.status == "APPROVED"
    assert c152.wic_amount == 3.34
    c153 = next((c for c in cycles if c.invoice_id == "153"), None)
    assert c153 is not None
    assert c153.is_declined is True
    assert c153.status == "DECLINED"
    assert c153.wic_amount == 0.0


def test_worldpay_v4_audit(apl_db=None):
    if not os.path.exists(SAMPLE_V4_WORLDPAY):
        return
    with open(SAMPLE_V4_WORLDPAY, "r", encoding="latin1") as f:
        lines = f.readlines()
    scanner = LogAuditScanner(lines, default_state="NZ")
    assert scanner.bank_name == "Worldpay ISO"
    assert scanner.log_version == "V4"
    cycles = scanner.scan()
    assert len(cycles) == 24, f"Expected 24 cycles, got {len(cycles)}"
    assert sum(1 for c in cycles if not c.is_inquiry_only) == 24
    c57 = next((c for c in cycles if c.invoice_id == "57"), None)
    assert c57 is not None
    c57.reconcile(apl_db)
    assert c57.auth_id == "343524"
    assert c57.wic_amount == 8.00


class TestEWicSyntheticSuite(unittest.TestCase):
    """Portable synthetic tests that always run in CI without local log files."""

    def test_v4_timestamp_and_bom_detection(self):
        bom_line = "\ufeff08:15:30.123|sc:ApiBuypassIP|lv:1|cap:PAY Response|dat:/PAYTRANCODE=2"
        self.assertEqual(extract_timestamp(bom_line), "08:15:30.123")
        self.assertEqual(detect_log_version([bom_line]), "V4")

    def test_state_detection_and_nv_override_scoping(self):
        pfx_map = {"NZ": "142", "NV": "142", "MI": "026"}
        raw = 'dat="EA01414201900005000" /PAYWICSTATE=MI'
        bals, _, st = parse_tlv_string(raw, default_state="NZ", state_prefix_map=pfx_map)
        self.assertEqual(st, "MI")
        self.assertEqual(bals[("19", "000")], 50.0)

        # Standard USDA FNS applies across states: 19=CVB ($$$), 50=Yogurt (OZ), 52=Low-Fat Milk (GAL), 54=Juice 64 oz (CBL)
        mi_cat19 = resolve_category("19", "000", is_nv_schema=False, state="MI")
        self.assertEqual(mi_cat19["description"], "Fruits & Veg CVB")
        self.assertEqual(mi_cat19["uom"], "$$$")
        self.assertTrue(mi_cat19["is_currency"])

        mi_cat50 = resolve_category("50", "000", is_nv_schema=False, state="MI")
        self.assertEqual(mi_cat50["description"], "Yogurt")
        self.assertFalse(mi_cat50["is_currency"])

        mi_cat52 = resolve_category("52", "000", is_nv_schema=False, state="MI")
        self.assertEqual(mi_cat52["description"], "Milk Low-Fat / Skim")

        mi_cat54 = resolve_category("54", "000", is_nv_schema=False, state="MI")
        self.assertEqual(mi_cat54["description"], "Juice 64 oz")

        # Custom category overrides (state-scoped and flat)
        overrides = {"TX": {"19/000": ["TX Produce CVV", "$$$", True]}, "99": ["Special Formula", "CAN", False]}
        tx_cat19 = resolve_category("19", "000", state="TX", custom_overrides=overrides)
        self.assertEqual(tx_cat19["description"], "TX Produce CVV")
        self.assertTrue(tx_cat19["is_currency"])
        cat99 = resolve_category("99", "000", state="MI", custom_overrides=overrides)
        self.assertEqual(cat99["description"], "Special Formula")

    def test_decline_void_partial_and_non_wic_filtering(self):
        lines = [
            "09:00:00.100|sc:ApiWinEps|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=TOK1 /PAYTERMID=T1",
            '09:00:00.200|sc:ApiWinEps|cap:E-WIC (BALANCE)|dat="EA01414200500001800EA01414201900002000EF00820261231"',
            "09:00:01.000|sc:ApiWinEps|cap:PAY Response|dat:/CARDTYPE=C /PAYTRANCODE=2 /PAYINVOICE=100 /PAYAMNT=15.00",
            "09:00:02.000|sc:ApiWinEps|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK1 /PAYINVOICE=101",
            "09:00:02.500|sc:ApiWinEps|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK1 /PAYINVOICE=101 /PAYWICSTATE=MI /PAYRCODE=HR /PAYTENDAMNT=0.00 /PAYAMNT=6.00 /PAYDISPLAY='ENTER < AMT !D'",
            "09:01:00.000|sc:ApiBuypassIP|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=TOK2 /PAYTERMID=T2",
            '09:01:00.100|sc:ApiBuypassIP|cap:E-WIC (BALANCE)|dat="EA01414200500001800"',
            "09:01:05.000|sc:ApiBuypassIP|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK2 /PAYINVOICE=102",
            '09:01:05.200|sc:ApiBuypassIP|cap:E-WIC (BALANCE)|dat="EA01414200500003600"',
            "09:01:05.300|sc:ApiBuypassIP|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK2 /PAYINVOICE=102 /PAYWICSTATE=MI /PAYTRANMODE=V /XCH=PAYVOID /PAYAMNT=0.00 /PAYDISPLAY='REVERSAL 123'",
            "09:02:00.000|sc:ApiWorldpay|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=103 /PAYWICSTATE=MI /PAYRCODE=10 /PAYORGAMNT=10.00 /PAYTENDAMNT=6.00 /PAYAMNT=6.00",
            "09:03:00.000|sc:ApiWinEps|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=104 /PAYWICSTATE=MN /PAYRCODE=00 /PAYTENDAMNT=0.00 /PAYAMNT=3.34 /PAYORGAMNT=3.34 /PAYDISPLAY='APPROVED'",
        ]
        scanner = LogAuditScanner(lines, default_state="MI", state_prefix_map={"NZ": "142", "NV": "142"})
        cycles = scanner.scan()
        self.assertEqual(len(cycles), 4)  # Non-WIC /CARDTYPE=C skipped

        c_dec = next(c for c in cycles if c.invoice_id == "101")
        self.assertTrue(c_dec.is_declined)
        self.assertEqual(c_dec.status, "DECLINED")
        self.assertEqual(c_dec.wic_amount, 0.0)
        self.assertEqual(c_dec.state, "MI")

        c_void = next(c for c in cycles if c.invoice_id == "102")
        self.assertTrue(c_void.is_void)
        self.assertEqual(c_void.status, "VOID / REVERSAL")
        c_void.reconcile()
        self.assertEqual(c_void.reconciled_rows[0]["deducted"], -18.00)

        c_part = next(c for c in cycles if c.invoice_id == "103")
        self.assertTrue(c_part.is_partial)
        self.assertEqual(c_part.status, "PARTIAL")

        c_ok = next(c for c in cycles if c.invoice_id == "104")
        self.assertFalse(c_ok.is_declined)
        self.assertEqual(c_ok.status, "APPROVED")
        self.assertEqual(c_ok.wic_amount, 3.34)

    def test_exhausted_omitted_category_and_no_penny_drift(self):
        c = EWICTransactionCycle("200")
        c.state = "MI"
        c.status = "APPROVED"
        c.wic_amount = 7.00
        c.inquiry_balances = {("05", "000"): 18.00, ("50", "000"): 20.00}
        c.settled_balances = {("50", "000"): 13.00}  # (05, 000) exhausted -> omitted
        from RapscallionEWicParser.ewic_core import EWICLineItem
        c.items = [
            EWICLineItem(1, "111", 1.0, 3.33, 10),
            EWICLineItem(2, "222", 1.0, 3.33, 11),
            EWICLineItem(3, "333", 1.0, 3.34, 12),
        ]
        c.reconcile(show_zeros=True)
        row05 = next(r for r in c.reconciled_rows if r["cat"] == "05")
        self.assertEqual(row05["remaining"], 0.0)
        self.assertEqual(row05["deducted"], 18.0)
        self.assertAlmostEqual(sum(it.wic_paid for it in c.items), 7.00, places=2)

    def test_tlv_hardening_ef_hex_and_multi_length(self):
        payload = 'dat="ID999EA01414200500003600EF356B90AFE7412345EF00820261231"'
        bals, exp, _ = parse_tlv_string(payload)
        self.assertEqual(bals[("05", "000")], 36.0)
        self.assertEqual(exp, "2026-12-31")

        self.assertTrue(is_ewic_balance_line('dat="EA0132600500001800"'))
        bals13, _, _ = parse_tlv_string('dat="EA0132600500001800"')
        self.assertEqual(bals13[("05", "000")], 18.0)
        bals11, _, _ = parse_tlv_string('dat="EA01100500001200"')
        self.assertEqual(bals11[("05", "000")], 12.0)

    def test_apl_plu_padding_uom_and_unique_upc_count(self):
        # Fixed-width APL fixture (D6 & D4 >= 194 chars)
        def _pad(s, width):
            return s.ljust(width)[:width]

        d6 = _pad(
            "D6" + (" " * 77) + "19" + _pad("Whole Grains", 50) + "000" + _pad("Oats", 50) + _pad("OZ", 10),
            194,
        )
        d6_sub = _pad(
            "D6" + (" " * 77) + "50" + _pad("Yogurt", 50) + "002" + _pad("Low/Non-Fat", 50) + _pad("OZ", 10),
            194,
        )
        d4 = _pad(
            "D4" + (" " * 10) + "10000000000004011" + _pad("BANANAS PLU 4011", 50) + "19" + _pad("Produce", 50) + "000" + _pad("Apples", 50) + _pad("OZ", 10),
            214,
        )
        with tempfile.NamedTemporaryFile("w", suffix=".apl", delete=False, encoding="latin1") as tmp:
            tmp.write("A100000020260101" + (" " * 40) + "MI  \n")
            tmp.write(d6 + "\n")
            tmp.write(d6_sub + "\n")
            tmp.write(d4 + "\n")
            apl_path = tmp.name

        try:
            db = APLDatabase(apl_path)
            self.assertEqual(db.unique_upc_count, 1)
            cat19 = db.lookup_category("19", "000")
            self.assertFalse(cat19["is_currency"])  # uom is OZ, not $$$
            cat50 = db.lookup_category("50", "002")
            self.assertIn("Low/Non-Fat", cat50["description"])
            self.assertIsNotNone(db.lookup_upc("4011"))
            self.assertIsNotNone(db.lookup_upc("00000000000004011"))
        finally:
            os.remove(apl_path)

    def test_html_renderer_and_csv_json_exports(self):
        md = (
            "# Report\n\n"
            "| Cat | Val | Bold |\n"
            "| :---: | :---: | :--- |\n"
            "| 19/000 | **$1,234.56** | `**keep**` | \n"
        )
        # Ensure th alignments and pill formatting work
        html_doc = markdown_to_standalone_html(md, title="Test")
        self.assertIn('<th class="text-center">Cat</th>', html_doc)
        self.assertIn('<span class="pill-deducted">$1,234.56</span>', html_doc)
        self.assertIn("<code>**keep**</code>", html_doc)

        self.assertTrue(_build_browser_file_uri(os.path.abspath(__file__)).startswith("file:///"))
        self.assertIn('<span class="pill-err">DECLINED</span>', _format_inline("`DECLINED`"))

        c = EWICTransactionCycle("300")
        c.state = "MI"
        c.status = "APPROVED"
        c.wic_amount = 4.25
        c.inquiry_balances = {("05", "000"): 18.0}
        c.settled_balances = {("05", "000"): 9.0}
        c.reconcile()

        csv_out = render_csv_report([c])
        rows = list(csv.reader(io.StringIO(csv_out)))
        self.assertEqual(rows[0][0], "Invoice")
        self.assertEqual(rows[1][0], "300")

        json_out = json.loads(render_json_report([c], log_path="test.sl4"))
        self.assertEqual(json_out["transaction_count"], 1)
        self.assertEqual(json_out["transactions"][0]["invoice_id"], "300")

    def test_multi_qty_extended_pricing_and_nte(self):
        from RapscallionEWicParser.ewic_core import EWICLineItem
        c = EWICTransactionCycle("401")
        c.state = "MI"
        c.status = "APPROVED"
        c.wic_amount = 5.00
        c.items = [
            EWICLineItem(1, "4011", 3.00, 1.00, 10),   # extended 3.00
            EWICLineItem(2, "12345", 2.00, 1.50, 11),  # extended 3.00 -> total shelf 6.00
        ]
        c.reconcile()
        self.assertEqual(c.items[0].extended_price, 3.00)
        self.assertEqual(c.items[1].extended_price, 3.00)
        self.assertEqual(c.nte_savings, 1.00)
        self.assertAlmostEqual(c.items[0].wic_paid, 2.50, places=2)
        self.assertAlmostEqual(c.items[1].wic_paid, 2.50, places=2)
        md, _ = render_markdown_report([c])
        self.assertIn("$3.00", md)
        self.assertIn("x3 @ $1.00", md)
        self.assertNotIn("F1032:", md)

    def test_retried_settlement_preserves_inquiry_and_latest_basket(self):
        lines = [
            "09:00:00.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=TOK_RETRY /PAYTERMID=901",
            '09:00:00.200|sc:ApiBuypassIP|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414200500003600EA01414201900002500"',
            "09:00:00.300|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=TOK_RETRY /PAYDISPLAY='BALANCE $25.00'",
            # Attempt 1: DECLINED with old item 111
            "09:00:10.000|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK_RETRY /PAYINVOICE=501",
            "09:00:10.050|sc:ApiBuypassIP|lv:3|id:1|cap:Xml line item|dat:Line=1 UPC=00000000000000111 qty=00100 price=000500",
            "09:00:10.500|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK_RETRY /PAYINVOICE=501 /PAYWICSTATE=MI /PAYRCODE=HR /PAYAMNT=5.00 /PAYDISPLAY='ENTER < AMT !D'",
            # Attempt 2: APPROVED retry with edited basket (item 222 only, qty=2 * $1.50)
            "09:00:20.000|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK_RETRY /PAYINVOICE=501",
            "09:00:20.050|sc:ApiBuypassIP|lv:3|id:1|cap:Xml line item|dat:Line=2 UPC=00000000000000222 qty=00200 price=000150",
            '09:00:20.400|sc:ApiBuypassIP|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414200500001800EA01414201900002200"',
            "09:00:20.500|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=TOK_RETRY /PAYINVOICE=501 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=3.00 /PAYDISPLAY='APPROVED 123456'",
        ]
        scanner = LogAuditScanner(lines, default_state="MI")
        cycles = scanner.scan()
        # Should be 2 cycles (declined + approved), NOT 3 (no duplicate standalone inquiry)
        self.assertEqual(len(cycles), 2)
        c_dec, c_app = cycles[0], cycles[1]
        self.assertTrue(c_dec.is_declined)
        self.assertFalse(c_app.is_declined)
        self.assertEqual(c_app.inquiry_line, 1)
        self.assertEqual(len(c_app.items), 1)
        self.assertEqual(c_app.items[0].upc, "00000000000000222")
        c_app.reconcile()
        row_05 = next(r for r in c_app.reconciled_rows if r["cat"] == "05")
        self.assertEqual(row_05["initial"], 36.0)
        self.assertEqual(row_05["deducted"], 18.0)
        self.assertEqual(row_05["remaining"], 18.0)

    def test_multilane_channel_isolation_and_interleaved_dedup(self):
        lines = [
            "10:00:00.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=LANE1 /PAYTERMID=901",
            '10:00:00.150|sc:ApiBuypassIP|lv:3|id:2|cap:E-WIC (BALANCE)|dat="EA01414200500009900"',
            '10:00:00.200|sc:ApiBuypassIP|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414200500003600"',
            "10:00:01.000|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE1 /PAYINVOICE=700",
            '10:00:01.100|sc:ApiBuypassIP|lv:3|id:2|cap:E-WIC (BALANCE)|dat="EA01414200500008800"',
            '10:00:01.200|sc:ApiBuypassIP|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414200500001800"',
            "10:00:01.300|sc:ApiBuypassIP|lv:3|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE1 /PAYINVOICE=700 /PAYSEQUENCE=001122 /AUTHID=998877 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=4.00",
            "10:00:01.310|sc:ApiBuypassIP|lv:3|id:2|cap:Thread|dat:noise1",
            "10:00:01.320|sc:ApiBuypassIP|lv:3|id:2|cap:Thread|dat:noise2",
            "10:00:01.330|sc:ApiBuypassIP|lv:3|id:2|cap:Thread|dat:noise3",
            "10:00:01.340|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE1 /PAYINVOICE=700 /PAYSEQUENCE=001122 /AUTHID=998877 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=4.00",
        ]
        scanner = LogAuditScanner(lines, default_state="MI")
        cycles = scanner.scan()
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0].inquiry_balances[("05", "000")], 36.0)
        self.assertEqual(cycles[0].settled_balances[("05", "000")], 18.0)

    def test_latin1_utf8_bom_and_display_quote_cleanup(self):
        bom_latin1 = '\xef\xbb\xbf08:15:30.123|sc:ApiBuypassIP|lv:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=12 /PAYDISPLAY=APPROVAL"'
        self.assertEqual(extract_timestamp(bom_latin1), "08:15:30.123")
        self.assertEqual(detect_log_version([bom_latin1]), "V4")
        scanner = LogAuditScanner([bom_latin1], default_state="MI")
        cycles = scanner.scan()
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0].auth_display, "APPROVAL")

    def test_report_line_jump_and_hover_gating(self):
        import types
        from unittest import mock
        stub_sublime = types.ModuleType("sublime")
        stub_sublime.HOVER_TEXT = 1
        stub_sublime.HIDE_ON_MOUSE_MOVE_AWAY = 1
        stub_sublime.View = object
        stub_sublime.Window = object
        stub_sublime.Region = object
        stub_plugin = types.ModuleType("sublime_plugin")
        stub_plugin.TextCommand = object
        stub_plugin.WindowCommand = object
        stub_plugin.EventListener = object

        with mock.patch.dict(sys.modules, {"sublime": stub_sublime, "sublime_plugin": stub_plugin}):
            from RapscallionEWicParser.commands import _extract_report_table_log_line
            from RapscallionEWicParser.ewic_hover import _extract_hovered_report_log_line

            basket_row = "| 1 | `670` | `00000884912014269` | POST HNY BNCH | $8.79 | $6.33 |"
            trace_row = "| `670` | `08:57:05.900` | Basket Item #1 | Xml line item |"
            auth_bullet = "- **Settlement Authorization**: `578350` (`APPROVED`)"
            bal_row = "| 05/000 | Adult Cereal | 36.00 | **18.00** | 18.00 | OZ |"

            self.assertEqual(_extract_report_table_log_line(basket_row), 670)
            self.assertEqual(_extract_report_table_log_line(trace_row), 670)
            self.assertIsNone(_extract_report_table_log_line(auth_bullet))
            self.assertIsNone(_extract_report_table_log_line(bal_row))

            col_670_basket = basket_row.index("670")
            col_upc_basket = basket_row.index("00000884912014269")
            col_670_trace = trace_row.index("670")
            col_auth = auth_bullet.index("578350")
            self.assertEqual(_extract_hovered_report_log_line(basket_row, col_670_basket), 670)
            self.assertIsNone(_extract_hovered_report_log_line(basket_row, col_upc_basket))
            self.assertEqual(_extract_hovered_report_log_line(trace_row, col_670_trace), 670)
            self.assertIsNone(_extract_hovered_report_log_line(auth_bullet, col_auth))

    def test_ps047_and_ps034_parsing_and_discount_reconciliation(self):
        from RapscallionEWicParser.ewic_core import parse_ps_tags

        raw_ps047 = "PS04747E00000001111060905200020000200000002490020012"
        raw_ps034 = "PS0344620100000000000300210001000025005"
        parsed47 = parse_ps_tags(raw_ps047)
        self.assertEqual(len(parsed47), 1)
        self.assertEqual(parsed47[0].tag_type, "PS047")
        self.assertEqual(parsed47[0].upc, "00000011110609052")
        self.assertEqual(parsed47[0].paid_unit_price, 2.00)
        self.assertEqual(parsed47[0].approved_qty, 2.00)
        self.assertEqual(parsed47[0].orig_unit_price, 2.49)
        self.assertEqual(parsed47[0].paid_total, 4.00)
        self.assertEqual(parsed47[0].orig_total, 4.98)
        self.assertEqual(parsed47[0].nte_reduction, 0.98)

        parsed34 = parse_ps_tags(raw_ps034)
        self.assertEqual(len(parsed34), 1)
        self.assertEqual(parsed34[0].tag_type, "PS034")
        self.assertTrue(parsed34[0].is_plu)
        self.assertEqual(parsed34[0].paid_total, 2.50)

        # Synthetic transaction with store discount 9752840C000000000249 ($2.49) + PS047 NTE ($0.98)
        lines = [
            "11:41:17.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=DISC1 /PAYINVOICE=204",
            "11:41:17.200|sc:ApiBuypassIP|lv:3|id:1|cap:Xml line item|dat:Line=2 UPC=00000011110609052 qty=00200 price=000249",
            "11:41:17.201|sc:ApiBuypassIP|lv:3|id:1|cap:Xml line item|dat:Line=4 UPC=00000071072012307 qty=00100 price=000100",
            "11:41:17.247|sc:ApiBuypassIP|lv:3|id:1|cap:SegmentEBT|dat:Result=103{1C}0116{1C}{1C}{1C}9752840C000000000249{1C}0078",
            f"11:41:17.647|sc:ApiBuypassIP|lv:3|id:1|cap:E-WIC (BALANCE)|dat:{raw_ps047}EA01414200200098000",
            "11:41:17.677|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=DISC1 /PAYINVOICE=204 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=2.51 /PAYDISPLAY='APPROVED 250198'",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        self.assertEqual(len(cycles), 1)
        c = cycles[0]
        c.reconcile()
        self.assertEqual(c.discount_amount, 2.49)
        self.assertEqual(c.nte_savings, 0.98)
        self.assertTrue(c.items[0].ps_matched)
        self.assertEqual(c.items[0].nte_reduction, 0.98)
        self.assertAlmostEqual(sum(it.wic_paid for it in c.items), 2.51, places=2)
        md, _ = render_markdown_report([c])
        self.assertIn("NTE Adj", md)
        self.assertIn("Store / Coupon Discount", md)

    def test_eight_distinct_statuses_and_void_linking(self):
        lines = [
            "09:00:00.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=801 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=5.00 /PAYDISPLAY='APPROVED 111'",
            "09:00:01.100|sc:ApiWorldpay|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=802 /PAYWICSTATE=MI /PAYRCODE=10 /PAYORGAMNT=10.00 /PAYTENDAMNT=6.00 /PAYAMNT=6.00",
            "09:00:02.100|sc:ApiWorldpay|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=803 /PAYWICSTATE=MI /PAYRCODE=00 /PAYHOSTCODE=53 /PAYAMNT=4.00 /PAYDISPLAY='SAF APPROVAL'",
            "09:00:03.100|sc:ApiWorldpay|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=804 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=0.00 /PAYDISPLAY='PROCESSED LOCALLY'",
            "09:00:04.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=805 /PAYWICSTATE=MI /PAYRCODE=CA /PAYAMNT=5.00 /PAYDISPLAY='OPERATION CANCELED'",
            "09:00:05.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=806 /PAYWICSTATE=MI /PAYRCODE=NR /PAYHOSTCODE=54 /PAYAMNT=5.00 /PAYDISPLAY='Bank Offline/Card Not Allowed'",
            "09:00:06.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=807 /PAYWICSTATE=MI /PAYRCODE=HR /PAYHOSTCODE=!J /PAYAMNT=5.00 /PAYDISPLAY='INSF EBT FNDS !J'",
            "09:00:07.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /PAYINVOICE=801 /PAYWICSTATE=MI /PAYTRANMODE=V /XCH=PAYVOID /PAYAMNT=5.00 /PAYDISPLAY='REVERSAL 111'",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        self.assertEqual(
            [c.status for c in cycles],
            ["APPROVED", "PARTIAL", "SAF APPROVAL", "LOCAL APPROVAL", "CANCELLED", "OFFLINE", "DECLINED", "VOID / REVERSAL"],
        )
        c_app = cycles[0]
        c_void = cycles[-1]
        self.assertTrue(c_app.is_reversed)
        self.assertIn("Invoice #801", c_void.reversed_invoice_ref or "")

        for c in cycles:
            c.reconcile()
        md, _ = render_markdown_report(cycles)
        # Gross = 5 + 6 + 4 + 0 = 15.00; Reversed = 5.00; Net = 10.00
        self.assertIn("Gross WIC Settled**: `$15.00`", md)
        self.assertIn("Reversed**: `-$5.00`", md)
        self.assertIn("Net WIC Settled**: `$10.00`", md)
        self.assertIn("Insufficient EBT Funds", md)

        html_doc = markdown_to_standalone_html(md, title="Status Pills")
        self.assertIn('<span class="pill-approved">SAF APPROVAL</span>', html_doc)
        self.assertIn('<span class="pill-warn">LOCAL APPROVAL</span>', html_doc)
        self.assertIn('<span class="pill-warn">CANCELLED</span>', html_doc)
        self.assertIn('<span class="pill-err">OFFLINE</span>', html_doc)

    def test_response_code_dictionary_and_nearby_state_inference(self):
        from RapscallionEWicParser.usda_fallback import describe_response_code
        from RapscallionEWicParser.ewic_core import infer_state_from_lines

        self.assertEqual(describe_response_code("CA", is_host=False), "Cancelled / Aborted")
        self.assertEqual(describe_response_code("NR", is_host=False), "No Response / Host Offline")
        self.assertEqual(describe_response_code("51", is_host=True), "Insufficient Funds")
        self.assertEqual(describe_response_code("55", is_host=True), "Invalid PIN")
        self.assertEqual(describe_response_code("!J", is_host=True), "Insufficient EBT Funds")
        self.assertEqual(describe_response_code("2Q", is_host=True), "Host Error — Please Retry")

        sample_lines = [
            "09:00:00.100|sc:ApiWinEps|cap:BIN Definition|dat:BIN: 610727,MN",
            "09:00:00.200|sc:ApiWinEps|cap:E-WIC (BALANCE)|dat:EA01414201900005000",
            "09:00:00.300|sc:ApiWinEps|cap:PAY Response|dat:/PAYWICSTATE=MI /PAYRCODE=00",
        ]
        self.assertEqual(infer_state_from_lines(sample_lines, 1, radius=5, fallback_state="NZ"), "MN")
        self.assertEqual(infer_state_from_lines(["plain line", "another line"], 0, radius=5, fallback_state="NZ"), "NZ")

    def test_apl_a1_agency_d4_dates_plu_and_search(self):
        def _pad(s, width):
            return s.ljust(width)[:width]

        a1 = "A1000001202610260700030400000000001" + _pad("UPC/PLU STORE FILE", 33) + "5634NZ00000000000"
        self.assertEqual(len(a1), 85)

        d4_plu = (
            "D4" + (" " * 10) + "10000000000004011"
            + _pad("BANANAS PLU 4011", 50)
            + "19" + _pad("Fruits and Veg CVV", 50)
            + "000" + _pad("Produce", 50)
            + _pad("LB", 10) + "00100" + "00050" + _pad("LB", 10)
            + (" " * 40) + "00000001" + (" " * 15) + "2020033020500101121"
        )
        d4_cer = (
            "D4" + (" " * 10) + "00000884912014269"
            + _pad("POST HNY BNCH OATS", 50)
            + "05" + _pad("Adult Cereal", 50)
            + "000" + _pad("Cereal", 50)
            + _pad("OZ", 10) + "00100" + "00180" + _pad("OZ", 10)
            + (" " * 40) + "00000001" + (" " * 15) + "2022011520401231100"
        )
        self.assertEqual(len(d4_plu), 296)
        self.assertEqual(len(d4_cer), 296)

        with tempfile.NamedTemporaryFile("w", suffix=".apl", delete=False, encoding="latin1") as tmp:
            tmp.write(a1 + "\n")
            tmp.write(d4_plu + "\n")
            tmp.write(d4_cer + "\n")
            apl_path = tmp.name

        try:
            db = APLDatabase(apl_path)
            self.assertEqual(db.agency_code, "5634NZ")
            self.assertEqual(db.state_code, "NZ")
            self.assertEqual(db.unique_upc_count, 2)

            ban = db.lookup_upc("4011")
            self.assertIsNotNone(ban)
            self.assertEqual(ban["description"], "BANANAS PLU 4011")
            self.assertEqual(ban["effective_date"], "2020-03-30")
            self.assertEqual(ban["end_date"], "2050-01-01")
            self.assertEqual(ban["package_size"], 0.50)
            self.assertEqual(ban["flags"], "121")
            self.assertIsNotNone(db.lookup_upc("04011"))
            self.assertIsNone(db.lookup_upc("0401"))

            self.assertEqual(len(db.search_items("bananas")), 1)
            self.assertEqual(len(db.search_items("cat:05")), 1)
            self.assertEqual(db.search_items("cat:05")[0]["description"], "POST HNY BNCH OATS")
            self.assertEqual(len(db.search_items("884912014269")), 1)
        finally:
            os.remove(apl_path)

    def test_apl_mtime_staleness_and_discover_pruning(self):
        from RapscallionEWicParser.apl_parser import (
            clear_apl_cache,
            discover_candidate_apls,
            get_cached_apl,
            set_cached_apl,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            git_dir = os.path.join(tmpdir, ".git")
            nm_dir = os.path.join(tmpdir, "node_modules")
            sub_dir = os.path.join(tmpdir, "catalogs")
            os.makedirs(git_dir, exist_ok=True)
            os.makedirs(nm_dir, exist_ok=True)
            os.makedirs(sub_dir, exist_ok=True)

            ignored_1 = os.path.join(git_dir, "ignored.apl")
            ignored_2 = os.path.join(nm_dir, "ignored2.apl")
            good_apl = os.path.join(sub_dir, "store.apl")

            d4_base = (
                "D4" + (" " * 10) + "00000111111111111"
                + "ITEM ONE".ljust(50) + "05" + "Adult Cereal".ljust(50) + "000" + "Cereal".ljust(50) + "OZ".ljust(10)
            )
            for p in (ignored_1, ignored_2, good_apl):
                with open(p, "w", encoding="latin1") as f:
                    f.write("A100000120260101\n")
                    f.write(d4_base + "\n")

            found = discover_candidate_apls(project_folders=[tmpdir])
            self.assertEqual(found, [os.path.normpath(good_apl)])

            wid = 999991
            try:
                db1 = APLDatabase(good_apl)
                set_cached_apl(wid, db1)
                self.assertEqual(db1.unique_upc_count, 1)

                # Modify file and advance mtime to trigger automatic stale reload
                with open(good_apl, "a", encoding="latin1") as f:
                    f.write(d4_base.replace("00000111111111111", "00000222222222222") + "\n")
                os.utime(good_apl, (db1.mtime + 5, db1.mtime + 5))

                db2 = get_cached_apl(wid)
                self.assertIsNotNone(db2)
                self.assertEqual(db2.unique_upc_count, 2)
            finally:
                clear_apl_cache(wid)

    def test_transaction_order_log_trace_and_cursor_lookup(self):
        from RapscallionEWicParser.ewic_core import find_cycle_at_line, render_transaction_order_report

        lines = [
            "09:00:00.100|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=LANE_A /PAYTERMID=901",
            "09:00:00.200|sc:ApiBuypassIP|lv:1|id:2|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=LANE_B /PAYTERMID=902",
            '09:00:00.300|sc:ApiBuypassIP|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414200500003600"',
            '09:00:00.400|sc:ApiBuypassIP|lv:3|id:2|cap:E-WIC (BALANCE)|dat="EA01414201900005000"',
            "09:00:01.000|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE_A /PAYINVOICE=10",
            "09:00:01.200|sc:ApiBuypassIP|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE_A /PAYINVOICE=10 /PAYRCODE=00 /PAYAMNT=2.00",
            "09:00:02.000|sc:ApiBuypassIP|lv:1|id:2|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE_B /PAYINVOICE=20",
            "09:00:02.200|sc:ApiBuypassIP|lv:1|id:2|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=LANE_B /PAYINVOICE=20 /PAYRCODE=00 /PAYAMNT=3.00",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        self.assertEqual(len(cycles), 2)

        trace_md, trace_tbl = render_transaction_order_report(cycles, log_path="2026-05-01_test.sl4")
        self.assertIn("Transaction Order (Log Trace)", trace_md)
        self.assertIn("Lane 1", trace_tbl)
        self.assertIn("Lane 2", trace_tbl)
        # Ensure rows are chronologically ordered by log line number (1..8)
        row_lines = [l for l in trace_tbl.splitlines() if l.startswith("| `")]
        nums = [int(l.split("`")[1]) for l in row_lines]
        self.assertEqual(nums, sorted(nums))

        # Cursor lookup finds enclosing cycle
        c_at_5 = find_cycle_at_line(cycles, 5)
        c_at_7 = find_cycle_at_line(cycles, 7)
        self.assertIsNotNone(c_at_5)
        self.assertEqual(c_at_5.invoice_id, "10")
        self.assertIsNotNone(c_at_7)
        self.assertEqual(c_at_7.invoice_id, "20")
        self.assertIsNone(find_cycle_at_line(cycles, 500, max_distance=50))

    def test_analytics_rollups_expiration_warnings_and_items_csv(self):
        from RapscallionEWicParser.ewic_core import render_items_csv_report

        lines = [
            "09:00:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101 /PAYDATE=2026-05-10",
            "09:00:00.150|sc:ApiWinEps|lv:3|id:1|cap:Xml line item|dat:Line=1 UPC=00000077236000203 qty=00100 price=000340",
            '09:00:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="PS04747E00000007723600020300020000100000003400010012EA01414200500003600EF00820260501"',
            "09:00:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101 /PAYDATE=2026-05-10 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=2.00 /PAYTERMID=001",
            "09:01:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T2 /PAYINVOICE=102 /PAYDATE=2026-05-10 /PAYWICSTATE=MI /PAYRCODE=HR /PAYHOSTCODE=!J /PAYTERMID=002 /PAYDISPLAY='INSF EBT FNDS !J'",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        self.assertEqual(len(cycles), 2)
        for c in cycles:
            c.reconcile()

        self.assertIn("EXPIRED", cycles[0].expiration_warning)
        md, _ = render_markdown_report(cycles, log_path="test.sl4")
        self.assertIn("Expiration Warnings", md)
        self.assertIn("### Failure & Decline Breakdown", md)
        self.assertIn("### Top NTE-Reduced Items", md)
        self.assertIn("INSF EBT FNDS !J", md)

        bal_csv = list(csv.reader(io.StringIO(render_csv_report(cycles))))
        self.assertIn("Timestamp", bal_csv[0])
        self.assertIn("IsReversed", bal_csv[0])
        self.assertEqual(bal_csv[1][0], "101")

        item_csv = list(csv.reader(io.StringIO(render_items_csv_report(cycles))))
        self.assertEqual(item_csv[0][0], "Invoice")
        self.assertIn("NTEReduction", item_csv[0])
        self.assertEqual(item_csv[1][7], "00000077236000203")
        self.assertEqual(item_csv[1][14], "1.40")

    def test_interactive_html_dashboard_and_temp_cleanup(self):
        from RapscallionEWicParser.report_renderer import _cleanup_old_temp_reports

        md = (
            "# Report\n\n"
            "## Executive Summary\n\n- **Breakdown**: Approved: `1` | Declined: `1`\n\n"
            "---\n"
            "## Transaction 1: Invoice #101\n\n- **Status**: `APPROVED`\n- **Expiration Warning**: EXPIRED (2026-05-01)\n\n"
            "| Cat | Bal |\n| :---: | :---: |\n| 05/000 | 18.00 |\n\n"
            "---\n"
            "## Transaction 2: Invoice #102\n\n- **Status**: `DECLINED`\n\n"
            "| Cat | Bal |\n| :---: | :---: |\n| 05/000 | 0.00 |\n"
        )
        html_doc = markdown_to_standalone_html(md, title="Dashboard")
        self.assertIn("<thead>", html_doc)
        self.assertIn("<tbody>", html_doc)
        self.assertIn('class="toc-sidebar"', html_doc)
        self.assertIn('class="dashboard-toolbar"', html_doc)
        self.assertIn('id="ewic-search"', html_doc)
        self.assertIn('id="theme-toggle"', html_doc)
        self.assertIn('data-filter="WARNINGS"', html_doc)
        self.assertIn('class="alert-err"', html_doc)

        with tempfile.TemporaryDirectory() as tmpdir:
            for idx in range(6):
                p = os.path.join(tmpdir, f"ewic_report_t_{idx}.html")
                with open(p, "w", encoding="utf-8") as f:
                    f.write("<html></html>")
                os.utime(p, (1000 + idx * 10, 1000 + idx * 10))
            _cleanup_old_temp_reports(tmpdir, keep=3)
            remaining = sorted(os.listdir(tmpdir))
            self.assertEqual(len(remaining), 3)
            self.assertEqual(remaining, ["ewic_report_t_3.html", "ewic_report_t_4.html", "ewic_report_t_5.html"])

    def test_card_continuity_check_and_void_exemption(self):
        from RapscallionEWicParser.ewic_core import _extract_card_fingerprint, analyze_card_continuity

        self.assertEqual(_extract_card_fingerprint("****************"), "")
        self.assertEqual(_extract_card_fingerprint("************4321=2612"), "4321")

        # Two approved purchases on same card with balance gap: 20.00 -> next starts at 15.00
        lines = [
            "09:00:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=C1 /PAYINVOICE=100 /PAYTRACK=************4321",
            '09:00:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900002500"',
            "09:00:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C1 /PAYINVOICE=101 /PAYTRACK=************4321",
            '09:00:00.400|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900002000"',
            "09:00:00.500|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C1 /PAYINVOICE=101 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=5.00 /PAYTRACK=************4321",
            # Next purchase on same card starts with 15.00 instead of 20.00
            "09:05:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=C2 /PAYINVOICE=102 /PAYTRACK=************4321",
            '09:05:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900001500"',
            "09:05:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C2 /PAYINVOICE=102 /PAYTRACK=************4321",
            '09:05:00.400|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900001000"',
            "09:05:00.500|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C2 /PAYINVOICE=102 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=5.00 /PAYTRACK=************4321",
            # Reversed purchase (Inv 103) + Void (Inv 103): must NOT trigger continuity warning on Inv 104
            "09:10:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=C3 /PAYINVOICE=103 /PAYTRACK=************4321",
            '09:10:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900001000"',
            "09:10:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C3 /PAYINVOICE=103 /PAYTRACK=************4321",
            '09:10:00.400|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900000600"',
            "09:10:00.500|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C3 /PAYINVOICE=103 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=4.00 /PAYTRACK=************4321",
            "09:11:00.500|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C3 /PAYINVOICE=103 /PAYTRANMODE=V /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=4.00 /PAYTRACK=************4321",
            # Purchase after void returns cleanly at 10.00 (matches Inv 102's end!)
            "09:12:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=1 /CN=C4 /PAYINVOICE=104 /PAYTRACK=************4321",
            '09:12:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900001000"',
            "09:12:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C4 /PAYINVOICE=104 /PAYTRACK=************4321",
            '09:12:00.400|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="EA01414201900000800"',
            "09:12:00.500|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=C4 /PAYINVOICE=104 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=2.00 /PAYTRACK=************4321",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        warns = analyze_card_continuity(cycles)
        self.assertEqual(len(warns), 1)
        self.assertEqual(warns[0]["invoice_id"], "102")
        self.assertIn("19/000: 20.00->15.00 (-5.00)", warns[0]["diff_summary"])

        c102 = next(c for c in cycles if c.invoice_id == "102")
        c104 = next(c for c in cycles if c.invoice_id == "104")
        self.assertIn("20.00->15.00", c102.continuity_note)
        self.assertEqual(c104.continuity_note, "")

        for c in cycles:
            c.reconcile()
        md, _ = render_markdown_report(cycles, log_path="cont.sl4")
        self.assertIn("Card Continuity Warnings", md)
        self.assertIn("**Continuity Warning**:", md)
        j = json.loads(render_json_report(cycles, log_path="cont.sl4"))
        self.assertEqual(j["transactions"][1]["continuity_note"], c102.continuity_note)

    def test_tlv_diff_report(self):
        from RapscallionEWicParser.ewic_core import render_tlv_diff_report

        snap_a = 'dat="EA01414200500003600EA01414201900005300EF00820261031" /PAYWICSTATE=TX'
        snap_b = 'dat="EA01414200500003600EA01414201900004100EA01414205000201600EF00820261031" /PAYWICSTATE=TX'
        md, clip = render_tlv_diff_report(snap_a, snap_b, label_a="Before", label_b="After", default_state="TX")
        self.assertIn("# E-WIC TLV Balance Diff", md)
        self.assertIn("`05/000`", md)
        self.assertIn("**-$12.00**", md)
        self.assertIn("**+16.00**", md)
        self.assertIn("| OZ |", md)
        self.assertIn("Delta (B - A)", clip)

    def test_batch_folder_audit_and_exports(self):
        from RapscallionEWicParser.ewic_core import (
            audit_log_files,
            render_batch_csv_report,
            render_batch_json_report,
            render_batch_markdown_report,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            f1 = os.path.join(tmpdir, "2026-05-10_store1.sl4")
            sub = os.path.join(tmpdir, "pos2")
            os.makedirs(sub, exist_ok=True)
            f2 = os.path.join(sub, "2026-05-11_store2.sl4")
            ignored = os.path.join(tmpdir, "notes.txt")

            with open(f1, "w", encoding="utf-8") as fh:
                fh.write("\n".join([
                    "09:00:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101",
                    "09:00:00.150|sc:ApiWinEps|lv:3|id:1|cap:Xml line item|dat:Line=1 UPC=00000077236000203 qty=00100 price=000340",
                    '09:00:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="PS04747E00000007723600020300020000100000003400010012EA01414200500003600EF00820260501"',
                    "09:00:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=2.00",
                ]))
            with open(f2, "w", encoding="utf-8") as fh:
                fh.write(
                    "10:00:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T2 /PAYINVOICE=202 /PAYWICSTATE=MI /PAYRCODE=HR /PAYHOSTCODE=!J /PAYDISPLAY='INSF EBT FNDS'\n"
                )
            with open(ignored, "w", encoding="utf-8") as fh:
                fh.write("unrelated")

            res = audit_log_files([f1, f2], default_state="MI")
            self.assertEqual(res["totals"]["total_files"], 2)
            self.assertEqual(res["totals"]["files_with_ewic"], 2)
            self.assertEqual(res["totals"]["total_tx"], 2)
            self.assertEqual(res["totals"]["approved"], 1)
            self.assertEqual(res["totals"]["declined"], 1)
            self.assertEqual(res["totals"]["net_settled"], 2.00)
            self.assertEqual(res["totals"]["nte_savings"], 1.40)
            self.assertEqual(len(res["failures"]), 1)
            self.assertEqual(len(res["top_nte_items"]), 1)

            md, clip = render_batch_markdown_report(res, folder_path=tmpdir)
            self.assertIn("# E-WIC Batch Folder Audit Report", md)
            self.assertIn("2026-05-10_store1.sl4", md)
            self.assertIn("## Cross-File Failure & Decline Breakdown", md)
            self.assertIn("## Top NTE-Reduced Items Across Folder", md)
            self.assertIn("2026-05-11_store2.sl4", clip)

            csv_rows = list(csv.reader(io.StringIO(render_batch_csv_report(res))))
            self.assertEqual(len(csv_rows), 3)
            self.assertEqual(csv_rows[1][0], "2026-05-10_store1.sl4")

            j = json.loads(render_batch_json_report(res, folder_path=tmpdir))
            self.assertEqual(j["totals"]["total_tx"], 2)

    def test_receipt_and_xml_hover_path_resolution(self):
        import types

        stub_sublime = types.ModuleType("sublime")
        stub_sublime.HIDE_ON_MOUSE_MOVE_AWAY = 1
        stub_sublime.Region = object
        stub_plugin = types.ModuleType("sublime_plugin")
        stub_plugin.EventListener = object
        stub_plugin.ViewEventListener = object
        orig_s = sys.modules.get("sublime")
        orig_sp = sys.modules.get("sublime_plugin")
        sys.modules["sublime"] = stub_sublime
        sys.modules["sublime_plugin"] = stub_plugin
        try:
            from RapscallionEWicParser.ewic_hover import (
                _extract_referenced_artifact_path,
                _resolve_existing_artifact_path,
            )

            line = '09:00:00.100|sc:Api|cap:Receipt|dat:FILE="rec_99.xml" CFG=store.ini'
            col_xml = line.index("rec_99.xml") + 2
            col_cap = line.index("Receipt") + 2
            self.assertEqual(_extract_referenced_artifact_path(line, col_xml), "rec_99.xml")
            self.assertIsNone(_extract_referenced_artifact_path(line, col_cap))

            with tempfile.TemporaryDirectory() as tmpdir:
                log_file = os.path.join(tmpdir, "sample.sl4")
                rec_dir = os.path.join(tmpdir, "receipts")
                os.makedirs(rec_dir, exist_ok=True)
                xml_path = os.path.join(rec_dir, "rec_99.xml")
                dwr_path = os.path.join(tmpdir, "ticket.dwr")
                with open(xml_path, "w", encoding="utf-8") as fh:
                    fh.write("<receipt/>")
                with open(dwr_path, "w", encoding="utf-8") as fh:
                    fh.write("RECEIPT DATA")

                self.assertEqual(
                    _resolve_existing_artifact_path("rec_99.xml", view_file=log_file),
                    os.path.normpath(xml_path),
                )
                self.assertEqual(
                    _resolve_existing_artifact_path("ticket.dwr", folders=[tmpdir]),
                    os.path.normpath(dwr_path),
                )
                self.assertIsNone(_resolve_existing_artifact_path("missing.xml", view_file=log_file))
        finally:
            if orig_s is not None:
                sys.modules["sublime"] = orig_s
            else:
                sys.modules.pop("sublime", None)
            if orig_sp is not None:
                sys.modules["sublime_plugin"] = orig_sp
            else:
                sys.modules.pop("sublime_plugin", None)

    def test_reconciliation_sanity_check_variance_and_always_mode(self):
        lines = [
            # Matched: $3.40 shelf - $1.40 NTE = $2.00 vs Paid $2.00
            "09:00:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101",
            "09:00:00.150|sc:ApiWinEps|lv:3|id:1|cap:Xml line item|dat:Line=1 UPC=00000077236000203 qty=00100 price=000340",
            '09:00:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="PS04747E00000007723600020300020000100000003400010012EA01414200500003600"',
            "09:00:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=2.00",
            # Variance: $3.40 shelf - $1.40 PS047 NTE = Expected $2.00, but Paid $3.50 (Variance +$1.50)
            "09:05:00.100|sc:ApiWinEps|lv:1|id:2|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T2 /PAYINVOICE=102",
            "09:05:00.150|sc:ApiWinEps|lv:3|id:2|cap:Xml line item|dat:Line=1 UPC=00000077236000203 qty=00100 price=000340",
            '09:05:00.200|sc:ApiWinEps|lv:3|id:2|cap:E-WIC (BALANCE)|dat="PS04747E00000007723600020300020000100000003400010012EA01414200500003600"',
            "09:05:00.300|sc:ApiWinEps|lv:1|id:2|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T2 /PAYINVOICE=102 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=3.50",
            # Partial split tender: PAYRCODE=10
            "09:06:00.100|sc:ApiWinEps|lv:1|id:3|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T3 /PAYINVOICE=103",
            "09:06:00.150|sc:ApiWinEps|lv:3|id:3|cap:Xml line item|dat:Line=1 UPC=00000011111000011 qty=00100 price=000500",
            "09:06:00.300|sc:ApiWinEps|lv:1|id:3|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T3 /PAYINVOICE=103 /PAYWICSTATE=MI /PAYRCODE=10 /PAYAMNT=2.50",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        for c in cycles:
            c.reconcile()

        c101, c102, c103 = cycles[0], cycles[1], cycles[2]
        self.assertEqual(c101.reconciliation_check["status"], "MATCHED")
        self.assertEqual(c102.reconciliation_check["status"], "VARIANCE")
        self.assertEqual(c102.reconciliation_check["variance"], 1.50)
        self.assertEqual(c103.reconciliation_check["status"], "PARTIAL / SPLIT TENDER")

        md_var, _ = render_markdown_report(cycles, log_path="sanity.sl4", sanity_check_mode="variance_only")
        self.assertIn("**Reconciliation Warning**:", md_var)
        self.assertNotIn("**Reconciliation Check**:", md_var)
        self.assertIn("Reconciliation Variances", md_var)

        md_all, _ = render_markdown_report(cycles, log_path="sanity.sl4", sanity_check_mode="always")
        self.assertIn("**Reconciliation Check**: `MATCHED`", md_all)

        j = json.loads(render_json_report(cycles, log_path="sanity.sl4"))
        self.assertEqual(j["transactions"][1]["reconciliation_check"]["status"], "VARIANCE")

    def test_filter_cycles_and_report_banner(self):
        from RapscallionEWicParser.ewic_core import filter_cycles

        lines = [
            "09:00:00.100|sc:ApiWinEps|lv:1|id:1|cap:PAY Request|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101",
            "09:00:00.150|sc:ApiWinEps|lv:3|id:1|cap:Xml line item|dat:Line=1 UPC=00000077236000203 qty=00100 price=000340",
            '09:00:00.200|sc:ApiWinEps|lv:3|id:1|cap:E-WIC (BALANCE)|dat="PS04747E00000007723600020300020000100000003400010012EA01414200500003600"',
            "09:00:00.300|sc:ApiWinEps|lv:1|id:1|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T1 /PAYINVOICE=101 /PAYWICSTATE=MI /PAYRCODE=00 /PAYAMNT=2.00 /PAYTERMID=001",
            "09:01:00.050|sc:ApiWinEps|lv:3|id:2|cap:E-WIC (BALANCE)|dat=\"EA01414201900001000\"",
            "09:01:00.100|sc:ApiWinEps|lv:1|id:2|cap:PAY Response|dat:/CARDTYPE=W /PAYTRANCODE=2 /CN=T2 /PAYINVOICE=102 /PAYWICSTATE=MI /PAYRCODE=HR /PAYHOSTCODE=!J /PAYTERMID=002 /PAYDISPLAY='INSF EBT FNDS'",
        ]
        cycles = LogAuditScanner(lines, default_state="MI").scan()
        for c in cycles:
            c.reconcile()

        f_fail, lbl_fail = filter_cycles(cycles, {"kind": "failures"})
        self.assertEqual([c.invoice_id for c in f_fail], ["102"])
        self.assertIn("Failures & Declines Only", lbl_fail)

        f_nte, _ = filter_cycles(cycles, {"kind": "nte"})
        self.assertEqual([c.invoice_id for c in f_nte], ["101"])

        f_term, _ = filter_cycles(cycles, {"kind": "terminal", "value": "001"})
        self.assertEqual([c.invoice_id for c in f_term], ["101"])

        f_cat, _ = filter_cycles(cycles, {"kind": "category", "value": "05/000"})
        self.assertEqual([c.invoice_id for c in f_cat], ["101"])

        f_all, lbl_all = filter_cycles(cycles, {"kind": "all"})
        self.assertEqual(len(f_all), 2)
        self.assertEqual(lbl_all, "")

        md, _ = render_markdown_report(f_fail, log_path="filt.sl4", active_filter_label=lbl_fail)
        self.assertIn("- **Active Filter**:", md)

    def test_extended_report_hover_target_extraction(self):
        import types

        stub_sublime = types.ModuleType("sublime")
        stub_sublime.HIDE_ON_MOUSE_MOVE_AWAY = 1
        stub_sublime.Region = object
        stub_plugin = types.ModuleType("sublime_plugin")
        stub_plugin.EventListener = object
        stub_plugin.ViewEventListener = object
        orig_s = sys.modules.get("sublime")
        orig_sp = sys.modules.get("sublime_plugin")
        sys.modules["sublime"] = stub_sublime
        sys.modules["sublime_plugin"] = stub_plugin
        try:
            from RapscallionEWicParser.ewic_hover import _extract_report_hover_target

            item_row = "| 1 | `42` | `00000077236000203` | Cheerios | $3.40 | $2.00 |"
            self.assertEqual(_extract_report_hover_target(item_row, item_row.index("42")), ("log_line", "42"))
            self.assertEqual(_extract_report_hover_target(item_row, item_row.index("00000077236000203") + 3), ("upc", "00000077236000203"))

            bal_row = "| 05/000 | Cereal | 36.00 | **18.00** | 18.00 | OZ |"
            self.assertEqual(_extract_report_hover_target(bal_row, bal_row.index("05/000") + 2), ("cat_sub", "05/000"))

            fail_row = "| `DECLINED` | `HR` | `!J` | Insufficient EBT Funds | 1 | 002 | `88` |"
            self.assertEqual(_extract_report_hover_target(fail_row, fail_row.index("HR")), ("rcode", "HR"))
            self.assertEqual(_extract_report_hover_target(fail_row, fail_row.index("!J")), ("hostcode", "!J"))
        finally:
            if orig_s is not None:
                sys.modules["sublime"] = orig_s
            else:
                sys.modules.pop("sublime", None)
            if orig_sp is not None:
                sys.modules["sublime_plugin"] = orig_sp
            else:
                sys.modules.pop("sublime_plugin", None)

    def test_html_dashboard_phases_9_and_10_features(self):
        md = (
            "# Report\n\n"
            "- **Log File**: `sample_p9_10.sl4`\n\n"
            "## Executive Summary\n\n"
            "- **Breakdown**: Approved: `1` | Declined: `1`\n"
            "- **Total WIC Settled**: `$2.00`\n"
            "- **Total NTE Savings**: `$1.40`\n\n"
            "### Failure & Decline Breakdown\n\n"
            "| Status | RCode | Host | Reason / Display | Count | Terminals | Sample Lines |\n"
            "| :--- | :---: | :---: | :--- | :---: | :--- | :--- |\n"
            "| `DECLINED` | `HR` | `!J` | INSF EBT FNDS | 1 | 002 | `20` |\n\n"
            "---\n"
            "## Transaction 1: Invoice #101\n\n"
            "- **Status**: `APPROVED`\n"
            "- **State / Schema**: `MI`\n"
            "- **Terminal / Store**: Term `001` | Store `10`\n"
            "- **Response / Host Code**: `00` (Approved) / `00` (Approved)\n"
            "- **Total WIC Paid Amount**: `$2.00`\n"
            "- **NTE Price Savings**: `$1.40`\n\n"
            "### Balance Reconciliation Table\n\n"
            "| Cat/Sub | Description | Initial Balance | Deducted | Remaining Balance | UOM |\n"
            "| :---: | :--- | :---: | :---: | :---: | :---: |\n"
            "| 05/000 | Cereal | 36.00 | **18.00** | 18.00 | OZ |\n"
            "| 19/000 | Produce CVB | $10.00 | $0.00 | $10.00 | $$$ |\n\n"
            "---\n"
            "## Transaction 2: Invoice #102\n\n"
            "- **Status**: `DECLINED`\n"
            "- **State / Schema**: `MI`\n"
            "- **Terminal / Store**: Term `002` | Store `10`\n"
            "- **Response / Host Code**: `HR` / `!J`\n"
            "- **Reconciliation Warning**: Basket mismatch\n"
            "- **Total WIC Paid Amount**: `$0.00`\n\n"
            "### Balance Reconciliation Table\n\n"
            "| Cat/Sub | Description | Initial Balance | Deducted | Remaining Balance | UOM |\n"
            "| :---: | :--- | :---: | :---: | :---: | :---: |\n"
            "| 05/000 | Cereal | 18.00 | 0.00 | 18.00 | OZ |\n"
        )
        html_doc = markdown_to_standalone_html(md, title="Dashboard P9-10")
        for needle in (
            "copyCardTsv",
            "copyCardTicket",
            'class="sortable-table"',
            'class="balance-table"',
            'data-unchanged="1"',
            'id="filter-terminal"',
            'id="filter-rcode"',
            'id="changed-only-toggle"',
            'data-filter="FLAGGED"',
            'class="exec-charts"',
            "<svg",
            'class="cmp-check"',
            'id="compare-drawer"',
            'class="triage-tag"',
            'class="triage-note"',
            'id="export-triage-btn"',
            'id="print-flagged-btn"',
            "print-visible-only",
        ):
            self.assertIn(needle, html_doc, f"Missing expected HTML feature marker: {needle}")


class TestEWicParser(unittest.TestCase):
    def test_tlv_parsing(self):
        test_tlv_parsing()

    def test_tlv_parsing_malformed_ea(self):
        bals, _, _ = parse_tlv_string('dat="EA014142XX500003600"', "NZ")
        self.assertEqual(bals, {})

    def test_sample_log_audits_when_present(self):
        apl_db = test_apl_loading() if os.path.exists(SAMPLE_APL) else None
        test_log_audit(apl_db)
        test_rbs_audit(apl_db)
        test_wineps_audit(apl_db)
        test_buypass_v4_audit(apl_db)
        test_wineps_v4_audit(apl_db)
        test_worldpay_v4_audit(apl_db)

        buypass_retry_log = r"D:\eWIC\V4\BuyPassIP\2023-05-01_ApiBuypassIP_001901.sl4"
        if os.path.exists(buypass_retry_log):
            with open(buypass_retry_log, "r", encoding="latin1", errors="replace") as f:
                lines = f.read().splitlines()
            scanner = LogAuditScanner(lines, default_state="NZ")
            cycles = scanner.scan()
            for inv in ("316", "319", "321"):
                app_c = next((c for c in cycles if c.invoice_id == inv and not c.is_unsuccessful and not c.is_void), None)
                self.assertIsNotNone(app_c, f"Expected APPROVED cycle for Inv {inv}")
                self.assertTrue(bool(app_c.inquiry_balances), f"Expected inquiry balances on Inv {inv}")
                app_c.reconcile(apl_db)
                for r in app_c.reconciled_rows:
                    self.assertGreaterEqual(r["initial"], r["remaining"], f"Negative diff on Inv {inv} {r['cat_sub']}")

        if os.path.exists(SAMPLE_V4_BUYPASS):
            with open(SAMPLE_V4_BUYPASS, "r", encoding="latin1", errors="replace") as f:
                bp_lines = f.read().splitlines()
            bp_cycles = LogAuditScanner(bp_lines, default_state="NZ").scan()
            for c in bp_cycles:
                c.reconcile(apl_db)
            c185 = next(c for c in bp_cycles if c.invoice_id == "185")
            self.assertEqual(c185.discount_amount, 1.50)
            self.assertEqual(c185.nte_savings, 1.40)
            c186 = next(c for c in bp_cycles if c.invoice_id == "186")
            self.assertEqual(c186.discount_amount, 2.00)
            self.assertEqual(c186.nte_savings, 1.40)
            c204 = next(c for c in bp_cycles if c.invoice_id == "204")
            self.assertEqual(c204.discount_amount, 2.49)
            self.assertEqual(c204.nte_savings, 0.98)
            v209 = next(c for c in bp_cycles if c.invoice_id == "209" and c.is_void)
            a209 = next(c for c in bp_cycles if c.invoice_id == "209" and not c.is_void)
            self.assertTrue(a209.is_reversed)
            self.assertIn("Invoice #209", v209.reversed_invoice_ref or "")


if __name__ == "__main__":
    unittest.main()

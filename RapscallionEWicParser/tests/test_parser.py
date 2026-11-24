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

    cereal = db.lookup_upc("00000884912014269")
    assert cereal is not None, "Post Honey Bunches of Oats not found"
    assert "HNY" in cereal["description"].upper(), f"Unexpected desc: {cereal['description']}"
    assert cereal["cat"] == "05", f"Expected cat 05, got {cereal['cat']}"
    assert cereal["uom"] == "OZ", f"Expected UOM OZ, got {cereal['uom']}"

    avo = db.lookup_upc("00000000000042253")
    assert avo is not None, "Avocados PLU not found"
    assert "AVOCADO" in avo["description"].upper(), f"Unexpected desc: {avo['description']}"
    assert avo["cat"] == "19", f"Expected cat 19, got {avo['cat']}"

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

        # Standard USDA applies when not NV/NZ; NV override applies when NV/NZ
        mi_cat19 = resolve_category("19", "000", is_nv_schema=False)
        self.assertEqual(mi_cat19["description"], "Whole Grains")
        self.assertFalse(mi_cat19["is_currency"])

        nv_cat19 = resolve_category("19", "000", is_nv_schema=True)
        self.assertEqual(nv_cat19["description"], "Fruits & Veg CVV")
        self.assertTrue(nv_cat19["is_currency"])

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


if __name__ == "__main__":
    unittest.main()

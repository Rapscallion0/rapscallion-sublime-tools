"""Core E-WIC Protocol Parser, Multi-State TLV Decoder & Log Aggregation Engine.

Handles Buypass / FIS, RBSLynk ISO, Worldpay ISO, and WinEPS retail POS logs (*.sls / *.sl4),
extracts E-WIC transaction cycles, correlates inquiry and settlement events, extracts line items,
and performs reconciliation against Approved Product Lists (APL) or USDA fallbacks.
"""

import csv
import datetime
import io
import json
import os
import re
from dataclasses import dataclass
from typing import Dict, Any, List, Optional, Tuple, Sequence, Set
from .usda_fallback import resolve_category, format_balance, describe_response_code
from .apl_parser import APLDatabase


# Pre-compiled protocol patterns
_TS_V3_RE = re.compile(r'ts="([^"]+)"')
_TS_V4_RE = re.compile(r"^(?:\ufeff|\xef\xbb\xbf)?(\d{2}:\d{2}:\d{2}\.\d{3})\|")
_V4_LINE_RE = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d{3}\|sc:")
_BRACKET_PREFIX_RE = re.compile(r"^\[[^\]]+\]\s*")
_DAT_QUOTED_RE = re.compile(r'dat="([^"]+)"')
_STATE_TOKEN_RE = re.compile(r"/(?:PAYWICSTATE|WICONLY)=([A-Z]{2})")
_BIN_STATE_RE = re.compile(r"BIN:\s*\d+,([A-Z]{2})")
_TLV_RESYNC_RE = re.compile(r"(EA|EF|PS)(\d{3})")
_KNOWN_TLV_TAGS = {"EA", "EF", "PS", "EP", "EC", "ES", "ED", "ET", "ER", "EI"}

_INI_V3_RE = re.compile(r'cap="In(?:i|it)"\s+dat="([^"]+)"')
_INI_V4_RE = re.compile(r"cap:Ini(?: for Setup)?\|dat:([^\r\n|]+)")

_INV_RE = re.compile(r"/(?:PAYINVOICE|F1032|FIL1)=(\d+)")
_INV_OUT_RE = re.compile(r"_S0*(\d+)(?:_|\.|\b)")
_SEQ_RE = re.compile(r'/PAYSEQUENCE=([^\s/">]+)')
_AUTH_RE = re.compile(r'/(?:AUTHID|AUTH)=([^\s/">]+)')
_AUTH_NEAR_RE = re.compile(r"AuthorizationNumber=([^\s|>]+)")
_TERM_RE = re.compile(r'/PAYTERMID=([^\s/">]+)')
_STORE_RE = re.compile(r'/PAYSTOREID=([^\s/">]+)')
_OPER_RE = re.compile(r'/PAYOPERID=([^\s/">]+)')
_DISPLAY_RE = re.compile(r"/PAYDISPLAY=(?:'([^']*)'|\"([^\"]*)\"|([^\s/\">]+))")
_PREAUTH_RE = re.compile(r'/PAYPREAUTHID=(?:\'([^\']*)\'|"([^"]*)"|([^\s/">]+))')
_AMNT_RE = re.compile(r"/PAYAMNT=([\d.]+)")
_ORG_AMNT_RE = re.compile(r"/PAYORGAMNT=([\d.]+)")
_TEND_AMNT_RE = re.compile(r"/PAYTENDAMNT=([\d.]+)")
_RCODE_RE = re.compile(r'/PAYRCODE=([^\s/">]+)')
_HOSTCODE_RE = re.compile(r'/PAYHOSTCODE=([^\s/">]+)')
_TRANMODE_RE = re.compile(r'/PAYTRANMODE=([^\s/">]+)')
_XCH_RE = re.compile(r'/XCH=([^\s/">]+)')
_CN_RE = re.compile(r"/CN=([A-Z0-9]+)")
_TRACK_RE = re.compile(r'/PAYTRACK=([^\s/">]+)')
_CARDTYPE_RE = re.compile(r'/CARDTYPE=([^\s/">]+)')
_LOG_ID_RE = re.compile(r"\|id:(\d+)\|")

_ITEM_LINE_RE = re.compile(r"Line=(\d+)")
_ITEM_UPC_RE = re.compile(r'UPC=([^\s"|]+)')
_ITEM_QTY_RE = re.compile(r"qty=([\d.]+)")
_ITEM_PRICE_RE = re.compile(r"price=([\d.]+)")
_DIGITS_4_8_RE = re.compile(r"^\d{4,8}$")
_DIGITS_4_PLUS_RE = re.compile(r"\b\d{4,}\b")
_PAYDATE_RE = re.compile(r"/PAYDATE=(\d{4}-\d{2}-\d{2})")
_FILENAME_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")

_PS047_RE = re.compile(r"PS04747E([01])([0-9 ]{17})(\d{6})(\d{5})(\d{8})(\d{5})(\d{2})")
_PS034_RE = re.compile(r"PS034462([01])([0-9 ]{17})(\d{6})(\d{5})(\d{2})")
_WIC_DISCOUNT_RE = re.compile(r"9752840C(\d{12})")


@dataclass
class PurchaseSummaryItem:
    """Represents a decoded ANSI X9.93 PS047 (NTE-adjusted) or PS034 (submitted) item tag."""
    tag_type: str
    is_plu: bool
    upc: str
    paid_unit_price: float
    approved_qty: float
    orig_unit_price: float
    orig_qty: float
    upc_len_code: str = ""

    @property
    def paid_total(self) -> float:
        return round(self.paid_unit_price * self.approved_qty, 2)

    @property
    def orig_total(self) -> float:
        return round(self.orig_unit_price * self.orig_qty, 2)

    @property
    def nte_reduction(self) -> float:
        return round(max(0.0, self.orig_total - self.paid_total), 2)


def parse_ps_tags(raw_text: str) -> List[PurchaseSummaryItem]:
    """Extract ANSI X9.93 PS047 (NTE response) and PS034 (request) item summary tags."""
    items: List[PurchaseSummaryItem] = []
    if not raw_text:
        return items

    for m in _PS047_RE.finditer(raw_text):
        upc_str = m.group(2).strip()
        len_code = m.group(7)
        items.append(PurchaseSummaryItem(
            tag_type="PS047",
            is_plu=(len_code in ("04", "05") or upc_str.startswith("100000000000") or m.group(1) == "1"),
            upc=upc_str,
            paid_unit_price=int(m.group(3)) / 100.0,
            approved_qty=int(m.group(4)) / 100.0,
            orig_unit_price=int(m.group(5)) / 100.0,
            orig_qty=int(m.group(6)) / 100.0,
            upc_len_code=len_code,
        ))

    for m in _PS034_RE.finditer(raw_text):
        upc_str = m.group(2).strip()
        len_code = m.group(5)
        u_price = int(m.group(3)) / 100.0
        qty = int(m.group(4)) / 100.0
        items.append(PurchaseSummaryItem(
            tag_type="PS034",
            is_plu=(len_code in ("04", "05") or upc_str.startswith("100000000000") or m.group(1) == "1"),
            upc=upc_str,
            paid_unit_price=u_price,
            approved_qty=qty,
            orig_unit_price=u_price,
            orig_qty=qty,
            upc_len_code=len_code,
        ))

    return items


def _norm_upc_key(upc: str) -> str:
    s = str(upc or "").strip()
    if len(s) == 17 and s.startswith("100000000000"):
        s = s[12:]
    return s.lstrip("0") or s


def infer_state_from_lines(
    lines: Sequence[str],
    center_idx: int,
    radius: int = 60,
    fallback_state: str = "NZ",
) -> str:
    """Infer 2-letter WIC state code from surrounding POS log lines."""
    n = len(lines)
    if n == 0:
        return fallback_state
    center = max(0, min(center_idx, n - 1))
    offsets = [0]
    for d in range(1, radius + 1):
        offsets.append(-d)
        offsets.append(d)
    for off in offsets:
        idx = center + off
        if 0 <= idx < n:
            line = lines[idx]
            m = _STATE_TOKEN_RE.search(line) or _BIN_STATE_RE.search(line)
            if m:
                return m.group(1)
    return fallback_state


def _parse_iso_date(raw: str) -> Optional[datetime.date]:
    if not raw or len(raw) != 10:
        return None
    parts = raw.split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    try:
        return datetime.date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return None


def _compute_expiration_warning(exp_date: str, ref_date: str) -> str:
    """Compare EF008 expiration date against transaction/log date."""
    exp_d = _parse_iso_date(exp_date)
    ref_d = _parse_iso_date(ref_date)
    if not exp_d or not ref_d:
        return ""
    delta = (exp_d - ref_d).days
    if delta < 0:
        return f"EXPIRED (Benefits expired {exp_date}, {abs(delta)} day(s) before transaction)"
    if delta <= 3:
        return f"EXPIRING SOON (Benefits expire {exp_date}, in {delta} day(s))"
    return ""


def find_cycle_at_line(
    cycles: Sequence["EWICTransactionCycle"],
    target_line: int,
    max_distance: int = 150,
) -> Optional["EWICTransactionCycle"]:
    """Return the transaction cycle enclosing `target_line` (or nearest within `max_distance`)."""
    best_containing: Optional[Tuple[int, EWICTransactionCycle]] = None
    best_near: Optional[Tuple[int, EWICTransactionCycle]] = None

    for c in cycles:
        pts = [ev.line_no for ev in c.events if ev.line_no > 0]
        if c.inquiry_line > 0:
            pts.append(c.inquiry_line)
        if c.settlement_line > 0:
            pts.append(c.settlement_line)
        if not pts:
            continue
        lo, hi = min(pts), max(pts)
        if lo <= target_line <= hi:
            span = hi - lo
            if best_containing is None or span < best_containing[0]:
                best_containing = (span, c)
        else:
            dist = (lo - target_line) if target_line < lo else (target_line - hi)
            if dist <= max_distance and (best_near is None or dist < best_near[0]):
                best_near = (dist, c)

    if best_containing is not None:
        return best_containing[1]
    return best_near[1] if best_near is not None else None


@dataclass
class LogEventRecord:
    """Represents a milestone event in an E-WIC transaction cycle."""
    line_no: int
    timestamp: str
    event_type: str
    summary: str
    raw_tag: str = ""


def _strip_bom(line: str) -> str:
    """Strip UTF-8 BOM decoded either as Unicode U+FEFF or Latin-1 'ï»¿'."""
    if line.startswith("\ufeff"):
        return line[1:]
    if line.startswith("\xef\xbb\xbf"):
        return line[3:]
    return line


def extract_timestamp(line: str) -> str:
    """Extract timestamp from V3 XML (`ts="..."`) or V4 (`HH:MM:SS.mmm|`) log line."""
    m = _TS_V3_RE.search(line)
    if m:
        return m.group(1)
    m4 = _TS_V4_RE.match(line)
    return m4.group(1) if m4 else ""


def _esc_md(text: Any) -> str:
    return str(text or "").replace("|", "\\|").replace("\r", "").replace("\n", " ").strip()


def _parse_pos_float(val_str: Optional[str], default: float) -> float:
    if not val_str:
        return default
    if "." in val_str:
        return float(val_str)
    return int(val_str) / 100.0


def _is_valid_date_yyyymmdd(raw: str) -> bool:
    if len(raw) != 8 or not raw.isdigit():
        return False
    yyyy = int(raw[0:4])
    mm = int(raw[4:6])
    dd = int(raw[6:8])
    return (1990 <= yyyy <= 2100) and (1 <= mm <= 12) and (1 <= dd <= 31)


class EWICLineItem:
    """Represents a scanned basket item within an E-WIC transaction."""

    def __init__(self, line_no: int, upc: str, qty: float, price: float, log_line: int = 0):
        self.line_no = line_no
        self.upc = upc
        self.qty = qty
        self.price = price
        self.log_line = log_line
        self.description = ""
        self.cat = ""
        self.subcat = ""
        self.uom = ""
        self.wic_paid = 0.0
        self.approved_qty: Optional[float] = None
        self.nte_unit_price: Optional[float] = None
        self.nte_reduction: float = 0.0
        self.ps_matched: bool = False

    @property
    def extended_price(self) -> float:
        """Total shelf price for this line item (`qty * unit_price`)."""
        return round(self.qty * self.price, 2)

    def resolve_with_apl(self, apl_db: Optional[APLDatabase]) -> None:
        """Resolve item description, category, and UOM using APL if available."""
        if apl_db:
            info = apl_db.lookup_upc(self.upc)
            if info:
                self.description = info.get("description", "")
                self.cat = info.get("cat", "")
                self.subcat = info.get("subcat", "")
                self.uom = info.get("uom", "")
                return

        if not self.description:
            clean_upc = self.upc.lstrip("0")
            if len(clean_upc) in (4, 5):
                self.description = f"PLU {clean_upc}"
            else:
                self.description = f"UPC {self.upc}"


class EWICTransactionCycle:
    """Encapsulates a full E-WIC cycle: Inquiry -> Basket -> Settlement -> Balance."""

    def __init__(self, invoice_id: str):
        self.invoice_id = str(invoice_id)
        self.has_f1032: bool = False
        self.state = ""
        self.terminal_id = ""
        self.store_id = ""
        self.operator_id = ""
        self.card_track = ""
        self.exp_date = ""
        self.pay_date = ""
        self.expiration_warning = ""
        self.preauth_id = ""
        self.inquiry_sequence_no: Optional[str] = None
        self.auth_id = ""
        self.auth_display = ""
        self.status = "APPROVED"
        self.response_code = ""
        self.host_code = ""
        self.tran_mode = ""
        self.exchange_type = ""
        self.tend_amount: Optional[float] = None
        self.is_void: bool = False
        self.is_declined: bool = False
        self.is_cancelled: bool = False
        self.is_offline: bool = False
        self.is_saf: bool = False
        self.is_local_approval: bool = False
        self.is_partial: bool = False
        self.is_reversed: bool = False
        self.reversed_invoice_ref: Optional[str] = None
        self.discount_amount: float = 0.0
        self.ps_adjustments: List[PurchaseSummaryItem] = []
        self.nte_savings: float = 0.0
        self.discrepancy_note: str = ""
        self.continuity_note: str = ""
        self.reconciliation_check: Dict[str, Any] = {}
        self.wic_amount = 0.0
        self.org_amount = 0.0
        self.bank_name: str = ""
        self.log_version: str = "V3"
        self.is_inquiry_only: bool = False

        # Correlation tokens
        self.client_tokens: List[str] = []
        self.log_channel_id: str = ""
        self.sequence_no = ""

        # Balances: (cat, subcat) -> float balance
        self.inquiry_balances: Dict[Tuple[str, str], float] = {}
        self.settled_balances: Dict[Tuple[str, str], float] = {}

        # Basket items
        self.items: List[EWICLineItem] = []

        # Line tracking in log file
        self.inquiry_line = 0
        self.settlement_line = 0
        self.events: List[LogEventRecord] = []

        # Reconciled rows: list of dicts
        self.reconciled_rows: List[Dict[str, Any]] = []

    @property
    def is_unsuccessful(self) -> bool:
        """True if settlement failed (declined, cancelled, or offline)."""
        return self.is_declined or self.is_cancelled or self.is_offline

    def reconcile(
        self,
        apl_db: Optional[APLDatabase] = None,
        show_zeros: bool = True,
        custom_overrides: Optional[Dict[str, Any]] = None,
        ref_date: str = "",
    ) -> None:
        """Calculate deductions, match PS047 NTE adjustments, and map categories."""
        self.expiration_warning = _compute_expiration_warning(self.exp_date, self.pay_date or ref_date)
        # 1. Resolve items and match host PS047 purchase summary adjustments
        total_items_price = round(sum(item.extended_price for item in self.items), 2)
        for item in self.items:
            item.resolve_with_apl(apl_db)
            item.approved_qty = None
            item.nte_unit_price = None
            item.nte_reduction = 0.0
            item.ps_matched = False

        ps047_list = [ps for ps in self.ps_adjustments if ps.tag_type == "PS047"]
        if ps047_list and self.items and not self.is_unsuccessful:
            used_ps: Set[int] = set()
            for item in self.items:
                item_key = _norm_upc_key(item.upc)
                matched_idx = None
                for p_idx, ps in enumerate(ps047_list):
                    if p_idx in used_ps:
                        continue
                    ps_key = _norm_upc_key(ps.upc)
                    if ps_key == item_key or (
                        len(ps_key) == 5 and len(item_key) == 4 and ps_key[:4] == item_key
                    ) or (
                        len(item_key) == 5 and len(ps_key) == 4 and item_key[:4] == ps_key
                    ):
                        matched_idx = p_idx
                        break
                if matched_idx is not None:
                    used_ps.add(matched_idx)
                    ps = ps047_list[matched_idx]
                    item.ps_matched = True
                    item.nte_unit_price = ps.paid_unit_price
                    item.approved_qty = ps.approved_qty
                    item.nte_reduction = ps.nte_reduction

        post_nte_prices = [
            round(it.nte_unit_price * (it.approved_qty if it.approved_qty is not None else it.qty), 2)
            if it.ps_matched and it.nte_unit_price is not None
            else it.extended_price
            for it in self.items
        ]
        total_post_nte = round(sum(post_nte_prices), 2)

        if len(self.items) == 1:
            it = self.items[0]
            if self.is_unsuccessful:
                it.wic_paid = 0.0
            elif self.wic_amount > 0:
                it.wic_paid = self.wic_amount
            else:
                it.wic_paid = post_nte_prices[0]
        elif len(self.items) > 1:
            if self.is_unsuccessful:
                for it in self.items:
                    it.wic_paid = 0.0
            elif total_post_nte > 0 and self.wic_amount > 0:
                if abs(total_post_nte - self.wic_amount) <= 0.005:
                    for idx, it in enumerate(self.items):
                        it.wic_paid = post_nte_prices[idx]
                elif total_post_nte > self.wic_amount:
                    # Allocate proportional integer cents by post-NTE price and assign residual penny cleanly
                    target_cents = int(round(self.wic_amount * 100))
                    raw_cents = [int((post_nte_prices[idx] / total_post_nte) * target_cents) for idx in range(len(self.items))]
                    diff_cents = target_cents - sum(raw_cents)
                    if diff_cents != 0:
                        max_idx = max(range(len(self.items)), key=lambda idx: post_nte_prices[idx])
                        raw_cents[max_idx] += diff_cents
                    for idx, it in enumerate(self.items):
                        it.wic_paid = raw_cents[idx] / 100.0
                else:
                    for idx, it in enumerate(self.items):
                        it.wic_paid = post_nte_prices[idx]
            else:
                for idx, it in enumerate(self.items):
                    it.wic_paid = post_nte_prices[idx]

        # Compute NTE savings: exact PS047 total when present, else basket-delta fallback
        if (
            not self.is_inquiry_only
            and not self.is_unsuccessful
            and not self.is_void
            and not self.is_partial
        ):
            if ps047_list:
                self.nte_savings = round(sum(ps.nte_reduction for ps in ps047_list), 2)
            elif self.wic_amount > 0 and (total_items_price - self.discount_amount) > self.wic_amount + 0.005:
                self.nte_savings = round((total_items_price - self.discount_amount) - self.wic_amount, 2)
            else:
                self.nte_savings = 0.0
        else:
            self.nte_savings = 0.0

        # Update event descriptions for items if resolved
        for ev in self.events:
            if ev.event_type.startswith("Basket Item #"):
                m_no = re.search(r"#(\d+)", ev.event_type)
                if m_no:
                    l_no = int(m_no.group(1))
                    match_item = next((it for it in self.items if it.line_no == l_no), None)
                    if match_item and match_item.description:
                        if match_item.qty != 1.0:
                            price_desc = (
                                f"Shelf ${match_item.extended_price:,.2f} "
                                f"({match_item.qty:g} x ${match_item.price:,.2f})"
                            )
                        else:
                            price_desc = f"Shelf ${match_item.extended_price:,.2f}"
                        if match_item.nte_reduction > 0:
                            price_desc += f", NTE -${match_item.nte_reduction:,.2f}"
                        ev.summary = (
                            f"Xml line item (UPC {match_item.upc} - {match_item.description}, {price_desc})"
                        )

        # 2. Reconcile balances
        all_keys = set(self.inquiry_balances.keys()) | set(self.settled_balances.keys())
        rows = []
        is_nv_schema = self.state in ("NV", "NZ")
        has_settled = bool(self.settled_balances)
        total_currency_deducted = 0.0
        has_currency_deduction = False

        for cat, subcat in sorted(all_keys):
            init_bal = self.inquiry_balances.get((cat, subcat), 0.0)
            if self.is_inquiry_only or self.is_unsuccessful:
                deducted = 0.0
                rem_bal = init_bal if self.is_inquiry_only else self.settled_balances.get((cat, subcat), init_bal)
            else:
                if (cat, subcat) in self.settled_balances:
                    rem_bal = self.settled_balances[(cat, subcat)]
                elif has_settled and not self.is_void:
                    # Category existed on inquiry and was omitted on settlement -> exhausted to 0.0
                    rem_bal = 0.0
                else:
                    rem_bal = init_bal

                deducted = round(init_bal - rem_bal, 2)
                if not self.is_void and deducted < 0:
                    deducted = 0.0

            if not show_zeros and init_bal == 0 and deducted == 0 and rem_bal == 0:
                continue

            if apl_db:
                cat_info = apl_db.lookup_category(
                    cat,
                    subcat,
                    is_nv_schema=is_nv_schema,
                    state=self.state,
                    custom_overrides=custom_overrides,
                )
            else:
                cat_info = resolve_category(
                    cat,
                    subcat,
                    is_nv_schema=is_nv_schema,
                    state=self.state,
                    custom_overrides=custom_overrides,
                )

            desc = cat_info.get("description", f"Category {cat}")
            uom = cat_info.get("uom", "EA")
            is_curr = cat_info.get("is_currency", False) or uom == "$$$"
            if is_curr and deducted > 0:
                total_currency_deducted += deducted
                has_currency_deduction = True

            rows.append({
                "cat": cat,
                "subcat": subcat,
                "cat_sub": f"{cat}/{subcat}",
                "description": desc,
                "initial": init_bal,
                "deducted": deducted,
                "remaining": rem_bal,
                "uom": uom,
                "is_currency": is_curr,
            })

        self.reconciled_rows = rows
        self.discrepancy_note = ""
        if (
            not self.is_inquiry_only
            and not self.is_unsuccessful
            and not self.is_void
            and has_currency_deduction
            and self.wic_amount > 0
            and abs(total_currency_deducted - self.wic_amount) > 0.01
            and not any(r for r in rows if not r["is_currency"] and r["deducted"] > 0)
        ):
            self.discrepancy_note = (
                f"Currency balance deduction (${total_currency_deducted:,.2f}) differs from "
                f"WIC Paid (${self.wic_amount:,.2f})."
            )

        basket_ext = round(sum(it.extended_price for it in self.items), 2)
        expected_wic = round(max(0.0, basket_ext - self.discount_amount - self.nte_savings), 2)
        variance = round(self.wic_amount - expected_wic, 2)
        if self.is_inquiry_only or self.is_unsuccessful or self.is_void:
            rc_status = "N/A"
            variance = 0.0
        elif not self.items:
            rc_status = "NO BASKET"
            variance = 0.0
        elif self.is_partial:
            rc_status = "PARTIAL / SPLIT TENDER"
        elif abs(variance) <= 0.01:
            rc_status = "MATCHED"
        else:
            rc_status = "VARIANCE"

        self.reconciliation_check = {
            "status": rc_status,
            "basket_extended": basket_ext,
            "discount_amount": round(self.discount_amount, 2),
            "nte_savings": round(self.nte_savings, 2),
            "expected_wic": expected_wic,
            "actual_wic": round(self.wic_amount, 2),
            "cvb_deducted": round(total_currency_deducted, 2),
            "variance": variance,
        }


def filter_cycles(
    cycles: Sequence[EWICTransactionCycle],
    filter_spec: Optional[Dict[str, Any]] = None,
) -> Tuple[List[EWICTransactionCycle], str]:
    """Filter transaction cycles by status, warning, NTE, terminal, or category."""
    all_cycles = list(cycles)
    if not filter_spec or filter_spec.get("kind") in (None, "", "all"):
        return all_cycles, ""

    kind = str(filter_spec.get("kind", "")).lower()
    val = str(filter_spec.get("value", "") or "").strip()

    if kind == "failures":
        matched = [c for c in all_cycles if c.is_unsuccessful]
        return matched, f"Failures & Declines Only ({len(matched)} of {len(all_cycles)})"

    if kind == "warnings":
        matched = [
            c for c in all_cycles
            if (
                c.expiration_warning
                or c.continuity_note
                or c.discrepancy_note
                or (c.reconciliation_check or {}).get("status") == "VARIANCE"
            )
        ]
        return matched, f"Warnings Only ({len(matched)} of {len(all_cycles)})"

    if kind == "nte":
        matched = [c for c in all_cycles if c.nte_savings > 0]
        return matched, f"NTE Adjusted Only ({len(matched)} of {len(all_cycles)})"

    if kind == "terminal":
        matched = [c for c in all_cycles if (c.terminal_id or "") == val]
        return matched, f"Terminal {val or 'N/A'} ({len(matched)} of {len(all_cycles)})"

    if kind == "category":
        matched = [
            c for c in all_cycles
            if any(r.get("cat_sub") == val for r in c.reconciled_rows)
        ]
        return matched, f"Category {val} ({len(matched)} of {len(all_cycles)})"

    return all_cycles, ""


def parse_tlv_string(
    raw_text: str,
    default_state: str = "NZ",
    state_prefix_map: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[Tuple[str, str], float], Optional[str], Optional[str]]:
    """Parse raw TLV string containing EA (balance) and EF (expiration) tags.

    Supports multi-state schema formats:
    - 14-digit value: [3-digit prefix] + [3-digit cat] + [3-digit subcat] + [5-digit qty]
    - 13-digit value: [2-digit prefix] + [3-digit cat] + [3-digit subcat] + [5-digit qty]
    - 11-digit value: [3-digit cat] + [3-digit subcat] + [5-digit qty]
    """
    balances: Dict[Tuple[str, str], float] = {}
    exp_date: Optional[str] = None

    if "|dat:" in raw_text:
        content = raw_text.split("|dat:", 1)[1].strip()
    elif 'dat="' in raw_text:
        m_dat = _DAT_QUOTED_RE.search(raw_text)
        content = m_dat.group(1) if m_dat else raw_text
    elif "dat:" in raw_text:
        content = raw_text.split("dat:", 1)[1].strip()
    else:
        content = raw_text

    content = _BRACKET_PREFIX_RE.sub("", content)

    explicit_state: Optional[str] = None
    m_st = _STATE_TOKEN_RE.search(raw_text)
    if not m_st:
        m_st = _BIN_STATE_RE.search(raw_text)
    if m_st:
        explicit_state = m_st.group(1)

    detected_state = explicit_state or default_state

    # Only infer state from a prefix if the prefix unambiguously maps to a single state
    prefix_to_state: Dict[str, str] = {}
    if state_prefix_map:
        pfx_counts: Dict[str, int] = {}
        for pfx in state_prefix_map.values():
            pfx_counts[pfx] = pfx_counts.get(pfx, 0) + 1
        for st, pfx in state_prefix_map.items():
            if pfx_counts.get(pfx, 0) == 1:
                prefix_to_state[pfx] = st

    i = 0
    n = len(content)
    while i < n:
        if n < i + 5:
            break
        tag = content[i:i + 2]
        len_str = content[i + 2:i + 5]
        if tag not in _KNOWN_TLV_TAGS or not len_str.isdigit():
            m = _TLV_RESYNC_RE.search(content[i + 1:])
            if m:
                i = i + 1 + m.start()
                continue
            break

        length = int(len_str)
        if i + 5 + length > n:
            m = _TLV_RESYNC_RE.search(content[i + 1:])
            if m:
                i = i + 1 + m.start()
                continue
            break

        val = content[i + 5:i + 5 + length]
        i += 5 + length

        if tag == "EA":
            if len(val) == 14 and val[3:6].isdigit() and val[9:14].isdigit():
                state_pfx = val[:3]
                if not explicit_state and state_pfx in prefix_to_state:
                    detected_state = prefix_to_state[state_pfx]

                cat = str(int(val[3:6])).zfill(2)
                subcat = val[6:9]
                qty = int(val[9:14]) / 100.0
                balances[(cat, subcat)] = qty

            elif len(val) == 13 and val[2:5].isdigit() and val[8:13].isdigit():
                cat = str(int(val[2:5])).zfill(2)
                subcat = val[5:8]
                qty = int(val[8:13]) / 100.0
                balances[(cat, subcat)] = qty

            elif len(val) == 11 and val[0:3].isdigit() and val[6:11].isdigit():
                cat = str(int(val[0:3])).zfill(2)
                subcat = val[3:6]
                qty = int(val[6:11]) / 100.0
                balances[(cat, subcat)] = qty

        elif tag == "EF":
            if len(val) >= 8:
                raw_exp = val[:8]
                if _is_valid_date_yyyymmdd(raw_exp):
                    exp_date = f"{raw_exp[0:4]}-{raw_exp[4:6]}-{raw_exp[6:8]}"

    return balances, exp_date, detected_state


def detect_bank_name(lines: Sequence[str]) -> str:
    """Detect the bank processor / driver name from log header and tokens."""
    for line in lines[:150]:
        m = _INI_V3_RE.search(line)
        if not m:
            m = _INI_V4_RE.search(line)
        if m:
            ini = m.group(1).lower()
            if "buypass" in ini:
                return "Buypass / FIS"
            if "worldpay" in ini or "vantiv" in ini:
                return "Worldpay ISO"
            if "rbs" in ini or "lynk" in ini:
                return "RBSLynk ISO"
            if "wineps" in ini or "openeps" in ini:
                return "WinEPS"
            return m.group(1)

        if "<ApiBuypass" in line or "sc:ApiBuypass" in line:
            return "Buypass / FIS"
        if "sc:ApiPayWorldpay" in line or "sc:ApiWorldpay" in line:
            return "Worldpay ISO"
        if "<ApiRBS" in line or "<ApiLynk" in line or "sc:ApiRBS" in line or "sc:ApiLynk" in line:
            return "RBSLynk ISO"
        if "<ApiWinEps" in line or "<ApiOpenEps" in line or "sc:ApiWinEps" in line:
            return "WinEPS"

    for line in lines:
        line_lower = line.lower()
        if "/PAYHOSTNAME=WP" in line or "worldpay" in line_lower or "vantiv" in line_lower:
            return "Worldpay ISO"
        if "/PAYHOSTNAME=BY" in line or "ApiBuypass" in line:
            return "Buypass / FIS"
        if "/PAYHOSTNAME=RB" in line or "ApiRBS" in line or "lynksystems" in line_lower:
            return "RBSLynk ISO"
        if "/PAYHOSTNAME=WE" in line or "/PAYMENT=WINEPS" in line or "ApiWinEps" in line or "openeps" in line_lower:
            return "WinEPS"

    return "Generic"


def is_ewic_balance_line(line: str) -> bool:
    """Check if line contains an E-WIC balance tag across all bank variants and versions."""
    if ('cap="E-WIC' in line or "cap:E-WIC" in line) and "BALANCE" in line:
        return True
    if ('cap="SendRequest response"' in line or "SendRequest response" in line) and (
        "EA014" in line or "EA013" in line or "EA011" in line
    ):
        return True
    if (
        'dat="EA014' in line
        or "dat:EA014" in line
        or 'dat="EA013' in line
        or "dat:EA013" in line
        or 'dat="EA011' in line
        or "dat:EA011" in line
        or 'dat="[SMSPayStatus] EA01' in line
        or "EA014142" in line
        or "dat:PS047" in line
        or 'dat="PS047' in line
    ):
        return True
    return False


def detect_log_version(lines: Sequence[str], file_path: Optional[str] = None) -> str:
    """Detect log software version format: 'V3' (.sls) or 'V4' (.sl4)."""
    if file_path:
        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".sl4":
            return "V4"
        if ext == ".sls":
            return "V3"

    for line in lines[:30]:
        s = _strip_bom(line).strip()
        if s.startswith("<Api"):
            return "V3"
        if _V4_LINE_RE.match(s) or "|sc:Api" in s or "|lv:" in s:
            return "V4"

    return "V3"


def clean_preauth_tokens(raw: str) -> Tuple[str, Optional[str]]:
    """Clean and parse pre-authorization ID and inquiry sequence across banks."""
    if not raw:
        return "N/A", None

    val = raw.strip("'\" ")
    if not val:
        return "N/A", None

    if "." in val and " " in val:
        tokens = val.split()
        first_parts = tokens[0].split(".")
        inq_seq = first_parts[2] if len(first_parts) >= 3 else None
        auth_found = None
        if len(tokens) > 1:
            dot_parts = tokens[1].split(".")
            for k in range(len(dot_parts) - 1):
                p1 = dot_parts[k].strip()
                p2 = dot_parts[k + 1].strip()
                if _DIGITS_4_8_RE.match(p1) and _DIGITS_4_8_RE.match(p2):
                    inq_seq = p1
                    auth_found = p2
                    break
        auth_id = auth_found or (first_parts[2] if len(first_parts) >= 3 else val)
        return auth_id, inq_seq

    return val, None


class LogAuditScanner:
    """Scans and correlates POS log buffers (Buypass / FIS, RBSLynk ISO, etc.) into E-WIC cycles."""

    def __init__(
        self,
        lines: List[str],
        default_state: str = "NZ",
        state_prefix_map: Optional[Dict[str, str]] = None,
        lookback_limit: int = 1500,
    ):
        self.lines = lines
        self.default_state = default_state
        self.state_prefix_map = state_prefix_map or {"NZ": "142", "NV": "142"}
        self.lookback_limit = lookback_limit
        self.bank_name = detect_bank_name(lines)
        self.log_version = detect_log_version(lines)

    def _matches_target(self, line: str, near_start: int, near_end: int, norm_target: str, inv_id: str) -> bool:
        if inv_id == norm_target:
            return True
        m_seq = _SEQ_RE.search(line)
        if m_seq:
            s = m_seq.group(1).strip("'\" ")
            if (str(int(s)) if s.isdigit() else s) == norm_target:
                return True
        m_auth = _AUTH_RE.search(line)
        if m_auth:
            a = m_auth.group(1).strip("'\" ")
            if (str(int(a)) if a.isdigit() else a) == norm_target:
                return True
        m_pre = _PREAUTH_RE.search(line)
        if m_pre:
            raw_p = (m_pre.group(1) or m_pre.group(2) or m_pre.group(3) or "").strip("'\" ")
            a_id, _ = clean_preauth_tokens(raw_p)
            if (str(int(a_id)) if a_id.isdigit() else a_id) == norm_target:
                return True
        for near_i in range(max(0, near_start), min(len(self.lines), near_end)):
            m_n = _AUTH_NEAR_RE.search(self.lines[near_i])
            if m_n:
                na = m_n.group(1).strip("'\" ")
                if (str(int(na)) if na.isdigit() else na) == norm_target:
                    return True
        return False

    def _same_channel(self, line: str, channel_id: str) -> bool:
        if not channel_id:
            return True
        m_id = _LOG_ID_RE.search(line)
        return (not m_id) or (m_id.group(1) == channel_id)

    def _is_committed_settlement_line(self, line: str) -> bool:
        if "PAY Response" not in line or "/PAYTRANCODE=2" not in line:
            return False
        m_ct = _CARDTYPE_RE.search(line)
        if m_ct and m_ct.group(1).upper() != "W":
            return False
        m_tm = _TRANMODE_RE.search(line)
        if m_tm and m_tm.group(1).upper() == "V":
            return False
        m_xch = _XCH_RE.search(line)
        if m_xch and m_xch.group(1).upper() == "PAYVOID":
            return False
        m_rc = _RCODE_RE.search(line)
        if m_rc:
            rc = m_rc.group(1).strip("'\" ").upper()
            if rc and rc not in ("00", "0", "10", "AP"):
                return False
        m_disp = _DISPLAY_RE.search(line)
        if m_disp:
            disp = (m_disp.group(1) or m_disp.group(2) or m_disp.group(3) or "").upper()
            if any(tok in disp for tok in ("DECLINE", "!D", "CANCEL", "REVERSAL")):
                return False
        return True

    def scan(self, target_invoice: Optional[str] = None) -> List[EWICTransactionCycle]:
        """Scan buffer and return correlated E-WIC transaction cycles (purchases and standalone inquiries)."""
        cycles: List[EWICTransactionCycle] = []
        settlement_entries: List[Tuple[int, str, str, str, str]] = []
        claimed_inquiry_lines: Set[int] = set()
        referenced_inquiry_lines: Set[int] = set()

        clean_target = str(target_invoice).strip() if target_invoice else None
        norm_target = (str(int(clean_target)) if clean_target and clean_target.isdigit() else clean_target) if clean_target else None

        # 1. Identify WIC settlement responses (PAYTRANCODE=2)
        for idx, line in enumerate(self.lines):
            if "PAY Response" in line and "/PAYTRANCODE=2" in line:
                # Filter out explicitly non-WIC settlement lines when /CARDTYPE= is present
                m_ct = _CARDTYPE_RE.search(line)
                if m_ct and m_ct.group(1).upper() != "W":
                    continue

                inv_match = _INV_RE.search(line) or _INV_OUT_RE.search(line)
                if not inv_match and idx > 0:
                    for prev_i in range(max(0, idx - 15), idx):
                        prev_line = self.lines[prev_i]
                        inv_match = _INV_RE.search(prev_line) or _INV_OUT_RE.search(prev_line)
                        if inv_match:
                            break

                if inv_match:
                    inv_id = str(int(inv_match.group(1)))
                    m_seq = _SEQ_RE.search(line)
                    seq_no = m_seq.group(1).strip("'\" ") if m_seq else ""
                    m_auth = _AUTH_RE.search(line)
                    auth_id = m_auth.group(1).strip("'\" ") if m_auth else ""
                    m_cn = _CN_RE.search(line)
                    cn = m_cn.group(1) if m_cn else ""

                    replaced = False
                    for pos in range(len(settlement_entries) - 1, -1, -1):
                        prev_idx, prev_inv, prev_seq, prev_auth, prev_cn = settlement_entries[pos]
                        if (idx - prev_idx) > 10:
                            break
                        if prev_inv == inv_id and (
                            (idx - prev_idx) <= 2
                            or (
                                cn
                                and prev_cn == cn
                                and seq_no
                                and prev_seq == seq_no
                                and auth_id
                                and prev_auth == auth_id
                                and not any("PAY Request" in self.lines[k] for k in range(prev_idx + 1, idx))
                            )
                        ):
                            settlement_entries[pos] = (idx, inv_id, seq_no, auth_id, cn)
                            replaced = True
                            break
                    if not replaced:
                        settlement_entries.append((idx, inv_id, seq_no, auth_id, cn))

        # 2. Correlate settlements backward
        for set_idx, inv_id, _, _, _ in settlement_entries:
            if norm_target is not None:
                if not self._matches_target(self.lines[set_idx], set_idx - 30, set_idx + 10, norm_target, inv_id):
                    continue

            cycle = self._correlate_cycle(set_idx, inv_id, claimed_inquiry_lines)
            if cycle:
                if norm_target is not None:
                    matches = False
                    for cid in (cycle.invoice_id, cycle.sequence_no, cycle.auth_id, cycle.preauth_id):
                        if cid:
                            norm_cid = str(int(cid)) if cid.isdigit() else cid
                            if norm_cid == norm_target:
                                matches = True
                                break
                    if not matches:
                        continue

                cycles.append(cycle)
                if cycle.inquiry_line > 0:
                    referenced_inquiry_lines.add(cycle.inquiry_line - 1)
                    if not cycle.is_unsuccessful:
                        claimed_inquiry_lines.add(cycle.inquiry_line - 1)

        # 3. Identify standalone WIC balance inquiries (not claimed or referenced by any settlement cycle)
        for idx, line in enumerate(self.lines):
            if "PAY Response" in line and (
                "/PRN=TRS_POS_Bank_eWIC_Inquiry" in line
                or ("/CARDTYPE=W" in line and ("/PAYTRANCODE=6" in line or "/PAYTRANCODE=1" in line))
                or ("/PAYFUNCTION=119" in line and "/PAYTRANCODE=6" in line)
            ):
                m_resp_id = _LOG_ID_RE.search(line)
                resp_chan = m_resp_id.group(1) if m_resp_id else ""
                inq_req_idx = idx
                for prev_i in range(idx - 1, max(-1, idx - 101), -1):
                    p_line = self.lines[prev_i]
                    if not self._same_channel(p_line, resp_chan):
                        continue
                    if ("PAY Request" in p_line or "SmsPayRequest" in p_line) and (
                        "/PAYTRANCODE=6" in p_line or "/PAYTRANCODE=1" in p_line or "/PRN=TRS_POS_Bank_eWIC_Inquiry" in p_line
                    ):
                        inq_req_idx = prev_i
                        break

                if inq_req_idx in referenced_inquiry_lines or idx in referenced_inquiry_lines:
                    continue

                inq_cycle = self._build_standalone_inquiry_cycle(idx, inq_req_idx)
                if inq_cycle:
                    if norm_target is not None:
                        matches = False
                        for cid in (inq_cycle.invoice_id, inq_cycle.sequence_no, inq_cycle.auth_id):
                            if cid:
                                norm_cid = str(int(cid)) if cid.isdigit() else cid
                                if norm_cid == norm_target:
                                    matches = True
                                    break
                        if not matches:
                            continue

                    cycles.append(inq_cycle)
                    referenced_inquiry_lines.add(inq_req_idx)
                    referenced_inquiry_lines.add(idx)

        cycles.sort(key=lambda c: c.settlement_line or c.inquiry_line)

        # 4. Link VOID / REVERSAL records back to preceding committed purchases
        for idx_v, v_cyc in enumerate(cycles):
            if not v_cyc.is_void or v_cyc.is_inquiry_only:
                continue
            for idx_o in range(idx_v - 1, -1, -1):
                orig = cycles[idx_o]
                if orig.is_inquiry_only or orig.is_unsuccessful or orig.is_void or orig.is_reversed:
                    continue
                if orig.invoice_id == v_cyc.invoice_id or (
                    v_cyc.wic_amount > 0
                    and abs(orig.wic_amount - v_cyc.wic_amount) < 0.01
                    and orig.terminal_id == v_cyc.terminal_id
                    and orig.card_track
                    and orig.card_track == v_cyc.card_track
                ):
                    orig.is_reversed = True
                    v_cyc.reversed_invoice_ref = f"Invoice #{orig.invoice_id} (Line {orig.settlement_line})"
                    break

        analyze_card_continuity(cycles)
        return cycles

    def _populate_status_fields(
        self,
        cycle: EWICTransactionCycle,
        resp_line: str,
        is_local_hint: bool = False,
    ) -> None:
        m_rc = _RCODE_RE.search(resp_line)
        if m_rc:
            cycle.response_code = m_rc.group(1)

        m_hc = _HOSTCODE_RE.search(resp_line)
        if m_hc:
            cycle.host_code = m_hc.group(1)

        m_tm = _TRANMODE_RE.search(resp_line)
        if m_tm:
            cycle.tran_mode = m_tm.group(1)

        m_xch = _XCH_RE.search(resp_line)
        if m_xch:
            cycle.exchange_type = m_xch.group(1)

        m_tend = _TEND_AMNT_RE.search(resp_line)
        if m_tend:
            try:
                cycle.tend_amount = float(m_tend.group(1))
            except ValueError:
                pass

        disp_upper = cycle.auth_display.upper()
        rc_upper = cycle.response_code.upper()
        if cycle.tran_mode.upper() == "V" or cycle.exchange_type.upper() == "PAYVOID" or "REVERSAL" in disp_upper:
            cycle.is_void = True
            cycle.status = "VOID / REVERSAL"
        elif rc_upper == "CA" or "CANCEL" in disp_upper:
            cycle.is_cancelled = True
            cycle.status = "CANCELLED"
            cycle.wic_amount = 0.0
        elif rc_upper == "NR" or "OFFLINE" in disp_upper:
            cycle.is_offline = True
            cycle.status = "OFFLINE"
            cycle.wic_amount = 0.0
        elif (
            (rc_upper and rc_upper not in ("00", "0", "000", "10", "AP"))
            or "DECLINE" in disp_upper
            or "!D" in disp_upper
        ):
            cycle.is_declined = True
            cycle.status = "DECLINED"
            cycle.wic_amount = 0.0
        elif "SAF" in disp_upper:
            cycle.is_saf = True
            cycle.status = "SAF APPROVAL"
        elif "PROCESSED LOCALLY" in disp_upper or (is_local_hint and cycle.wic_amount == 0.0):
            cycle.is_local_approval = True
            cycle.status = "LOCAL APPROVAL"
        elif (
            rc_upper == "10"
            or (
                cycle.tend_amount is not None
                and cycle.org_amount > 0
                and 0.0 < cycle.tend_amount < cycle.org_amount
            )
        ):
            cycle.is_partial = True
            cycle.status = "PARTIAL"
            if cycle.tend_amount is not None and cycle.tend_amount > 0.0:
                cycle.wic_amount = cycle.tend_amount
        else:
            cycle.status = "APPROVED"

    def _build_standalone_inquiry_cycle(self, resp_idx: int, req_idx: int) -> Optional[EWICTransactionCycle]:
        """Construct an EWICTransactionCycle for a standalone WIC balance inquiry."""
        resp_line = self.lines[resp_idx]

        m_seq = _SEQ_RE.search(resp_line)
        seq_no = m_seq.group(1).strip("'\" ") if m_seq else ""

        m_auth = _AUTH_RE.search(resp_line)
        auth_id = m_auth.group(1).strip("'\" ") if m_auth else ""

        inv_id = seq_no or auth_id or f"Inq-{resp_idx + 1}"

        cycle = EWICTransactionCycle(inv_id)
        cycle.is_inquiry_only = True
        cycle.settlement_line = resp_idx + 1
        cycle.inquiry_line = req_idx + 1
        cycle.bank_name = self.bank_name
        cycle.log_version = self.log_version
        cycle.sequence_no = seq_no
        cycle.auth_id = auth_id

        m_id = _LOG_ID_RE.search(resp_line)
        if m_id:
            cycle.log_channel_id = m_id.group(1)

        m_state = _STATE_TOKEN_RE.search(resp_line)
        if m_state:
            cycle.state = m_state.group(1)

        m_term = _TERM_RE.search(resp_line)
        if m_term:
            cycle.terminal_id = m_term.group(1)

        m_store = _STORE_RE.search(resp_line)
        if m_store:
            cycle.store_id = m_store.group(1)

        m_oper = _OPER_RE.search(resp_line)
        if m_oper:
            cycle.operator_id = m_oper.group(1)

        m_disp = _DISPLAY_RE.search(resp_line)
        if m_disp:
            cycle.auth_display = (m_disp.group(1) or m_disp.group(2) or m_disp.group(3) or "").strip("'\" ")

        m_pdate = _PAYDATE_RE.search(resp_line) or _PAYDATE_RE.search(self.lines[req_idx])
        if m_pdate:
            cycle.pay_date = m_pdate.group(1)

        self._populate_status_fields(cycle, resp_line)

        bal_line_idx = None
        for b_i in range(max(0, req_idx - 10), min(len(self.lines), resp_idx + 25)):
            b_line = self.lines[b_i]
            if not self._same_channel(b_line, cycle.log_channel_id):
                continue
            if is_ewic_balance_line(b_line):
                bals, exp, st = parse_tlv_string(b_line, cycle.state or self.default_state, self.state_prefix_map)
                if bals:
                    cycle.inquiry_balances = bals
                    cycle.settled_balances = dict(bals)
                    bal_line_idx = b_i
                if exp:
                    cycle.exp_date = exp
                if st and not cycle.state:
                    cycle.state = st
                if bals:
                    break

        if not cycle.state:
            cycle.state = self.default_state

        if not cycle.inquiry_balances:
            return None

        is_v4 = self.log_version == "V4"
        t_req = "cap:PAY Request" if is_v4 else 'cap="PAY Request"'
        t_resp = "cap:PAY Response" if is_v4 else 'cap="PAY Response"'
        t_bal = "cap:E-WIC (BALANCE)" if is_v4 else 'cap="E-WIC (BALANCE)"'

        req_line = self.lines[req_idx]
        inq_tc = "6" if "/PAYTRANCODE=6" in req_line else ("1" if "/PAYTRANCODE=1" in req_line else "eWIC_Inquiry")
        cycle.events.append(LogEventRecord(
            line_no=req_idx + 1,
            timestamp=extract_timestamp(req_line),
            event_type="Inquiry Request",
            summary=f"PAY Request (/PAYTRANCODE={inq_tc}, Term {cycle.terminal_id or 'N/A'}, Store {cycle.store_id or 'N/A'})",
            raw_tag=t_req,
        ))

        if bal_line_idx is not None:
            bal_line = self.lines[bal_line_idx]
            cycle.events.append(LogEventRecord(
                line_no=bal_line_idx + 1,
                timestamp=extract_timestamp(bal_line),
                event_type="Initial Balances",
                summary=f"E-WIC Balance Record ({len(cycle.inquiry_balances)} categories loaded, Exp: {cycle.exp_date or 'N/A'})",
                raw_tag=t_bal,
            ))

        cycle.events.append(LogEventRecord(
            line_no=resp_idx + 1,
            timestamp=extract_timestamp(resp_line),
            event_type="Inquiry Response",
            summary=f"PAY Response ({cycle.auth_display or cycle.status}, Auth: {cycle.auth_id or 'N/A'}, Seq: {cycle.sequence_no or 'N/A'})",
            raw_tag=t_resp,
        ))

        cycle.events.sort(key=lambda ev: ev.line_no)
        return cycle

    def _correlate_cycle(
        self,
        set_resp_idx: int,
        inv_id: str,
        processed_inquiry_lines: Optional[Set[int]] = None,
    ) -> Optional[EWICTransactionCycle]:
        """Correlate a single transaction cycle starting from settlement response."""
        cycle = EWICTransactionCycle(inv_id)
        cycle.settlement_line = set_resp_idx + 1
        cycle.bank_name = self.bank_name
        cycle.log_version = self.log_version
        claimed_inqs = processed_inquiry_lines if processed_inquiry_lines is not None else set()

        set_resp_line = self.lines[set_resp_idx]
        cycle.has_f1032 = "/F1032=" in set_resp_line

        m_id = _LOG_ID_RE.search(set_resp_line)
        if m_id:
            cycle.log_channel_id = m_id.group(1)

        m_state = _STATE_TOKEN_RE.search(set_resp_line)
        if m_state:
            cycle.state = m_state.group(1)

        m_term = _TERM_RE.search(set_resp_line)
        if m_term:
            cycle.terminal_id = m_term.group(1)

        m_store = _STORE_RE.search(set_resp_line)
        if m_store:
            cycle.store_id = m_store.group(1)

        m_oper = _OPER_RE.search(set_resp_line)
        if m_oper:
            cycle.operator_id = m_oper.group(1)

        m_auth = _AUTH_RE.search(set_resp_line)
        if m_auth:
            cycle.auth_id = m_auth.group(1).strip("'\" ")
        else:
            for near_i in range(max(0, set_resp_idx - 30), min(len(self.lines), set_resp_idx + 10)):
                m_auth_near = _AUTH_NEAR_RE.search(self.lines[near_i])
                if m_auth_near:
                    cycle.auth_id = m_auth_near.group(1).strip("'\" ")
                    break

        m_disp = _DISPLAY_RE.search(set_resp_line)
        if m_disp:
            cycle.auth_display = (m_disp.group(1) or m_disp.group(2) or m_disp.group(3) or "").strip("'\" ")

        m_preauth = _PREAUTH_RE.search(set_resp_line)
        if m_preauth:
            raw_p = (m_preauth.group(1) or m_preauth.group(2) or m_preauth.group(3) or "").strip("'\" ")
            auth_id, inq_seq = clean_preauth_tokens(raw_p)
            cycle.preauth_id = auth_id
            cycle.inquiry_sequence_no = inq_seq

        m_seq = _SEQ_RE.search(set_resp_line)
        if m_seq:
            cycle.sequence_no = m_seq.group(1)

        m_amnt = _AMNT_RE.search(set_resp_line)
        if m_amnt:
            try:
                cycle.wic_amount = float(m_amnt.group(1))
            except ValueError:
                pass

        m_org = _ORG_AMNT_RE.search(set_resp_line)
        if m_org:
            try:
                cycle.org_amount = float(m_org.group(1))
            except ValueError:
                pass

        m_cn = _CN_RE.search(set_resp_line)
        if m_cn:
            cycle.client_tokens.append(m_cn.group(1))

        m_trk = _TRACK_RE.search(set_resp_line)
        if m_trk:
            cycle.card_track = m_trk.group(1)

        m_pdate = _PAYDATE_RE.search(set_resp_line)
        if m_pdate:
            cycle.pay_date = m_pdate.group(1)

        self._populate_status_fields(cycle, set_resp_line)

        # 1. Look back up to 250 lines (nearest-first) for settlement request details
        set_req_idx = set_resp_idx
        for prev_i in range(set_resp_idx - 1, max(-1, set_resp_idx - 251), -1):
            line = self.lines[prev_i]
            if not self._same_channel(line, cycle.log_channel_id):
                continue
            if ("PAY Request" in line or "SmsPayRequest" in line) and "/PAYTRANCODE=2" in line:
                m_inv_req = _INV_RE.search(line)
                if m_inv_req and str(int(m_inv_req.group(1))) != cycle.invoice_id:
                    continue
                m_cn_req = _CN_RE.search(line)
                if m_cn_req and cycle.client_tokens and m_cn_req.group(1) not in cycle.client_tokens:
                    continue
                set_req_idx = prev_i
                if m_cn_req and m_cn_req.group(1) not in cycle.client_tokens:
                    cycle.client_tokens.append(m_cn_req.group(1))
                if not cycle.card_track:
                    m_trk_req = _TRACK_RE.search(line)
                    if m_trk_req:
                        cycle.card_track = m_trk_req.group(1)
                if not cycle.pay_date:
                    m_pd_req = _PAYDATE_RE.search(line)
                    if m_pd_req:
                        cycle.pay_date = m_pd_req.group(1)
                break

        # Detect local $0 approval hints & transaction-level WIC discount inside settlement window
        is_local_hint = False
        hint_start = set_req_idx if set_req_idx < set_resp_idx else max(0, set_resp_idx - 35)
        for h_i in range(hint_start, set_resp_idx + 1):
            h_line = self.lines[h_i]
            if not self._same_channel(h_line, cycle.log_channel_id):
                continue
            if "Local approval" in h_line or "approved locally as 0" in h_line:
                is_local_hint = True
            if cycle.discount_amount == 0.0:
                m_disc = _WIC_DISCOUNT_RE.search(h_line)
                if m_disc:
                    cycle.discount_amount = int(m_disc.group(1)) / 100.0
        if is_local_hint:
            self._populate_status_fields(cycle, set_resp_line, is_local_hint=True)

        # 2. Scan for settled balance & PS047 purchase adjustments within this settlement window
        settled_bal_idx = None
        bal_start = set_req_idx if set_req_idx < set_resp_idx else max(0, set_resp_idx - 8)
        bal_end = min(len(self.lines), set_resp_idx + 12)
        for b_i in range(bal_start, bal_end):
            line = self.lines[b_i]
            if not self._same_channel(line, cycle.log_channel_id):
                continue
            if b_i > set_resp_idx and ("PAY Request" in line or "PAY Response" in line):
                break
            if b_i < set_resp_idx and set_req_idx == set_resp_idx and ("PAY Request" in line or "PAY Response" in line):
                # Do not cross prior transaction boundary
                if "/CN=" in line and cycle.client_tokens:
                    m_b_cn = _CN_RE.search(line)
                    if m_b_cn and m_b_cn.group(1) not in cycle.client_tokens:
                        continue
            if cycle.client_tokens:
                m_b_cn = _CN_RE.search(line)
                if m_b_cn and m_b_cn.group(1) not in cycle.client_tokens:
                    continue
            if not cycle.ps_adjustments and "PS04747E" in line:
                parsed_ps = [ps for ps in parse_ps_tags(line) if ps.tag_type == "PS047"]
                if parsed_ps:
                    cycle.ps_adjustments = parsed_ps
            if is_ewic_balance_line(line):
                bals, exp, st = parse_tlv_string(line, cycle.state or self.default_state, self.state_prefix_map)
                if bals:
                    cycle.settled_balances = bals
                    settled_bal_idx = b_i
                if exp:
                    cycle.exp_date = exp
                if st and not cycle.state:
                    cycle.state = st

        # 3. Correlate backward to find Inquiry (/PAYTRANCODE=1 or 6)
        start_lookback = max(0, set_req_idx - self.lookback_limit)
        inquiry_idx = None
        inq_bal_idx = None
        inq_resp_idx = None
        inq_trancode = "1"
        inq_resp_summary = "APPROVED"

        for rev_i in range(set_req_idx - 1, start_lookback - 1, -1):
            if rev_i in claimed_inqs:
                continue
            line = self.lines[rev_i]
            if not self._same_channel(line, cycle.log_channel_id):
                continue

            # Stop before reaching past an earlier committed settlement for the same token/invoice
            if self._is_committed_settlement_line(line):
                m_prev_cn = _CN_RE.search(line)
                m_prev_inv = _INV_RE.search(line)
                same_cn = bool(m_prev_cn and m_prev_cn.group(1) in cycle.client_tokens)
                same_inv = bool(m_prev_inv and str(int(m_prev_inv.group(1))) == cycle.invoice_id)
                if same_cn or same_inv:
                    break

            if ("PAY Request" in line or "SmsPayRequest" in line) and (
                "/PAYTRANCODE=1" in line or "/PAYTRANCODE=6" in line
            ):
                m_cn_inq = _CN_RE.search(line)
                cn_match = bool(m_cn_inq and m_cn_inq.group(1) in cycle.client_tokens)
                m_trk_inq = _TRACK_RE.search(line)
                trk_inq = m_trk_inq.group(1) if m_trk_inq else ""

                # If CN does not match and both tracks expose conflicting digits, skip
                if (
                    not cn_match
                    and trk_inq
                    and cycle.card_track
                    and any(ch.isdigit() for ch in trk_inq)
                    and any(ch.isdigit() for ch in cycle.card_track)
                    and trk_inq != cycle.card_track
                ):
                    continue

                is_match = cn_match

                if not is_match and trk_inq and cycle.card_track and trk_inq == cycle.card_track:
                    is_match = True

                if not is_match and cycle.terminal_id:
                    m_term_inq = _TERM_RE.search(line)
                    if m_term_inq and m_term_inq.group(1) == cycle.terminal_id:
                        is_match = True

                if is_match:
                    inquiry_idx = rev_i
                    cycle.inquiry_line = rev_i + 1
                    inq_trancode = "6" if "/PAYTRANCODE=6" in line else "1"
                    for fwd_i in range(inquiry_idx, min(len(self.lines), inquiry_idx + 80)):
                        fwd_line = self.lines[fwd_i]
                        if not self._same_channel(fwd_line, cycle.log_channel_id):
                            continue
                        if fwd_i > inquiry_idx + 1 and ("PAY Request" in fwd_line or "SmsPayRequest" in fwd_line) and "/PAYTRANCODE=2" in fwd_line:
                            break
                        if is_ewic_balance_line(fwd_line):
                            bals, exp, st = parse_tlv_string(
                                fwd_line, cycle.state or self.default_state, self.state_prefix_map
                            )
                            if bals:
                                cycle.inquiry_balances = bals
                                inq_bal_idx = fwd_i
                            if exp and not cycle.exp_date:
                                cycle.exp_date = exp
                            if st and not cycle.state:
                                cycle.state = st
                            if bals:
                                break

                    for inq_r_i in range(inquiry_idx + 1, min(len(self.lines), inquiry_idx + 80)):
                        inq_r_line = self.lines[inq_r_i]
                        if not self._same_channel(inq_r_line, cycle.log_channel_id):
                            continue
                        if "PAY Response" in inq_r_line and (
                            "/PAYTRANCODE=1" in inq_r_line
                            or "/PAYTRANCODE=6" in inq_r_line
                            or "/PAYPREAUTHID=" in inq_r_line
                            or ("/AUTHID=" in inq_r_line and "/PAYTRANCODE=2" not in inq_r_line)
                        ):
                            inq_resp_idx = inq_r_i
                            m_inq_disp = _DISPLAY_RE.search(inq_r_line)
                            if m_inq_disp:
                                disp_val = (m_inq_disp.group(1) or m_inq_disp.group(2) or m_inq_disp.group(3) or "").strip("'\" ")
                                if disp_val:
                                    inq_resp_summary = disp_val
                            break
                    break

        if not cycle.state:
            cycle.state = self.default_state

        # 4. Scan for XML line items across the active settlement pass (fallback if no distinct request line)
        discovered_items: Dict[int, EWICLineItem] = {}

        def _collect_items(scan_start: int, scan_end: int) -> None:
            for item_i in range(scan_start, scan_end):
                line = self.lines[item_i]
                if "Xml line item" not in line:
                    continue
                if not self._same_channel(line, cycle.log_channel_id):
                    continue
                if cycle.client_tokens:
                    m_item_cn = _CN_RE.search(line)
                    if m_item_cn and m_item_cn.group(1) not in cycle.client_tokens:
                        continue

                m_line = _ITEM_LINE_RE.search(line)
                m_upc = _ITEM_UPC_RE.search(line)
                m_qty = _ITEM_QTY_RE.search(line)
                m_price = _ITEM_PRICE_RE.search(line)

                if m_line and m_upc:
                    line_no = int(m_line.group(1))
                    upc = m_upc.group(1)
                    qty = _parse_pos_float(m_qty.group(1) if m_qty else None, 1.0)
                    price = _parse_pos_float(m_price.group(1) if m_price else None, 0.0)
                    existing = discovered_items.get(line_no)
                    if existing is None or (existing.upc, existing.qty, existing.price) != (upc, qty, price):
                        discovered_items[line_no] = EWICLineItem(line_no, upc, qty, price, log_line=item_i + 1)

        items_end = min(len(self.lines), set_resp_idx + 15)
        if set_req_idx < set_resp_idx:
            _collect_items(set_req_idx, items_end)
        elif not cycle.is_void:
            fallback_start = inquiry_idx if inquiry_idx is not None else start_lookback
            _collect_items(fallback_start, items_end)

        cycle.items = [discovered_items[k] for k in sorted(discovered_items.keys())]

        # 5. Build chronological event trace
        is_v4 = self.log_version == "V4"
        t_req = "cap:PAY Request" if is_v4 else 'cap="PAY Request"'
        t_resp = "cap:PAY Response" if is_v4 else 'cap="PAY Response"'
        t_bal = "cap:E-WIC (BALANCE)" if is_v4 else 'cap="E-WIC (BALANCE)"'
        t_item = "cap:Xml line item" if is_v4 else 'cap="Xml line item"'

        if inquiry_idx is not None:
            inq_line = self.lines[inquiry_idx]
            cycle.events.append(LogEventRecord(
                line_no=inquiry_idx + 1,
                timestamp=extract_timestamp(inq_line),
                event_type="Inquiry Request",
                summary=f"PAY Request (/PAYTRANCODE={inq_trancode}, Term {cycle.terminal_id or 'N/A'}, Store {cycle.store_id or 'N/A'})",
                raw_tag=t_req,
            ))

        if inq_bal_idx is not None:
            inq_b_line = self.lines[inq_bal_idx]
            cycle.events.append(LogEventRecord(
                line_no=inq_bal_idx + 1,
                timestamp=extract_timestamp(inq_b_line),
                event_type="Initial Balances",
                summary=f"E-WIC Balance Record ({len(cycle.inquiry_balances)} categories loaded, Exp: {cycle.exp_date or 'N/A'})",
                raw_tag=t_bal,
            ))

        if inq_resp_idx is not None:
            inq_r_line = self.lines[inq_resp_idx]
            cycle.events.append(LogEventRecord(
                line_no=inq_resp_idx + 1,
                timestamp=extract_timestamp(inq_r_line),
                event_type="Inquiry Response",
                summary=f"PAY Response ({inq_resp_summary}, Pre-Auth: {cycle.preauth_id or 'N/A'}, Seq: {cycle.inquiry_sequence_no or 'N/A'})",
                raw_tag=t_resp,
            ))

        for item in cycle.items:
            item_line_idx = item.log_line - 1
            item_line_str = self.lines[item_line_idx] if 0 <= item_line_idx < len(self.lines) else ""
            cycle.events.append(LogEventRecord(
                line_no=item.log_line,
                timestamp=extract_timestamp(item_line_str),
                event_type=f"Basket Item #{item.line_no}",
                summary=f"Xml line item (UPC {item.upc}, Shelf ${item.extended_price:,.2f})",
                raw_tag=t_item,
            ))

        if set_req_idx != set_resp_idx:
            set_r_line = self.lines[set_req_idx]
            cycle.events.append(LogEventRecord(
                line_no=set_req_idx + 1,
                timestamp=extract_timestamp(set_r_line),
                event_type="Settlement Request",
                summary=f"PAY Request (/PAYTRANCODE=2, Inv #{cycle.invoice_id}, Amnt: ${cycle.wic_amount:,.2f})",
                raw_tag=t_req,
            ))

        if settled_bal_idx is not None:
            set_b_line = self.lines[settled_bal_idx]
            cycle.events.append(LogEventRecord(
                line_no=settled_bal_idx + 1,
                timestamp=extract_timestamp(set_b_line),
                event_type="Settled Balances",
                summary=f"E-WIC Balance Record ({len(cycle.settled_balances)} categories updated)",
                raw_tag=t_bal,
            ))

        cycle.events.append(LogEventRecord(
            line_no=set_resp_idx + 1,
            timestamp=extract_timestamp(set_resp_line),
            event_type="Settlement Response",
            summary=f"PAY Response ({cycle.auth_display or cycle.status}, Auth: {cycle.auth_id or 'N/A'}, Seq: {cycle.sequence_no or 'N/A'}, Paid: ${cycle.wic_amount:,.2f})",
            raw_tag=t_resp,
        ))

        cycle.events.sort(key=lambda ev: ev.line_no)
        return cycle


def render_markdown_report(
    cycles: List[EWICTransactionCycle],
    log_path: str = "Buffer",
    apl_name: Optional[str] = None,
    show_zeros: bool = True,
    highlight_deductions: bool = True,
    bank_name: Optional[str] = None,
    sanity_check_mode: str = "variance_only",
    active_filter_label: str = "",
) -> Tuple[str, str]:
    """Generate Markdown audit report and clean copyable table string."""
    if not cycles:
        return ("# E-WIC Audit Report\n\nNo E-WIC transactions discovered in log.", "")

    full_lines: List[str] = []
    clipboard_tables: List[str] = []

    file_display = os.path.basename(log_path) if log_path else "Active Buffer"
    apl_display = apl_name if apl_name else "Standard USDA Fallback"
    m_fdate = _FILENAME_DATE_RE.search(file_display)
    file_ref_date = m_fdate.group(1) if m_fdate else ""

    detected_bank = bank_name or cycles[0].bank_name or "Generic"
    detected_ver = cycles[0].log_version if cycles else "V3"

    title = (
        f"# {detected_bank} E-WIC Transaction Audit Report"
        if detected_bank != "Generic"
        else "# E-WIC Transaction Audit Report"
    )

    full_lines.append(title)
    full_lines.append("")
    full_lines.append(f"- **Log File**: `{_esc_md(file_display)}`")
    full_lines.append(f"- **Bank / Processor**: `{_esc_md(detected_bank)}`")
    full_lines.append(f"- **Log Format**: `{_esc_md(detected_ver)}`")
    full_lines.append(f"- **APL Reference**: `{_esc_md(apl_display)}`")
    full_lines.append(f"- **Transactions Found**: {len(cycles)}")
    if active_filter_label:
        full_lines.append(f"- **Active Filter**: `{_esc_md(active_filter_label)}`")
    full_lines.append("")

    cycle_exp_warnings: Dict[int, str] = {}
    for idx_w, cyc in enumerate(cycles):
        w = cyc.expiration_warning or _compute_expiration_warning(cyc.exp_date, cyc.pay_date or file_ref_date)
        if w:
            cycle_exp_warnings[idx_w] = w

    cont_warnings = analyze_card_continuity(cycles)

    if len(cycles) > 1:
        approved_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "APPROVED")
        partial_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "PARTIAL")
        saf_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "SAF APPROVAL")
        local_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "LOCAL APPROVAL")
        declined_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "DECLINED")
        cancelled_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "CANCELLED")
        offline_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "OFFLINE")
        void_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.is_void)
        inq_cnt = sum(1 for c in cycles if c.is_inquiry_only)

        gross_settled = sum(
            c.wic_amount for c in cycles
            if not c.is_inquiry_only and not c.is_unsuccessful and not c.is_void
        )
        reversed_total = sum(
            c.wic_amount for c in cycles
            if not c.is_inquiry_only and c.is_reversed
        )
        net_settled = round(gross_settled - reversed_total, 2)
        total_nte = sum(c.nte_savings for c in cycles if not c.is_reversed)
        total_disc = sum(c.discount_amount for c in cycles if not c.is_inquiry_only and not c.is_unsuccessful and not c.is_void and not c.is_reversed)

        bd_parts = [f"Approved: `{approved_cnt}`", f"Partial: `{partial_cnt}`"]
        if saf_cnt:
            bd_parts.append(f"SAF: `{saf_cnt}`")
        if local_cnt:
            bd_parts.append(f"Local ($0): `{local_cnt}`")
        bd_parts.append(f"Declined: `{declined_cnt}`")
        if cancelled_cnt:
            bd_parts.append(f"Cancelled: `{cancelled_cnt}`")
        if offline_cnt:
            bd_parts.append(f"Offline: `{offline_cnt}`")
        bd_parts.extend([f"Void/Reversal: `{void_cnt}`", f"Balance Inquiries: `{inq_cnt}`"])

        full_lines.append("## Executive Summary")
        full_lines.append("")
        full_lines.append("- **Breakdown**: " + " | ".join(bd_parts))
        if reversed_total > 0:
            full_lines.append(
                f"- **Gross WIC Settled**: `${gross_settled:,.2f}` | "
                f"**Reversed**: `-${reversed_total:,.2f}` | "
                f"**Net WIC Settled**: `${net_settled:,.2f}`"
            )
        else:
            full_lines.append(f"- **Total WIC Settled**: `${gross_settled:,.2f}`")
        if total_nte > 0:
            full_lines.append(f"- **Total NTE Savings**: `${total_nte:,.2f}`")
        if total_disc > 0:
            full_lines.append(f"- **Total Store / Coupon Discounts**: `${total_disc:,.2f}`")
        if cycle_exp_warnings:
            full_lines.append(f"- **Expiration Warnings**: `{len(cycle_exp_warnings)}` transaction(s) with expired or near-expiring benefits")
        if cont_warnings:
            full_lines.append(
                f"- **Card Continuity Warnings**: `{len(cont_warnings)}` balance gap(s) detected across repeated card usage"
            )
        recon_warns = sum(1 for c in cycles if (c.reconciliation_check or {}).get("status") == "VARIANCE")
        if recon_warns:
            full_lines.append(
                f"- **Reconciliation Variances**: `{recon_warns}` transaction(s) with basket-to-paid variance > $0.01"
            )
        full_lines.append("")

        if cont_warnings:
            full_lines.append("### Card Continuity Warnings")
            full_lines.append("")
            full_lines.append("| Invoice / Seq | Card Digits | Prior Transaction | Balance Drift Detected |")
            full_lines.append("| :--- | :---: | :--- | :--- |")
            for cw in cont_warnings:
                tx_ref = f"#{cw['invoice_id']}" if cw["invoice_id"] else f"Line {cw['line']}"
                full_lines.append(
                    f"| `{_esc_md(tx_ref)}` | `*{_esc_md(cw['card_fp'][-4:])}` | {_esc_md(cw['prior_ref'])} | {_esc_md(cw['diff_summary'])} |"
                )
            full_lines.append("")

        # Failure & Decline Breakdown rollup
        failed_cycles = [c for c in cycles if c.is_unsuccessful]
        if failed_cycles:
            fail_groups: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
            for fc in failed_cycles:
                raw_disp = fc.auth_display or describe_response_code(fc.host_code, is_host=True) or describe_response_code(fc.response_code, is_host=False) or fc.status
                norm_disp = _DIGITS_4_PLUS_RE.sub("<#>", raw_disp).strip()
                gkey = (fc.status, fc.response_code or "N/A", fc.host_code or "N/A", norm_disp)
                grp = fail_groups.setdefault(gkey, {"count": 0, "terms": set(), "lines": []})
                grp["count"] += 1
                if fc.terminal_id:
                    grp["terms"].add(fc.terminal_id)
                if fc.settlement_line:
                    grp["lines"].append(str(fc.settlement_line))

            full_lines.append("### Failure & Decline Breakdown")
            full_lines.append("")
            full_lines.append("| Status | RCode | Host | Reason / Display | Count | Terminals | Sample Lines |")
            full_lines.append("| :--- | :---: | :---: | :--- | :---: | :--- | :--- |")
            for (st, rc, hc, disp_s), grp in sorted(fail_groups.items(), key=lambda kv: (-kv[1]["count"], kv[0])):
                terms_s = ", ".join(sorted(grp["terms"])) if grp["terms"] else "N/A"
                lines_s = ", ".join(f"`{ln}`" for ln in grp["lines"][:4])
                if len(grp["lines"]) > 4:
                    lines_s += f" (+{len(grp['lines']) - 4})"
                full_lines.append(
                    f"| `{_esc_md(st)}` | `{_esc_md(rc)}` | `{_esc_md(hc)}` | {_esc_md(disp_s)} | {grp['count']} | {_esc_md(terms_s)} | {lines_s or 'N/A'} |"
                )
            full_lines.append("")

        # Top NTE-Reduced Items rollup
        nte_items: Dict[str, Dict[str, Any]] = {}
        for c in cycles:
            if c.is_inquiry_only or c.is_unsuccessful or c.is_void or c.is_reversed:
                continue
            for it in c.items:
                if it.nte_reduction > 0:
                    ent = nte_items.setdefault(it.upc, {
                        "desc": it.description or f"UPC {it.upc}",
                        "count": 0,
                        "shelf_sum": 0.0,
                        "cap_sum": 0.0,
                        "savings": 0.0,
                    })
                    ent["count"] += 1
                    ent["shelf_sum"] += it.price
                    ent["cap_sum"] += (it.nte_unit_price if it.nte_unit_price is not None else it.price)
                    ent["savings"] += it.nte_reduction

        if nte_items:
            full_lines.append("### Top NTE-Reduced Items")
            full_lines.append("")
            full_lines.append("| UPC / PLU | Description | Adjustments | Avg Shelf | Avg NTE Cap | Total NTE Savings |")
            full_lines.append("| :--- | :--- | :---: | :---: | :---: | :---: |")
            for upc_k, ent in sorted(nte_items.items(), key=lambda kv: (-kv[1]["savings"], kv[0]))[:15]:
                cnt = ent["count"]
                avg_shelf = ent["shelf_sum"] / cnt
                avg_cap = ent["cap_sum"] / cnt
                full_lines.append(
                    f"| `{_esc_md(upc_k)}` | {_esc_md(ent['desc'])} | {cnt} | ${avg_shelf:,.2f} | ${avg_cap:,.2f} | **${ent['savings']:,.2f}** |"
                )
            full_lines.append("")

    for idx, cycle in enumerate(cycles):
        full_lines.append("---")
        if cycle.is_inquiry_only:
            tx_title = f"## Transaction {idx + 1}: Balance Inquiry (Seq: {cycle.sequence_no or cycle.invoice_id} | Auth: {cycle.auth_id or 'APPROVED'})"
        elif cycle.has_f1032:
            tx_title = f"## Transaction {idx + 1}: Invoice #{cycle.invoice_id} (F1032: {cycle.invoice_id})"
        else:
            tx_title = f"## Transaction {idx + 1}: Invoice #{cycle.invoice_id}"
        full_lines.append(tx_title)
        full_lines.append("")
        if cycle.is_inquiry_only:
            full_lines.append("- **Transaction Type**: `Balance Inquiry (No Basket Items)`")
        status_line = f"- **Status**: `{cycle.status}`"
        if cycle.is_reversed:
            status_line += " *(Reversed by subsequent Void)*"
        elif cycle.reversed_invoice_ref:
            status_line += f" *(Reverses {_esc_md(cycle.reversed_invoice_ref)})*"
        full_lines.append(status_line)
        full_lines.append(f"- **State / Schema**: `{_esc_md(cycle.state)}`")
        full_lines.append(f"- **Terminal / Store**: Term `{_esc_md(cycle.terminal_id or 'N/A')}` | Store `{_esc_md(cycle.store_id or 'N/A')}`")
        full_lines.append(f"- **Benefit Expiration Date**: `{_esc_md(cycle.exp_date or 'N/A')}`")
        if idx in cycle_exp_warnings:
            full_lines.append(f"- **Expiration Warning**: {_esc_md(cycle_exp_warnings[idx])}")

        if cycle.is_inquiry_only:
            full_lines.append(f"- **Authorization**: `{_esc_md(cycle.auth_id or 'N/A')}` (`{_esc_md(cycle.auth_display or cycle.status)}`)")
            full_lines.append(f"- **Sequence Number**: `{_esc_md(cycle.sequence_no or 'N/A')}`")
            full_lines.append("- **Total WIC Paid Amount**: `$0.00 (Inquiry)`")
        else:
            full_lines.append(f"- **Settlement Authorization**: `{_esc_md(cycle.auth_id or 'N/A')}` (`{_esc_md(cycle.auth_display or cycle.status)}`)")
            if cycle.response_code or cycle.host_code:
                rc_desc = describe_response_code(cycle.response_code, is_host=False)
                hc_desc = describe_response_code(cycle.host_code, is_host=True)
                rc_part = f"`{_esc_md(cycle.response_code or 'N/A')}`" + (f" ({_esc_md(rc_desc)})" if rc_desc else "")
                hc_part = f"`{_esc_md(cycle.host_code or 'N/A')}`" + (f" ({_esc_md(hc_desc)})" if hc_desc else "")
                full_lines.append(f"- **Response / Host Code**: {rc_part} / {hc_part}")

            if cycle.preauth_id:
                pre_str = f"`{_esc_md(cycle.preauth_id)}` / `{_esc_md(cycle.sequence_no or 'N/A')}`"
                if cycle.inquiry_sequence_no and cycle.inquiry_sequence_no != cycle.sequence_no:
                    pre_str += f" (Inq Seq: `{_esc_md(cycle.inquiry_sequence_no)}`)"
                full_lines.append(f"- **Pre-Auth ID / Sequence**: {pre_str}")

            full_lines.append(f"- **Total WIC Paid Amount**: `${cycle.wic_amount:,.2f}`")
            if cycle.nte_savings > 0:
                full_lines.append(f"- **NTE Price Savings**: `${cycle.nte_savings:,.2f}`")
            if cycle.discount_amount > 0:
                full_lines.append(f"- **Store / Coupon Discount**: `${cycle.discount_amount:,.2f}`")
            if cycle.discrepancy_note:
                full_lines.append(f"- **Discrepancy Warning**: {_esc_md(cycle.discrepancy_note)}")
            if cycle.continuity_note:
                full_lines.append(f"- **Continuity Warning**: {_esc_md(cycle.continuity_note)}")
            rc = cycle.reconciliation_check or {}
            rc_st = rc.get("status", "")
            if rc_st == "VARIANCE":
                v_amt = rc.get("variance", 0.0)
                v_sign = "+" if v_amt > 0 else "-"
                full_lines.append(
                    "- **Reconciliation Warning**: "
                    f"Basket (${rc.get('basket_extended', 0.0):,.2f}) - Discounts (${rc.get('discount_amount', 0.0):,.2f}) "
                    f"- NTE (${rc.get('nte_savings', 0.0):,.2f}) = Expected ${rc.get('expected_wic', 0.0):,.2f} "
                    f"vs WIC Paid ${rc.get('actual_wic', 0.0):,.2f} (Variance {v_sign}${abs(v_amt):,.2f})"
                )
            elif sanity_check_mode == "always" and rc_st in ("MATCHED", "PARTIAL / SPLIT TENDER"):
                full_lines.append(
                    f"- **Reconciliation Check**: `{_esc_md(rc_st)}` "
                    f"(Basket ${rc.get('basket_extended', 0.0):,.2f} - Disc ${rc.get('discount_amount', 0.0):,.2f} "
                    f"- NTE ${rc.get('nte_savings', 0.0):,.2f} = ${rc.get('expected_wic', 0.0):,.2f} | "
                    f"Paid ${rc.get('actual_wic', 0.0):,.2f} | CVB Deducted ${rc.get('cvb_deducted', 0.0):,.2f})"
                )
        full_lines.append("")

        if cycle.items:
            has_nte_cols = any(it.nte_reduction > 0 for it in cycle.items)
            full_lines.append("### Scanned Basket Items")
            full_lines.append("")
            if has_nte_cols:
                full_lines.append("| Line | Log Line | UPC / PLU | Description | Shelf Price | WIC Paid | NTE Adj |")
                full_lines.append("| :---: | :---: | :--- | :--- | :---: | :---: | :---: |")
            else:
                full_lines.append("| Line | Log Line | UPC / PLU | Description | Shelf Price | WIC Paid |")
                full_lines.append("| :---: | :---: | :--- | :--- | :---: | :---: |")
            for item in cycle.items:
                desc = _esc_md(item.description or f"UPC {item.upc}")
                if item.qty != 1.0:
                    desc = f"{desc} (x{item.qty:g} @ ${item.price:,.2f})"
                log_ref = f"`{item.log_line}`" if item.log_line else "`N/A`"
                if has_nte_cols:
                    nte_cell = f"-${item.nte_reduction:,.2f}" if item.nte_reduction > 0 else "-"
                    full_lines.append(
                        f"| {item.line_no} | {log_ref} | `{_esc_md(item.upc)}` | {desc} | ${item.extended_price:,.2f} | ${item.wic_paid:,.2f} | {nte_cell} |"
                    )
                else:
                    full_lines.append(
                        f"| {item.line_no} | {log_ref} | `{_esc_md(item.upc)}` | {desc} | ${item.extended_price:,.2f} | ${item.wic_paid:,.2f} |"
                    )
            full_lines.append("")

        full_lines.append("### Balance Reconciliation Table")
        full_lines.append("")

        table_header = [
            "| Cat/Sub | Description | Initial Balance | Deducted | Remaining Balance | UOM |",
            "| :---: | :--- | :---: | :---: | :---: | :---: |",
        ]
        table_rows = []

        for row in cycle.reconciled_rows:
            is_curr = row["is_currency"]
            uom = _esc_md(row["uom"])
            init_str = format_balance(row["initial"], is_curr, uom)
            rem_str = format_balance(row["remaining"], is_curr, uom)

            ded_val = row["deducted"]
            ded_str = format_balance(ded_val, is_curr, uom)
            if highlight_deductions and ded_val != 0:
                ded_str = f"**{ded_str}**"

            table_rows.append(
                f"| {_esc_md(row['cat_sub'])} | {_esc_md(row['description'])} | {init_str} | {ded_str} | {rem_str} | {uom} |"
            )

        if not table_rows:
            table_rows.append("| - | No benefit categories reported | 0.00 | 0.00 | 0.00 | - |")

        full_lines.extend(table_header)
        full_lines.extend(table_rows)
        full_lines.append("")

        if cycle.events:
            full_lines.append("### Log Event Trace")
            full_lines.append("")
            full_lines.append("| Line | Time | Event | Summary |")
            full_lines.append("| :---: | :---: | :--- | :--- |")
            for ev in cycle.events:
                t_str = f"`{ev.timestamp}`" if ev.timestamp else "`N/A`"
                full_lines.append(f"| `{ev.line_no}` | {t_str} | {_esc_md(ev.event_type)} | {_esc_md(ev.summary)} |")
            full_lines.append("")

        if cycle.is_inquiry_only:
            clip_header = f"### WIC Balance Inquiry - Seq: {cycle.sequence_no or cycle.invoice_id} (Auth: {cycle.auth_id or 'APPROVED'})\n"
        else:
            clip_header = f"### WIC Balance Reconciliation - Invoice #{cycle.invoice_id} (Auth: {cycle.auth_id or 'APPROVED'})\n"
        clip_table = clip_header + "\n".join(table_header + table_rows) + "\n"
        clipboard_tables.append(clip_table)

    return "\n".join(full_lines), "\n\n".join(clipboard_tables)


def render_transaction_order_report(
    cycles: List[EWICTransactionCycle],
    log_path: str = "Buffer",
    apl_name: Optional[str] = None,
    bank_name: Optional[str] = None,
) -> Tuple[str, str]:
    """Generate a unified chronological multi-lane Log Event Trace across all E-WIC cycles."""
    if not cycles:
        return ("# E-WIC Transaction Order (Log Trace)\n\nNo E-WIC transactions discovered in log.", "")

    file_display = os.path.basename(log_path) if log_path else "Active Buffer"
    apl_display = apl_name if apl_name else "Standard USDA Fallback"
    detected_bank = bank_name or cycles[0].bank_name or "Generic"
    detected_ver = cycles[0].log_version if cycles else "V3"

    rows_data: List[Tuple[int, str, str, str, str, str, str]] = []
    for c in cycles:
        tx_label = f"Inq #{c.sequence_no or c.invoice_id}" if c.is_inquiry_only else f"Inv #{c.invoice_id}"
        lane = f"Lane {c.log_channel_id}" if c.log_channel_id else (f"Term {c.terminal_id}" if c.terminal_id else "-")
        for ev in c.events:
            rows_data.append((
                ev.line_no,
                ev.timestamp or "N/A",
                lane,
                tx_label,
                c.status,
                ev.event_type,
                ev.summary,
            ))

    rows_data.sort(key=lambda r: r[0])

    header = [
        f"# {detected_bank} E-WIC Transaction Order (Log Trace)" if detected_bank != "Generic" else "# E-WIC Transaction Order (Log Trace)",
        "",
        f"- **Log File**: `{_esc_md(file_display)}`",
        f"- **Bank / Processor**: `{_esc_md(detected_bank)}` | **Format**: `{_esc_md(detected_ver)}` | **APL**: `{_esc_md(apl_display)}`",
        f"- **Transactions**: {len(cycles)} | **Trace Events**: {len(rows_data)}",
        "",
    ]

    table_lines = [
        "| Line | Time | Lane | Transaction | Status | Event | Summary |",
        "| :---: | :---: | :---: | :--- | :---: | :--- | :--- |",
    ]
    for ln, ts, lane, tx_label, status, ev_type, summary in rows_data:
        table_lines.append(
            f"| `{ln}` | `{_esc_md(ts)}` | {_esc_md(lane)} | {_esc_md(tx_label)} | `{_esc_md(status)}` | {_esc_md(ev_type)} | {_esc_md(summary)} |"
        )

    table_md = "\n".join(table_lines) + "\n"
    full_md = "\n".join(header) + table_md
    return full_md, table_md


def _cycle_timestamp(c: EWICTransactionCycle) -> str:
    for ev in reversed(c.events):
        if ev.timestamp:
            return ev.timestamp
    return ""


def render_csv_report(cycles: List[EWICTransactionCycle]) -> str:
    """Serialize audited E-WIC cycles and category balances to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "Invoice",
        "Status",
        "State",
        "AuthID",
        "Sequence",
        "WICPaid",
        "NTESavings",
        "CatSub",
        "CategoryDesc",
        "InitialBalance",
        "Deducted",
        "RemainingBalance",
        "UOM",
        "SettlementLine",
        "Timestamp",
        "Bank",
        "LogVersion",
        "TerminalID",
        "StoreID",
        "ResponseCode",
        "HostCode",
        "DisplayMessage",
        "DiscountAmount",
        "IsReversed",
    ])
    for c in cycles:
        ts = _cycle_timestamp(c)
        tail = [
            ts,
            c.bank_name,
            c.log_version,
            c.terminal_id,
            c.store_id,
            c.response_code,
            c.host_code,
            c.auth_display,
            f"{c.discount_amount:.2f}",
            "1" if c.is_reversed else "0",
        ]
        if c.reconciled_rows:
            for r in c.reconciled_rows:
                writer.writerow([
                    c.invoice_id,
                    c.status,
                    c.state,
                    c.auth_id,
                    c.sequence_no,
                    f"{c.wic_amount:.2f}",
                    f"{c.nte_savings:.2f}",
                    r["cat_sub"],
                    r["description"],
                    f"{r['initial']:.2f}",
                    f"{r['deducted']:.2f}",
                    f"{r['remaining']:.2f}",
                    r["uom"],
                    c.settlement_line,
                ] + tail)
        else:
            writer.writerow([
                c.invoice_id,
                c.status,
                c.state,
                c.auth_id,
                c.sequence_no,
                f"{c.wic_amount:.2f}",
                f"{c.nte_savings:.2f}",
                "",
                "",
                "0.00",
                "0.00",
                "0.00",
                "",
                c.settlement_line,
            ] + tail)
    return buf.getvalue()


def render_items_csv_report(cycles: List[EWICTransactionCycle]) -> str:
    """Serialize scanned basket items and PS047 NTE adjustments to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "Invoice",
        "Status",
        "Timestamp",
        "State",
        "AuthID",
        "LineNo",
        "LogLine",
        "UPC",
        "Description",
        "Qty",
        "UnitPrice",
        "ExtendedPrice",
        "WICPaid",
        "NTEUnitPrice",
        "NTEReduction",
        "PSMatched",
        "Category",
        "UOM",
    ])
    for c in cycles:
        ts = _cycle_timestamp(c)
        for it in c.items:
            cat_str = f"{it.cat}/{it.subcat}" if it.cat else ""
            nte_unit = f"{it.nte_unit_price:.2f}" if it.nte_unit_price is not None else ""
            writer.writerow([
                c.invoice_id,
                c.status,
                ts,
                c.state,
                c.auth_id,
                it.line_no,
                it.log_line,
                it.upc,
                it.description,
                f"{it.qty:g}",
                f"{it.price:.2f}",
                f"{it.extended_price:.2f}",
                f"{it.wic_paid:.2f}",
                nte_unit,
                f"{it.nte_reduction:.2f}",
                "1" if it.ps_matched else "0",
                cat_str,
                it.uom,
            ])
    return buf.getvalue()


def render_json_report(cycles: List[EWICTransactionCycle], log_path: str = "Buffer") -> str:
    """Serialize audited E-WIC cycles into structured JSON."""
    payload = {
        "log_file": os.path.basename(log_path) if log_path else "Active Buffer",
        "transaction_count": len(cycles),
        "transactions": [],
    }
    for c in cycles:
        payload["transactions"].append({
            "invoice_id": c.invoice_id,
            "status": c.status,
            "is_inquiry_only": c.is_inquiry_only,
            "state": c.state,
            "pay_date": c.pay_date,
            "exp_date": c.exp_date,
            "expiration_warning": c.expiration_warning,
            "bank_name": c.bank_name,
            "log_version": c.log_version,
            "auth_id": c.auth_id,
            "preauth_id": c.preauth_id,
            "sequence_no": c.sequence_no,
            "response_code": c.response_code,
            "host_code": c.host_code,
            "wic_amount": c.wic_amount,
            "nte_savings": c.nte_savings,
            "discount_amount": c.discount_amount,
            "is_reversed": c.is_reversed,
            "reversed_invoice_ref": c.reversed_invoice_ref,
            "discrepancy_note": c.discrepancy_note,
            "continuity_note": c.continuity_note,
            "reconciliation_check": c.reconciliation_check,
            "settlement_line": c.settlement_line,
            "inquiry_line": c.inquiry_line,
            "items": [
                {
                    "line_no": it.line_no,
                    "log_line": it.log_line,
                    "upc": it.upc,
                    "qty": it.qty,
                    "price": it.price,
                    "extended_price": it.extended_price,
                    "wic_paid": it.wic_paid,
                    "approved_qty": it.approved_qty,
                    "nte_unit_price": it.nte_unit_price,
                    "nte_reduction": it.nte_reduction,
                    "ps_matched": it.ps_matched,
                    "description": it.description,
                }
                for it in c.items
            ],
            "balances": c.reconciled_rows,
        })
    return json.dumps(payload, indent=2)


def _extract_card_fingerprint(card_track: str) -> str:
    """Extract a masked-PAN digit fingerprint when at least 4 PAN digits are visible."""
    if not card_track:
        return ""
    pan_part = re.split(r"[=^D]", card_track, maxsplit=1)[0]
    digits = "".join(re.findall(r"\d+", pan_part))
    if len(digits) < 4:
        return ""
    return digits


def analyze_card_continuity(cycles: Sequence[EWICTransactionCycle]) -> List[Dict[str, Any]]:
    """Detect remaining-to-initial balance drift across consecutive transactions on the same card.

    Voided transactions and the original purchases they reverse are exempted from mismatch alerts.
    Returns structured continuity warning records and populates `cycle.continuity_note`.
    """
    for c in cycles:
        c.continuity_note = ""

    ordered = sorted(cycles, key=lambda c: (c.settlement_line or c.inquiry_line or 0))
    last_end_by_card: Dict[Tuple[str, str], Tuple[str, Dict[Tuple[str, str], float]]] = {}
    warnings: List[Dict[str, Any]] = []

    for c in ordered:
        if c.is_unsuccessful or c.is_void or c.is_reversed:
            continue
        card_fp = _extract_card_fingerprint(c.card_track)
        if not card_fp:
            continue

        group_key = (card_fp, c.state or "")
        start_bal = dict(c.inquiry_balances) if c.inquiry_balances else {}
        if c.is_inquiry_only and c.settled_balances:
            end_bal = dict(c.settled_balances)
        elif c.is_inquiry_only:
            end_bal = dict(c.inquiry_balances)
        else:
            end_bal = dict(c.settled_balances)

        tx_label = (
            f"Inquiry #{c.sequence_no or c.invoice_id} (Line {c.inquiry_line})"
            if c.is_inquiry_only
            else f"Invoice #{c.invoice_id} (Line {c.settlement_line or c.inquiry_line})"
        )

        if group_key in last_end_by_card and start_bal:
            prev_label, prev_end = last_end_by_card[group_key]
            diffs: List[str] = []
            for key in sorted(set(prev_end.keys()) | set(start_bal.keys())):
                p_val = prev_end.get(key, 0.0)
                s_val = start_bal.get(key, 0.0)
                if abs(s_val - p_val) > 0.009:
                    delta = s_val - p_val
                    sign = "+" if delta > 0 else ""
                    diffs.append(f"{key[0]}/{key[1]}: {p_val:.2f}->{s_val:.2f} ({sign}{delta:.2f})")
            if diffs:
                shown = ", ".join(diffs[:4])
                if len(diffs) > 4:
                    shown += f" (+{len(diffs) - 4} more)"
                note = f"Prior {prev_label} ended differently than this tx started ({shown})"
                c.continuity_note = note
                warnings.append({
                    "invoice_id": c.invoice_id,
                    "line": c.settlement_line or c.inquiry_line,
                    "card_fp": card_fp,
                    "prior_ref": prev_label,
                    "diff_summary": shown,
                    "note": note,
                })

        if end_bal:
            last_end_by_card[group_key] = (tx_label, end_bal)

    return warnings


def render_tlv_diff_report(
    raw_a: str,
    raw_b: str,
    label_a: str = "Snapshot A",
    label_b: str = "Snapshot B",
    default_state: str = "NZ",
    state_prefix_map: Optional[Dict[str, str]] = None,
    apl_db: Optional[APLDatabase] = None,
    custom_overrides: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """Compare two TLV benefit balance strings or log lines and render a Markdown delta table."""
    inferred_a = infer_state_from_lines([raw_a], 0, fallback_state=default_state)
    inferred_b = infer_state_from_lines([raw_b], 0, fallback_state=inferred_a)
    bal_a, exp_a, state_a = parse_tlv_string(raw_a, default_state=inferred_a, state_prefix_map=state_prefix_map)
    bal_b, exp_b, state_b = parse_tlv_string(raw_b, default_state=inferred_b, state_prefix_map=state_prefix_map)

    state_label = state_a if state_a == state_b else f"{state_a} / {state_b}"
    all_keys = sorted(set(bal_a.keys()) | set(bal_b.keys()))

    lines: List[str] = [
        "# E-WIC TLV Balance Diff",
        "",
        f"- **Snapshot A**: `{_esc_md(label_a)}` (State: `{_esc_md(state_a)}`, Exp: `{_esc_md(exp_a or 'N/A')}`, Categories: `{len(bal_a)}`)",
        f"- **Snapshot B**: `{_esc_md(label_b)}` (State: `{_esc_md(state_b)}`, Exp: `{_esc_md(exp_b or 'N/A')}`, Categories: `{len(bal_b)}`)",
        f"- **Effective Schema**: `{_esc_md(state_label)}`",
        "",
    ]

    if not all_keys:
        lines.append("No valid `EA` TLV balance tags were decoded in either snapshot.")
        return ("\n".join(lines), "")

    table_header = [
        "| Cat/Sub | Description | Snapshot A | Snapshot B | Delta (B - A) | UOM |",
        "| :---: | :--- | :---: | :---: | :---: | :---: |",
    ]
    rows: List[str] = []
    changed_count = 0

    eff_state = state_b if state_b != "NZ" else state_a
    is_nv_schema = eff_state in ("NV", "NZ")
    for cat, subcat in all_keys:
        va = bal_a.get((cat, subcat), 0.0)
        vb = bal_b.get((cat, subcat), 0.0)
        delta = round(vb - va, 2)
        if apl_db:
            cat_info = apl_db.lookup_category(
                cat,
                subcat,
                is_nv_schema=is_nv_schema,
                state=eff_state,
                custom_overrides=custom_overrides,
            )
        else:
            cat_info = resolve_category(
                cat,
                subcat,
                is_nv_schema=is_nv_schema,
                state=eff_state,
                custom_overrides=custom_overrides,
            )
        desc = cat_info.get("description", f"Category {cat}")
        uom = cat_info.get("uom", "EA")
        is_curr = bool(cat_info.get("is_currency", False))
        str_a = format_balance(va, is_curr, uom)
        str_b = format_balance(vb, is_curr, uom)
        if abs(delta) > 0.009:
            changed_count += 1
            sign = "+" if delta > 0 else "-"
            mag = format_balance(abs(delta), is_curr, uom)
            str_d = f"**{sign}{mag}**"
        else:
            str_d = "0.00"
        rows.append(f"| `{cat}/{subcat}` | {_esc_md(desc)} | {str_a} | {str_b} | {str_d} | {_esc_md(uom)} |")

    lines.append(f"- **Categories Compared**: `{len(all_keys)}` (`{changed_count}` changed)")
    lines.append("")
    lines.extend(table_header)
    lines.extend(rows)
    lines.append("")
    clip = "### E-WIC TLV Balance Diff\n" + "\n".join(table_header + rows) + "\n"
    return ("\n".join(lines), clip)


def audit_log_files(
    file_paths: Sequence[str],
    apl_db: Optional[APLDatabase] = None,
    default_state: str = "NZ",
    state_prefix_map: Optional[Dict[str, str]] = None,
    lookback_limit: int = 1500,
    show_zeros: bool = True,
    custom_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Scan and reconcile multiple POS log files and return aggregated batch metrics."""
    file_summaries: List[Dict[str, Any]] = []
    failure_groups: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    nte_items: Dict[str, Dict[str, Any]] = {}

    totals = {
        "total_files": len(file_paths),
        "files_with_ewic": 0,
        "files_with_errors": 0,
        "total_tx": 0,
        "approved": 0,
        "partial": 0,
        "saf": 0,
        "local": 0,
        "declined": 0,
        "cancelled": 0,
        "offline": 0,
        "void": 0,
        "inquiry": 0,
        "gross_settled": 0.0,
        "reversed_total": 0.0,
        "net_settled": 0.0,
        "nte_savings": 0.0,
        "discount_amount": 0.0,
        "exp_warnings": 0,
        "continuity_warnings": 0,
    }

    for fpath in file_paths:
        bname = os.path.basename(fpath)
        m_fdate = _FILENAME_DATE_RE.search(bname)
        file_ref_date = m_fdate.group(1) if m_fdate else ""

        entry: Dict[str, Any] = {
            "file_name": bname,
            "file_path": fpath,
            "log_format": "",
            "bank_name": "",
            "tx_count": 0,
            "approved": 0,
            "partial": 0,
            "saf": 0,
            "local": 0,
            "declined": 0,
            "cancelled": 0,
            "offline": 0,
            "void": 0,
            "inquiry": 0,
            "gross_settled": 0.0,
            "reversed_total": 0.0,
            "net_settled": 0.0,
            "nte_savings": 0.0,
            "discount_amount": 0.0,
            "exp_warnings": 0,
            "continuity_warnings": 0,
            "error": "",
        }

        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
            scanner = LogAuditScanner(
                lines,
                default_state=default_state,
                state_prefix_map=state_prefix_map,
                lookback_limit=lookback_limit,
            )
            cycles = scanner.scan()
            for c in cycles:
                c.reconcile(
                    apl_db=apl_db,
                    show_zeros=show_zeros,
                    custom_overrides=custom_overrides,
                    ref_date=file_ref_date,
                )

            if cycles:
                totals["files_with_ewic"] += 1
                entry["log_format"] = cycles[0].log_version
                entry["bank_name"] = cycles[0].bank_name

            entry["tx_count"] = len(cycles)
            entry["approved"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "APPROVED")
            entry["partial"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "PARTIAL")
            entry["saf"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "SAF APPROVAL")
            entry["local"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "LOCAL APPROVAL")
            entry["declined"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "DECLINED")
            entry["cancelled"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "CANCELLED")
            entry["offline"] = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "OFFLINE")
            entry["void"] = sum(1 for c in cycles if not c.is_inquiry_only and c.is_void)
            entry["inquiry"] = sum(1 for c in cycles if c.is_inquiry_only)

            gross = sum(
                c.wic_amount for c in cycles
                if not c.is_inquiry_only and not c.is_unsuccessful and not c.is_void
            )
            rev = sum(
                c.wic_amount for c in cycles
                if not c.is_inquiry_only and c.is_reversed
            )
            entry["gross_settled"] = round(gross, 2)
            entry["reversed_total"] = round(rev, 2)
            entry["net_settled"] = round(gross - rev, 2)
            entry["nte_savings"] = round(sum(c.nte_savings for c in cycles if not c.is_reversed), 2)
            entry["discount_amount"] = round(
                sum(
                    c.discount_amount for c in cycles
                    if not c.is_inquiry_only and not c.is_unsuccessful and not c.is_void and not c.is_reversed
                ),
                2,
            )
            entry["exp_warnings"] = sum(1 for c in cycles if c.expiration_warning)
            entry["continuity_warnings"] = sum(1 for c in cycles if c.continuity_note)

            for c in cycles:
                if c.is_unsuccessful:
                    raw_disp = (
                        c.auth_display
                        or describe_response_code(c.host_code, is_host=True)
                        or describe_response_code(c.response_code, is_host=False)
                        or c.status
                    )
                    norm_disp = _DIGITS_4_PLUS_RE.sub("<#>", raw_disp).strip()
                    gkey = (c.status, c.response_code or "N/A", c.host_code or "N/A", norm_disp)
                    grp = failure_groups.setdefault(gkey, {"count": 0, "files": set()})
                    grp["count"] += 1
                    grp["files"].add(bname)
                elif not c.is_inquiry_only and not c.is_void and not c.is_reversed:
                    for it in c.items:
                        if it.nte_reduction > 0:
                            ne = nte_items.setdefault(it.upc, {
                                "upc": it.upc,
                                "desc": it.description or f"UPC {it.upc}",
                                "count": 0,
                                "savings": 0.0,
                            })
                            ne["count"] += 1
                            ne["savings"] += it.nte_reduction

            for k in (
                "tx_count", "approved", "partial", "saf", "local",
                "declined", "cancelled", "offline", "void", "inquiry",
                "exp_warnings", "continuity_warnings",
            ):
                dst_k = "total_tx" if k == "tx_count" else k
                totals[dst_k] += entry[k]
            totals["gross_settled"] = round(totals["gross_settled"] + entry["gross_settled"], 2)
            totals["reversed_total"] = round(totals["reversed_total"] + entry["reversed_total"], 2)
            totals["net_settled"] = round(totals["net_settled"] + entry["net_settled"], 2)
            totals["nte_savings"] = round(totals["nte_savings"] + entry["nte_savings"], 2)
            totals["discount_amount"] = round(totals["discount_amount"] + entry["discount_amount"], 2)

        except Exception as e:
            entry["error"] = str(e)
            totals["files_with_errors"] += 1

        file_summaries.append(entry)

    serialized_failures = [
        {
            "status": k[0],
            "response_code": k[1],
            "host_code": k[2],
            "reason": k[3],
            "count": v["count"],
            "files": sorted(v["files"]),
        }
        for k, v in sorted(failure_groups.items(), key=lambda kv: (-kv[1]["count"], kv[0]))
    ]
    serialized_nte = [
        {
            "upc": v["upc"],
            "description": v["desc"],
            "count": v["count"],
            "savings": round(v["savings"], 2),
        }
        for v in sorted(nte_items.values(), key=lambda x: (-x["savings"], x["upc"]))[:15]
    ]

    return {
        "totals": totals,
        "files": file_summaries,
        "failures": serialized_failures,
        "top_nte_items": serialized_nte,
    }


def render_batch_markdown_report(
    batch_result: Dict[str, Any],
    folder_path: str = "",
    apl_name: Optional[str] = None,
) -> Tuple[str, str]:
    """Render a consolidated Markdown report and clipboard table from `audit_log_files` output."""
    totals = batch_result.get("totals", {})
    files = batch_result.get("files", [])
    failures = batch_result.get("failures", [])
    top_nte = batch_result.get("top_nte_items", [])
    apl_display = apl_name or "Standard USDA Fallback"

    lines: List[str] = [
        "# E-WIC Batch Folder Audit Report",
        "",
        f"- **Folder**: `{_esc_md(folder_path or 'Selected Files')}`",
        f"- **APL Reference**: `{_esc_md(apl_display)}`",
        f"- **Files Scanned**: `{totals.get('total_files', 0)}` (`{totals.get('files_with_ewic', 0)}` with E-WIC activity)",
        f"- **Total Transactions**: `{totals.get('total_tx', 0)}`",
        "",
        "## Executive Summary",
        "",
        (
            "- **Breakdown**: "
            f"Approved: `{totals.get('approved', 0)}` | "
            f"Partial: `{totals.get('partial', 0)}` | "
            f"Declined: `{totals.get('declined', 0)}` | "
            f"Cancelled: `{totals.get('cancelled', 0)}` | "
            f"Offline: `{totals.get('offline', 0)}` | "
            f"Void/Reversal: `{totals.get('void', 0)}` | "
            f"Inquiries: `{totals.get('inquiry', 0)}`"
        ),
        (
            f"- **Gross WIC Settled**: `${totals.get('gross_settled', 0.0):,.2f}` | "
            f"**Reversed**: `-${totals.get('reversed_total', 0.0):,.2f}` | "
            f"**Net WIC Settled**: `${totals.get('net_settled', 0.0):,.2f}`"
        ),
        f"- **Total NTE Savings**: `${totals.get('nte_savings', 0.0):,.2f}` | **Discounts**: `${totals.get('discount_amount', 0.0):,.2f}`",
    ]
    if totals.get("exp_warnings", 0) or totals.get("continuity_warnings", 0):
        lines.append(
            f"- **Warnings**: Expiration: `{totals.get('exp_warnings', 0)}` | "
            f"Card Continuity: `{totals.get('continuity_warnings', 0)}`"
        )
    lines.append("")

    file_header = [
        "| File | Format | Tx | Approved | Partial | Failed | Void | Inquiries | Net Settled | NTE Savings | Warnings |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    file_rows: List[str] = []
    for f in files:
        if f.get("error"):
            file_rows.append(
                f"| `{_esc_md(f['file_name'])}` | ERR | 0 | 0 | 0 | 0 | 0 | 0 | $0.00 | $0.00 | {_esc_md(f['error'])} |"
            )
            continue
        failed_cnt = f["declined"] + f["cancelled"] + f["offline"]
        warn_cnt = f["exp_warnings"] + f["continuity_warnings"]
        file_rows.append(
            f"| `{_esc_md(f['file_name'])}` | `{_esc_md(f['log_format'] or '-')}` | {f['tx_count']} | "
            f"{f['approved'] + f['saf'] + f['local']} | {f['partial']} | {failed_cnt} | {f['void']} | "
            f"{f['inquiry']} | ${f['net_settled']:,.2f} | ${f['nte_savings']:,.2f} | {warn_cnt} |"
        )

    lines.append("## Per-File Audit Summary")
    lines.append("")
    lines.extend(file_header)
    lines.extend(file_rows or ["| - | - | 0 | 0 | 0 | 0 | 0 | 0 | $0.00 | $0.00 | 0 |"])
    lines.append("")

    if failures:
        lines.append("## Cross-File Failure & Decline Breakdown")
        lines.append("")
        lines.append("| Status | RCode | Host | Reason / Display | Count | Files |")
        lines.append("| :--- | :---: | :---: | :--- | :---: | :--- |")
        for fg in failures:
            f_list = ", ".join(fg["files"][:4])
            if len(fg["files"]) > 4:
                f_list += f" (+{len(fg['files']) - 4})"
            lines.append(
                f"| `{_esc_md(fg['status'])}` | `{_esc_md(fg['response_code'])}` | `{_esc_md(fg['host_code'])}` | "
                f"{_esc_md(fg['reason'])} | {fg['count']} | {_esc_md(f_list)} |"
            )
        lines.append("")

    if top_nte:
        lines.append("## Top NTE-Reduced Items Across Folder")
        lines.append("")
        lines.append("| UPC / PLU | Description | Adjustments | Total NTE Savings |")
        lines.append("| :--- | :--- | :---: | :---: |")
        for ne in top_nte:
            lines.append(
                f"| `{_esc_md(ne['upc'])}` | {_esc_md(ne['description'])} | {ne['count']} | **${ne['savings']:,.2f}** |"
            )
        lines.append("")

    clip = "### E-WIC Batch Folder Audit Summary\n" + "\n".join(file_header + file_rows) + "\n"
    return ("\n".join(lines), clip)


def render_batch_csv_report(batch_result: Dict[str, Any]) -> str:
    """Serialize batch folder per-file audit summary to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "FileName", "FilePath", "LogFormat", "Bank", "TxCount",
        "Approved", "Partial", "SAF", "Local",
        "Declined", "Cancelled", "Offline", "Void", "Inquiries",
        "GrossSettled", "ReversedTotal", "NetSettled",
        "NTESavings", "DiscountAmount", "ExpWarnings", "ContinuityWarnings", "Error",
    ])
    for f in batch_result.get("files", []):
        writer.writerow([
            f["file_name"], f["file_path"], f["log_format"], f["bank_name"], f["tx_count"],
            f["approved"], f["partial"], f["saf"], f["local"],
            f["declined"], f["cancelled"], f["offline"], f["void"], f["inquiry"],
            f"{f['gross_settled']:.2f}", f"{f['reversed_total']:.2f}", f"{f['net_settled']:.2f}",
            f"{f['nte_savings']:.2f}", f"{f['discount_amount']:.2f}",
            f["exp_warnings"], f["continuity_warnings"], f["error"],
        ])
    return buf.getvalue()


def render_batch_json_report(batch_result: Dict[str, Any], folder_path: str = "") -> str:
    """Serialize batch folder audit results to JSON."""
    payload = {
        "folder_path": folder_path,
        "totals": batch_result.get("totals", {}),
        "files": batch_result.get("files", []),
        "failures": batch_result.get("failures", []),
        "top_nte_items": batch_result.get("top_nte_items", []),
    }
    return json.dumps(payload, indent=2)

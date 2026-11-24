"""Core E-WIC Protocol Parser, Multi-State TLV Decoder & Log Aggregation Engine.

Handles Buypass / FIS, RBSLynk ISO, Worldpay ISO, and WinEPS retail POS logs (*.sls / *.sl4),
extracts E-WIC transaction cycles, correlates inquiry and settlement events, extracts line items,
and performs reconciliation against Approved Product Lists (APL) or USDA fallbacks.
"""

import csv
import io
import json
import os
import re
from dataclasses import dataclass
from typing import Dict, Any, List, Optional, Tuple, Sequence, Set
from .usda_fallback import resolve_category, format_balance
from .apl_parser import APLDatabase


# Pre-compiled protocol patterns
_TS_V3_RE = re.compile(r'ts="([^"]+)"')
_TS_V4_RE = re.compile(r"^\ufeff?(\d{2}:\d{2}:\d{2}\.\d{3})\|")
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
_DISPLAY_RE = re.compile(r"/PAYDISPLAY=(?:'([^']*)'|\"([^\"]*)\"|([^\s/>]+))")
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


@dataclass
class LogEventRecord:
    """Represents a milestone event in an E-WIC transaction cycle."""
    line_no: int
    timestamp: str
    event_type: str
    summary: str
    raw_tag: str = ""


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
        self.state = ""
        self.terminal_id = ""
        self.store_id = ""
        self.operator_id = ""
        self.card_track = ""
        self.exp_date = ""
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
        self.is_partial: bool = False
        self.nte_savings: float = 0.0
        self.discrepancy_note: str = ""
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

    def reconcile(self, apl_db: Optional[APLDatabase] = None, show_zeros: bool = True) -> None:
        """Calculate deductions and map categories to descriptions and UOMs."""
        # 1. Resolve items and allocate wic_paid cleanly without penny drift
        total_items_price = sum(item.price for item in self.items)
        for item in self.items:
            item.resolve_with_apl(apl_db)

        if len(self.items) == 1:
            it = self.items[0]
            if self.is_declined:
                it.wic_paid = 0.0
            else:
                it.wic_paid = self.wic_amount if self.wic_amount > 0 else it.price
        elif len(self.items) > 1:
            if self.is_declined:
                for it in self.items:
                    it.wic_paid = 0.0
            elif total_items_price > 0 and self.wic_amount > 0:
                if total_items_price > self.wic_amount:
                    # Allocate proportional integer cents and assign residual penny cleanly
                    target_cents = int(round(self.wic_amount * 100))
                    raw_cents = [int((item.price / total_items_price) * target_cents) for item in self.items]
                    diff_cents = target_cents - sum(raw_cents)
                    if diff_cents != 0:
                        max_idx = max(range(len(self.items)), key=lambda idx: self.items[idx].price)
                        raw_cents[max_idx] += diff_cents
                    for idx, it in enumerate(self.items):
                        it.wic_paid = raw_cents[idx] / 100.0
                else:
                    for it in self.items:
                        it.wic_paid = it.price
            else:
                for it in self.items:
                    it.wic_paid = it.price

        # Compute NTE savings when basket shelf sum exceeds WIC settled amount
        if (
            not self.is_inquiry_only
            and not self.is_declined
            and not self.is_void
            and not self.is_partial
            and self.wic_amount > 0
            and total_items_price > self.wic_amount + 0.005
        ):
            self.nte_savings = round(total_items_price - self.wic_amount, 2)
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
                        ev.summary = (
                            f"Xml line item (UPC {match_item.upc} - {match_item.description}, "
                            f"Shelf ${match_item.price:,.2f})"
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
            if self.is_inquiry_only or self.is_declined:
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
                cat_info = apl_db.lookup_category(cat, subcat, is_nv_schema=is_nv_schema)
            else:
                cat_info = resolve_category(cat, subcat, is_nv_schema=is_nv_schema)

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
            and not self.is_declined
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
        s = line.lstrip("\ufeff").strip()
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

    def scan(self, target_invoice: Optional[str] = None) -> List[EWICTransactionCycle]:
        """Scan buffer and return correlated E-WIC transaction cycles (purchases and standalone inquiries)."""
        cycles: List[EWICTransactionCycle] = []
        settlement_indices: List[Tuple[int, str]] = []
        processed_inquiry_lines: Set[int] = set()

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
                    if settlement_indices and settlement_indices[-1][1] == inv_id and (idx - settlement_indices[-1][0]) <= 2:
                        settlement_indices[-1] = (idx, inv_id)
                        continue
                    settlement_indices.append((idx, inv_id))

        # 2. Correlate settlements backward
        for set_idx, inv_id in settlement_indices:
            if norm_target is not None:
                if not self._matches_target(self.lines[set_idx], set_idx - 30, set_idx + 10, norm_target, inv_id):
                    continue

            cycle = self._correlate_cycle(set_idx, inv_id, processed_inquiry_lines)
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
                    processed_inquiry_lines.add(cycle.inquiry_line - 1)

        # 3. Identify standalone WIC balance inquiries (not claimed by any settlement cycle)
        for idx, line in enumerate(self.lines):
            if "PAY Response" in line and (
                "/PRN=TRS_POS_Bank_eWIC_Inquiry" in line
                or ("/CARDTYPE=W" in line and ("/PAYTRANCODE=6" in line or "/PAYTRANCODE=1" in line))
                or ("/PAYFUNCTION=119" in line and "/PAYTRANCODE=6" in line)
            ):
                inq_req_idx = idx
                for prev_i in range(max(0, idx - 100), idx):
                    p_line = self.lines[prev_i]
                    if ("PAY Request" in p_line or "SmsPayRequest" in p_line) and (
                        "/PAYTRANCODE=6" in p_line or "/PAYTRANCODE=1" in p_line or "/PRN=TRS_POS_Bank_eWIC_Inquiry" in p_line
                    ):
                        inq_req_idx = prev_i
                        break

                if inq_req_idx in processed_inquiry_lines or idx in processed_inquiry_lines:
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
                    processed_inquiry_lines.add(inq_req_idx)
                    processed_inquiry_lines.add(idx)

        cycles.sort(key=lambda c: c.settlement_line or c.inquiry_line)
        return cycles

    def _populate_status_fields(self, cycle: EWICTransactionCycle, resp_line: str) -> None:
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
        elif (
            (rc_upper and rc_upper not in ("00", "0", "10", "AP"))
            or "DECLINE" in disp_upper
            or "!D" in disp_upper
            or "CANCEL" in disp_upper
        ):
            cycle.is_declined = True
            cycle.status = "DECLINED"
            cycle.wic_amount = 0.0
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

        self._populate_status_fields(cycle, resp_line)

        bal_line_idx = None
        for b_i in range(max(0, req_idx - 10), min(len(self.lines), resp_idx + 25)):
            b_line = self.lines[b_i]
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
        cycle.events.append(LogEventRecord(
            line_no=req_idx + 1,
            timestamp=extract_timestamp(req_line),
            event_type="Inquiry Request",
            summary=f"PAY Request (/PRN=eWIC_Inquiry, Term {cycle.terminal_id or 'N/A'}, Store {cycle.store_id or 'N/A'})",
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

        self._populate_status_fields(cycle, set_resp_line)

        # 1. Look back up to 250 lines (nearest-first) for settlement request details
        set_req_idx = set_resp_idx
        for prev_i in range(set_resp_idx - 1, max(-1, set_resp_idx - 251), -1):
            line = self.lines[prev_i]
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
                break

        # 2. Scan for settled balance within this settlement window
        settled_bal_idx = None
        bal_start = set_req_idx if set_req_idx < set_resp_idx else max(0, set_resp_idx - 8)
        bal_end = min(len(self.lines), set_resp_idx + 12)
        for b_i in range(bal_start, bal_end):
            if b_i > set_resp_idx and ("PAY Request" in self.lines[b_i] or "PAY Response" in self.lines[b_i]):
                break
            line = self.lines[b_i]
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

        for rev_i in range(set_req_idx - 1, start_lookback - 1, -1):
            if rev_i in claimed_inqs:
                continue
            line = self.lines[rev_i]

            if ("PAY Request" in line or "SmsPayRequest" in line) and (
                "/PAYTRANCODE=1" in line or "/PAYTRANCODE=6" in line
            ):
                is_match = False
                m_cn_inq = _CN_RE.search(line)
                if m_cn_inq and m_cn_inq.group(1) in cycle.client_tokens:
                    is_match = True

                m_trk_inq = _TRACK_RE.search(line)
                if m_trk_inq and cycle.card_track and m_trk_inq.group(1) == cycle.card_track:
                    is_match = True

                if not is_match and cycle.terminal_id:
                    m_term_inq = _TERM_RE.search(line)
                    if m_term_inq and m_term_inq.group(1) == cycle.terminal_id:
                        is_match = True

                if is_match:
                    inquiry_idx = rev_i
                    cycle.inquiry_line = rev_i + 1
                    for fwd_i in range(inquiry_idx, min(len(self.lines), inquiry_idx + 80)):
                        fwd_line = self.lines[fwd_i]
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
                        if "PAY Response" in inq_r_line and (
                            "/PAYTRANCODE=1" in inq_r_line
                            or "/PAYTRANCODE=6" in inq_r_line
                            or "/PAYPREAUTHID=" in inq_r_line
                            or ("/AUTHID=" in inq_r_line and "/PAYTRANCODE=2" not in inq_r_line)
                        ):
                            inq_resp_idx = inq_r_i
                            break
                    break

        if not cycle.state:
            cycle.state = self.default_state

        # 4. Scan for XML line items across transaction window
        items_start = inquiry_idx if inquiry_idx is not None else start_lookback
        discovered_items: Dict[int, EWICLineItem] = {}

        for item_i in range(items_start, min(len(self.lines), set_resp_idx + 15)):
            line = self.lines[item_i]
            if "Xml line item" in line:
                # If item carries an explicit CN or channel ID that conflicts, skip cross-lane noise
                if cycle.client_tokens:
                    m_item_cn = _CN_RE.search(line)
                    if m_item_cn and m_item_cn.group(1) not in cycle.client_tokens:
                        continue
                if cycle.log_channel_id:
                    m_item_id = _LOG_ID_RE.search(line)
                    if m_item_id and m_item_id.group(1) != cycle.log_channel_id:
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
                    if line_no not in discovered_items:
                        discovered_items[line_no] = EWICLineItem(line_no, upc, qty, price, log_line=item_i + 1)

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
                summary=f"PAY Request (/PAYTRANCODE=1, Term {cycle.terminal_id or 'N/A'}, Store {cycle.store_id or 'N/A'})",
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
                summary=f"PAY Response (APPROVED, Pre-Auth: {cycle.preauth_id or 'N/A'}, Seq: {cycle.inquiry_sequence_no or 'N/A'})",
                raw_tag=t_resp,
            ))

        for item in cycle.items:
            item_line_idx = item.log_line - 1
            item_line_str = self.lines[item_line_idx] if 0 <= item_line_idx < len(self.lines) else ""
            cycle.events.append(LogEventRecord(
                line_no=item.log_line,
                timestamp=extract_timestamp(item_line_str),
                event_type=f"Basket Item #{item.line_no}",
                summary=f"Xml line item (UPC {item.upc}, Shelf ${item.price:,.2f})",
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
) -> Tuple[str, str]:
    """Generate Markdown audit report and clean copyable table string."""
    if not cycles:
        return ("# E-WIC Audit Report\n\nNo E-WIC transactions discovered in log.", "")

    full_lines: List[str] = []
    clipboard_tables: List[str] = []

    file_display = os.path.basename(log_path) if log_path else "Active Buffer"
    apl_display = apl_name if apl_name else "Standard USDA Fallback"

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
    full_lines.append("")

    if len(cycles) > 1:
        approved_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "APPROVED")
        partial_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "PARTIAL")
        declined_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.status == "DECLINED")
        void_cnt = sum(1 for c in cycles if not c.is_inquiry_only and c.is_void)
        inq_cnt = sum(1 for c in cycles if c.is_inquiry_only)
        total_settled = sum(c.wic_amount for c in cycles if not c.is_inquiry_only and not c.is_declined and not c.is_void)
        total_nte = sum(c.nte_savings for c in cycles)

        full_lines.append("## Executive Summary")
        full_lines.append("")
        full_lines.append(
            f"- **Breakdown**: Approved: `{approved_cnt}` | Partial: `{partial_cnt}` | "
            f"Declined: `{declined_cnt}` | Void/Reversal: `{void_cnt}` | Balance Inquiries: `{inq_cnt}`"
        )
        full_lines.append(f"- **Total WIC Settled**: `${total_settled:,.2f}`")
        if total_nte > 0:
            full_lines.append(f"- **Total NTE Savings**: `${total_nte:,.2f}`")
        full_lines.append("")

    for idx, cycle in enumerate(cycles):
        full_lines.append("---")
        if cycle.is_inquiry_only:
            tx_title = f"## Transaction {idx + 1}: Balance Inquiry (Seq: {cycle.sequence_no or cycle.invoice_id} | Auth: {cycle.auth_id or 'APPROVED'})"
        else:
            tx_title = f"## Transaction {idx + 1}: Invoice #{cycle.invoice_id} (F1032: {cycle.invoice_id})"
        full_lines.append(tx_title)
        full_lines.append("")
        if cycle.is_inquiry_only:
            full_lines.append("- **Transaction Type**: `Balance Inquiry (No Basket Items)`")
        full_lines.append(f"- **Status**: `{cycle.status}`")
        full_lines.append(f"- **State / Schema**: `{_esc_md(cycle.state)}`")
        full_lines.append(f"- **Terminal / Store**: Term `{_esc_md(cycle.terminal_id or 'N/A')}` | Store `{_esc_md(cycle.store_id or 'N/A')}`")
        full_lines.append(f"- **Benefit Expiration Date**: `{_esc_md(cycle.exp_date or 'N/A')}`")

        if cycle.is_inquiry_only:
            full_lines.append(f"- **Authorization**: `{_esc_md(cycle.auth_id or 'N/A')}` (`{_esc_md(cycle.auth_display or cycle.status)}`)")
            full_lines.append(f"- **Sequence Number**: `{_esc_md(cycle.sequence_no or 'N/A')}`")
            full_lines.append("- **Total WIC Paid Amount**: `$0.00 (Inquiry)`")
        else:
            full_lines.append(f"- **Settlement Authorization**: `{_esc_md(cycle.auth_id or 'N/A')}` (`{_esc_md(cycle.auth_display or cycle.status)}`)")
            if cycle.response_code or cycle.host_code:
                full_lines.append(f"- **Response / Host Code**: `{_esc_md(cycle.response_code or 'N/A')}` / `{_esc_md(cycle.host_code or 'N/A')}`")

            if cycle.preauth_id:
                pre_str = f"`{_esc_md(cycle.preauth_id)}` / `{_esc_md(cycle.sequence_no or 'N/A')}`"
                if cycle.inquiry_sequence_no and cycle.inquiry_sequence_no != cycle.sequence_no:
                    pre_str += f" (Inq Seq: `{_esc_md(cycle.inquiry_sequence_no)}`)"
                full_lines.append(f"- **Pre-Auth ID / Sequence**: {pre_str}")

            full_lines.append(f"- **Total WIC Paid Amount**: `${cycle.wic_amount:,.2f}`")
            if cycle.nte_savings > 0:
                full_lines.append(f"- **NTE Price Savings**: `${cycle.nte_savings:,.2f}`")
            if cycle.discrepancy_note:
                full_lines.append(f"- **Discrepancy Warning**: {_esc_md(cycle.discrepancy_note)}")
        full_lines.append("")

        if cycle.items:
            full_lines.append("### Scanned Basket Items")
            full_lines.append("")
            full_lines.append("| Line | Log Line | UPC / PLU | Description | Shelf Price | WIC Paid |")
            full_lines.append("| :---: | :---: | :--- | :--- | :---: | :---: |")
            for item in cycle.items:
                desc = _esc_md(item.description or f"UPC {item.upc}")
                if item.qty != 1.0:
                    desc = f"{desc} (x{item.qty:g})"
                log_ref = f"`{item.log_line}`" if item.log_line else "`N/A`"
                full_lines.append(
                    f"| {item.line_no} | {log_ref} | `{_esc_md(item.upc)}` | {desc} | ${item.price:,.2f} | ${item.wic_paid:,.2f} |"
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
    ])
    for c in cycles:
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
                ])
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
            "bank_name": c.bank_name,
            "log_version": c.log_version,
            "auth_id": c.auth_id,
            "preauth_id": c.preauth_id,
            "sequence_no": c.sequence_no,
            "response_code": c.response_code,
            "host_code": c.host_code,
            "wic_amount": c.wic_amount,
            "nte_savings": c.nte_savings,
            "discrepancy_note": c.discrepancy_note,
            "settlement_line": c.settlement_line,
            "inquiry_line": c.inquiry_line,
            "items": [
                {
                    "line_no": it.line_no,
                    "log_line": it.log_line,
                    "upc": it.upc,
                    "qty": it.qty,
                    "price": it.price,
                    "wic_paid": it.wic_paid,
                    "description": it.description,
                }
                for it in c.items
            ],
            "balances": c.reconciled_rows,
        })
    return json.dumps(payload, indent=2)

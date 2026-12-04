"""Standard USDA E-WIC Fallback Category Database.

Used when an active APL file is not supplied or when a category/subcategory
is missing from the provided APL catalog.
"""

from typing import Dict, Any, Optional, Tuple

# Standard USDA FNS 2-digit category definitions
# Category -> (Description, Default UOM, is_currency)
USDA_CATEGORY_MAP: Dict[str, Tuple[str, str, bool]] = {
    "01": ("Formula", "CAN", False),
    "02": ("Cheese/Tofu", "LB", False),
    "03": ("Eggs", "DOZ", False),
    "04": ("Juice", "OZ", False),
    "05": ("Adult Cereal", "OZ", False),
    "06": ("Legumes", "JBG", False),
    "07": ("Peanut Butter", "JAR", False),
    "08": ("Fish", "OZ", False),
    "09": ("Infant Cereal", "BOX", False),
    "12": ("Infant Fruits/Vegetables", "OZ", False),
    "13": ("Infant Meats", "JAR", False),
    "16": ("Whole Grains/Bread", "OZ", False),
    "19": ("Fruits & Veg CVB", "$$$", True),
    "21": ("Infant Formula", "CAN", False),
    "31": ("Exempt Infant Formula", "CAN", False),
    "41": ("WIC Eligible Nutritionals", "PKG", False),
    "49": ("Plant-Based Milk Alternatives", "GAL", False),
    "50": ("Yogurt", "OZ", False),
    "51": ("Milk Whole", "GAL", False),
    "52": ("Milk Low-Fat / Skim", "GAL", False),
    "54": ("Juice 64 oz", "CBL", False),
}

# Standard USDA Subcategory Refinements: (cat, subcat) -> (Description, UOM, is_currency)
USDA_SUBCAT_OVERRIDES: Dict[Tuple[str, str], Tuple[str, str, bool]] = {
    ("19", "000"): ("Fruits & Veg CVB", "$$$", True),
    ("19", "001"): ("Fruits & Veg CVB", "$$$", True),
    ("50", "000"): ("Yogurt", "OZ", False),
    ("50", "001"): ("Yogurt-Whole Milk", "OZ", False),
    ("50", "002"): ("Yogurt-Low/Non-Fat", "OZ", False),
    ("52", "000"): ("Milk Low-Fat / Skim", "GAL", False),
    ("52", "002"): ("Fluid Milk 1%/FF", "GAL", False),
    ("54", "000"): ("Juice 64 oz", "CBL", False),
    ("54", "002"): ("Juice 64 oz", "CBL", False),
}


def _coerce_override_entry(
    entry: Any,
    cat_padded: str,
    subcat_padded: str,
) -> Optional[Dict[str, Any]]:
    """Normalize a custom category override entry (list/tuple or dict)."""
    if isinstance(entry, (list, tuple)) and len(entry) >= 3:
        desc, uom, is_curr = entry[0], entry[1], bool(entry[2])
        return {
            "cat": cat_padded,
            "subcat": subcat_padded,
            "description": str(desc),
            "uom": str(uom),
            "is_currency": is_curr or str(uom) == "$$$",
        }
    if isinstance(entry, dict) and "description" in entry:
        uom = str(entry.get("uom", "EA"))
        is_curr = bool(entry.get("is_currency", False)) or uom == "$$$"
        return {
            "cat": cat_padded,
            "subcat": subcat_padded,
            "description": str(entry["description"]),
            "uom": uom,
            "is_currency": is_curr,
        }
    return None


def resolve_category(
    cat: str,
    subcat: str = "000",
    is_nv_schema: bool = False,
    state: str = "",
    custom_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve category and subcategory info using custom overrides or USDA FNS standards."""
    cat_padded = str(cat).zfill(2)
    subcat_padded = str(subcat).zfill(3)

    # 1. User-configured custom category overrides (state-scoped first, then flat keys)
    if isinstance(custom_overrides, dict) and custom_overrides:
        state_key = state.strip().upper() if state else ""
        search_scopes = []
        if state_key and isinstance(custom_overrides.get(state_key), dict):
            search_scopes.append(custom_overrides[state_key])
        search_scopes.append(custom_overrides)

        key_exact = f"{cat_padded}/{subcat_padded}"
        for scope in search_scopes:
            for k in (key_exact, cat_padded):
                if k in scope:
                    parsed = _coerce_override_entry(scope[k], cat_padded, subcat_padded)
                    if parsed:
                        return parsed

    # 2. Subcategory refinements (applies across USDA FNS states)
    if (cat_padded, subcat_padded) in USDA_SUBCAT_OVERRIDES:
        desc, uom, is_curr = USDA_SUBCAT_OVERRIDES[(cat_padded, subcat_padded)]
        return {
            "cat": cat_padded,
            "subcat": subcat_padded,
            "description": desc,
            "uom": uom,
            "is_currency": is_curr,
        }

    # 3. Standard USDA fallback
    if cat_padded in USDA_CATEGORY_MAP:
        desc, uom, is_curr = USDA_CATEGORY_MAP[cat_padded]
        return {
            "cat": cat_padded,
            "subcat": subcat_padded,
            "description": desc,
            "uom": uom,
            "is_currency": is_curr,
        }

    # 4. Generic fallback for unknown category
    return {
        "cat": cat_padded,
        "subcat": subcat_padded,
        "description": f"Category {cat_padded}",
        "uom": "EA",
        "is_currency": False,
    }


def format_balance(amount: float, is_currency: bool = False, uom: str = "") -> str:
    """Format numeric balance as currency or unit quantity."""
    if is_currency or uom == "$$$":
        if amount < 0:
            return f"-${abs(amount):,.2f}"
        return f"${amount:,.2f}"
    return f"{amount:,.2f}"


# POS-level /PAYRCODE= response codes across Buypass, Worldpay, RBSLynk, WinEPS
POS_RESPONSE_CODES: Dict[str, str] = {
    "00": "Approved",
    "0": "Approved",
    "000": "Approved",
    "AP": "Approved",
    "10": "Partial Approval",
    "HR": "Host Reject / Declined",
    "ND": "Not Approved / Declined",
    "CA": "Cancelled / Aborted",
    "NR": "No Response / Host Offline",
    "TO": "Host Timeout",
    "BR": "Bad Request / Format Error",
    "OE": "Operator / Entry Error",
}

# Host / ISO-8583 / EBT /PAYHOSTCODE= response codes
HOST_RESPONSE_CODES: Dict[str, str] = {
    "00": "Approved",
    "000": "Approved",
    "10": "Partial Approval",
    "13": "Invalid Transaction Amount",
    "39": "Host Rejected / No Credit Account",
    "51": "Insufficient Funds",
    "52": "No Checking Account",
    "53": "SAF / No Savings Account",
    "54": "Expired Card / Host Offline",
    "55": "Invalid PIN",
    "75": "PIN Tries Exceeded",
    "205": "Host Offline / Unavailable",
    "ND": "Not Approved / Host Declined",
    "2Q": "Host Error — Please Retry",
    "2G": "Invalid Transaction",
    "!3": "Invalid PIN",
    "!5": "Over PIN Retry Limit",
    "!8": "Invalid Account",
    "!D": "Amount Exceeds Limit (Enter < Amt)",
    "!J": "Insufficient EBT Funds",
}


def describe_response_code(code: str, is_host: bool = False) -> str:
    """Return human-readable description for a POS (/PAYRCODE) or Host (/PAYHOSTCODE) code."""
    key = str(code or "").strip().upper()
    if not key:
        return ""
    primary = HOST_RESPONSE_CODES if is_host else POS_RESPONSE_CODES
    secondary = POS_RESPONSE_CODES if is_host else HOST_RESPONSE_CODES
    if key in primary:
        return primary[key]
    if key in secondary:
        return secondary[key]
    return "Host-specific response code"

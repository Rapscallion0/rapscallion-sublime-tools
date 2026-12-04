"""APL (Approved Product List) Parser and In-Memory Lookup Engine.

Parses USDA / State WIC Direct Store Delivery fixed-width APL files
(specifically D4 item records and D6 category hierarchy records).
Provides fast normalization, UPC/PLU resolution, and window-level session caching.
"""

import os
from typing import Dict, Any, Optional, List, Tuple
from .usda_fallback import resolve_category

_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
}


def _format_apl_date(raw: str) -> str:
    val = raw.strip()
    if len(val) == 8 and val.isdigit():
        return f"{val[0:4]}-{val[4:6]}-{val[6:8]}"
    return val


class APLDatabase:
    """In-memory index for a single parsed APL file."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.file_name = os.path.basename(file_path)
        self.agency_code: str = ""
        self.state_code: str = ""
        self.effective_date: str = ""
        self.unique_upc_count: int = 0
        self.mtime: float = 0.0

        # Ordered unique D4 items for interactive search
        self.unique_items: List[Dict[str, Any]] = []

        # UPC Lookups: key -> dict of item attributes
        self.upc_map: Dict[str, Dict[str, Any]] = {}

        # Category Lookups: (cat, subcat) -> dict of category metadata
        self.cat_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

        self._parse()

    def is_stale(self) -> bool:
        """Return True if the backing APL file has been modified on disk since parsing."""
        try:
            if not self.file_path or not os.path.isfile(self.file_path):
                return False
            return os.path.getmtime(self.file_path) != self.mtime
        except OSError:
            return False

    def _parse(self) -> None:
        """Parse fixed-width lines from the APL file."""
        if not os.path.exists(self.file_path):
            return

        try:
            self.mtime = os.path.getmtime(self.file_path)
        except OSError:
            self.mtime = 0.0

        with open(self.file_path, "r", encoding="latin1", errors="replace") as f:
            for line in f:
                if len(line) < 10:
                    continue

                rec_type = line[0:2]

                # A1: Header Record
                if rec_type == "A1":
                    self.effective_date = line[8:16].strip()
                    ag = line[68:74].strip() if len(line) >= 74 else ""
                    if not ag and len(line) >= 60:
                        ag = line[56:60].strip()
                    self.agency_code = ag
                    if len(ag) >= 2 and ag[-2:].isalpha():
                        self.state_code = ag[-2:].upper()

                # D6: Category & Subcategory Definition
                elif rec_type == "D6":
                    if len(line) < 184:
                        continue
                    cat = line[79:81].strip().zfill(2)
                    cat_desc = line[81:131].strip()
                    subcat = line[131:134].strip().zfill(3)
                    subcat_desc = line[134:184].strip()
                    uom = line[184:194].strip() if len(line) >= 194 else ""

                    entry = {
                        "cat": cat,
                        "cat_desc": cat_desc,
                        "subcat": subcat,
                        "subcat_desc": subcat_desc,
                        "uom": uom,
                        "is_currency": (uom == "$$$" or (cat == "19" and not uom)),
                    }
                    self.cat_map[(cat, subcat)] = entry
                    if (cat, "000") not in self.cat_map:
                        self.cat_map[(cat, "000")] = entry

                # D4: UPC / PLU Item Record
                elif rec_type == "D4":
                    if len(line) < 184:
                        continue
                    raw_upc = line[12:29].strip()
                    desc = line[29:79].strip()
                    cat = line[79:81].strip().zfill(2)
                    cat_desc = line[81:131].strip()
                    subcat = line[131:134].strip().zfill(3)
                    subcat_desc = line[134:184].strip()
                    uom = line[184:194].strip() if len(line) >= 194 else ""
                    size = line[194:204].strip() if len(line) >= 204 else ""
                    size_uom = line[204:214].strip() if len(line) >= 214 else ""

                    raw_bqty = line[194:199].strip() if len(line) >= 199 else ""
                    raw_psize = line[199:204].strip() if len(line) >= 204 else ""
                    benefit_qty = (int(raw_bqty) / 100.0) if raw_bqty.isdigit() else None
                    package_size = (int(raw_psize) / 100.0) if raw_psize.isdigit() else None
                    eff_date = _format_apl_date(line[277:285]) if len(line) >= 285 else ""
                    end_date = _format_apl_date(line[285:293]) if len(line) >= 293 else ""
                    flags = line[293:296].strip() if len(line) >= 296 else ""

                    self.unique_upc_count += 1
                    item_info = {
                        "raw_upc": raw_upc,
                        "description": desc,
                        "cat": cat,
                        "cat_desc": cat_desc,
                        "subcat": subcat,
                        "subcat_desc": subcat_desc,
                        "uom": uom,
                        "size": size,
                        "size_uom": size_uom,
                        "benefit_qty": benefit_qty,
                        "package_size": package_size,
                        "effective_date": eff_date,
                        "end_date": end_date,
                        "flags": flags,
                        "is_currency": (uom == "$$$" or (cat == "19" and not uom)),
                    }
                    self.unique_items.append(item_info)

                    # Index by raw 17-char string
                    self.upc_map[raw_upc] = item_info

                    # Index by stripped UPC (no leading zeroes)
                    stripped = raw_upc.lstrip("0")
                    if stripped and stripped not in self.upc_map:
                        self.upc_map[stripped] = item_info

                    # Index produce PLUs (100000000000XXXXX)
                    if raw_upc.startswith("100000000000"):
                        plu_tail = raw_upc[12:]
                        if plu_tail and plu_tail not in self.upc_map:
                            self.upc_map[plu_tail] = item_info
                        plu_nozero = plu_tail.lstrip("0")
                        if plu_nozero and plu_nozero not in self.upc_map:
                            self.upc_map[plu_nozero] = item_info
                        if len(plu_nozero) == 5 and plu_nozero[:4] not in self.upc_map:
                            self.upc_map[plu_nozero[:4]] = item_info

    def lookup_upc(self, upc: str) -> Optional[Dict[str, Any]]:
        """Look up item metadata for a given UPC or PLU string."""
        if not upc:
            return None

        clean_upc = str(upc).strip()

        # 1. Direct match
        if clean_upc in self.upc_map:
            return self.upc_map[clean_upc]

        # 2. Stripped leading zeroes
        stripped = clean_upc.lstrip("0")
        if stripped and stripped in self.upc_map:
            return self.upc_map[stripped]

        # 3. 17-digit zero padded
        padded_17 = clean_upc.zfill(17)
        if padded_17 in self.upc_map:
            return self.upc_map[padded_17]

        # 4. PLU produce check: prefix '1' padded to 17 digits using stripped zeros
        if stripped and len(stripped) <= 6:
            plu_padded = ("1" + stripped.zfill(16))[-17:]
            if plu_padded in self.upc_map:
                return self.upc_map[plu_padded]

        # 5. Check if stripped without check digit matches
        if len(stripped) > 4:
            no_chk = stripped[:-1]
            if no_chk in self.upc_map:
                return self.upc_map[no_chk]

        return None

    def lookup_category(
        self,
        cat: str,
        subcat: str = "000",
        is_nv_schema: bool = False,
        state: str = "",
        custom_overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Look up category metadata from APL, with fallback to USDA standards."""
        cat_p = str(cat).zfill(2)
        subcat_p = str(subcat).zfill(3)

        # 1. Exact match (cat, subcat)
        if (cat_p, subcat_p) in self.cat_map:
            ent = self.cat_map[(cat_p, subcat_p)]
            cat_desc = ent.get("cat_desc", "")
            sub_desc = ent.get("subcat_desc", "")
            if subcat_p != "000" and cat_desc and sub_desc and sub_desc.lower() != cat_desc.lower():
                desc = f"{cat_desc} - {sub_desc}"
            else:
                desc = cat_desc or sub_desc
            return {
                "cat": cat_p,
                "subcat": subcat_p,
                "description": desc,
                "subcat_desc": sub_desc,
                "uom": ent["uom"],
                "is_currency": ent["is_currency"],
            }

        # 2. General category match (cat, "000")
        if (cat_p, "000") in self.cat_map:
            ent = self.cat_map[(cat_p, "000")]
            return {
                "cat": cat_p,
                "subcat": subcat_p,
                "description": ent["cat_desc"],
                "subcat_desc": ent["subcat_desc"],
                "uom": ent["uom"],
                "is_currency": ent["is_currency"],
            }

        # 3. Fallback to custom overrides / standard USDA definitions
        return resolve_category(
            cat_p,
            subcat_p,
            is_nv_schema=is_nv_schema,
            state=state,
            custom_overrides=custom_overrides,
        )

    def search_items(self, query: str, limit: int = 200) -> List[Dict[str, Any]]:
        """Search indexed D4 items by UPC, PLU, description keywords, or `cat:XX` filter."""
        tokens = [t for t in str(query or "").strip().lower().split() if t]
        if not tokens:
            return self.unique_items[:limit]

        cat_filters: List[str] = []
        text_tokens: List[str] = []
        for tok in tokens:
            if tok.startswith("cat:") and len(tok) > 4:
                cat_filters.append(tok[4:])
            else:
                text_tokens.append(tok)

        ranked: List[Tuple[int, Dict[str, Any]]] = []
        for it in self.unique_items:
            if cat_filters:
                cat_full = f"{it['cat']}/{it['subcat']}".lower()
                if not any(cf == it["cat"].lower() or cf == cat_full for cf in cat_filters):
                    continue

            if text_tokens:
                raw_upc = it["raw_upc"].lower()
                stripped_upc = raw_upc.lstrip("0")
                desc_lower = it["description"].lower()
                haystack = " ".join([
                    raw_upc,
                    stripped_upc,
                    desc_lower,
                    it["cat"].lower(),
                    it["cat_desc"].lower(),
                    it["subcat_desc"].lower(),
                    it["uom"].lower(),
                ])
                if not all(t in haystack for t in text_tokens):
                    continue

                if len(text_tokens) == 1 and text_tokens[0] in (raw_upc, stripped_upc):
                    score = 0
                elif all(desc_lower.startswith(t) for t in text_tokens[:1]):
                    score = 1
                else:
                    score = 2
            else:
                score = 1

            ranked.append((score, it))

        ranked.sort(key=lambda pair: (pair[0], pair[1]["description"]))
        return [pair[1] for pair in ranked[:limit]]


# Global window session cache: window_id -> APLDatabase
_WINDOW_APL_CACHE: Dict[int, APLDatabase] = {}


def get_cached_apl(window_id: int, auto_reload: bool = True) -> Optional[APLDatabase]:
    """Retrieve active APL database for the specified window session, reloading if modified on disk."""
    db = _WINDOW_APL_CACHE.get(window_id)
    if db is not None and auto_reload and db.is_stale():
        try:
            reloaded = APLDatabase(db.file_path)
            _WINDOW_APL_CACHE[window_id] = reloaded
            return reloaded
        except Exception as e:
            print(f"[RapscallionEWicParser] Failed to reload modified APL {db.file_path}: {e}")
    return db


def set_cached_apl(window_id: int, apl_db: APLDatabase) -> None:
    """Store active APL database for the specified window session."""
    _WINDOW_APL_CACHE[window_id] = apl_db


def clear_apl_cache(window_id: Optional[int] = None) -> None:
    """Clear cached APL database for a window or all windows."""
    if window_id is not None:
        _WINDOW_APL_CACHE.pop(window_id, None)
    else:
        _WINDOW_APL_CACHE.clear()


def discover_candidate_apls(active_file_path: Optional[str] = None, project_folders: Optional[List[str]] = None) -> List[str]:
    """Search case-insensitively (up to 2 levels deep) for candidate *.apl and *apl*.txt files."""
    candidates = []
    seen = set()

    search_dirs = []
    if active_file_path and os.path.isfile(active_file_path):
        search_dirs.append(os.path.dirname(active_file_path))

    if project_folders:
        for folder in project_folders:
            if os.path.isdir(folder) and folder not in search_dirs:
                search_dirs.append(folder)

    for s_dir in search_dirs:
        for root, dirs, files in os.walk(s_dir):
            rel = os.path.relpath(root, s_dir)
            depth = 0 if rel == "." else rel.count(os.sep) + 1
            if depth >= 2:
                dirs[:] = []
            else:
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
            for fname in files:
                lower = fname.lower()
                if lower.endswith(".apl") or ("apl" in lower and lower.endswith(".txt")):
                    full_p = os.path.normpath(os.path.join(root, fname))
                    norm_key = os.path.normcase(os.path.abspath(full_p))
                    if norm_key not in seen and os.path.isfile(full_p):
                        seen.add(norm_key)
                        candidates.append(full_p)

    return sorted(candidates)

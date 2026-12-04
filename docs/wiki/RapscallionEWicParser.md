# RapscallionEWicParser

Buypass/FIS, RBSLynk ISO, Worldpay ISO, and WinEPS E-WIC POS log decoder across V3 (`*.sls`) and V4 (`*.sl4`) logs, with multi-state TLV & `PS047`/`PS034` unpacking, APL catalog cross-referencing & search, live hover inspection, and an interactive HTML dashboard.

## Key Features
- **Full V3 & V4 POS Log Decoding**: Extracts V3 `ts="..."` and V4 `HH:MM:SS.mmm|` timestamps (handling UTF-8 BOMs), skips non-WIC tender rows, classifies 8 distinct statuses (`APPROVED`, `PARTIAL`, `SAF APPROVAL`, `LOCAL APPROVAL`, `CANCELLED`, `OFFLINE`, `DECLINED`, `VOID / REVERSAL`), links voids to original purchases for Net WIC Settled totals, and isolates retries and multiplexed lanes (`|id:N|`).
- **Hardened TLV, `PS047`/`PS034` & Analytics Engine**: Supports 14-digit (`EA014`), 13-digit (`EA013`), and 11-digit (`EA011`) TLV schemas, `PS047`/`PS034` host NTE item adjustments, `qty * price` extended basket totals, `EF008` expiration warnings, cross-transaction Card Continuity drift detection, Failure/Decline Breakdown tables, Top NTE-Reduced Items rollups, Batch Folder Audits across `.sls`/`.sl4` directories, TLV Snapshot Diffing (`Ctrl+Alt+W, V`), and USDA FNS standard categories with optional `custom_category_overrides`.
- **APL Catalog Cross-Referencing & Search**: Resolves 17-digit UPCs/PLUs cleanly, parses `A1` agency/state metadata and `D4` dates, auto-reloads modified `.apl` files, auto-uses the active cached APL (`auto_use_cached_apl`), shows an APL status bar indicator, and supports instant search (`Ctrl+Alt+W, F`).
- **Interactive Debugging, Report Controls & Exports**: Hover tooltips decode inline TLV balances, `PS047`/`PS034` tags, APL UPCs, POS/Host response codes, clickable `.dwr`/`.xml`/`.ini`/`.dat`/`.apl` artifact links, and report UPC/Category/RCode cells (`EwicLogHoverListener`); inline report `PhantomSet` pills (`[Open in Log]`, `[Copy Table]`, `[Export JSON]`, `[Pin Diff A]`), `[` / `]` issue jumping, split-pane log sync (`Ctrl+Alt+W, Y`), in-place report filtering (`Ctrl+Alt+W, R`), reconciliation sanity checks, and log gutter markers (`Ctrl+Alt+W, H`); interactive HTML dashboard features SVG charts, multi-facet filters, sortable summary tables, 2-card Compare Drawer, localStorage analyst triage + Export JSON, and Print Flagged PDF.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+W` / macOS `Super+Alt+W`) |
| :--- | :--- | :--- |
| Parse Selected Card Balances / PS Tags | `Raps: WIC - Parse Selected Card Balances` | `Ctrl+Alt+W, S` |
| Analyze Transaction by ID | `Raps: WIC - Analyze Transaction by Invoice / Sequence / Auth #` | `Ctrl+Alt+W, I` |
| Audit Transaction at Cursor | `Raps: WIC - Audit Transaction at Cursor` | `Ctrl+Alt+W, T` |
| Audit All Transactions in Log | `Raps: WIC - Audit All Transactions in Log` | `Ctrl+Alt+W, A` |
| Audit Transaction Order (Log Trace) | `Raps: WIC - Audit Transaction Order (Log Trace)` | `Ctrl+Alt+W, O` |
| Batch Audit Log Folder | `Raps: WIC - Batch Audit Log Folder…` | `Ctrl+Alt+W, M` |
| Diff Two TLV Snapshots | `Raps: WIC - Diff Two TLV Snapshots` | `Ctrl+Alt+W, V` |
| Toggle Log Gutter Highlights | `Raps: WIC - Toggle Log Gutter Highlights` | `Ctrl+Alt+W, H` |
| Jump to Transaction in Log | `Raps: WIC - Jump to Transaction in Log…` | `Ctrl+Alt+W, J` |
| Export Report (CSV / JSON / HTML / MD) | `Raps: WIC - Export Report (CSV / JSON / HTML / MD)…` | `Ctrl+Alt+W, E` |
| View Report in Browser | `Raps: WIC - View Report in Browser` | `Ctrl+Alt+W, B` |
| Set Report Output Destination | `Raps: WIC - Set Report Output Destination…` | `Ctrl+Alt+W, D` |
| Load APL Catalog File | `Raps: WIC - Load APL Catalog File…` | `Ctrl+Alt+W, L` |
| Search Loaded APL Catalog | `Raps: WIC - Search Loaded APL Catalog…` | `Ctrl+Alt+W, F` |
| Clear Active APL Cache | `Raps: WIC - Clear Active APL Cache` | `Ctrl+Alt+W, C` |
| Filter Current Audit Report | `Raps: WIC - Filter Current Audit Report…` | `Ctrl+Alt+W, R` |
| Toggle Report Split-Pane Sync | `Raps: WIC - Toggle Report Split-Pane Sync` | `Ctrl+Alt+W, Y` |
| Toggle Report Inline Action Lenses | `Raps: WIC - Toggle Report Inline Action Lenses` | `Ctrl+Alt+W, P` |
| Next / Previous Report Issue | — *(Active in Report Views)* | `]` / `[` |

Customize keybindings or settings via **Preferences > Package Settings > Rapscallion Tools > E-WIC Log Parser**.

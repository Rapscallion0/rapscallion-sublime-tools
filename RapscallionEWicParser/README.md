# RapscallionEWicParser

Buypass/FIS, RBSLynk ISO, Worldpay ISO, and WinEPS E-WIC POS log decoder across V3 (`*.sls`) and V4 (`*.sl4`) logs, featuring multi-state TLV unpacking, `PS047`/`PS034` NTE decoding, APL catalog cross-referencing & search, live hover inspection, clickable log jumps, and an interactive HTML dashboard.

## Key Features

- **Full V3 & V4 POS Log Decoding**:
  - Extracts V3 `ts="..."` and V4 `HH:MM:SS.mmm|` timestamps (handling UTF-8 BOM headers cleanly).
  - Filters non-WIC tender rows (`/CARDTYPE=W`) and distinguishes 8 statuses: `APPROVED`, `PARTIAL`, `SAF APPROVAL`, `LOCAL APPROVAL`, `CANCELLED`, `OFFLINE`, `DECLINED`, and `VOID / REVERSAL` — including WinEPS `/PAYTENDAMNT=0.00` approved settlements and automatic void-to-purchase Net WIC Settled totals.
  - Correlates inquiry cycles safely across retries and multiplexed lanes (`|id:N|`), separating store/coupon discounts from `PS047` host NTE savings and computing extended `qty * price` basket totals.
- **Hardened Multi-State TLV & Analytics Engine**:
  - Supports 14-digit (`EA014`), 13-digit (`EA013`), and 11-digit (`EA011`) TLV schemas with overflow resync, `YYYYMMDD` expiration checks (`EF008` expired/expiring-soon warnings), `PS047`/`PS034` purchase summary decoding, and cross-transaction **Card Continuity** drift detection.
  - Uses USDA FNS national category definitions with optional `custom_category_overrides`, Failure & Decline Breakdown rollups, Top NTE-Reduced Items tables, **Batch Folder Audits** (`.sls`/`.sl4` rollup to Markdown, CSV, JSON, or Browser), and side-by-side **TLV Snapshot Diff** (`Ctrl+Alt+W, V`).
- **APL Catalog Cross-Referencing & Search**:
  - Resolves 17-digit UPCs/PLUs cleanly, parses `A1` agency/state metadata and `D4` dates, auto-reloads modified `.apl` files, auto-reuses the active window APL (`auto_use_cached_apl`), displays an APL status bar badge, and provides interactive search (`Ctrl+Alt+W, F`).
- **Interactive Debugging, Dashboards & Multi-Format Exports**:
  - **Live Hover (`EwicLogHoverListener`)**: Hover over TLV balances, `PS047`/`PS034` summaries, APL UPCs, POS/Host response codes, or referenced `.dwr`/`.xml`/`.ini`/`.dat`/`.apl` files inside logs — plus UPC/Cat/Response cells inside audit reports.
  - **Interactive Report Controls**: Inline `PhantomSet` action pills (`[Open in Log]`, `[Copy Table]`, `[Export JSON]`, `[Pin Diff A]`), `[` / `]` warning navigation, split-pane log sync (`Ctrl+Alt+W, Y`), in-place report filtering (`Ctrl+Alt+W, R`), and basket-to-paid reconciliation sanity checks.
  - **Log Gutter Highlights (`Ctrl+Alt+W, H`)**: Toggle green/blue/red gutter markers directly in open POS logs for approved settlements, inquiries, and declined/void/warned events.
  - **Direct Log Jumps**: Press `Enter` on report table rows (`ewic_jump_to_report_line`), hover `Line` / `Log Line` cells, or use **Jump to Transaction in Log…** (`Ctrl+Alt+W, J`).
  - **Interactive HTML Dashboard & 5-Target Export (`Ctrl+Alt+W, E`)**: Export to Balance CSV, Basket Items CSV, JSON, Standalone Interactive HTML (inline SVG charts, multi-facet filters, Changed Categories Only, sortable summary tables, per-card Copy TSV/Ticket, 2-card Compare Drawer, localStorage analyst triage + Export JSON, and Print Flagged PDF), or Markdown.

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

## Settings & Configuration

Customize settings or keybindings via **Preferences > Package Settings > Rapscallion Tools > E-WIC Log Parser**.

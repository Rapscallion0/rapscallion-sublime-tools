# RapscallionEWicParser

Buypass/FIS, RBSLynk ISO, Worldpay ISO, and WinEPS E-WIC POS log decoder across V3 (`*.sls`) and V4 (`*.sl4`) logs, featuring multi-state TLV unpacking, APL catalog cross-referencing, live log hover inspection, clickable log jumps, and multi-format reconciliation exports.

## Key Features

- **Full V3 & V4 POS Log Decoding**:
  - Extracts both V3 `ts="..."` and V4 `HH:MM:SS.mmm|` timestamps (handling UTF-8 BOM headers cleanly).
  - Filters non-WIC tender rows (`/CARDTYPE=W`) and accurately identifies `APPROVED`, `PARTIAL`, `DECLINED`, and `VOID / REVERSAL` statuses — including WinEPS `/PAYTENDAMNT=0.00` approved settlements with `RCODE=00` / `DISPLAY='APPROVED'`.
  - Correlates balance inquiries to nearest-first settlement/purchase cycles across multiplexed POS lanes without mis-attaching trailing transactions.
- **Hardened Multi-State TLV Engine**:
  - Supports 14-digit (`EA014`), 13-digit (`EA013`), and 11-digit (`EA011`) TLV schemas with overflow resync and `YYYYMMDD` benefit expiration checks.
  - Scopes Nevada (`NV`/`NZ`) category-code overrides (`is_nv_schema`) cleanly without corrupting standard USDA states.
- **APL Catalog Cross-Referencing & Benefit Reconciliation**:
  - Resolves 17-digit UPCs/PLUs accurately, honors explicit units of measure, reconciles omitted exhausted categories and negative void restorations, and computes NTE price-reduction savings without penny-rounding drift.
  - Discovers `.apl` catalogs asynchronously across open workspace folders (with manual override and cache reset).
- **Interactive Log Inspection & Multi-Format Exports**:
  - **Live Hover (`EwicLogHoverListener`)**: Hover over TLV hex/ASCII payloads, APL UPCs, or POS response codes inside logs for instant decoded tooltips.
  - **Direct Log Jumps**: Click `Log Line` links inside HTML reports, press `Enter` on trace rows (`ewic_jump_to_log_line`), or use **Jump to Transaction in Log…** (`Ctrl+Alt+W, J`).
  - **Multi-Format Export**: Export parsed transaction audits and benefit reconciliations to CSV, JSON, HTML, or Markdown (`Ctrl+Alt+W, E`).

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+W` / macOS `Super+Alt+W`) |
| :--- | :--- | :--- |
| Parse Selected Card Balances | `Raps: WIC - Parse Selected Card Balances` | `Ctrl+Alt+W, S` |
| Analyze Transaction by ID | `Raps: WIC - Analyze Transaction by Invoice / Sequence / Auth #` | `Ctrl+Alt+W, I` |
| Audit All Transactions in Log | `Raps: WIC - Audit All Transactions in Log` | `Ctrl+Alt+W, A` |
| Jump to Transaction in Log | `Raps: WIC - Jump to Transaction in Log…` | `Ctrl+Alt+W, J` |
| Export Report (CSV / JSON / HTML / MD) | `Raps: WIC - Export Report (CSV / JSON / HTML / MD)…` | `Ctrl+Alt+W, E` |
| Audit Transaction Order (Log Trace) | `Raps: WIC - Audit Transaction Order (Log Trace)` | `Ctrl+Alt+W, O` |
| View Report in Browser | `Raps: WIC - View Report in Browser` | `Ctrl+Alt+W, B` |
| Set Report Output Destination | `Raps: WIC - Set Report Output Destination…` | `Ctrl+Alt+W, D` |
| Load APL Catalog File | `Raps: WIC - Load APL Catalog File…` | `Ctrl+Alt+W, L` |
| Clear Active APL Cache | `Raps: WIC - Clear Active APL Cache` | `Ctrl+Alt+W, C` |

## Settings & Configuration

Customize settings or keybindings via **Preferences > Package Settings > Rapscallion Tools > E-WIC Log Parser**.

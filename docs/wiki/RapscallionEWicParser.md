# RapscallionEWicParser

Buypass/FIS, RBSLynk ISO, Worldpay ISO, and WinEPS E-WIC POS log decoder across V3 (`*.sls`) and V4 (`*.sl4`) logs, with multi-state TLV unpacking, APL catalog cross-referencing, live hover inspection, and multi-format reconciliation exports.

## Key Features
- **Full V3 & V4 POS Log Decoding**: Extracts V3 `ts="..."` and V4 `HH:MM:SS.mmm|` timestamps (handling UTF-8 BOM), skips non-WIC tender rows, detects `APPROVED` / `PARTIAL` / `DECLINED` / `VOID / REVERSAL` statuses (including WinEPS `/PAYTENDAMNT=0.00` approved settlements), and links inquiry cycles nearest-first across multiplexed lanes.
- **Hardened TLV & Multi-State Engine**: Supports 14-digit (`EA014`), 13-digit (`EA013`), and 11-digit (`EA011`) TLV schemas with overflow resync and `YYYYMMDD` expiration checks; scopes Nevada (`NV`/`NZ`) category overrides cleanly without corrupting standard USDA states.
- **APL Catalog Cross-Referencing & Reconciliation**: Resolves 17-digit UPCS/PLUs cleanly, honors explicit UOMs, reconciles omitted exhausted categories and negative void restorations, computes NTE savings and executive summaries without penny-rounding drift, and searches asynchronously across open workspace folders.
- **Interactive Debugging & Exports**: Hover tooltips decode inline TLV strings, APL UPCs, and POS response codes (`EwicLogHoverListener`); click `Log Line` links inside reports or press `Enter` on log trace rows (`ewic_jump_to_log_line`) to jump directly into the log; jump transactions (`ewic_jump_to_transaction`); export reports to CSV, JSON, HTML, or Markdown (`ewic_export_report`).

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+W` / macOS `Super+Alt+W`) |
| :--- | :--- | :--- |
| Parse Selected Card Balances | `Raps: WIC - Parse Selected Card Balances` | `Ctrl+Alt+W, S` |
| Analyze Transaction by ID | `Raps: WIC - Analyze Transaction by Invoice / Sequence / Auth #` | `Ctrl+Alt+W, I` |
| Audit All Transactions in Log | `Raps: WIC - Audit All Transactions in Log` | `Ctrl+Alt+W, A` |
| Jump to Transaction in Log | `Raps: WIC - Jump to Transaction in Log…` | `Ctrl+Alt+W, J` |
| Export Report (CSV / JSON / HTML / MD) | `Raps: WIC - Export Report (CSV / JSON / HTML / MD)…` | `Ctrl+Alt+W, E` |
| Audit Transaction Order Log Trace | `Raps: WIC - Audit Transaction Order (Log Trace)` | `Ctrl+Alt+W, O` |
| View Report in Browser | `Raps: WIC - View Report in Browser` | `Ctrl+Alt+W, B` |
| Set Report Output Destination | `Raps: WIC - Set Report Output Destination…` | `Ctrl+Alt+W, D` |
| Load APL Catalog File | `Raps: WIC - Load APL Catalog File…` | `Ctrl+Alt+W, L` |
| Clear Active APL Cache | `Raps: WIC - Clear Active APL Cache` | `Ctrl+Alt+W, C` |

Customize keybindings or settings via **Preferences > Package Settings > Rapscallion Tools > E-WIC Log Parser**.

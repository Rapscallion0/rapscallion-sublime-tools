# RapscallionSILTools

In-memory SQLite query engine, synchronized 10-column rainbow syntax highlighter, interactive field hover inspector, table profiler, and comment-safe column aligner for **SIL (`@CREATE(...)`)**, **CSV**, and **TSV** files.

## Key Features
- **Cached In-Memory SQLite Engine**: Streams large SIL/CSV/TSV files into an in-memory `sqlite3` database on a background thread with a styled bottom progress panel (`progress_display_mode`: `"panel"` / `"banner"` / `"popup"` / `"status_bar"`), live row count & CSS percentage bar telemetry, clickable `[Cancel]`, green `SIL Ready` completion flash, and persistent `sil_cache_status` status bar badge (`SIL Ready: ...`). Caches connections per open view (`SIL_DB_CACHE`, LRU-managed), automatically invalidating on edits and cleaning up when views close.
- **Persistent SQL Query Bar (`Alt+Q`)**: Top-pinned toolbar (`▶ Run`, `⏹ Cancel`, `⊞ Cols`, `★ Save`, `Fmt:`, `Max:`, `↺ Reuse`, `✕ Esc`) with `SIL SQL` syntax highlighting (green `--` and `/* ... */` comments), multi-line editing (`Ctrl+Enter` / `Shift+Enter`), `Alt+G` column picker, `Up`/`Down` history navigation, and contextual `[Fetch All]` / `[Change Max…]` links when results are truncated.
- **Interactive Hover Actions**: Displays column name, index, and value with clickable **Filter `=`**, **Filter `!=`**, **Freq**, and **Copy** links.
- **Persistent Query History & Starred Queries**: Saves history and named queries across restarts in `Packages/User/RapscallionSILTools_queries.json`, surfaced in **Query Presets & History** (`Ctrl+Alt+I, P`).
- **5 Export Formats**: Output results as `CSV`, aligned `Markdown`, `TSV`, structured `JSON`, or re-ingestible **`SIL` (`@CREATE(...)`)** subset dumps, with configurable metadata placement (`header`/`footer`/`none`) and results tab reuse.
- **Large-File (89 MB+) Safety & Speed**: UI row guard (`max_result_rows`, default `50,000`) with quick presets/custom picker (`Set Max Result Rows…`, Query Bar `Max:` pill, Re-run Once vs Save as Default choice), automatic override for top-level SQL `LIMIT` clauses (`respect_explicit_sql_limit`), cancelable queries (`conn.interrupt()`), and on-demand in-memory column indexing (`CREATE INDEX IF NOT EXISTS`).
- **1-Click Table Profile (`Ctrl+Alt+I, T`)**: Instant column statistical summary (`#`, `Column`, `Type`, `Non-Null`, `% Null`, `Distinct`, `Min`, `Max`, `Sample`) available via shortcut, Command Palette, and Context Menu.
- **SQL Query Scratchpad & Comment-Safe Alignment**: Multi-table, type-annotated SQL completions (`Col (TYPE)`, `OTHER_TBL.col`) in the Scratchpad (`Ctrl+Alt+Q`), plus `Alt+A` alignment that respects `#` and `--` comment lines.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord / Shortcut |
| :--- | :--- | :--- |
| Query with SQLite | `Raps: SIL - Query with SQLite` | `Ctrl+Alt+I, Q` / `Alt+Q` |
| Column Frequency Analysis | `Raps: SIL - Frequency Analysis on Column` | `Ctrl+Alt+I, F` / `Alt+F` |
| Go to Column / Pick Column | `Raps: SIL - Go to Column / Schema Inspector` | `Ctrl+Alt+I, G` / `Alt+G` |
| Align Table Columns | `Raps: SIL - Align Table Columns` | `Ctrl+Alt+I, A` / `Alt+A` |
| Open SQL Query Scratchpad | `Raps: SIL - Open SQL Query Scratchpad` | `Ctrl+Alt+I, S` / `Ctrl+Alt+Q` |
| Execute Scratchpad / Query Bar | — | `Ctrl+Enter` *(scratchpad)* / `Enter` *(query bar)* |
| Query Presets & History | `Raps: SIL - Query Presets & History` | `Ctrl+Alt+I, P` |
| Table Profile / Schema Summary | `Raps: SIL - Table Profile / Schema Summary` | `Ctrl+Alt+I, T` *(also Context Menu)* |
| Save / Star SQL Query | `Raps: SIL - Save / Star SQL Query` | Command Palette / Context Menu |
| Delete Saved SQL Query | `Raps: SIL - Delete Saved SQL Query` | Command Palette |
| Index Column in Cache | `Raps: SIL - Index Column in Cache` | Command Palette / Context Menu |
| Cancel Running Query | `Raps: SIL - Cancel Running Query` | Command Palette / Query Bar (`⏹ Cancel`) |
| Select Result Format | `Raps: SIL - Select Result Format (CSV / MD / TSV / JSON / SIL)` | Command Palette / Context Menu |
| Set Max Result Rows | `Raps: SIL - Set Max Result Rows…` | Command Palette / Context Menu / Query Bar (`Max:`) |
| Toggle Result Format | `Raps: SIL - Toggle Result Format (CSV / Markdown)` | `Ctrl+Alt+I, R` |
| Cycle Query Output Placement | `Raps: SIL - Cycle Query Output Placement (Header / Footer / None)` | Command Palette / Context Menu |
| Toggle Keep Query Bar Open | `Raps: SIL - Toggle Keep Query Bar Open` | Command Palette / Context Menu |
| Toggle Reuse Results Tab | `Raps: SIL - Toggle Reuse Results Tab` | Command Palette / Context Menu |
| Reload / Clear SQLite Cache | `Raps: SIL - Reload / Clear SQLite Cache` | Command Palette / Context Menu |
| Toggle Field Hover | `Raps: SIL - Toggle Field Hover` | `Ctrl+Alt+I, H` |
| Settings & Key Bindings | `Raps: SIL - Settings` / `Raps: SIL - Key Bindings` | Command Palette |
| Documentation | `Raps: SIL - Documentation` | `Ctrl+Alt+I, D` |

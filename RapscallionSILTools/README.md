# Rapscallion Tools - SIL Inspector & Query Engine

**RapscallionSILTools** is a self-contained Sublime Text 4 package designed for parsing, inspecting, color-coding, formatting, profiling, and querying System Integration Language (**SIL `@CREATE(...)`**), **CSV**, and **TSV** datasets (tested on 89 MB+ production extracts).

---

## Features

* **Synchronized 10-Color Rainbow Highlighting (SIL, CSV & TSV):** Bundles `SIL (Rainbow)`, `CSV (Rainbow)`, and `TSV (Rainbow)` syntaxes sharing an identical 10-color cycle (matching headers and data rows across `.sil`, `.csv`, `.tsv`, and exported Results tabs).
* **Lexer-Accurate Parsing & Dynamic Type Inference:** Stateful tuple lexer safely handles consecutive commas inside quotes, standard SQL escaped quotes (`''`), and empty fields without regex corruption, automatically inferring `INTEGER`, `REAL`, or `TEXT` SQLite affinities from sample rows.
* **Cached Non-Blocking In-Memory SQLite Engine (`Alt + Q`):** Streams large SIL/CSV/TSV buffers (preserving leading zeros such as `'00123'` safely as `TEXT`) on a background worker thread with a styled bottom progress panel (live row count, table name, CSS percentage bar, elapsed time, `[Cancel]` abort, `200ms` flicker guard, and green `SIL Ready` completion flash; configurable as `"panel"`, `"banner"`, `"popup"`, or `"status_bar"`) plus a persistent `SIL Ready` / `SIL Updated` status bar cache badge (`sil_cache_status`), LRU-managed in `SIL_DB_CACHE` (`cache_max_views`).
* **Full SQL Updates (`UPDATE` / `DELETE` / `INSERT`) & Surgical Write-Back:** Run `UPDATE`, `DELETE`, and `INSERT` statements (including CTE `WITH ... UPDATE` and multi-statement Scratchpad scripts) against the in-memory SQLite cache with unfiltered `WHERE` confirmation (`confirm_unfiltered_updates`), before/after diff preview (`Ctrl+Alt+I, V`), in-cache Undo (`Ctrl+Alt+I, U`), Discard, Export Updated Copy, and surgical write-back to the source buffer (`Ctrl+Alt+I, W`, 1-step `Ctrl+Z` undoable) that preserves untouched rows, comments, directives, multi-table sections, and column formatting verbatim.
* **Persistent SQL Query Bar & `SIL SQL` Syntax:** Features a pinned Line-0 HTML toolbar (`▶ Run`, `⏹ Cancel`, `⊞ Cols`, `★ Save`, `Fmt:`, `Max:`, `↺ Reuse`, `✕ Esc`, plus contextual `[Diff]`, `[Apply]`, `[Export Copy]`, `[Undo]` buttons when updates are pending), `SIL SQL` syntax highlighting with green (`#6A9955`) single-line (`-- ...`) and block (`/* ... */`) comments, multi-line editing (`Ctrl+Enter` / `Shift+Enter`, `Super+Enter` on macOS), `Enter` to run, `Up`/`Down` history navigation, `Alt+G` column picking, `Esc` to close, and contextual `[Fetch All]` / `[Change Max…]` links whenever results are truncated.
* **Interactive Field Hover & Action Links (SIL, CSV & TSV):** Hover over any data cell or CSV/TSV header row across comma, tab, semicolon, or pipe-delimited files to see its 1-based column index, field name, colored value, and clickable **Filter `=`**, **Filter `!=`**, **Freq**, and **Copy** links (automatically normalized to SQLite column identifiers).
* **Status Bar Column Tracking:** Displays live column indices and header names directly in Sublime Text's status bar as you navigate rows.
* **Persistent Query History & Starred Named Queries:** Automatically retains history and saved/starred queries across restarts in `Packages/User/RapscallionSILTools_queries.json`, accessible alongside analytical templates inside **Query Presets & History** (`Ctrl+Alt+I, P`).
* **5 Export Formats (`CSV`, `Markdown`, `TSV`, `JSON`, `SIL`):** Export query results as `CSV`, aligned GitHub-Flavored `Markdown`, `TSV`, structured `JSON`, or re-ingestible rainbow-highlighted **`SIL` (`@CREATE(...)`)** subset dumps. Configure header/footer query metadata placement (`query_output_placement`, `query_output_include_metadata`) and results tab reuse (`reuse_results_tab`).
* **Iterative Drill-Down Querying:** Run queries directly against `<Table> Results.csv` tabs (`<Table>_SUB` or `DATA` for standalone `Results.csv`) for multi-stage filtering.
* **1-Click Table Profile / Schema Summary (`Ctrl+Alt+I, T`):** Generates a full column profile (`#`, `Column`, `Type`, `Non-Null`, `% Null`, `Distinct`, `Min`, `Max`, `Sample`) via shortcut, Command Palette, or Context Menu.
* **Large-File (89 MB+) Safety & Speed:** Guards UI responsiveness with bounded row fetching (`max_result_rows`, default `50,000`), easy limit presets/custom overrides (`Raps: SIL - Set Max Result Rows…`, Query Bar `Max:` pill, and contextual `[Fetch All]` / `[Change Max…]` links with Re-run Once vs Save as Default choice), automatic bypass when top-level SQL `LIMIT` is present (`respect_explicit_sql_limit: true`), cancelable running queries (`⏹ Cancel` / `conn.interrupt()`), and on-demand SQLite column indexing (**Index Column in Cache**, `CREATE INDEX IF NOT EXISTS`).
* **1-Click Column Frequency (`Alt + F`) & Go to Column (`Alt + G`):** Instant distinct value frequency breakdowns (`GROUP BY`) and fast wide-table column navigation.
* **Comment-Safe Column Alignment (`Alt + A`) & Multi-Line SQL Scratchpad (`Ctrl+Alt+Q`):** Vertically formats jagged tuples or CSV/TSV rows (undo with `Ctrl+Z`) while skipping `#` / `--` comment headers as boundaries and preserving comments verbatim inside selections; opens multi-table, type-annotated SQL Scratchpads (`Col (TYPE)`, `OTHER_TBL.col`).

---

## Key Bindings & Key Chords

All SIL tools feature unified key chords with prefix **`Ctrl+Alt+I`** (macOS: **`Super+Alt+I`**), alongside direct single-stroke shortcuts:

| Key Chord (Win/Linux / macOS) | Direct Shortcut | Context | Command | Description |
| :--- | :--- | :--- | :--- | :--- |
| `Ctrl+Alt+I, Q` / `Super+Alt+I, Q` | `Alt + Q` | SIL / CSV / TSV | `sil_sqlite_query` | Opens / focuses persistent SQLite Query Bar |
| `Ctrl+Alt+I, F` / `Super+Alt+I, F` | `Alt + F` | SIL / CSV / TSV | `sil_column_frequency` | Runs frequency distribution analysis on current column |
| `Ctrl+Alt+I, G` / `Super+Alt+I, G` | `Alt + G` | SIL / CSV / Query Bar | `sil_goto_column` / `sil_query_bar_pick_column` | Go to Column / Schema Inspector or pick column in Query Bar |
| `Ctrl+Alt+I, A` / `Super+Alt+I, A` | `Alt + A` | SIL / CSV / TSV | `sil_align_columns` | Vertically aligns table columns (comment-safe) |
| `Ctrl+Alt+I, S` / `Super+Alt+I, S` | `Ctrl+Alt+Q` (`Super+Alt+Q`) | SIL / CSV / TSV | `sil_open_scratchpad` | Opens multi-line SQL Query Scratchpad |
| `Ctrl+Alt+I, P` / `Super+Alt+I, P` | — | SIL / CSV / TSV | `sil_query_presets` | Opens Saved Queries, Presets & History panel |
| `Ctrl+Alt+I, W` / `Super+Alt+I, W` | — | SIL / CSV / Query Bar | `sil_apply_updates` | Applies pending SQL updates to source buffer |
| `Ctrl+Alt+I, V` / `Super+Alt+I, V` | — | SIL / CSV / Query Bar | `sil_preview_updates` | Opens unified diff preview of pending SQL updates |
| `Ctrl+Alt+I, U` / `Super+Alt+I, U` | — | SIL / CSV / Query Bar | `sil_undo_last_update` | Undoes the last SQL update in SQLite cache |
| `Ctrl+Alt+I, T` / `Super+Alt+I, T` | — | SIL / CSV / TSV | `sil_table_profile` | Generates 1-click Table Profile / Schema Summary |
| `Ctrl+Alt+I, R` / `Super+Alt+I, R` | — | Anywhere | `sil_toggle_result_format` | Toggles query result format |
| `Ctrl+Alt+I, H` / `Super+Alt+I, H` | — | Anywhere | `sil_toggle_hover` | Toggles field hover inspection tooltips |
| `Ctrl+Alt+I, D` / `Super+Alt+I, D` | — | Anywhere | `sil_show_docs` | Opens package documentation |
| — | `Enter` / `Ctrl+Enter` / `Shift+Enter` | In Query Bar | `sil_execute_query_bar` / `insert` | Execute query (`Enter`) or insert newline (`Ctrl/Shift+Enter`) |
| — | `Up` / `Down` / `Esc` | In Query Bar | `sil_query_bar_history` / `hide_panel` | Cycle query history or close Query Bar |
| — | `Ctrl + Enter` (`Super+Enter`) | In SQL Scratchpad | `sil_execute_scratchpad` | Executes active SQL statement or selection |

---

## Command Palette & Context Menu

Press `Ctrl + Shift + P` and type **`Raps: SIL -`**:

* `Raps: SIL - Settings`
* `Raps: SIL - Key Bindings`
* `Raps: SIL - Query with SQLite`
* `Raps: SIL - Preview Pending SQL Updates (Diff)`
* `Raps: SIL - Apply Pending SQL Updates to Source`
* `Raps: SIL - Undo Last SQL Update`
* `Raps: SIL - Discard Pending SQL Updates`
* `Raps: SIL - Export Updated File to New Tab`
* `Raps: SIL - Frequency Analysis on Column`
* `Raps: SIL - Go to Column / Schema Inspector`
* `Raps: SIL - Align Table Columns`
* `Raps: SIL - Open SQL Query Scratchpad`
* `Raps: SIL - Query Presets & History`
* `Raps: SIL - Save / Star SQL Query`
* `Raps: SIL - Delete Saved SQL Query`
* `Raps: SIL - Table Profile / Schema Summary`
* `Raps: SIL - Index Column in Cache`
* `Raps: SIL - Cancel Running Query`
* `Raps: SIL - Select Result Format (CSV / MD / TSV / JSON / SIL)`
* `Raps: SIL - Set Max Result Rows…`
* `Raps: SIL - Toggle Result Format (CSV / Markdown)`
* `Raps: SIL - Cycle Query Output Placement (Header / Footer / None)`
* `Raps: SIL - Toggle Keep Query Bar Open`
* `Raps: SIL - Toggle Reuse Results Tab`
* `Raps: SIL - Reload / Clear SQLite Cache`
* `Raps: SIL - Toggle Field Hover`
* `Raps: SIL - Documentation`

Right-clicking inside SIL, CSV, or TSV views opens **Rapscallion Tools > SIL & CSV Tools** with quick access to querying, profiling, indexing, saving queries, formatting, format selection, and cache controls.

---

## Configuration

Settings can be customized via **Preferences > Package Settings > Rapscallion Tools > SIL Query & Inspector > Settings** or by editing `Packages/User/RapscallionSILTools.sublime-settings`:

```json
{
    "hover_enabled": true,
    "hover_show_value": true,
    "hover_max_value_length": 80,
    "hover_show_actions": true,
    "hover_filter_auto_run": true,
    "status_bar_column_info": true,
    "goto_column_show_popup": true,
    "goto_column_select_inner_value": false,
    "async_ingestion": true,
    "cache_sqlite_ingestion": true,
    "cache_max_views": 5,
    "ingestion_batch_size": 5000,
    "type_inference_sample_size": 100,
    "progress_display_mode": "panel",
    "progress_show_delay_ms": 200,
    "progress_completion_toast_ms": 1500,
    "status_bar_cache_indicator": true,
    "multi_table_behavior": "prompt",
    "default_result_format": "csv",
    "query_output_placement": "header",
    "query_output_include_metadata": true,
    "persist_query_history": true,
    "query_history_max": 50,
    "max_result_rows": 50000,
    "respect_explicit_sql_limit": true,
    "keep_query_panel_open": true,
    "reuse_results_tab": true,
    "default_query_template": "SELECT * FROM {table}",
    "scratchpad_default_query_template": "SELECT *\nFROM {table}\nLIMIT 100;",
    "export_delimiter": ",",
    "auto_assign_csv_rainbow_syntax": true,
    "preferred_csv_syntax": "",
    "align_max_col_width": 120,
    "scratchpad_mode": "panel",
    "scratchpad_split_ratio": 0.35,
    "update_apply_mode": "staged",
    "confirm_unfiltered_updates": true
}
```

---

## Installation

### Automated (PowerShell)
From the repository root, run:
```powershell
.\install.ps1 -Packages RapscallionSILTools
```

### Manual
Copy the `RapscallionSILTools` folder into your Sublime Text `Packages` directory (accessible via **Preferences > Browse Packages...**).

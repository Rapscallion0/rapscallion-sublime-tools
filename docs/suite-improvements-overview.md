# Rapscallion Sublime Tools — Suite Improvements Overview (Tracks 1–8)

Comprehensive record of fixes, security hardenings, feature additions, architecture standardization, CI automation, and documentation updates completed across all **9 Sublime Text 4 packages**, standalone CLI utilities, and repository infrastructure.

---

## Executive Summary

| Metric | Before / Baseline | Current State |
| :--- | :--- | :--- |
| **Packages Validated in Suite** | Partial / untracked in CI | **9 / 9 packages** checked via [`tools/validate_suite.py`](../tools/validate_suite.py) |
| **Unit Test Coverage** | 3 suites running in CI (5 untested packages) | **9 / 9 package suites** passing (**79 total tests**) |
| **Python Compatibility** | Mixed CRLF `.python-version` files, no AST check | **41 `.py` files** verified against Python 3.8 AST & `py_compile`; **9 / 9** strict LF `3.8\n` `.python-version` files |
| **Sublime Configs** | Unvalidated JSONC / XML edits | **63 JSONC + 2 XML** configs validated cleanly |
| **Event Listener Resilience** | Multiple unguarded `EventListener.on_*` hooks | **52 `EventListener` `on_*` hooks** AST-verified wrapped in `try/except` |
| **CI Packaging & Checks** | Built 8 of 9 packages on tag push only | Push / PR / Tag CI validates full suite and packages all **9 `.sublime-package`** archives (excluding `tests/`) |

---

## Track-by-Track & Package-by-Package Breakdown

### Track 1 — Critical Safety, Data-Loss & Core Fixes

#### 1. [`RapscallionZip`](../RapscallionZip/) ([`rapscallion_zip.py`](../RapscallionZip/rapscallion_zip.py), [`RapscallionZip.sublime-syntax`](../RapscallionZip/RapscallionZip.sublime-syntax))
- **Prevented Archive Overwrites on Save:** Stopped mutating the file-backed binary `view` (where `Ctrl+S` / `Save All` / `save_on_focus_lost` could overwrite `.zip` archives with ASCII tree text). Archives now open in detached `window.new_file()` scratch views (`is_rapscallion_zip_view`) and close the underlying binary view immediately.
- **Zip-Bomb & Symlink Zip-Slip Defense:** Added streaming extraction tracking actual decompressed byte counts against `max_extract_size_mb` (100 MB) and `max_total_extract_size_mb` (500 MB), `os.path.realpath()` + `os.path.commonpath()` destination validation to block symlink/traversal escapes, and per-entry error resilience during multi-target extraction.
- **Read-Only Member Previews & Tree Fixes:** Opened extracted preview entries as read-only scratch views (`zip://...`), unhid `RapscallionExtractZipCommand` in the Command Palette (`files=None`), normalized backslash paths / `__MACOSX` ordering / file-before-directory sorting, fixed window-keyed `ACTIVE_ZIP_VIEWS` tracking `(window.id(), norm_path)`, and tightened `RapscallionZip.sublime-syntax` header/size matching.

#### 2. [`RapscallionTools`](../RapscallionTools/) & [`tools/decode_hex.py`](../tools/decode_hex.py)
- **External Media Routing ([`open_external_media.py`](../RapscallionTools/open_external_media.py)):** Fixed `winreg.QueryValue(key, "")` unpacking (which previously broke Windows default app detection), prevented `view.close()` from shutting the last Sublime window or hijacking transient previews (`ignore_transient_media_previews`), normalized paths/AppleScript escaping cleanly, moved `os.path.exists`/`os.stat`/process launches off the UI thread, updated preview card `minihtml` CSS to ST4 `color(... blend(...))`, and added `plugin_unloaded()` cleanup.
- **Status Bar Telemetry ([`status_bar_info.py`](../RapscallionTools/status_bar_info.py)):** Fixed `view.line_endings()` mapping (`"Windows"` → `CRLF`, `"Unix"` → `LF`, `"CR"` → `CR`), replaced invalid `<table>`/`color-mix()` HTML with ST4 `<div>` CSS, debounced `on_modified_async`, ignored `is_widget()` views, cached `os.stat` / `os.access` calls asynchronously on load/save/focus, added `GB` formatting and safe `strftime` guards, and initialized open views inside `plugin_loaded()`.
- **Single-Pass Hex Decoder ([`decode_hex.py`](../RapscallionTools/decode_hex.py) & [`tools/decode_hex.py`](../tools/decode_hex.py)):** Implemented single-pass alternation decoding to stop double-decoding (`"{25}20"` → `"%20"`) with byte-by-byte UTF-8 and Latin-1 fallback (`"{FF}{C3}{A9}"` → `"ÿé"`), honored `hex_decode_default_pattern`, guarded read-only views, skipped empty edits (`count == 0`), and hardened the standalone CLI with streaming I/O, UTF-8 clipboards (PowerShell/macOS/Wayland/X11), `--encoding`, atomic `--in-place` with `--backup`, and non-zero exit codes on missing/directory paths.
- **Cached Folder Session Manager ([`folder_session_manager.py`](../RapscallionTools/folder_session_manager.py)):** Removed persisted `window.settings()` flags that locked out future sessions, moved I/O to atomic background writes, defaulted storage cleanly to Sublime's cache directory (`"folder_session_storage": "cache"`) with opt-in `"project"` mode (`.sublime/folder-session.json`), normalized Windows path casing, restored active tab/group focus, and added explicit `Save / Restore Folder Session` (`Ctrl+Alt+U, W`).

#### 3. [`RapscallionSyntax`](../RapscallionSyntax/) ([`LOC.sublime-syntax`](../RapscallionSyntax/LOC.sublime-syntax), [`loc_syntax_detector.py`](../RapscallionSyntax/loc_syntax_detector.py), [`Comments (LOC).tmPreferences`](../RapscallionSyntax/Comments%20%28LOC%29.tmPreferences))
- **Eliminated Global `.sql` Hijack:** Removed `sql` from `LOC.sublime-syntax` `file_extensions` (retaining `.sqi` / `.sqm`) and introduced configurable path-rule and header-directive auto-assignment via [`loc_syntax_detector.py`](../RapscallionSyntax/loc_syntax_detector.py) and [`RapscallionSyntax.sublime-settings`](../RapscallionSyntax/RapscallionSyntax.sublime-settings) without hijacking standard SQL or `@CREATE(` SIL files.
- **Grammar & Comment Fixes:** Fixed `[Ž®©]` prefixed directive/function precedence, prevented `CREATE TABLE` / `DECLARE` contexts from leaking past nested `BEGIN...END` / `CASE...END`, split SQL types/functions cleanly, added `--` SQL comments + macro interpolation inside single-quoted strings, and shipped [`Comments (LOC).tmPreferences`](../RapscallionSyntax/Comments%20%28LOC%29.tmPreferences) for `Ctrl+/` toggling.

---

### Track 2 — `RapscallionEWicParser`: Protocol Accuracy, Performance & POS Debugging

Affected files: [`ewic_core.py`](../RapscallionEWicParser/ewic_core.py), [`usda_fallback.py`](../RapscallionEWicParser/usda_fallback.py), [`apl_parser.py`](../RapscallionEWicParser/apl_parser.py), [`report_renderer.py`](../RapscallionEWicParser/report_renderer.py), [`commands.py`](../RapscallionEWicParser/commands.py), [`ewic_hover.py`](../RapscallionEWicParser/ewic_hover.py), [`tests/test_parser.py`](../RapscallionEWicParser/tests/test_parser.py).

- **V3 / V4 Protocol & Multi-State Engine:** Added V4 `.sl4` `HH:MM:SS.mmm|` timestamp parsing and UTF-8 BOM stripping; removed dead `"NZ"` state initialization; scoped Nevada (`NV` / `NZ`) category overrides cleanly via `is_nv_schema` so standard USDA state lookups remain accurate; honored explicit APL units of measure (`uom="OZ"`).
- **Status Detection, Nearest-First Correlation & Reconciliation:** Filtered `/PAYTRANCODE=2` rows by `/CARDTYPE=W`; implemented `APPROVED`, `PARTIAL`, `DECLINED`, and `VOID / REVERSAL` detection — including WinEPS `/PAYTENDAMNT=0.00` approved settlements (`RCODE=00` / `DISPLAY='APPROVED'`); improved `_correlate_cycle()` to match nearest-first across multiplexed lanes; reconciled omitted exhausted `EA` categories and negative void restorations; hardened `EA014`/`EA013`/`EA011` TLV parsing, `EF008` expiration protection, 17-digit PLU normalization, and penny-exact NTE savings math.
- **Non-Blocking Performance & Debugging UX:** Moved large log reads, async workspace APL catalog discovery, and PowerShell dialogs off the UI thread; added clickable `Log Line` jumps (`ewic_jump_to_log_line`), **Jump to Transaction in Log…** (`Ctrl+Alt+W, J`), **Audit Transaction Order (Log Trace)** (`Ctrl+Alt+W, O`), live hover decoding (`EwicLogHoverListener` for inline TLV hex/ASCII, APL UPCs, and response codes), and multi-format **Export Report (CSV / JSON / HTML / MD)** (`Ctrl+Alt+W, E`). Resolved the bare `Ctrl+Alt+W` vs chord conflict.

---

### Track 3 — `RapscallionSMSScript`: IntelliSense Fixes & Authoring Upgrades

Affected files: [`data/macros.json`](../RapscallionSMSScript/data/macros.json), [`sms_registry.py`](../RapscallionSMSScript/sms_registry.py), [`sms_completions.py`](../RapscallionSMSScript/sms_completions.py), [`sms_hover.py`](../RapscallionSMSScript/sms_hover.py), [`sms_doc_generator.py`](../RapscallionSMSScript/sms_doc_generator.py), [`sms_commands.py`](../RapscallionSMSScript/sms_commands.py).

- **Completion & Snippet Reliability:** Converted VS Code `${1|...|}` choice placeholders across `macros.json` to native ST4 `${1:...}` tab-stops; prevented `-`/`+`/`$`/`#`/`%`/`!`/`=` separator prefix duplication (`trim_completion_for_sublime`); fixed `@dbS` completion hijack (`suffix[0] in formats`); added `@DSWD+` / `-` offset completions; tightened `DETAIL=` suggestions; fixed unclosed quotes / multi-line macro call context extraction; suppressed false triggers on emails, CSS `@media`, SQL `@Var`, and Backspace.
- **Hover, Macro Catalog & `LOC` Recognition:** Expanded `macros.json` (`@dbSelect`, `@dbGen`, `@dbHot`, `@dbRow`, `@dbDct`, `@dbZ`, `@dbView`, `@dbTable`, `@wizTarget`, `@wizIsBlank`, `@EXEC`, `@MACSIL`, `@IMPORT_SIL`, `@UPDATE_BATCH`, `@DEPLOY`, `@tools`, `@macShort`, `@winWait`, `@WINMAIL`, `@STORE`, `@TER`) and added the `Ž` macro prefix alongside `@`, `®`, and `©`. Added live `evaluate_dynamic_date()` output for `@D...` and nested `@DATE(@FMT(...), DXDF)` hover popups using valid ST4 `color(... blend(...))` HTML without `<table>`. Recognized `LOC.sublime-syntax` in `is_sms_view()`.
- **Authoring Tools, Linter & Docs Sync:** Added [`sms_commands.py`](../RapscallionSMSScript/sms_commands.py) (`SmsTestExpressionCommand`, `SmsCycleMacroPrefixCommand`, `SmsGotoWizardVarDefinitionCommand`, `SmsLintBufferCommand`), debounced static linting (`lint_sms_script`), reusable TOC HTML reference sheet, regenerated [`docs/sms-script-reference.md`](sms-script-reference.md) and [`docs/wiki/SMS-Script-Reference.md`](wiki/SMS-Script-Reference.md), and added Windows/Linux/OSX keymaps, context menu, and Command Palette entries.

---

### Track 4 — `RapscallionMarkdown`: Rendering, Decoupled Live Sync & Editing Helpers

Affected files: [`md_parser.py`](../RapscallionMarkdown/md_parser.py), [`md_server.py`](../RapscallionMarkdown/md_server.py), [`rapscallion_markdown.py`](../RapscallionMarkdown/rapscallion_markdown.py).

- **Parser & `minihtml` Accuracy:** Fixed nested task list (`items[-1][:-5]`) HTML corruption and mixed task/plain list items, added multi-pass `\x00TOK...\x00` inline restoration, preserved intraword `snake_case`, passed recursive `line_offset` in blockquotes/callouts, implemented code/escape-aware table parsing (supporting 1-column / 1-dash tables and paragraph interruption), added unique heading slugs and hard line breaks (`  \n` / `\\\n`), rendered aligned `<pre>` Markdown tables cleanly inside ST4 `minihtml` `HtmlSheet` panels, and sanitized unsafe `javascript:`/`data:` URLs while fixing `%20` `/asset` encoding.
- **Decoupled SSE Browser Server:** Moved server `start()`/`stop()` off the UI thread; decoupled lightweight `cursor` SSE events from full DOM refreshes (eliminating scroll jumps and text-selection loss); hardened `/action/toggle_task` with `Host` / `Origin` / 4 KB body checks bound by `view.id()`; fixed Windows `/asset` `normcase` + `commonpath` handling; bounded client SSE queues; added collapsible TOC sidebar, `#anchor` smooth scrolling, reconnect sync, and `localStorage`-persisted Auto/Light/Dark & Sync Scroll settings.
- **Side-Panel Coordination & Authoring Commands:** Coordinated panel layout with `RapscallionBookmarks` via `rapscallion_active_side_panel`; persisted panel split width cleanly; shipped missing Linux/OSX keymaps; added **Jump to Heading** (`Ctrl+Alt+M, H`), **Export Standalone HTML…** (`Ctrl+Alt+M, E`), multi-cursor **Toggle Task Checkbox** (`Ctrl+Alt+M, T`), and **Inline Formatting** (`Ctrl+Alt+M, 1..4`).

---

### Track 5 — `RapscallionBookmarks`: Reliability, Cached Storage & Theme Polish

Affected files: [`rapscallion_bookmarks.py`](../RapscallionBookmarks/rapscallion_bookmarks.py), [`RapscallionBookmarksPanel.sublime-syntax`](../RapscallionBookmarks/RapscallionBookmarksPanel.sublime-syntax).

- **Reliable Storage, Header Parsing & UUID Drift Sync:** Replaced direct repeated disk reads with thread-safe mtime-cached `BookmarkStorage` and temp-file atomic `os.replace` writes; assigned stable UUIDs and hidden persistent regions to each bookmark so edits/deletions/reorders update line numbers and previews accurately during `on_pre_save`; placed `[MISSING]` before `:` and matched unstripped file headers so previews like `def foo():` no longer break panel commands; avoided writing settings on every `on_pre_close`.
- **Theme-Aware UI, Category Filters & Panel Coordination:** Replaced hardcoded dark hex colors and `color-mix()` with ST4 CSS variables (`var(--bluish)`, `var(--yellowish)`, `var(--purplish)`, `var(--redish)`); sliced previews before `html.escape()`; normalized multi-root workspace paths as POSIX `/`; brought Side HTML Sheet to feature parity (`tag` / `edit` / `x` / `Refresh`, category filter pills, `[MISSING]` badges, preview snippets); added **Tag Bookmark at Cursor** (`Ctrl+Alt+B, G`) and **Filter by Category** (`Ctrl+Alt+B, F`); coordinated side panels with `RapscallionMarkdown`; added macOS `Backspace` panel removal; removed unused `pencil.svg`, `trash.svg`, and `trash_bin.png`.

---

### Track 6 — `RapscallionNotes`: Lifecycle, Template CRUD & Note Workflows

Affected files: [`notes_manager.py`](../RapscallionNotes/notes_manager.py), [`template_editor.py`](../RapscallionNotes/template_editor.py), [`RapscallionNotes.sublime-settings`](../RapscallionNotes/RapscallionNotes.sublime-settings).

- **Session Lifecycle, Drive Roots & Atomic Writes:** Replaced persisted `window.settings()` initialization flags with in-memory `(window.id(), norm_folder)` tracking so future folder switches still auto-open notes; fixed drive/POSIX root `is_path_within()` matching and `${folder_name}` fallback; ensured manual open focuses an existing note tab cleanly; executed atomic exclusive `open("x")` note creation off the UI thread; sanitized neutral default settings (`notes_path_rules: []`, `notes_pin_first_tab: true`).
- **Rule CRUD & Note Workflows:** Keyed Template Editor views by rule UUID / normalized prefix cleanly instead of mutable list indices; implemented full per-path Rule CRUD (edit `path_prefix`, `filename`, `subfolder`, template, delete rule, reject duplicate prefixes) plus rendered template preview and `Save All` handling; added **Quick Append Timestamped Entry…** (`Ctrl+Alt+N, A`) and **Browse Workspace & Rule Notes…** (`Ctrl+Alt+N, B`).

---

### Track 7 — Cross-Package Hygiene, `RapscallionSILTools`, `RapscallionTools` & `RapscallionZip`

- **Suite-Wide `EventListener` Guardrail:** Verified all **52** `EventListener` `on_*` hooks across the monorepo are protected with `try/except` blocks (closing gaps in `RapscallionSILTools`, `RapscallionSMSScript`, and `RapscallionTools`).
- **`RapscallionSILTools` ([`sil_syntax_detector.py`](../RapscallionSILTools/sil_syntax_detector.py), [`sil_field_hover.py`](../RapscallionSILTools/sil_field_hover.py), [`sil_table_align.py`](../RapscallionSILTools/sil_table_align.py), [`sil_sqlite_query.py`](../RapscallionSILTools/sil_sqlite_query.py)):** Added leading `--` / `#` / blank-line skipping when detecting `@CREATE(` dumps, tracked manual syntax overrides per view (`sil_syntax_auto_checked`) so `on_activated` respects intentional user changes, and wrapped hover/status hooks cleanly. Also carries over earlier SQLite Query Bar, `SIL SQL` green `--` / `/* ... */` comments, interactive hover actions, persistent history & starred queries, 5 export formats (`CSV`, `MD`, `TSV`, `JSON`, `SIL`), row guards, cancelable queries, column indexing, and `Ctrl+Alt+I, T` Table Profile work cleanly alongside CI tests.
- **`RapscallionTools` UX Fixes:** Rewrote [`jump_xml_tag.py`](../RapscallionTools/jump_xml_tag.py) with quote/comment/CDATA-aware multi-cursor tag matching; made [`jump_to_first_match.py`](../RapscallionTools/jump_to_first_match.py) non-destructive on misses; fixed UTC `%Z` / bracket-safe reverse multi-cursor replacement in [`insert_timestamp.py`](../RapscallionTools/insert_timestamp.py); cleaned `Main.sublime-menu` (dropped hardcoded `"pattern": "brace"`) and resolved legacy `Ctrl+F3` / `Alt+H` / macOS `Super+Alt+H` template conflicts (using `Ctrl+Alt+H` for Hex on macOS).
- **`RapscallionZip` Explorer Polish:** Expanded default recognized extensions (`.whl`, `.epub`, `.apk`, `.sublime-package`), marked encrypted members (`flag_bits & 0x1`) with `🔒`, and added `Right`/`Left` expand/collapse/parent jump, **Expand / Collapse All** (`Ctrl+Alt+Z, E` / `W`), `Esc` filter clear, `F5` refresh, **Extract Selected** (`Ctrl+Alt+Z, X`), and **Copy Inner Path** (`Ctrl+Alt+Z, Y`).
- **Menu Hygiene:** Deduplicated stacked context-menu separators and grouped `RapscallionEWicParser/Main.sublime-menu` consistently under **Preferences > Package Settings > Rapscallion Tools**.

---

### Track 8 — CI/Release Pipeline, Suite Validator & Documentation Sync

- **Automated Suite Validator ([`tools/validate_suite.py`](../tools/validate_suite.py)):** Single-command verification enforcing Python 3.8 AST compatibility (`ast.parse(..., feature_version=(3, 8))`), `py_compile`, comment-stripped JSONC and `.tmPreferences` XML validation, AST checking of all `EventListener.on_*` methods for `try/except`, strict LF `3.8\n` `.python-version` verification across all 9 packages, and running every package's `unittest` suite (`-W default`).
- **Updated CI Workflow ([`.github/workflows/package.yml`](../.github/workflows/package.yml)):** Enabled push/PR triggers in addition to release tags, ran `python tools/validate_suite.py`, included `RapscallionSMSScript`, and packaged all 9 `.sublime-package` archives while excluding `tests/`.
- **Syntax Test Coverage & LF Hygiene:** Added [`RapscallionSyntax/tests/syntax_test_loc.sqi`](../RapscallionSyntax/tests/syntax_test_loc.sqi) and normalized all 9 `.python-version` files to strict LF `3.8\n`.
- **Full Documentation Sync:** Updated root [`README.md`](../README.md), synced all [`docs/wiki/`](wiki/Home.md) pages (including [`Key-Chords-and-Command-Palette.md`](wiki/Key-Chords-and-Command-Palette.md), [`Architecture-and-Contributing.md`](wiki/Architecture-and-Contributing.md), [`RapscallionSMSScript.md`](wiki/RapscallionSMSScript.md)), and updated every package's `README.md`.

---

## Verification & Test Coverage Matrix

Verified via `python tools/validate_suite.py` (warnings enabled):

| Package | Test Suite File | Test Count | Harness / Real Coverage Scope |
| :--- | :--- | :---: | :--- |
| **RapscallionBookmarks** | [`tests/test_bookmarks.py`](../RapscallionBookmarks/tests/test_bookmarks.py) | 5 | Storage, atomic saves, panel header parsing, CSS & drift sync *(mocked `sublime`/`sublime_plugin`)* |
| **RapscallionEWicParser** | [`tests/test_parser.py`](../RapscallionEWicParser/tests/test_parser.py) | 10 | Real V3 `.sls` / V4 `.sl4` / ISO POS log decoding, NV/USDA schemas, WinEPS settlements, `.apl` catalog, HTML reports *(synthetic & file fixtures; mocked ST4 API where imported)* |
| **RapscallionMarkdown** | [`tests/test_markdown.py`](../RapscallionMarkdown/tests/test_markdown.py) | 5 | Parser rules, table/task rendering, live localhost HTTP + SSE server (`127.0.0.1:0`), `/action/toggle_task` security & HTML export *(real sockets; mocked ST4 API)* |
| **RapscallionNotes** | [`tests/test_notes.py`](../RapscallionNotes/tests/test_notes.py) | 4 | Path-rule matching, drive-root prefixes, atomic exclusive note creation, Rule CRUD & template preview *(mocked `sublime`/`sublime_plugin`)* |
| **RapscallionSILTools** | [`tests/test_sil_tools.py`](../RapscallionSILTools/tests/test_sil_tools.py) | 23 | SIL/CSV/TSV lexing, SQLite ingestion & querying, alignment, comment-header syntax detection, table profile & export *(real `sqlite3`; mocked ST4 API)* |
| **RapscallionSMSScript** | [`tests/test_sms_script.py`](../RapscallionSMSScript/tests/test_sms_script.py) | 15 | `macros.json` schema/tab-stops, prefix completions, dynamic `@D...` evaluation, nested hover, linter, docs export *(mocked `sublime`/`sublime_plugin`)* |
| **RapscallionSyntax** | [`tests/test_loc_syntax.py`](../RapscallionSyntax/tests/test_loc_syntax.py) | 3 | Path-rule & header-directive syntax routing, SIL `@CREATE(` exclusion, `syntax_test_loc.sqi` assertions *(mocked `sublime`/`sublime_plugin`)* |
| **RapscallionTools** | [`tests/test_rapscallion_tools.py`](../RapscallionTools/tests/test_rapscallion_tools.py) | 6 | Single-pass hex decoder + UTF-8/Latin-1 fallback, `tools/decode_hex.py` CLI, cached folder sessions, multi-cursor XML/timestamp utilities *(real CLI subprocess + mocked ST4 API)* |
| **RapscallionZip** | [`tests/test_rapscallion_zip.py`](../RapscallionZip/tests/test_rapscallion_zip.py) | 8 | Real zip read/extract workflows, Zip-Slip/Zip-Bomb limits, encrypted entry markers, multi-window navigation *(real `zipfile` I/O + mocked ST4 API)* |
| **Suite Total** | **`9 / 9` packages** | **79** | **41 `.py` files · 63 JSONC + 2 XML configs · 52 guarded listeners · 9 LF `.python-version` files** |

> [!NOTE]
> Sublime Text 4 UI API interactions (`sublime`, `sublime_plugin`) are validated inside `unittest` suites using isolated mock objects, while core file I/O, `sqlite3` queries, `zipfile` extraction, `http.server` SSE networking, V3/V4 POS log decoders, and CLI subprocesses execute against real inputs and local sockets. Interactive UI behavior inside a live Sublime Text 4 desktop session should still be spot-checked manually when updating ST4 builds.

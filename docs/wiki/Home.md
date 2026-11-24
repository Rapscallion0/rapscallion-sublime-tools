# Rapscallion Tools Suite for Sublime Text 4

A modular, high-performance productivity suite for Sublime Text 4 power users, support engineers, and developers.

## Design Philosophy
- **Zero External Dependencies**: Runs purely on Sublime Text 4's native **Python 3.8** standard library (`sqlite3`, `zipfile`, `http.server`, `csv`, `json`, `html`) and `sublime` / `sublime_plugin` APIs.
- **Non-Blocking Concurrency**: Heavy parsing, SQLite ingestion, archive extraction, and file scanning execute on background worker threads with UI updates marshalled safely via `sublime.set_timeout`.
- **Unified UX**: Standardized `Raps: <Tool> - <Action>` Command Palette captions, `Ctrl+Alt+<Key>` chord prefixes, and **Preferences > Package Settings > Rapscallion Tools** integration across all 10 packages.
- **Package Isolation**: All 10 packages operate independently without cross-package Python imports.

## Suite Packages

| Package | Purpose | Primary Chord | Guide |
| :--- | :--- | :--- | :--- |
| **RapscallionTools** | Single-pass hex decoder, status bar telemetry, external media routing, cached sessions, timestamps, XML jump | `Ctrl+Alt+U` / `Ctrl+Alt+H` | [RapscallionTools](RapscallionTools) |
| **RapscallionBookmarks** | Visual HTML side panel with category filters, Quick Panel preview, bottom dock panel, UUID drift sync, Markdown export | `Ctrl+Alt+B` | [RapscallionBookmarks](RapscallionBookmarks) |
| **RapscallionMarkdown** | Live `minihtml` side panel, cursor-sync SSE browser preview, TOC sidebar, inline formatting, HTML export | `Ctrl+Alt+M` | [RapscallionMarkdown](RapscallionMarkdown) |
| **RapscallionNotes** | Project scratchpad & Markdown notes with per-path Rule CRUD, Quick Append, Note Browser & template editor | `Ctrl+Alt+N` | [RapscallionNotes](RapscallionNotes) |
| **RapscallionProjects** | Automated Local (`.sublime/project/`) & Global project manager, Whitelist/Blacklist rules, Single-File & Loose Files workspace, scope migration, HTML Side Panel | `Ctrl+Alt+P` | [RapscallionProjects](RapscallionProjects) |
| **RapscallionSILTools** | In-memory SQLite query engine, 10-column rainbow syntax, hover filters, table profiler, column aligner | `Ctrl+Alt+I` | [RapscallionSILTools](RapscallionSILTools) |
| **RapscallionEWicParser** | Buypass/FIS, RBSLynk ISO, Worldpay ISO & WinEPS V3/V4 POS log decoder, TLV unpacker, APL lookup, live hover | `Ctrl+Alt+W` | [RapscallionEWicParser](RapscallionEWicParser) |
| **RapscallionSMSScript** | SMS Script macro completions, live evaluated `@D...` & `@FMT` hover, prefix cycler, wizard var jump & linter | `Ctrl+Alt+S` | [RapscallionSMSScript](RapscallionSMSScript) |
| **RapscallionZip** | Safe read-only `ZIP`, `JAR`, `WAR`, `NUPKG`, `WHL`, `EPUB`, `APK`, `.sublime-package` tree explorer & extractor | `Ctrl+Alt+Z` | [RapscallionZip](RapscallionZip) |
| **RapscallionSyntax** | Domain `.sublime-syntax` definitions (`SL4` logs and conditional `.sql`/`LOC` macros) | *Auto-assigned* | [RapscallionSyntax](RapscallionSyntax) |

## Quick Links
- [Installation & Setup](Installation-and-Setup) — Install via `install.ps1` live junctions, copy mode, or `.sublime-package` releases.
- [Key Chords & Command Palette](Key-Chords-and-Command-Palette) — Complete shortcut cheat sheet.
- [Suite Improvements Overview](../suite-improvements-overview.md) — Summary of Tracks 1–8 across all 9 packages.
- [SMS Script Reference](SMS-Script-Reference) — Auto-generated `@` macro & dynamic date reference.
- [Architecture & Contributing](Architecture-and-Contributing) — Python 3.8 rules, `HtmlSheet` patterns, and CI/release pipeline.

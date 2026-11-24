# Rapscallion Tools Suite for Sublime Text 4

A modular, high-performance productivity suite designed for Sublime Text 4 power users, support engineers, and developers. Built around atomic packages, non-blocking asynchronous workers, zero external dependencies, and unified `Rapscallion Tools` branding.

---

## Suite Packages

| Package | Purpose | Primary Shortcuts & Key Chords |
|---|---|---|
| **[RapscallionTools](RapscallionTools/)** | Core environment utilities: single-pass hex decoder, status bar telemetry, external media routing, cached folder sessions, timestamps, XML tag jump, and first-match jump. | `Ctrl + Alt + U` *(Utilities chord)*<br>`Ctrl + Alt + H` *(Hex chord)*<br>`Shift + F5` / `Alt + M` *(XML)* |
| **[RapscallionBookmarks](RapscallionBookmarks/)** | Visual bookmark manager with Quick Panel live preview, theme-aware HTML Side Panel, category filters, UUID drift tracking, bottom dock panel, and Markdown export. | `Ctrl + Alt + B` *(Bookmarks chord)*<br>`Alt + B` / `F2` / `Ctrl + F2` |
| **[RapscallionNotes](RapscallionNotes/)** | Instant project scratchpad & Markdown notes manager with full per-path Rule CRUD, timestamped Quick Append, workspace Note Browser, and interactive template editor. | `Ctrl + Alt + N` *(Notes chord)* |
| **[RapscallionProjects](RapscallionProjects/)** | Automated Local (`.sublime/project/`) & Global project manager with Whitelist/Blacklist rules, multi-folder workspaces, Single-File & Loose Files routing, File-Set projects, scope migration, and HTML Side Panel. | `Ctrl + Alt + P` *(Projects chord)* |
| **[RapscallionSILTools](RapscallionSILTools/)** | In-memory SQLite query engine, synchronized 10-column rainbow syntax, hover actions, table profiler, and column aligner for SIL database dumps and CSV logs. | `Ctrl + Alt + I` *(SIL chord)*<br>`Alt + Q` / `Alt + F` / `Alt + G` |
| **[RapscallionEWicParser](RapscallionEWicParser/)** | Buypass/FIS, RBSLynk ISO, Worldpay ISO, & WinEPS E-WIC POS log decoder (V3 `.sls` & V4 `.sl4`), TLV unpacker, APL lookup, live log hover, and CSV/JSON/HTML reconciliation. | `Ctrl + Alt + W` *(eWIC chord)* |
| **[RapscallionSMSScript](RapscallionSMSScript/)** | SMS Script authoring IntelliSense: `@`/`®`/`©`/`Ž` macro completions, live evaluated `@D...` date & `@FMT` hover popups, wizard var Go-to-Definition, static linter, and doc generator. | `Ctrl + Alt + S` *(SMS Script chord)* |
| **[RapscallionMarkdown](RapscallionMarkdown/)** | Zero-dependency live Markdown viewer & editor with theme-aware `minihtml` side panel, decoupled cursor-sync SSE browser preview, TOC sidebar, inline formatting shortcuts, and HTML export. | `Ctrl + Alt + M` *(Markdown chord)* |
| **[RapscallionZip](RapscallionZip/)** | Safe, read-only archive inspector (`.zip`, `.jar`, `.war`, `.nupkg`, `.whl`, `.epub`, `.apk`, `.sublime-package`) with detached scratch views, Zip-Slip/Zip-Bomb guards, and keyboard tree navigation. | `Ctrl + Alt + Z` *(Zip chord)* |
| **[RapscallionSyntax](RapscallionSyntax/)** | Domain syntax definitions and color schemes (`SL4` logs and `LOC` SQL/SMS macros with opt-in `.sql` path/directive detection and comment toggling). | Auto-assigned |

---

## Key Features Across the Suite

* **Zero External Dependencies:** Built strictly using Sublime Text 4's native Python 3.8 standard library and direct ST4 APIs (`sublime`, `sublime_plugin`).
* **Non-Blocking Concurrency:** File ingestion, log parsing, folder scanning, HTTP preview serving, and archive extraction run on background daemon threads (`threading.Thread`) with UI updates marshalled via `sublime.set_timeout`.
* **Unified Preferences Integration:** All 10 packages register cleanly under **Preferences > Package Settings > Rapscallion Tools** with standardized `Raps: <Tool> - ...` Command Palette captions and JSONC schemas.
* **Live Sync via Directory Junctions:** Managed as a single monorepo in this repository, linked directly into Sublime Text's `Packages` directory via Windows directory junctions for seamless version control and instant testing.

---

## Project Structure

```text
rapscallion-sublime-tools/
├── .agents/
│   └── rules.md                  # Target runtime constraints and ST4 API conventions
├── .github/
│   └── workflows/package.yml     # Automated suite validator & .sublime-package release CI
├── RapscallionBookmarks/         # Bookmarks engine (Quick Panel, Side HTML Sheet, Dock Panel, Gutters)
├── RapscallionEWicParser/        # E-WIC V3/V4 POS log parser, TLV unpacker & reconciliation engine
├── RapscallionMarkdown/          # Live Markdown side-panel & SSE browser previewer
├── RapscallionNotes/             # Project notes manager, rule CRUD & template editor
├── RapscallionProjects/          # Automated Local & Global project lifecycle manager
├── RapscallionSILTools/          # SIL SQLite query engine, hover actions & rainbow syntax
├── RapscallionSMSScript/         # SMS Script IntelliSense, live @D evaluator, linter & doc generator
├── RapscallionSyntax/            # SL4 log & LOC macro/SQL syntax definitions
├── RapscallionTools/             # Core status bar, media routing, sessions, hex & navigation tools
├── RapscallionZip/               # Archive viewer and virtual tree extractor
├── docs/                         # Generated references & wiki documentation
├── tools/                        # Standalone CLI utilities (decode_hex.py, render_doc.py, validate_suite.py)
├── .gitignore                    # Git ignore rules for caches and pycache
├── install.ps1                   # Interactive & CLI PowerShell package installer
└── README.md                     # Suite documentation
```

---

## Installation

### Method 1: Automated Installer (Recommended)

Run the included PowerShell installer from the repository root:

```powershell
# Interactive Selection Menu (pick and choose packages):
.\install.ps1

# Install All Packages via Live Junctions (edits in repo reflect immediately):
.\install.ps1 -All

# Install All Packages via Standalone Copy (independent of repo):
.\install.ps1 -All -Mode Copy

# Install Specific Packages Only:
.\install.ps1 -Packages RapscallionBookmarks,RapscallionNotes

# Uninstall Packages:
.\install.ps1 -All -Uninstall
```

### Method 2: Manual Installation (No Scripts)

1. In Sublime Text 4, open **Preferences > Browse Packages...** to reveal your `Packages` directory (`%APPDATA%\Sublime Text\Packages`).
2. Copy any desired package folder (e.g., `RapscallionBookmarks`) from this repository directly into that folder.
3. Sublime Text will instantly load the package without restarting.

### Method 3: Pre-built `.sublime-package` (GitHub Releases)

1. Download `<PackageName>.sublime-package` from the repository [Releases](https://github.com/Rapscallion0/rapscallion-sublime-tools/releases).
2. Copy the file into `%APPDATA%\Sublime Text\Installed Packages`.

---

## License

Private repository. All rights reserved.

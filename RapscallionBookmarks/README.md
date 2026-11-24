# RapscallionBookmarks

Visual bookmark manager for Sublime Text 4 featuring a Quick Panel with category filtering and live preview, a theme-aware HTML Side Panel (`HtmlSheet`), UUID-based line-drift synchronization, mtime-cached atomic storage, a bottom dock panel, gutter hover popups, and Markdown export.

## Key Features

- **Mtime-Cached Atomic Storage & UUID Drift Sync**: Persists POSIX-normalized bookmarks across all open workspace folders under `<project_root>/.sublime/RapscallionBooks.json` using thread-safe mtime caching and temp-file atomic `os.replace`. Tracks every bookmark via hidden persistent UUID regions so line edits, deletions, and reorders never desynchronize bookmark locations.
- **Theme-Aware Interactive HTML Side Panel**: Styled using native ST4 CSS variables (`var(--bluish)`, `var(--yellowish)`, `var(--purplish)`, `var(--redish)`), supporting category filter pills (`All`, user tags), `[MISSING]` badges, code preview snippets, `tag` / `edit` / `x` / `Refresh` links, and clean coordination with `RapscallionMarkdown` side panels.
- **Quick Panel & Category Filtering**: Jump across project folders with live line previews or narrow results directly with **Filter Bookmarks by Category** (`Ctrl+Alt+B, F`).
- **Bottom Dock Panel & Gutter Actions**: Unstripped header matching (immune to `def foo():` previews or `[MISSING]` badges), `Enter` jump, `r` rename, `t` tag, `Delete` / `Backspace` (macOS) remove, and `F5` refresh.

## Commands & Shortcuts

*(On macOS, `Ctrl+Alt+B` chords use `Super+Alt+B`.)*

| Action | Command Palette (`Ctrl+Shift+P`) | Chord / Shortcut |
| :--- | :--- | :--- |
| Toggle Bookmark | `Raps: Bookmarks - Toggle Bookmark` | `Ctrl+Alt+B, T` / `Ctrl+F2` |
| Add Named Bookmark | `Raps: Bookmarks - Add Named Bookmark…` | `Ctrl+Alt+B, N` / `Ctrl+Shift+F2` |
| Tag Bookmark at Cursor | `Raps: Bookmarks - Tag Bookmark at Cursor…` | `Ctrl+Alt+B, G` |
| Quick Panel (Jump / Search) | `Raps: Bookmarks - Quick Panel (Jump / Search)` | `Ctrl+Alt+B, Q` / `Alt+B` |
| Filter Bookmarks by Category | `Raps: Bookmarks - Filter by Category…` | `Ctrl+Alt+B, F` |
| Next / Previous Bookmark in File | `Raps: Bookmarks - Next / Previous Bookmark in File` | `F2` / `Shift+F2` |
| Next / Previous in Project | `Raps: Bookmarks - Next / Previous Bookmark in Project` | `Alt+F2` / `Alt+Shift+F2` |
| Toggle Bottom Panel | `Raps: Bookmarks - Toggle Bookmarks Panel` | `Ctrl+Alt+B, P` / `Alt+Shift+B` |
| Toggle Side Panel (HTML Sheet) | `Raps: Bookmarks - Toggle Side Panel (HTML Sheet)` | — |
| Clear Bookmarks in This File | `Raps: Bookmarks - Clear Bookmarks in This File` | `Ctrl+Alt+B, C` |
| Export Bookmarks to Markdown | `Raps: Bookmarks - Export Bookmarks to Markdown` | `Ctrl+Alt+B, E` |
| Clean Missing / Dead Bookmarks | `Raps: Bookmarks - Clean Missing / Dead Bookmarks` | — |

Customize settings or keybindings via **Preferences > Package Settings > Rapscallion Tools > Bookmarks**.

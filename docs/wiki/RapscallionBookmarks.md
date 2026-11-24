# RapscallionBookmarks

Visual bookmark manager for Sublime Text 4 featuring a Quick Panel with category filtering & live preview, a theme-aware HTML Side Panel (`HtmlSheet`), UUID-based line-drift sync, mtime-cached atomic storage, bottom dock panel, gutter hover popups, and Markdown export.

## Key Features
- **Mtime-Cached Atomic Storage & UUID Drift Sync**: Persists POSIX-normalized bookmarks under `<project_root>/.sublime/RapscallionBooks.json` via mtime caching and temp-file atomic `os.replace`, tracking each bookmark by persistent UUID region across edits, deletions, and reorders.
- **Theme-Aware Interactive HTML Side Panel**: Uses ST4 CSS variables (`var(--bluish)`, `var(--yellowish)`, `var(--purplish)`, `var(--redish)`), category filter pills (`All`, tags), `[MISSING]` file badges, code preview snippets, `tag`/`edit`/`x`/`Refresh` actions, and clean layout coordination with `RapscallionMarkdown`.
- **Quick Panel & Category Filtering**: Search bookmarks across all workspace folders with live preview or filter directly via **Filter by Category**.
- **Bottom Dock Panel & Gutter Actions**: Hardened unstripped file-header parsing (immune to `def foo():` previews or `[MISSING]` badges), `Enter` jump, `r` rename, `t` tag, `Delete`/`Backspace` (macOS) remove, `F5` refresh.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord / Shortcut |
| :--- | :--- | :--- |
| Toggle Bookmark | `Raps: Bookmarks - Toggle Bookmark` | `Ctrl+Alt+B, T` / `Ctrl+F2` |
| Add Named Bookmark | `Raps: Bookmarks - Add Named Bookmark…` | `Ctrl+Alt+B, N` / `Ctrl+Shift+F2` |
| Tag Bookmark at Cursor | `Raps: Bookmarks - Tag Bookmark at Cursor…` | `Ctrl+Alt+B, G` |
| Quick Panel (Jump / Search) | `Raps: Bookmarks - Quick Panel (Jump / Search)` | `Ctrl+Alt+B, Q` / `Alt+B` |
| Filter Bookmarks by Category | `Raps: Bookmarks - Filter by Category…` | `Ctrl+Alt+B, F` |
| Next / Previous in File | `Raps: Bookmarks - Next / Previous Bookmark in File` | `F2` / `Shift+F2` |
| Next / Previous in Project | `Raps: Bookmarks - Next / Previous Bookmark in Project` | `Alt+F2` / `Alt+Shift+F2` |
| Toggle Bottom Panel | `Raps: Bookmarks - Toggle Bookmarks Panel` | `Ctrl+Alt+B, P` / `Alt+Shift+B` |
| Toggle Side Panel (HTML Sheet) | `Raps: Bookmarks - Toggle Side Panel (HTML Sheet)` | — |
| Clear Bookmarks in File | `Raps: Bookmarks - Clear Bookmarks in This File` | `Ctrl+Alt+B, C` |
| Export Bookmarks to Markdown | `Raps: Bookmarks - Export Bookmarks to Markdown` | `Ctrl+Alt+B, E` |
| Clean Missing / Dead Bookmarks | `Raps: Bookmarks - Clean Missing / Dead Bookmarks` | — |

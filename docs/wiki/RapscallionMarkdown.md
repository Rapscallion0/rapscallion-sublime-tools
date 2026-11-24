# RapscallionMarkdown

Zero-dependency live Markdown viewer and editor for Sublime Text 4, offering both an in-editor `minihtml` side panel and a real-time localhost SSE browser preview.

## Key Features
- **In-Editor Side-Panel Preview (`HtmlSheet`)**: Theme-aware rendering using ST4 CSS expressions (`var(--background)`, `color(... blend(...))`), aligned `<pre>` Markdown table fallbacks, clickable `[ ]` / `[x]` task checkboxes, nested task/list support, clickable `#anchor` & heading jump links, active-block cursor highlighting, and clean coordination with `RapscallionBookmarks` side panels.
- **Live Browser Preview (`ThreadingHTTPServer` + SSE)**: Spins up an off-thread `127.0.0.1:0` server pushing flicker-free `cursor` SSE events separately from full DOM refreshes.
  - Collapsible Table of Contents sidebar + smooth `#anchor` scrolling
  - Interactive table sorting (smart auto-typed numbers/currency/dates/natural text + `Shift+Click` multi-column sort), Excel-style header filter popovers (`!term`, `a|b`, value checkboxes), table search, and **Copy CSV** / **Copy MD**
  - `localStorage`-persisted Auto/Light/Dark theme, **Sync Scroll**, and **Width: Reading / Full** toggles (with wide tables auto-expanding up to full window width)
  - Hardened `/action/toggle_task` (`Host`/`Origin`/size guards, bound by `view.id()`) and normalized `/asset` serving
  - Intraword `snake_case` safety, multi-pass inline token restoration, hard line breaks (`  \n` / `\\\n`), and escaped table pipes
- **Editing & Navigation**: Quick Panel **Jump to Heading**, **Export Standalone HTML** (with TOC sidebar and interactive table sort/filter), **Toggle Task Checkbox** (multi-cursor), and **Inline Formatting** (`bold`, `italic`, `code`, `strikethrough`).

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+M` / macOS `Super+Alt+M`) |
| :--- | :--- | :--- |
| Toggle Side Panel Preview | `Raps: Markdown - Toggle Side Panel Preview` | `Ctrl+Alt+M, P` |
| Open Live Browser Preview | `Raps: Markdown - Open Live Browser Preview` | `Ctrl+Alt+M, B` |
| Stop Live Browser Server | `Raps: Markdown - Stop Live Browser Server` | `Ctrl+Alt+M, X` |
| Jump to Heading | `Raps: Markdown - Jump to Heading` | `Ctrl+Alt+M, H` |
| Export Standalone HTML | `Raps: Markdown - Export Standalone HTML…` | `Ctrl+Alt+M, E` |
| Toggle Task Checkbox | `Raps: Markdown - Toggle Task Checkbox` | `Ctrl+Alt+M, T` *(in MD)* |
| Format Bold / Italic / Code / Strike | `Raps: Markdown - Toggle Bold / Italic / Code / Strike` | `Ctrl+Alt+M, 1 / 2 / 3 / 4` *(in MD)* |

## Settings (`RapscallionMarkdown.sublime-settings`)

```json
{
    "preview_panel_side": "right",
    "preview_panel_width": 0.45,
    "live_preview_debounce_ms": 150,
    "browser_sync_scroll": true,
    "highlight_cursor_line": true,
    "browser_table_controls": true
}
```

# RapscallionMarkdown

Zero-dependency live Markdown viewer and editor for Sublime Text 4, offering both an in-editor `minihtml` side panel and a real-time localhost SSE browser preview.

## Key Features

- **In-Editor Side-Panel Preview (`HtmlSheet`)**:
  - Theme-aware rendering built with ST4-native CSS expressions (`var(--background)`, `color(... blend(...))`), synchronized safely across `RapscallionBookmarks` side panels.
  - Aligned `<pre>` Markdown table fallbacks (code/escape-aware pipe parsing, 1-column & 1-dash table separators), clickable `[ ]` / `[x]` multi-cursor task checkboxes, nested list/task rendering, clickable `#anchor` & heading jump links, and active-block cursor highlighting.
- **Live Browser Preview (`ThreadingHTTPServer` + SSE)**:
  - Runs an off-thread `127.0.0.1:0` HTTP + Server-Sent Events server pushing decoupled, flicker-free `cursor` SSE events separately from full DOM updates.
  - Includes a collapsible Table of Contents sidebar, smooth `#anchor` scrolling, copy-code buttons, `localStorage`-persisted Auto/Light/Dark theme, **Sync Scroll**, and **Width: Reading / Full** toggles (wide tables also auto-expand up to full window width cleanly in Reading mode), hardened `/action/toggle_task` (`Host`/`Origin`/size guards tied to `view.id()`), and path-safe `/asset` image serving.
  - **Interactive Data-Grid Table Controls**: 3-state smart auto-typed column sorting (numbers, commas, currency, percentages, dates, natural text) + `Shift+Click` multi-column sort priority, Excel-style column header filter popovers (search, `!term` negation, `a|b` OR, distinct value checkboxes with cross-filtered counts), table-wide search, and **Copy CSV** / **Copy MD** (persisting across live SSE edits).
- **Parser & Authoring Tools**:
  - Intraword `snake_case` safety, multi-pass inline token restoration, hard line breaks (`  \n` and `\\\n`), duplicate-safe heading slugs, Quick Panel **Jump to Heading**, **Export Standalone HTML** (with TOC sidebar and interactive table controls), **Toggle Task Checkbox**, and **Inline Formatting** commands.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+M` / macOS `Super+Alt+M`) |
| :--- | :--- | :--- |
| Toggle Side Panel Preview | `Raps: Markdown - Toggle Side Panel Preview` | `Ctrl+Alt+M, P` |
| Open Live Browser Preview | `Raps: Markdown - Open Live Browser Preview` | `Ctrl+Alt+M, B` |
| Stop Live Browser Server | `Raps: Markdown - Stop Live Browser Server` | `Ctrl+Alt+M, X` |
| Jump to Heading | `Raps: Markdown - Jump to Heading` | `Ctrl+Alt+M, H` |
| Export Standalone HTML | `Raps: Markdown - Export Standalone HTML…` | `Ctrl+Alt+M, E` |
| Toggle Task Checkbox | `Raps: Markdown - Toggle Task Checkbox` | `Ctrl+Alt+M, T` *(in Markdown)* |
| Format Bold / Italic / Code / Strike | `Raps: Markdown - Toggle Bold / Italic / Code / Strike` | `Ctrl+Alt+M, 1 / 2 / 3 / 4` *(in Markdown)* |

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

Customize settings or keybindings via **Preferences > Package Settings > Rapscallion Tools > Markdown Viewer**.

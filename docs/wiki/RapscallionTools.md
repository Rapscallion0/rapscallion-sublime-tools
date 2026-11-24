# RapscallionTools

Core environment utilities for Sublime Text 4: single-pass hex character decoding, debounced status bar telemetry, external media routing, cached folder session management, timestamp insertion, and XML tag jumping.

## Key Features
- **Single-Pass Hex Character Decoder**: Decodes `{HH}`, `%HH`, `\xHH`, or all formats simultaneously in a single pass (preventing double-decoding `"{25}20"` → `"%20"`) with byte-by-byte UTF-8 and Latin-1 fallback (`"{FF}{C3}{A9}"` → `"ÿé"`).
- **Standalone CLI (`tools/decode_hex.py`)**: Supports streaming pipes, `--encoding`, atomic `--in-place` with `--backup`, UTF-8 clipboards (PowerShell/macOS/Wayland/X11), and explicit non-zero exit status on errors.
- **Status Bar Info (`sb_info`)**: Cached asynchronous disk telemetry showing `[RO]`, encoding, `CRLF`/`LF`/`CR` line endings, `B`/`KB`/`MB`/`GB` size, permissions, modified time, git branch, total lines, and an interactive `minihtml` Details popup.
- **External Media Routing**: Safely intercepts binary media previews in background threads (`ignore_transient_media_previews`, `external_app_overrides`) and opens a detached scratch preview card.
- **Folder Session Manager**: Stores sessions cleanly in Sublime's cache directory by default (`"folder_session_storage": "cache"`, opt-in `"project"` mode for `.sublime/folder-session.json`) using atomic writes and active tab/group focus restoration.
- **Quick Utilities**: Reverse multi-cursor UTC/local timestamps, multi-cursor attribute-safe XML matching tag jump (`<!--...-->`/`<![CDATA[...]]>` aware), and non-destructive jump-to-first-match.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord / Shortcut |
| :--- | :--- | :--- |
| Decode Hex (`{0x..}`) In Place | `Raps: Tools - Decode Hex Characters (In Place)` | `Ctrl+Alt+H, B` |
| Decode Hex (`{0x..}`) To New Tab | `Raps: Tools - Decode Hex Characters (To New Tab)` | `Ctrl+Alt+H, T` |
| Decode All Hex Formats In Place | `Raps: Tools - Decode Hex Characters (All Formats - In Place)` | `Ctrl+Alt+H, A` |
| Decode All Hex Formats To New Tab | `Raps: Tools - Decode Hex Characters (All Formats - To New Tab)` | `Ctrl+Alt+H, N` |
| Insert Full Timestamp | `Raps: Tools - Insert Timestamp` | `Ctrl+Alt+U, T` / `Shift+F5` |
| Insert Date / Time / ISO UTC | — | `Ctrl+Alt+U, D` / `H` / `I` |
| Jump to Matching XML Tag | `Raps: Tools - Jump to Matching XML Tag` | `Ctrl+Alt+U, X` / `Alt+M` *(XML)* |
| Jump to First Match | `Raps: Tools - Jump to First Match` | `Ctrl+Alt+U, M` |
| Toggle Status Bar Info | `Raps: Tools - Toggle Status Bar Info` | `Ctrl+Alt+U, S` |
| Show Status Bar Details | `Raps: Tools - Show Status Bar Info Details` | `Ctrl+Alt+U, P` |
| Save / Restore Folder Session | `Raps: Tools - Save / Restore Folder Session` | `Ctrl+Alt+U, W` |

## Settings (`RapscallionTools.sublime-settings`)
- `open_external_media_enabled`, `ignore_transient_media_previews`, `external_media_extensions`, `external_app_overrides`, `relaunch_if_already_open`
- `hex_decode_default_pattern` (`"brace"`, `"percent"`, `"escaped"`, `"all"`)
- `folder_session_enabled`, `folder_session_storage` (`"cache"` default or `"project"`)
- Status bar toggles (`size`, `permissions`, `modified`, `total_lines`, `show_status_bar_info`)

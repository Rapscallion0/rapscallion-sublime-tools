# RapscallionTools

Core environment utilities for Sublime Text 4: single-pass hex character decoding (plus standalone CLI), cached asynchronous status bar telemetry, external media routing, cached folder session management, reverse multi-cursor timestamps, XML matching-tag jumping, and non-destructive jump-to-first-match.

## Key Features

- **Single-Pass Hex Character Decoder**: Decodes `{HH}`, `%HH`, `\xHH`, or all formats simultaneously in a single alternation pass (preventing double-decoding like `"{25}20"` → `"%20"`) with byte-by-byte UTF-8 and Latin-1 fallback (`"{FF}{C3}{A9}"` → `"ÿé"`).
- **Standalone CLI ([`tools/decode_hex.py`](../tools/decode_hex.py))**: Streams stdin or files, supports `--encoding` and atomic `--in-place` with optional `--backup`, handles UTF-8 clipboards across PowerShell/macOS/Wayland/X11, and returns explicit non-zero exit codes on errors.
- **Status Bar Info (`sb_info`)**: Cached asynchronous `os.stat` telemetry displaying `[RO]`, encoding, `CRLF`/`LF`/`CR` line endings, `B`/`KB`/`MB`/`GB` file size, permissions, modified time, git branch, total lines, and an interactive `minihtml` Details popup.
- **External Media Routing**: Intercepts binary media opens off the UI thread (`ignore_transient_media_previews`, `external_app_overrides`, `relaunch_if_already_open`) and replaces the tab with a detached scratch preview card.
- **Folder Session Manager**: Saves open files, group layouts, and active tab/group focus in Sublime's cache directory by default (`"folder_session_storage": "cache"`, using atomic writes), with opt-in `"project"` storage (`.sublime/folder-session.json`).
- **Editing & Navigation Utilities**: Reverse multi-cursor UTC (`%Z`) / local timestamps, multi-cursor attribute-safe XML matching tag jump (`<!--...-->` and `<![CDATA[...]]>` aware), and non-destructive Jump to First Match.

## Commands & Shortcuts

*(On macOS, `Ctrl+Alt+U` becomes `Super+Alt+U`, while `Ctrl+Alt+H` keeps `Ctrl+Alt+H` to avoid the system Hide Others shortcut. Legacy `Ctrl+F3` / `Super+F3` / `Alt+H` bindings are left commented out as optional templates so default chords stay conflict-free.)*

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

Configure via **Preferences > Package Settings > Rapscallion Tools > Core Tools**:

- **Media Routing**: `open_external_media_enabled`, `ignore_transient_media_previews`, `external_media_extensions`, `external_app_overrides`, `relaunch_if_already_open`
- **Hex Decoder**: `hex_decode_default_pattern` (`"brace"`, `"percent"`, `"escaped"`, `"all"`)
- **Folder Sessions**: `folder_session_enabled`, `folder_session_storage` (`"cache"` default or `"project"`)
- **Status Bar Info**: `show_status_bar_info` plus toggles for `size`, `permissions`, `modified`, and `total_lines`

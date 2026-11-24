# RapscallionNotes

Instant project scratchpad and Markdown notes manager for Sublime Text 4, with per-path Rule CRUD, rendered template preview, timestamped Quick Append, workspace Note Browser, and an interactive scratch template editor.

## Key Features

- **Project-Scoped Notes & Drive-Root Support**: Automatically creates or opens workspace notes asynchronously via exclusive atomic writes (`open("x")`) without locking re-opened Sublime sessions (`notes_pin_first_tab` optional). Matches path prefixes safely including drive/filesystem roots (`D:\`, `/`) with clean `${folder_name}` fallback.
- **Full Path Rule CRUD & Rendered Preview**: Create, edit (`path_prefix`, `filename`, `subfolder`, template), preview rendered output with token substitution, and delete path rules keyed by stable UUIDs while rejecting duplicate normalized prefixes.
- **Interactive Template Editor**: Opens a scratch buffer with live status bar token hints (`${folder_name}`, `${date}`, `${time}`, `${user}`, `${ticket_number}`, `${tac_name}`), unsaved modification tracking, and `Ctrl+S` / `Save All` settings commit.
- **Quick Append & Note Browser**: Append formatted `## YYYY-MM-DD HH:MM` timestamped entries without stealing focus or opening duplicates, and browse existing workspace/rule notes in a Quick Panel.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+N` / macOS `Super+Alt+N`) |
| :--- | :--- | :--- |
| Create or Open Note | `Raps: Notes - Create or Open Note` | `Ctrl+Alt+N, C` / `Ctrl+Alt+N, N` |
| Quick Append Timestamped Entry | `Raps: Notes - Quick Append Timestamped Entry…` | `Ctrl+Alt+N, A` |
| Browse Workspace & Rule Notes | `Raps: Notes - Browse Workspace & Rule Notes…` | `Ctrl+Alt+N, B` |
| Edit Note Template & Path Rules | `Raps: Notes - Edit Template & Path Rules` | `Ctrl+Alt+N, T` |

## Settings (`RapscallionNotes.sublime-settings`)

Configure via **Preferences > Package Settings > Rapscallion Tools > Project Notes**:

- `notes_auto_open` (default `true`)
- `notes_auto_create_outside_rules` (default `false`)
- `notes_pin_first_tab` (default `true`)
- `notes_subfolder` (default `".sublime"`)
- `notes_default_filename` (default `".notes.md"`)
- `default_tac_name`, `notes_default_template`, `notes_path_rules` (`[]` by default)

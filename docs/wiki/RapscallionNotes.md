# RapscallionNotes

Instant project scratchpad and Markdown notes manager with path-based rules, Rule CRUD manager, timestamped Quick Append, workspace Note Browser, and interactive template editor.

## Key Features
- **Project-Scoped Notes & Drive-Root Support**: Automatically creates or opens notes asynchronously using exclusive atomic writes without `.sublime-session` lockout flags; matches path prefixes safely including drive/filesystem roots (`D:\`, `/`) and `${folder_name}` fallback.
- **Full Path Rule CRUD & Preview**: Create, edit (`path_prefix`, `filename`, `subfolder`, template), live-preview with token substitution, and delete path rules keyed by stable UUIDs (preventing duplicate normalized prefixes).
- **Interactive Template Editor**: Scratch buffer with live status bar token hint (`${folder_name}`, `${date}`, `${time}`, `${user}`, `${ticket_number}`, `${tac_name}`), unsaved modification tracking, and `Ctrl+S` / `Save All` settings commit.
- **Quick-Append & Note Browser**: Append timestamped `## YYYY-MM-DD HH:MM` log entries cleanly or browse existing note files across workspace folders and rule roots in a Quick Panel.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+N` / macOS `Super+Alt+N`) |
| :--- | :--- | :--- |
| Create or Open Note | `Raps: Notes - Create or Open Note` | `Ctrl+Alt+N, C` / `Ctrl+Alt+N, N` |
| Quick Append Timestamped Entry | `Raps: Notes - Quick Append Timestamped Entry…` | `Ctrl+Alt+N, A` |
| Browse Workspace & Rule Notes | `Raps: Notes - Browse Workspace & Rule Notes…` | `Ctrl+Alt+N, B` |
| Edit Note Template & Path Rules | `Raps: Notes - Edit Template & Path Rules` | `Ctrl+Alt+N, T` |

## Settings (`RapscallionNotes.sublime-settings`)
- `notes_auto_open` (default `true`)
- `notes_auto_create_outside_rules` (default `false`)
- `notes_pin_first_tab` (default `true`)
- `notes_subfolder` (default `".sublime"`)
- `notes_default_filename` (default `".notes.md"`)
- `default_tac_name`, `notes_default_template`, `notes_path_rules` (empty `[]` by default)

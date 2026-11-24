# RapscallionProjects

Automated **Local** and **Global** project lifecycle manager for Sublime Text 4.

## Key Features

- **Auto-Create & Auto-Attach on Folder Open**: Opens existing `.sublime-project` files automatically, or creates new Local or Global projects based on deterministic Whitelist / Blacklist rules.
- **Local vs. Global Storage**:
  - **Local**: Stored cleanly inside `<folder>/.sublime/project/<slug>.sublime-project` with portable relative folder paths (`"../.."`), separated from sibling `.sublime/.notes.md` and `.sublime/RapscallionBooks.json`.
  - **Global**: Stored centrally in `Packages/User/RapscallionProjects/projects/` (customizable) — zero files written inside opened folders or Git repositories.
- **Whitelist / Blacklist Rule Engine**: Supports path rules (`any`, `children`, `direct_children`, `exact`), glob patterns, `re:...` regexes, built-in system blacklist (`%TEMP%`, `/tmp`, `C:\Windows`, `node_modules`, `.git`), and longest-prefix-wins precedence.
- **Multi-Project Global Management**: Create multiple named Global projects, compose multi-folder workspaces, clone/fork existing projects, organize with groups/tags, and safely delete/archive without touching source directories.
- **Single-File & Loose Files Management**: Detects if an opened standalone file belongs to a known project, routes unmatched loose files to a persistent **Loose Files** Global workspace, supports folderless **File-Set Global Projects**, and offers 1-click **Promote File's Parent Folder**.
- **Unified Project Manager UI**: Searchable Quick Panel switcher (`Ctrl+Alt+P, P`) and theme-aware HTML Side Panel / Tab Dashboard (`Ctrl+Alt+P, M`).
- **Robustness Tools**: Local ↔ Global scope migration, project templates (`default`, `python`, `node`, `ticket`), Git awareness (`.git/HEAD` branch badge + `.git/info/exclude` helper), status bar indicator, auto-discovery scanner, health check & relocate/prune, soft archive, and `RapscallionTools` folder-session coordination.

## Default Key Chords (`Ctrl+Alt+P` / `Super+Alt+P`)

| Chord | Action |
| :--- | :--- |
| `Ctrl+Alt+P, P` | Switch Project (Unified Quick Panel) |
| `Ctrl+Alt+P, N` | Open Project in New Window |
| `Ctrl+Alt+P, M` | Toggle Project Manager (HTML Side Panel / Tab) |
| `Ctrl+Alt+P, C` | Create Project from Current Window |
| `Ctrl+Alt+P, G` | New Global Project |
| `Ctrl+Alt+P, A` | Save Open Files as File-Set Global Project |
| `Ctrl+Alt+P, D` | Promote Active File's Parent Folder |
| `Ctrl+Alt+P, W` | Open Loose Files Workspace |
| `Ctrl+Alt+P, F` | Manage Project Folders / Files |
| `Ctrl+Alt+P, S` | Convert Scope (Local ↔ Global) |
| `Ctrl+Alt+P, R` | Manage Whitelist / Blacklist Rules |
| `Ctrl+Alt+P, L` | Switch to Previous Project (MRU) |
| `Ctrl+Alt+P, E` | Edit Current `.sublime-project` File |
| `Ctrl+Alt+P, T` | Explain Rule Match for Current Folder |

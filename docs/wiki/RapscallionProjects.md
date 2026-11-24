# RapscallionProjects

Automated **Local** and **Global** project lifecycle management for Sublime Text 4.

## Features
- **Local vs. Global Storage**:
  - **Local** projects are saved in `<folder>/.sublime/project/<slug>.sublime-project` with portable relative paths (`"../.."`), cleanly separated from sibling `.sublime/.notes.md` and `.sublime/RapscallionBooks.json`.
  - **Global** projects are saved centrally in `Packages/User/RapscallionProjects/projects/` (customizable via `global_projects_dir`), keeping opened folders and Git repos 100% clean.
- **Whitelist / Blacklist Rule Engine**: Longest-prefix-wins rule matching with `any`, `children`, `direct_children`, and `exact` modes, glob/`re:` patterns, and a built-in system blacklist (`%TEMP%`, `/tmp`, `C:\Windows`, `node_modules`, `.git`).
- **Multi-Project Global Management**: Create multiple named Global projects, compose multi-folder workspaces, clone/fork projects, organize with groups/tags, and safely delete/archive.
- **Single-File & Loose Files Management**: Detects if a standalone opened file belongs to a known project, routes unmatched loose files to a persistent **Loose Files** Global workspace, supports folderless **File-Set Global Projects**, and offers 1-click **Promote Active File's Parent Folder**.
- **Unified Manager UI**: Fast Quick Panel switcher (`Ctrl+Alt+P, P`) and theme-aware HTML Side Panel / Tab Dashboard (`Ctrl+Alt+P, M`) coordinated via `rapscallion_active_side_panel`.
- **Robustness Tools**: Local ↔ Global scope migration, project templates (`default`, `python`, `node`, `ticket`), pure-Python Git branch badge + `.git/info/exclude` helper, live status bar indicator (`raps_project_info`), background discovery & health check, relocate/prune, soft archive, and `RapscallionTools` folder-session coordination.

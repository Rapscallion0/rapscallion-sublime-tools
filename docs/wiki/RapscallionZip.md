# RapscallionZip

Safe, read-only archive inspector and virtual file navigator for `.zip`, `.jar`, `.war`, `.nupkg`, `.whl`, `.epub`, `.apk`, and `.sublime-package` archives.

## Key Features
- **Detached Read-Only Scratch Explorer**: Opens archives as detached scratch views (`is_rapscallion_zip_view`) and closes the underlying binary view immediately so `Ctrl+S` can never overwrite an archive.
- **Zip-Slip & Zip-Bomb Guards**: Enforces `os.path.realpath` + `os.path.commonpath` symlink/traversal validation and streams member bytes against `max_extract_size_mb` (100 MB) and `max_total_extract_size_mb` (500 MB); marks encrypted entries with `🔒`.
- **Keyboard & Mouse Navigation**: Click `▸`/`▾` or press `Enter` / `Right` / `Left` to expand, collapse, jump to parent directory, or extract preview members cleanly to read-only scratch views; press `Ctrl+F` to filter (`Esc` to clear) and `F5` to refresh.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord / Shortcut |
| :--- | :--- | :--- |
| Filter Archive Tree | `Raps: Zip - Filter Current Archive Tree` | `Ctrl+Alt+Z, F` / `Ctrl+F` *(in view)* |
| Clear Filter | — | `Esc` *(when filtered)* |
| Expand / Collapse All | `Raps: Zip - Expand / Collapse All Folders` | `Ctrl+Alt+Z, E` / `W` |
| Navigate Tree / Open Member | — | `Right` / `Left` / `Enter` *(in view)* |
| Refresh Tree View | `Raps: Zip - Refresh Archive Tree` | `F5` *(in view)* |
| Extract Selected / Whole Archive | `Raps: Zip - Extract Selected Entry / Archive` | `Ctrl+Alt+Z, X` / Command Palette |
| Copy Selected Inner Path | `Raps: Zip - Copy Selected Inner Path` | `Ctrl+Alt+Z, Y` |
| Clear Extracted Cache | `Raps: Zip - Clear Extracted Cache` | `Ctrl+Alt+Z, C` |

# Rapscallion Tools - Archive Explorer (Zip)

Interactive archive inspection, navigation, and extraction for Sublime Text 4.

## Features
- **Detached Read-Only Virtual Tree View:** Opens compressed archives (`.zip`, `.jar`, `.war`, `.nupkg`, `.whl`, `.epub`, `.apk`, `.sublime-package`) in a detached scratch buffer (`is_rapscallion_zip_view`) and closes the binary file view so `Ctrl+S` never overwrites archives.
- **Custom Syntax Coloring & Badges:** Highlights archive headers, sizes, dates, directory indicators (`RapscallionZip.sublime-syntax`), and encrypted member badges (`🔒`).
- **Interactive Navigation:** Click `▸`/`▾`, press `Right`/`Left`/`Enter` to toggle folders or navigate to parent folders, or press `F5` to refresh; `Expand/Collapse All`, `Extract Selected...`, and `Copy Inner Path` also available.
- **Async & Secure Extraction:** Streams extraction in background daemon threads enforcing Zip-Slip (`realpath` + `commonpath`), per-member (`max_extract_size_mb`), and full-archive (`max_total_extract_size_mb`) decompression limits.
- **Live Search Filtering:** Press `Ctrl+F` inside an archive buffer to filter files (`Esc` clears an active filter).

## Installation

### Automated (PowerShell)
From the repository root, run:
```powershell
.\install.ps1 -Packages RapscallionZip
```

### Manual
Copy this `RapscallionZip` folder into your Sublime Text Packages directory (accessible via **Preferences > Browse Packages...**).

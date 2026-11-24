# Rapscallion Tools - Syntax Definitions

Custom syntax highlighting grammar definitions for domain-specific languages and SQL dialects in Sublime Text 4.

---

## Included Syntaxes

### LOC (`LOC.sublime-syntax`)
- Syntax definition for LOC SQL macros and directives (`.sqi`, `.sqm`, plus conditional `.sql` detection via `loc_syntax_detector.py` matching configurable path rules or LOC directives while preserving standard SQL and SIL files).
- Clean embedded SQL block parsing (`BEGIN ... END`, `CASE ... END`, `RIGHT(...)` vs `RIGHT JOIN`).
- Scoping for `@`, `Ž`, `®`, `©` macro accessors, wizard control directives (`@WIZRPL`, `@WIZSET`, `@IMPORT_SIL`), string macro interpolation, `--` line comments (`Comments (LOC).tmPreferences`), and field identifiers (`F1000`).

### SL4 (`SL4.sublime-syntax`)
- High-contrast syntax highlighting for structured `.sl4` POS and application logs.

## Installation

### Automated (PowerShell)
From the repository root, run:
```powershell
.\install.ps1 -Packages RapscallionSyntax
```

### Manual
Copy this `RapscallionSyntax` folder into your Sublime Text Packages directory (accessible via **Preferences > Browse Packages...**).

# RapscallionSyntax

Domain-specific `.sublime-syntax` definitions and comment configurations for log analysis and structured data files.

## Included Definitions
- **`SL4` Log Syntax**: High-contrast highlighting for POS/application `.sl4` logs (timestamps, severity levels, transaction markers, payloads).
- **`LOC` Syntax** (`LOC.sublime-syntax`) & **`loc_syntax_detector.py`**: Highlighting for `.sqi` / `.sqm` LOC SQL macro scripts plus configurable path-rule (`**/Office/**/*.sql`) and header-directive auto-detection for `.sql` files without hijacking standard SQL buffers or SIL `@CREATE(` dumps. Includes `Comments (LOC).tmPreferences` for `--` comment toggling.

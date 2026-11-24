# RapscallionSMSScript

SMS Script IntelliSense (autocomplete, live `@D...` dynamic date evaluator, hover documentation, wizard variable navigation, static linter, and Markdown/HTML reference generator) for Sublime Text 4.

## Features

- **Macro Autocomplete**: Context-aware completions across `@`, `®`, `©`, and `Ž` prefixes (including `@date`, `@Dabc`, `@Dabcdef`, `@wiz*`, `@fmt`, `@dbSelect`, `@dbGen`, `@dbHot`, `@MACSIL`, `@DEPLOY`, etc.), word-separator prefix trimming (preventing `@DSW-` or `@FMT($` duplication), and in-file wizard variable completions inside `@WIZGET`/`@WIZCLR`/`@WIZEXIST`.
- **Live Computed Hover Popups**: Hover over `@date(@FMT(...), DXDF)`, `@D...` tokens (`@DSWD-001`, `@DJWD+010`), `@FMT(...)` specs, or lint highlights to inspect documentation, parameter tables, and live-evaluated example dates.
- **Authoring Tools & Static Linter**:
  - Cycle macro evaluation prefixes (`@` → `®` → `©` → `Ž` → `@`) via `Ctrl+Alt+S, P`.
  - Test `@D...` / `@FMT` expressions via `Ctrl+Alt+S, E`, jump to wizard variable definitions via `Ctrl+Alt+S, G`, and inspect static lint findings (unclosed parens, missing `@WIZDISPLAY`, undefined `@WIZGET`, malformed `@D...`, unescaped `@` in `CMP`) via `Ctrl+Alt+S, L`.
- **Multi-File-Type Support**: Activates automatically on `.html`, `.htm`, `.sqi`, `.sql`, `.sqr`, `.rpt`, `.sqm`, `.ini`, `.xsl`, `.sms`, and `LOC.sublime-syntax` views, or toggleable per view via **Raps: SMS Script - Toggle in Current View**.
- **Documentation Generator**: Generates [sms-script-reference.md](../docs/sms-script-reference.md) and [SMS-Script-Reference.md](../docs/wiki/SMS-Script-Reference.md) from `data/macros.json`, or opens a reusable interactive HTML reference sheet inside Sublime Text 4 (`Ctrl+Alt+S, D`).

## Shortcuts (`Ctrl+Alt+S` / macOS `Super+Alt+S`)

| Chord | Command | Action |
| :--- | :--- | :--- |
| `Ctrl+Alt+S, D` | `sms_show_docs` | Open Reference (HTML Sheet) |
| `Ctrl+Alt+S, T` | `sms_toggle_view` | Toggle in Current View |
| `Ctrl+Alt+S, P` | `sms_cycle_macro_prefix` | Cycle Macro Prefix (`@` / `®` / `©` / `Ž`) |
| `Ctrl+Alt+S, E` | `sms_test_expression` | Test Date / `@FMT` Expression |
| `Ctrl+Alt+S, G` | `sms_goto_wizard_var_definition` | Go to Wizard Variable Definition |
| `Ctrl+Alt+S, L` | `sms_lint_buffer` | Lint Active Buffer |

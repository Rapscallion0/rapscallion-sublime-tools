# RapscallionSMSScript

SMS Script IntelliSense, live dynamic date evaluator, hover documentation, static linter, and Markdown/HTML reference generator for Sublime Text 4.

## Key Features
- **Macro & Argument Autocomplete**: Context-aware suggestions for `@`, `®`, `©`, and `Ž` macro prefixes (`@date`, `@Dabc`, `@Dabcdef`, `@wiz*`, `@fmt`, `@dbSelect`, `@dbGen`, `@dbHot`, `@MACSIL`, `@DEPLOY`, etc.), word-separator trimming (preventing `@DSW-` / `@FMT($` duplication), and in-file wizard variable completions for `@WIZGET`/`@WIZCLR`/`@WIZEXIST`/`@WIZISBLANK`.
- **Live Computed `@D...` & Nested `@FMT` Hover**: Evaluates dynamic date expressions (`@DSWD`, `@DJWD+010`, `@DSM-M1D`, nested `@DATE(@FMT(...), DXDF)`) to show live example dates alongside field documentation and lint diagnostics.
- **Authoring Tools & Static Linter**:
  - Cycle macro evaluation prefix (`@` → `®` → `©` → `Ž` → `@`) on tokens at cursor(s).
  - Live Expression Tester (`sms_test_expression`) and Go-to Wizard Variable Definition (`sms_goto_wizard_var_definition`).
  - Background linter flagging unclosed macro parentheses, unclosed `@WIZINIT` blocks, undefined `@WIZGET` variables, malformed `@D...` tokens, and unescaped `@` in `@FMT(CMP, ...)`.
- **Documentation Generator**: Opens a reusable HTML reference sheet with clickable TOC or regenerates [SMS-Script-Reference](SMS-Script-Reference) from `data/macros.json`.

## Commands & Shortcuts

| Action | Command Palette (`Ctrl+Shift+P`) | Chord (`Ctrl+Alt+S` / macOS `Super+Alt+S`) |
| :--- | :--- | :--- |
| Open Reference (HTML Sheet) | `Raps: SMS Script - Open Reference (HTML Sheet)` | `Ctrl+Alt+S, D` |
| Toggle View IntelliSense | `Raps: SMS Script - Toggle in Current View` | `Ctrl+Alt+S, T` |
| Cycle Macro Prefix | `Raps: SMS Script - Cycle Macro Prefix (@ / ® / © / Ž)` | `Ctrl+Alt+S, P` |
| Test Date / FMT Expression | `Raps: SMS Script - Test Date / FMT Expression…` | `Ctrl+Alt+S, E` |
| Go to Wizard Variable Def | `Raps: SMS Script - Go to Wizard Variable Definition` | `Ctrl+Alt+S, G` |
| Lint Active Buffer | `Raps: SMS Script - Lint Active Buffer` | `Ctrl+Alt+S, L` |
| Generate Markdown Docs | `Raps: SMS Script - Generate Markdown Docs` | — |

## Settings (`RapscallionSMSScript.sublime-settings`)
- `enabled`, `hover_enabled`, `completions_enabled`, `lint_enabled`, `inhibit_word_completions_in_macro`
- `file_extensions`: `[ "html", "htm", "sqi", "sql", "sqr", "rpt", "sqm", "ini", "xsl", "sms" ]`

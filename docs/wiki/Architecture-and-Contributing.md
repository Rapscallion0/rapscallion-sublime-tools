# Architecture & Contributing

All packages in this repository follow the architectural standards defined in [`.agents/rules.md`](https://github.com/Rapscallion0/rapscallion-sublime-tools/blob/main/.agents/rules.md).

## Core Engineering Rules
1. **Python 3.8 Only**: Every Python package declares strict LF `3.8` in `.python-version`. Do not use Python 3.9+ syntax (`str.removeprefix`, `dict1 | dict2`, `list[str]` annotations, `match/case`).
2. **Zero External Dependencies**: Use only Python 3.8's standard library and `sublime` / `sublime_plugin`. Never require `pip` or PyPI packages.
3. **Strict Edit Token Rule**: Never store `edit` tokens or pass them to `sublime.set_timeout` or background threads. Asynchronous mutations must invoke a `TextCommand`.
4. **Non-Blocking I/O**: Operations taking >10ms run on daemon `threading.Thread` workers and marshal UI updates back via `sublime.set_timeout(..., 0)`.
5. **Resilient Event Listeners**: Every `on_*` method inside `EventListener` subclasses wraps logic in `try/except`.
6. **Package Isolation**: Never import Python modules across `Rapscallion*` packages; coordinate via `view.settings()`, `window.settings()`, or `run_command(...)`.
7. **ST4 Minihtml CSS**: Use ST4-native `color(var(--background) blend(...))` / `color(var(--foreground) alpha(...))` expressions (avoid Chromium-only `color-mix()` in Sublime popups and `HtmlSheet` panels).

## Testing & CI Pipeline

Before committing or tagging a release, run the suite-wide validator (covers Python 3.8 AST, `py_compile`, JSONC/XML configs, `EventListener` guards, `.python-version` LF checks, and all 9 unit test suites):

```powershell
python tools/validate_suite.py
```

Pushing to `main`/`master`, opening a pull request, or pushing a `v*` tag triggers `.github/workflows/package.yml` to run `tools/validate_suite.py`, package all 9 `.sublime-package` archives (excluding `tests/`), and publish GitHub Releases on tags.

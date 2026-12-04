# Key Chords & Command Palette

Every package registers commands in the Sublime Command Palette (`Ctrl+Shift+P`) using the format:

```text
Raps: <Tool> - <Descriptive Action>
```

Each package also uses a dedicated **`Ctrl+Alt+<Letter>`** two-key chord prefix so shortcuts stay memorable and conflict-free (use `Super+Alt+<Letter>` on macOS except Hex `Ctrl+Alt+H`, which avoids macOS Hide Others).

---

## Master Chord Prefix Map

| Prefix | Package | Actions |
| :--- | :--- | :--- |
| **`Ctrl+Alt+B`** | **RapscallionBookmarks** | `T` Toggle · `N` Named · `G` Tag at Cursor · `Q` Quick Panel · `F` Filter Category · `P` Bottom Panel · `C` Clear File · `E` Export MD |
| **`Ctrl+Alt+H`** | **RapscallionTools (Hex)** | `B` Brace In-Place · `T` Brace to Tab · `A` All Formats In-Place · `N` All Formats to Tab |
| **`Ctrl+Alt+I`** | **RapscallionSILTools** | `Q` SQLite Query · `F` Frequency · `T` Table Profile · `G` Go to Column · `A` Align · `S` Scratchpad · `P` Presets · `W` Apply Updates · `V` Preview Diff · `U` Undo Update · `R` Format · `H` Hover · `D` Docs |
| **`Ctrl+Alt+M`** | **RapscallionMarkdown** | `P` Side Panel · `B` Browser Preview · `X` Stop Server · `H` Jump Heading · `E` Export HTML · `T` Toggle Task · `1..4` Bold/Italic/Code/Strike |
| **`Ctrl+Alt+N`** | **RapscallionNotes** | `C` / `N` Create or Open Note · `A` Quick Append Entry · `B` Browse Notes · `T` Edit Template & Rules |
| **`Ctrl+Alt+P`** | **RapscallionProjects** | `P` Switch · `N` New Window · `M` Manager Panel · `C` Create · `G` New Global · `A` File-Set · `D` Promote Dir · `W` Loose Files · `F` Folders/Files · `S` Convert Scope · `R` Rules · `L` Previous · `E` Edit · `T` Explain |
| **`Ctrl+Alt+S`** | **RapscallionSMSScript** | `D` Docs Sheet · `T` Toggle View · `P` Cycle Prefix (`@`/`®`/`©`/`Ž`) · `E` Test Expr · `G` Go to Var Def · `L` Lint Buffer |
| **`Ctrl+Alt+U`** | **RapscallionTools (Utils)** | `T` Full Timestamp · `D` Date · `H` Time · `I` ISO UTC · `X` Jump XML Tag · `M` First Match · `S` Status Bar · `P` Status Details · `W` Save Session |
| **`Ctrl+Alt+W`** | **RapscallionEWicParser** | `S` Parse Selection · `I` Analyze ID · `T` Audit at Cursor · `A` Audit Log · `O` Log Trace · `M` Batch Folder · `V` Diff TLV · `H` Gutter Highlights · `R` Filter Report · `Y` Sync Report · `P` Action Lenses · `J` Jump Tx · `E` Export Report · `B` Browser · `D` Output Dest · `L` Load APL · `F` Search APL · `C` Clear Cache *(plus `[`/`]` & `Enter` in report view)* |
| **`Ctrl+Alt+Z`** | **RapscallionZip** | `F` Filter · `E` Expand All · `W` Collapse All · `X` Extract Selected · `Y` Copy Inner Path · `C` Clear Cache *(plus `Right`/`Left`/`Enter`/`F5`/`Esc` in zip view)* |

---

## Resolving `User` Keymap Conflicts

Sublime Text gives `Packages/User/Default (Windows).sublime-keymap` higher priority than package keymaps. If you have a single-key binding like `ctrl+alt+m` in your `User` keymap, it will fire immediately instead of waiting for the second key in a chord. Remove or remap the conflicting `User` binding, or customize any package shortcut via **Raps: &lt;Tool&gt; - Key Bindings**.

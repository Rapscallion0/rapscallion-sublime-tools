# SMS Script Reference

> Auto-generated from `RapscallionSMSScript/data/macros.json`.

## Table of Contents

- [`@date`](#date) — Replacement macro: format a SQL date using a @D-style specification (D<a><b><c>[+/-###]).
- [`@Dabc`](#dabc) — Dynamic date token with format (a), period (b), boundary (c), and optional day offset (+/-###).
- [`@Dabcdef`](#dabcdef) — Extended dynamic date token with period arithmetic (+/- <period> <count> <D|F>).
- [`@wizreset`](#wizreset) — Reset all parameters in the wizard pool.
- [`@wizset`](#wizset) — Assign a value to a wizard variable without overwriting an existing value.
- [`@wizrpl`](#wizrpl) — Assign a value to a wizard variable, overwriting any existing value.
- [`@wizclr`](#wizclr) — Erase a variable from the wizard parameter pool.
- [`@wizget`](#wizget) — Replacement macro: return the value of a wizard variable.
- [`@wizexist`](#wizexist) — Return 1 if a parameter exists in the pool, otherwise 0.
- [`@wizexistall`](#wizexistall) — Return 1 if any parameter in the pool starts with a prefix, otherwise 0.
- [`@wizinit`](#wizinit) — Initialize wizard dialog before adding UI prompt commands.
- [`@wizdisplay`](#wizdisplay) — Display the wizard UI built since @wizinit.
- [`@wizedit`](#wizedit) — Display a text entry box inside a wizard dialog.
- [`@wizmenu`](#wizmenu) — Display a choice list inside a wizard dialog.
- [`@wizfil`](#wizfil) — Display a SQL-backed choice list inside a wizard dialog.
- [`@wizdetail`](#wizdetail) — Display a period selector box (Day, Week, Month, Year, Period, Fiscal).
- [`@wizdate`](#wizdate) — Display a date prompt box inside a wizard dialog.
- [`@fmt`](#fmt) — Format dates, numbers, strings, multiline labels, conditional (CMP) branches, substring positions (POS), and character conversions.
- [`@dbSelect`](#dbselect) — Execute a SQL query inline and return the scalar result.
- [`@dbGen`](#dbgen) — Generate and increment a sequential counter in the database.
- [`@dbHot`](#dbhot) — Read a field from a named record/dictionary buffer such as HOT_IDX or HEADER_DCT.
- [`@dbRow`](#dbrow) — Return the current iteration row index inside a database loop or table.
- [`@dbDct`](#dbdct) — Read metadata or field description from the SMS data dictionary.
- [`@dbZ`](#dbz) — Execute a silent/zero-output database command or row-count check.
- [`@dbView`](#dbview) — Execute or query an SMS view template block.
- [`@dbTable`](#dbtable) — Iterate over SQL result rows inside `<dbtable>` / `@dbTable` blocks.
- [`@wizTarget`](#wiztarget) — Set or query the target destination (file, printer, viewer) for wizard output.
- [`@wizIsBlank`](#wizisblank) — Return 1 if a wizard variable is unset or empty/whitespace, otherwise 0.
- [`@EXEC`](#exec) — Execute an external SQL script, SIL script, or OS batch command.
- [`@MACSIL`](#macsil) — Execute a SIL file generation or SIL macro transformation.
- [`@IMPORT_SIL`](#import_sil) — Import a SIL batch file directly into the SMS database.
- [`@UPDATE_BATCH`](#update_batch) — Apply or commit pending SMS batch updates to live tables.
- [`@DEPLOY`](#deploy) — Deploy generated SIL, batch, or configuration files to POS terminals.
- [`@tools`](#tools) — Invoke an SMS internal helper tool routine.
- [`@macShort`](#macshort) — Expand or reference a short macro alias defined in SMS configuration.
- [`@winWait`](#winwait) — Pause execution or wait for a synchronous sub-process window/task.
- [`@WINMAIL`](#winmail) — Send an email notification from an SMS script.
- [`@STORE`](#store) — System token resolving to the current SMS store number.
- [`@TER`](#ter) — System token resolving to the current SMS terminal / lane identifier.

---

## `@date`

**Family:** `DATE` | **Status:** `draft`

Replacement macro that formats a SQL date (MM/DD/YYYY) using the same specification as @D without the leading '@' (D<a><b><c>[+/-###]). A nested macro (e.g. @FMT or @WIZGET) can be used for SQLdate.

### Signature: `@date(SQLdate, D<a><b><c>[+/-###])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `SQLdate` | Yes | Source date in SQL format (MM/DD/YYYY), or a nested macro such as @WIZGET(DATE) or @FMT(...). |
| `D<a><b><c>[+/-###]` | Yes | Target format using the @D macro specification without '@' (e.g. DIDF, DXDF, DSDF-001). |

**Returns:** Formatted date string (substituted inline).

### Examples

- `@date(SQLdate,DIDF)` — Formatting the SQL date to international format (YYYYMMDD).
- `@DATE(@WIZGET(DATE),DXDF)` — Format wizard DATE parameter into XML format (YYYY-MM-DD) (from backup_reseller.sqi).

### Notes

- First argument must evaluate to a SQL date (MM/DD/YYYY); use @FMT(...) nested inside @date(...) if converting from another date format.
- Second argument must follow the @D<a><b><c>[+/-###] format without the leading '@'.

**See also:** `@Dabc`, `@Dabcdef`, `@FMT`

---

## `@Dabc`

**Family:** `DATE` | **Status:** `draft`

Generates a formatted date relative to the current soft date (or system date when b='S'). Syntax: @D<a><b><c>[+/-###]. Also usable as source format inside @FMT(D<a><b><c>, value).

### Signature: `@D<a><b><c>[+/-###]`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `a (Format)` | Yes | Output date format code (S, J, I, D, M, Y, W, 6, 5, 3, A, F, 2, X, P, L). |
| `b (Period)` | Yes | Reference period: D (Day), W (Week), M (Month), Y (Year), C (Century), S (Current system date, not soft date). |
| `c (Boundary)` | Yes | D (Start) or F (Finish). |
| `+/-### (Offset)` | No | Optional offset in days (e.g., -001, +010). |

**Returns:** Formatted date string.

### Examples

- `@DSWD` — Start (first day) of the current week in SQL format (MM/DD/YYYY).
- `@DSWF` — End (last day) of the current week in SQL format (MM/DD/YYYY).
- `@DSDF` — Current soft day in SQL format (MM/DD/YYYY) (seen in backup_reseller.sqi & xStore_clt_chk_chg.sqi).
- `@DISD / @DISD+001` — Today's date (20261113) and tomorrow's date (20261114) in International format.
- `@DSWD-001` — Start of the current week minus 1 day (SQL format).
- `@DJWD+010` — Start of the current week plus 10 days (Julian format YYYYDDD).
- `@FMT(DXDD,'2007-06-03')` — Convert XML date 2007-06-03 to SQL using DXDD as the source format in @FMT.

### Notes

- Case-insensitive (@dsdf is valid), though uppercase (@DSDF) is preferred.
- When used inside @FMT or as the 2nd argument to @date, omit the leading '@' (e.g. DXDD, DXDF, DIDF).

**See also:** `@Dabcdef`, `@date`, `@FMT`

---

## `@Dabcdef`

**Family:** `DATE` | **Status:** `draft`

Generates a formatted date by adding or subtracting days, weeks, months, or years from the reference period, then snapping to start (D) or finish (F). Syntax: @D<a><b><+|-> <d:D|W|M|Y> <e:#> <f:D|F>.

### Signature: `@D<a><b><+|-> <D|W|M|Y> <#> <D|F>`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `a (Format)` | Yes | Output date format code (same as @Dabc). |
| `b (Period)` | Yes | Reference period (D, W, M, Y, C, S). |
| `c (+/-)` | Yes | + to add, - to subtract. |
| `d (Period)` | Yes | Period to add/subtract: D (Days), W (Weeks), M (Months), Y (Years). |
| `e (# Count)` | Yes | Number of periods (as many digits as required; system reads until F or D). |
| `f (Boundary)` | Yes | D (Start of period) or F (End of period) after arithmetic. |

**Returns:** Formatted date string.

### Examples

- `@DSM-M1D` — First day of the previous month in SQL format (MM/DD/YYYY).

### Notes

- Case-insensitive, though uppercase is preferred.

**See also:** `@Dabc`, `@date`, `@FMT`

---

## `@wizreset`

**Family:** `WIZ` | **Status:** `approved`

Clears and resets all parameters currently stored in the wizard parameter pool.

### Signature: `@wizreset`

**Returns:** Nothing.

### Examples

- `@WIZRESET;` — Reset all pool parameters before configuring a new step (backup_reseller.sqi).

**See also:** `@wizset`, `@wizrpl`, `@wizclr`

---

## `@wizset`

**Family:** `WIZ` | **Status:** `approved`

Assigns `value` to `var` in the parameter pool only if `var` is not already set.

### Signature: `@wizset(var=value);`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Target variable name. |
| `value` | Yes | Value or macro expression to assign. |

**Returns:** Nothing.

### Examples

- `@WIZSET(DATE=@DSDF);` — Initialize DATE to current soft date if not already set (backup_reseller.sqi).

### Notes

- Does not overwrite if `var` already exists in the pool; use @wizrpl to force overwrite.

**See also:** `@wizrpl`, `@wizget`, `@wizclr`

---

## `@wizrpl`

**Family:** `WIZ` | **Status:** `approved`

Assigns `value` to `var` in the parameter pool and overwrites it if `var` already exists.

### Signature: `@wizrpl(var=value);`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Target variable name (supports bracket notation like HEADER_DCT[F913]). |
| `value` | Yes | Value or macro expression to assign. |

**Returns:** Nothing.

### Examples

- `@WIZRPL(F902=@DBGEN(F902,1));` — Generate and store a new batch number (xStore_clt_chk_chg.sqi).
- `@WIZRPL(HEADER_DCT[F913]=CHANGED CUSTOMER RECORDS FROM @STORE@TER);` — Set dictionary field parameter.

**See also:** `@wizset`, `@wizget`, `@wizclr`

---

## `@wizclr`

**Family:** `WIZ` | **Status:** `approved`

Removes or clears `var` from the wizard parameter pool.

### Signature: `@wizclr(var);`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Variable name to erase. |

**Returns:** Nothing.

### Examples

- `@WIZCLR(HEADER_DCT[F913]);` — Clear temporary header description parameter (xStore_clt_chk_chg.sqi).

**See also:** `@wizreset`, `@wizset`, `@wizrpl`

---

## `@wizget`

**Family:** `WIZ` | **Status:** `approved`

Retrieves and substitutes the current value of `var` from the wizard parameter pool.

### Signature: `@wizget(var)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Variable name to read. |

**Returns:** The stored string value of `var`.

### Examples

- `@DATE(@WIZGET(DATE),DXDF)` — Read DATE parameter and format as XML date (backup_reseller.sqi).
- `FROM @WIZGET(BATCH)` — Substitute batch table name into SQL query (xStore_clt_chk_chg.sqi).

**See also:** `@wizset`, `@wizrpl`, `@wizexist`

---

## `@wizexist`

**Family:** `WIZ` | **Status:** `approved`

Checks whether `param` exists in the wizard parameter pool and returns boolean `1` or `0`.

### Signature: `@wizexist(param)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `param` | Yes | Parameter name to check. |

**Returns:** `1` if `param` exists, `0` otherwise.

### Examples

- `@wizexist(BATCH)` — Check if BATCH parameter is defined.

**See also:** `@wizexistall`, `@wizget`

---

## `@wizexistall`

**Family:** `WIZ` | **Status:** `approved`

Checks whether any parameter in the wizard parameter pool starts with `param1` and returns `1` or `0`.

### Signature: `@wizexistall(param1)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `param1` | Yes | Parameter name prefix to match. |

**Returns:** `1` if any matching parameter exists, `0` otherwise.

### Examples

- `@wizexistall(FIL1)` — Check if any parameter starting with FIL1 exists.

**See also:** `@wizexist`, `@wizget`

---

## `@wizinit`

**Family:** `WIZ` | **Status:** `approved`

Begins a wizard UI block; subsequent @wiz* UI commands are queued until @wizdisplay is called.

### Signature: `@wizinit`

**Returns:** Nothing.

### Examples

- `@WIZINIT;
@WIZDATE(DATE);
@WIZDISPLAY;` — Prompt user for DATE (backup_reseller.sqi).

**See also:** `@wizdisplay`, `@wizedit`, `@wizmenu`, `@wizfil`, `@wizdetail`, `@wizdate`

---

## `@wizdisplay`

**Family:** `WIZ` | **Status:** `approved`

Renders and executes the interactive wizard dialog containing all @wiz* UI commands queued after @wizinit.

### Signature: `@wizdisplay`

**Returns:** Nothing.

### Examples

- `@WIZINIT;
@WIZDATE(DATE);
@WIZDISPLAY;` — Display the date prompt dialog.

**See also:** `@wizinit`

---

## `@wizedit`

**Family:** `WIZ` | **Status:** `approved`

Prompts the user for text input and stores the result in `var`.

### Signature: `@wizedit(var[=text1][,text2])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Variable name to store entered text. |
| `text1` | No | Default text shown in the input field. |
| `text2` | No | Title/label for the input box. |

**Returns:** Nothing (assigns input to `var`).

### Examples

- `@wizedit(NOTE=Default,Enter Note)` — Prompt user for a note with default value.

**See also:** `@wizinit`, `@wizdisplay`, `@wizmenu`

---

## `@wizmenu`

**Family:** `WIZ` | **Status:** `approved`

Displays a list of choices and assigns the selected value to `var`.

### Signature: `@wizmenu(var=title,choice1=val,choice2=val,...);`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var=title` | Yes | Wizard variable name `var` and dialog title `title`. |
| `choiceN=val` | Yes | One or more `DisplayChoice=Value` pairs; selecting `choiceN` stores `val` into `var`. |

**Returns:** Nothing (assigns selected `val` to `var`).

### Examples

- `@wizmenu(MODE=Select Mode,Full=1,Delta=2)` — Display a two-option menu.

**See also:** `@wizinit`, `@wizdisplay`, `@wizfil`

---

## `@wizfil`

**Family:** `WIZ` | **Status:** `approved`

Populates a wizard choice list from a SQL query (range `var1` to `var2`, using `CAST(...)` to control column widths) and configures the selection form via `@wizfil(FRM,...)`.

### Signature: `@wizfil(var1,[var2],SQL)`

Populate a wizard choice list from a SQL SELECT query (range var1 to var2).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var1` | Yes | Start variable / filter identifier. |
| `var2` | No | Optional end range variable. |
| `SQL` | Yes | SQL SELECT query; use CAST(col as CHAR(n)) to control column widths. |

**Returns:** Nothing.

### Signature: `@wizfil(FRM,LABEL=title,FIELD=fieldToChoose,DEFAULT=whichOne)`

Configure the label, return field, and default row for a @wizfil selection form.

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `FRM` | Yes | Literal keyword `FRM` to configure the form. |
| `LABEL` | Yes | Title/prompt label for the list. |
| `FIELD` | Yes | Column/field name to return. |
| `DEFAULT` | No | Default row index or selection. |

**Returns:** Nothing.

### Examples

- `@WIZINIT;
@WIZFIL(FIL1,,SELECT CAST(F902 as CHAR(10)) as F902,F913 FROM HEADER_BAT WHERE F916='ALLOW_BAT' ORDER BY F902);
@WIZFIL(FRM,label=SELECT A BATCH,field=F902,default=1);
@WIZDISPLAY;` — Display a batch selection list from HEADER_BAT.

### Notes

- To control column widths in the list, CAST each column in the SQL SELECT.

**See also:** `@wizinit`, `@wizdisplay`, `@wizmenu`

---

## `@wizdetail`

**Family:** `WIZ` | **Status:** `approved`

Displays a wizard box prompting the user to choose a reporting/detail period.

### Signature: `@wizdetail(DETAIL=D|W|M|Y|P|F)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `DETAIL` | Yes | Period code: D (Day), W (Week), M (Month), Y (Year), P (Period), F (Fiscal). |

**Returns:** Nothing.

### Examples

- `@wizdetail(DETAIL=D)` — Prompt for period defaulting to Day.

**See also:** `@wizinit`, `@wizdisplay`, `@wizdate`

---

## `@wizdate`

**Family:** `WIZ` | **Status:** `approved`

Displays a date input/picker box in the wizard UI for the specified `date` variable.

### Signature: `@wizdate(var);`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Variable name (can be anything) where the selected date will be stored. |

**Returns:** Nothing.

### Examples

- `@WIZSET(DATE=@DSDF);
@WIZINIT;
@WIZDATE(DATE);
@WIZDISPLAY;` — Prompt user for DATE defaulted to current soft date (backup_reseller.sqi).

**See also:** `@wizinit`, `@wizdisplay`, `@wizdetail`

---

## `@fmt`

**Family:** `FMT` | **Status:** `approved`

Versatile formatting and evaluation macro supporting non-SQL source date conversion to SQL date, conditional if/else (`CMP`), substring search (`POS`), ASCII character generation (`CHR`), numeric/currency/percentage formatting, string slicing/alignment, word-wrapped multiline label formatting, barcode/UPC helpers, null suppression, and HTML/URL/JS/quote/space escaping.

### Signature: `@fmt(D<a><b><c>, NonSqlDate)`

Convert a non-SQL date from source format D<a><b><c> (e.g. DXDD, DWDD) into SQL format (MM/DD/YYYY).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `D<a><b><c>` | Yes | Source date format using @D specification without '@' (e.g. DXDD for XML date, DWDD for Windows date). |
| `NonSqlDate` | Yes | Source date string or nested macro (e.g. '2007-06-03', @dbSELECT(...)). |

**Returns:** Date converted to SQL date format (MM/DD/YYYY).

### Signature: `@fmt(CMP, 'condition', 'true', 'false')`

Conditional comparison (if/else): evaluate 'true' or 'false' branch (use ® or © for deferred macros).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `CMP` | Yes | Literal keyword `CMP` for if/else conditional evaluation. |
| `condition` | Yes | Comparison expression (e.g. `@WIZGET(LAST_INV)=` or `'a'='b'`). |
| `true` | Yes | Result or command evaluated when condition is true (use `®` or `©` instead of `@` for deferred macros). |
| `false` | Yes | Result or command evaluated when condition is false (use `®` or `©` instead of `@` for deferred macros). |

**Returns:** Evaluated `true` or `false` branch.

### Signature: `@fmt(POS, what_to_find, what_to_search_in)`

Find 1-based position of a substring or match against a ';'-delimited list ('300;400;500'); returns 0 if not found.

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `POS` | Yes | Literal keyword `POS` for substring or multi-value position search. |
| `what_to_find` | Yes | Substring or value to find (e.g. `ta` or `@wizget(Value)`). |
| `what_to_search_in` | Yes | Target string or semicolon-delimited list of values (e.g. `total` or `'300;400;500'`). |

**Returns:** 1-based character position (or `1` if matched in semicolon list), `0` if not found.

### Signature: `@fmt(CHR, ascii_code)`

Return the ASCII character for ascii_code (e.g. 65 → 'A', 27 → Escape to stop script execution).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `CHR` | Yes | Literal keyword `CHR` to return an ASCII character. |
| `ascii_code` | Yes | ASCII decimal code (e.g. `65` returns `A`; `27` returns Escape to stop script execution). |

**Returns:** ASCII character corresponding to `ascii_code`.

### Signature: `@fmt($w:d | #w:d | %w:d | !c:w:d, field)`

Format a numeric field as currency ($w:d), quantity (#w:d), percentage (%w:d), or custom-padded quantity (!c:w:d).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `format` | Yes | Numeric spec: `$w:d` (amount using Windows setting), `#w:d` (quantity), `%w:d` (percentage), or `!c:w:d` (quantity padded with char `c` to width `w` with `d` decimals). |
| `field` | Yes | Numeric value or field to format. |

**Returns:** Formatted numeric string.

### Signature: `@fmt(L<n> | R<n> | C<n> | S<start>:<len>, string)`

Slice or align a string: left N chars (L<n>), right N chars (R<n>), center in N chars (C<n>), or substring (S<start>:<len>).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `slice_spec` | Yes | `L<n>` (first `n` chars), `R<n>` (last `n` chars), `C<n>` (center in `n` chars), or `S<start>:<len>` (1-based start and length). |
| `string` | Yes | Source string or macro expression. |

**Returns:** Sliced or aligned string.

### Signature: `@fmt(M|L|R|C<1..4>:<max_len>, string)`

Word-wrap a label string across up to 4 lines (M1..M4, or justified L1..L4, R1..R4, C1..C4) without cutting words.

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `line_spec` | Yes | Word-wrap line selector (`M1`..`M4`, or justified `L1`..`L4` left, `R1`..`R4` right, `C1`..`C4` center) followed by `:<max_len>`. |
| `string` | Yes | Source text to word-wrap without cutting words. |

**Returns:** The specified wrapped line (1 to 4) up to `max_len` characters.

### Signature: `@fmt(code, value)`

Apply special formatting (UPPER, TRIM, TRIMZERO, Z#, LEN, MOD10, LTR, NUL/NUS/NUD, FLG, UPC/I2OF5) or escaping (2HTML, 2URL, 2JS, 2QUOT, 2SPACE, SPACE2).

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `code` | Yes | Special formatting or character conversion code (see Reference Tables). |
| `value` | Yes | Input value, field, or nested macro. |

**Returns:** Formatted or converted string.

### Examples

- `@FMT(DXDD,'2007-06-03')` — Convert XML date 2007-06-03 to SQL format.
- `@WIZRPL(LAST_INV=@FMT(DWDD,@dbSELECT(SELECT MAX(F254) FROM DATA_REG ...)));` — Convert Windows-formatted date returned from @dbSELECT into SQL date.
- `@FMT(CMP,@WIZGET(LAST_INV)=,'®WIZRPL(F253=@DATE(@WIZGET(F254),DSWD))','®WIZRPL(F253=®DATE(®WIZGET(LAST_INV),DSD+001))');` — Conditional if/else using ® (Alt+0174) for deferred macro execution in branches.
- `©WIZRPL(SMTPSUBJECT=@FMT(CMP,@WIZGET(SUBJECT)=,Customer communication,@WIZGET(SUBJECT)));` — Default empty SUBJECT to 'Customer communication' inside a <dbtable> loop using ©.
- `@FMT(POS,ta,total)` — Returns 3 (1-based position of 'ta' in 'total', or 0 if not found).
- `@FMT(POS,@wizget(Value),'300;400;500')` — Returns 1 if Value is 300, 400, or 500.
- `©wizrpl(TF1822=@FMT(Z#,@FMT(R8,@dbHOT(HOT_IDX,F1822))));` — Take rightmost 8 characters of HOT_IDX and strip leading zeros with Z#.
- `©wizrpl(TMSG=@FMT(2HTML,@wizget(TMSG)));` — Escape string for safe HTML output.
- `@FMT(CHR,27)` — Emit ASCII 27 (Escape) to stop execution of a script.
- `@FMT(M1:20,@WIZGET(F29))
@FMT(M2:20,@WIZGET(F22))
@FMT(M3:20,@WIZGET(F255))` — Word-wrap label fields across multiple 20-character lines without cutting words.

### Notes

- When converting dates with @FMT(D<a><b><c>, NonSqlDate), the D<a><b><c> argument specifies the SOURCE format (unlike @date where it specifies the target format).
- Inside @FMT(CMP, 'condition', 'true', 'false') branches or <dbtable> loops, use `®` (Alt+0174) or `©` instead of `@` to defer macro evaluation.
- Use `@FMT(CHR,27)` (Escape) to stop the execution of a script.
- Multi-line formatting supports up to 4 lines (`M1`..`M4`), and `M` can be replaced with `L` (left), `R` (right), or `C` (center) justification.

**See also:** `@date`, `@Dabc`, `@wizget`

---

## `@dbSelect`

**Family:** `DB` | **Status:** `approved`

Evaluates a single-value SQL SELECT query against the active database connection and substitutes the first column of the first returned row.

### Signature: `@dbSELECT(SQL)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `SQL` | Yes | SQL SELECT query returning a scalar value. |

**Returns:** First column of the first returned row, or empty string if no rows match.

### Examples

- `@WIZRPL(LAST_INV=@FMT(DWDD,@dbSELECT(SELECT MAX(F254) FROM DATA_REG)));` — Query the latest invoice date and format it.

### Notes

- Ensure subqueries return a single column and row to avoid truncation.

**See also:** `@dbRow`, `@dbTable`, `@dbView`

---

## `@dbGen`

**Family:** `DB` | **Status:** `approved`

Reads and increments a system sequence/batch counter field (e.g. F902 batch number).

### Signature: `@dbGEN(field, increment)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `field` | Yes | Target counter field identifier (e.g. F902). |
| `increment` | No | Optional step size (defaults to 1). |

**Returns:** Newly generated sequence value.

### Examples

- `@WIZRPL(F902=@DBGEN(F902,1));` — Allocate a new batch number for F902.

**See also:** `@dbHot`, `@wizrpl`

---

## `@dbHot`

**Family:** `DB` | **Status:** `approved`

Looks up a column value from an active in-memory database row or hot buffer.

### Signature: `@dbHOT(buffer_name, field)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `buffer_name` | Yes | Buffer or dictionary table name (e.g. HOT_IDX). |
| `field` | Yes | Field code to extract. |

**Returns:** Field value as a string.

### Examples

- `©wizrpl(TF1822=@FMT(Z#,@FMT(R8,@dbHOT(HOT_IDX,F1822))));` — Read field F1822 from HOT_IDX inside a loop.

### Notes

- Inside <dbtable> loops, defer evaluation with © or ®.

**See also:** `@dbDct`, `@dbRow`

---

## `@dbRow`

**Family:** `DB` | **Status:** `approved`

Substitutes the 1-based row number currently processed by `<dbtable>` or query iteration.

### Signature: `@dbRow([table])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `table` | No | Optional table identifier when multiple loops exist. |

**Returns:** Current row counter.

### Examples

- `@dbRow` — Insert current row number in output.

**See also:** `@dbTable`, `@dbHot`

---

## `@dbDct`

**Family:** `DB` | **Status:** `approved`

Queries dictionary definitions (labels, types, lengths) for a table or field code.

### Signature: `@dbDCT(table, field[, attr])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `table` | Yes | Target table name. |
| `field` | Yes | Target field name. |
| `attr` | No | Optional dictionary attribute. |

**Returns:** Dictionary metadata value.

### Examples

- `@dbDCT(HEADER_DCT,F913)` — Look up dictionary metadata for HEADER_DCT.F913.

**See also:** `@dbHot`, `@dbZ`

---

## `@dbZ`

**Family:** `DB` | **Status:** `approved`

Evaluates a database statement cleanly without emitting standard query headers, useful for batch status checks or row cleanup.

### Signature: `@dbZ(SQL)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `SQL` | Yes | SQL statement to execute. |

**Returns:** Command execution status or count.

### Examples

- `@dbZ(DELETE FROM TMP_WRK);` — Clear a temporary table.

**See also:** `@dbSelect`, `@EXEC`

---

## `@dbView`

**Family:** `DB` | **Status:** `approved`

Evaluates a named database view or formatted result block.

### Signature: `@dbView(view_name[, SQL])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `view_name` | Yes | View template identifier. |
| `SQL` | No | Optional query filter. |

**Returns:** Rendered view output.

### Examples

- `@dbView(RPT_SUMMARY)` — Invoke RPT_SUMMARY database view.

**See also:** `@dbTable`, `@dbSelect`

---

## `@dbTable`

**Family:** `DB` | **Status:** `approved`

Defines or substitutes fields within a multi-row SQL table iteration block. Use deferred prefixes (`©` or `®`) for per-row macros.

### Signature: `@dbTable(SQL)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `SQL` | Yes | SQL SELECT driving the row iteration. |

**Returns:** Iterated row block output.

### Examples

- `@dbTable(SELECT F01,F02 FROM OBJ_TAB)` — Iterate OBJ_TAB rows.

### Notes

- Defer inner wizard or format calls with © or ® inside <dbtable> loops.

**See also:** `@dbRow`, `@dbHot`, `@dbSelect`

---

## `@wizTarget`

**Family:** `WIZ` | **Status:** `approved`

Configures or returns the output target channel for wizard script execution.

### Signature: `@wizTarget([target])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `target` | No | Optional output target identifier. |

**Returns:** Configured target string.

### Examples

- `@WIZTARGET(FILE)` — Route output to file target.

**See also:** `@wizinit`, `@wizdisplay`

---

## `@wizIsBlank`

**Family:** `WIZ` | **Status:** `approved`

Checks whether `var` is undefined, empty, or whitespace-only in the wizard pool.

### Signature: `@wizIsBlank(var)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `var` | Yes | Wizard variable name to test. |

**Returns:** `1` if blank/unset, `0` if non-empty.

### Examples

- `@FMT(CMP,@WIZISBLANK(STORE)=1,'@WIZSET(STORE=001)','')` — Default STORE when blank.

**See also:** `@wizexist`, `@wizget`

---

## `@EXEC`

**Family:** `SYS` | **Status:** `approved`

Invokes another script or command from within an SMS control/SQI script.

### Signature: `@EXEC(command_or_script)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `command_or_script` | Yes | Script path or executable command. |

**Returns:** Execution status.

### Examples

- `@EXEC(backup_reseller.sqi);` — Run external SQI script.

**See also:** `@MACSIL`, `@IMPORT_SIL`, `@DEPLOY`

---

## `@MACSIL`

**Family:** `SYS` | **Status:** `approved`

Processes a template into SIL commands or invokes SIL macro generation.

### Signature: `@MACSIL(input_file[, output_file])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `input_file` | Yes | Source query or macro file. |
| `output_file` | No | Optional target .sil output path. |

**Returns:** Generated SIL result.

### Examples

- `@MACSIL(export.sqi, out.sil);` — Generate out.sil via SIL macro engine.

**See also:** `@IMPORT_SIL`, `@UPDATE_BATCH`, `@DEPLOY`

---

## `@IMPORT_SIL`

**Family:** `SYS` | **Status:** `approved`

Ingests a `.sil` file using `@CREATE(...)` / `@UPDATE(...)` blocks.

### Signature: `@IMPORT_SIL(sil_file)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `sil_file` | Yes | Path to .sil file to import. |

**Returns:** Import execution status.

### Examples

- `@IMPORT_SIL(Office\DBT\items.sil);` — Import SIL file into SMS.

**See also:** `@MACSIL`, `@UPDATE_BATCH`, `@DEPLOY`

---

## `@UPDATE_BATCH`

**Family:** `SYS` | **Status:** `approved`

Triggers processing of a staged batch table (`HEADER_BAT` / batch ID).

### Signature: `@UPDATE_BATCH([batch_id])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `batch_id` | No | Optional batch number or pool parameter. |

**Returns:** Batch commit status.

### Examples

- `@UPDATE_BATCH(@WIZGET(F902));` — Apply staged batch F902.

**See also:** `@IMPORT_SIL`, `@dbGen`

---

## `@DEPLOY`

**Family:** `SYS` | **Status:** `approved`

Distributes SIL/batch payloads via `@DEPLOY`, `@AUTO_DEPLOY`, `@SIL_DEPLOY`, or `@BATCH_DEPLOY`.

### Signature: `@DEPLOY(target_or_file)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `target_or_file` | Yes | Target terminal group or payload file. |

**Returns:** Deployment queue status.

### Examples

- `@SIL_DEPLOY(@WIZGET(BATCH));` — Deploy SIL batch to store lanes.

**See also:** `@IMPORT_SIL`, `@UPDATE_BATCH`, `@STORE`, `@TER`

---

## `@tools`

**Family:** `SYS` | **Status:** `approved`

Calls built-in SMS utility actions such as file operations, string helpers, or environment queries.

### Signature: `@tools(action[, args])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `action` | Yes | Tool action name. |
| `args` | No | Optional arguments for the action. |

**Returns:** Tool action output.

### Examples

- `@tools(GETENV,COMPUTERNAME)` — Read environment variable via @tools.

**See also:** `@macShort`, `@winWait`

---

## `@macShort`

**Family:** `SYS` | **Status:** `approved`

Substitutes a registered short macro definition.

### Signature: `@macShort(name)`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `name` | Yes | Short macro identifier. |

**Returns:** Expanded macro string.

### Examples

- `@macShort(HDR)` — Insert HDR short macro.

**See also:** `@tools`, `@MACSIL`

---

## `@winWait`

**Family:** `SYS` | **Status:** `approved`

Waits until an invoked external process or UI window finishes before continuing.

### Signature: `@winWait([timeout_ms])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `timeout_ms` | No | Optional timeout in milliseconds. |

**Returns:** Nothing.

### Examples

- `@winWait(3000);` — Wait up to 3 seconds.

**See also:** `@EXEC`, `@WINMAIL`

---

## `@WINMAIL`

**Family:** `SYS` | **Status:** `approved`

Dispatches an SMTP/Windows mail message using configured sender, recipient, subject, and body parameters.

### Signature: `@WINMAIL([params])`

| Parameter | Required | Description |
| :--- | :---: | :--- |
| `params` | No | Recipient address or wizard SMTP parameters (SMTPSUBJECT, etc.). |

**Returns:** Send status.

### Examples

- `©WIZRPL(SMTPSUBJECT=Store Notice); @WINMAIL;` — Send customer email.

**See also:** `@wizrpl`, `@EXEC`

---

## `@STORE`

**Family:** `SYS` | **Status:** `approved`

Substitutes the active store identifier configured for the running SMS station.

### Signature: `@STORE`

**Returns:** Active store number string.

### Examples

- `CHANGED CUSTOMER RECORDS FROM @STORE@TER` — Label batch origin with store and terminal.

**See also:** `@TER`, `@DEPLOY`

---

## `@TER`

**Family:** `SYS` | **Status:** `approved`

Substitutes the active terminal identifier configured for the running SMS session.

### Signature: `@TER`

**Returns:** Active terminal identifier string.

### Examples

- `CHANGED CUSTOMER RECORDS FROM @STORE@TER` — Include terminal ID in description.

**See also:** `@STORE`, `@DEPLOY`

---

## Reference Tables

### Dynamic Date Format Codes (`a`)

| Code | Meaning |
| :--- | :--- |
| `S` | SQL (MM/DD/YYYY) |
| `J` | Julian (YYYYDDD) |
| `I` | International (YYYYMMDD) |
| `D` | Day only (DD) |
| `M` | Month only (MM) |
| `Y` | Year only (YYYY) |
| `W` | Windows international setting |
| `6` | Compress date (YYMMDD) |
| `5` | Compress date short year (YMMDD) |
| `3` | Compress month (YMM) |
| `A` | American format (MMDDYYYY) |
| `F` | French format (DDMMYYYY) |
| `2` | Two digit year (YY) |
| `X` | XML (YYYY-MM-DD) |
| `P` | POS format (MMDDYYYY in English, DDMMYYYY in French) |
| `L` | Long date format |

### Dynamic Date Period Codes (`b`)

| Code | Meaning |
| :--- | :--- |
| `D` | Day |
| `W` | Week |
| `M` | Month |
| `Y` | Year |
| `C` | Century |
| `S` | Current system date (not soft date) |

### Dynamic Date Boundary Codes (`c` / `f`)

| Code | Meaning |
| :--- | :--- |
| `D` | Start |
| `F` | Finish |

### Dynamic Date Arithmetic Units (`d`)

| Code | Meaning |
| :--- | :--- |
| `D` | Days |
| `W` | Weeks |
| `M` | Months |
| `Y` | Years |

### `@wizdetail` Period Codes (`DETAIL=`)

| Code | Meaning |
| :--- | :--- |
| `D` | Day |
| `W` | Week |
| `M` | Month |
| `Y` | Year |
| `P` | Period |
| `F` | Fiscal |

### `@fmt` Special & Character Conversion Codes

| Code | Meaning |
| :--- | :--- |
| `CMP` | Conditional comparison: @FMT(CMP,'condition','true','false') |
| `POS` | Find 1-based position (or match in ';'-delimited list): @FMT(POS,find,search_in) |
| `CHR` | Return ASCII character for code (e.g. 65='A', 27=Escape/stop script) |
| `NUL` | Display nothing if numerical data is NUL |
| `NUS` | Display nothing if string data is NUL |
| `NUD` | Display nothing if date data is NUL |
| `FLG` | Display "checked" if flag=1 (for HTML form checkbox) |
| `RND` | Reformat a random weight UPC |
| `I2OF5` | Reformat a code to print Interleaved 2 of 5 barcode |
| `UPCA` | Reformat a code to print a UPC-A barcode |
| `UPC` | Normalize a UPC code |
| `UPPER` | Return the uppercase value of a string |
| `TRIM` | Remove leading and trailing spaces of a string |
| `TRIMZERO` | Remove leading zeros of a number |
| `Z#` | Strip leading zeros / format numeric identifier |
| `LEN` | Return the length of a string |
| `MOD10` | Return the modulus-10 check digit of a string |
| `LTR` | Return a number in English literal format |
| `LTRFR` | Return a number in French literal format |
| `2QUOT` | Protect quotes by doubling them ('' ) |
| `QUOT2` | Unprotect doubled quotes back to single quote (') |
| `2HTML` | Protect/escape string for HTML |
| `HTML2` | Unprotect/unescape string from HTML |
| `2URL` | Protect/encode string for URL |
| `URL2` | Unprotect/decode string from URL |
| `2JS` | Protect/escape string for JavaScript |
| `JS2` | Unprotect/unescape string from JavaScript |
| `2SPACE` | Replace space with underscore (_) (V2.2.0+) |
| `SPACE2` | Replace underscore (_) with space (V2.2.0+) |
| `SCAPE2` | Replace underscore (_) with space (legacy doc alias for SPACE2, V2.2.0+) |

### `@fmt` Pattern Specifiers

| Code | Meaning |
| :--- | :--- |
| `D<a><b><c>` | Convert non-SQL date from source format D<a><b><c> to SQL date |
| `$<w>:<d>` | Display as currency amount using Windows setting, space-padded to <w> chars with <d> decimals (e.g. $10:2) |
| `#<w>:<d>` | Display as quantity, space-padded to <w> chars with <d> decimals (e.g. #10:2) |
| `%<w>:<d>` | Display as percentage, space-padded to <w> chars with <d> decimals (e.g. %10:2) |
| `!<c>:<w>:<d>` | Display as quantity padded with char <c> to <w> chars with <d> decimals (e.g. !*:10:0) |
| `L<n>` | Take first <n> characters from the left (e.g. L20, L2) |
| `R<n>` | Take last <n> characters from the right (e.g. R10, R8, R2) |
| `C<n>` | Center string in <n> characters (e.g. C20) |
| `S<start>:<len>` | Substring starting at <start> (1-based) for <len> characters (e.g. S2:6) |
| `M<1..4>:<len>` | Word-wrap multiline label (line 1..4, max length <len>, e.g. M1:20) |
| `L<1..4>:<len>` | Left-justified word-wrap multiline label (line 1..4, max length <len>, e.g. L1:20) |
| `R<1..4>:<len>` | Right-justified word-wrap multiline label (line 1..4, max length <len>, e.g. R1:20) |
| `C<1..4>:<len>` | Center-justified word-wrap multiline label (line 1..4, max length <len>, e.g. C1:20) |

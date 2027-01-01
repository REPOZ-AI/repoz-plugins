---
name: tableau-calc-to-dax
description: How to translate a Tableau calculation into DAX that returns the same values, for repozai_dax_submit. Use when writing or fixing DAX for a calculation in a RepozAI migration batch, or when repozai_dax_submit reports problems or different values from Tableau.
---
# Tableau calculation → DAX that RepozAI can prove

Every DAX you submit is checked twice by `repozai_dax_submit`:

1. **Static check**: every name resolves in the model, the syntax balances, the object is the right kind on the right
   table, the model still opens.
2. **Calculation proof**: your DAX and the workbook's own Tableau formula are evaluated on the same generated test
   rows (with missing values, zeros, negatives, every parameter value) and compared cell by cell.

So the goal is not DAX that runs. It is DAX that **returns what Tableau returns**, including on rows with missing
values.

## The loop for one object

- Use the **exact name, kind and table** the batch gives. Never add suffixes, never build on another table, never make
  a copy to get past an error.
- Reference columns as `'Table'[Column]` (always table-qualified) and measures and parameters as `[Name]`. The batch
  already maps every Tableau field to its model reference: use those.
- Submit. On `ok: false`, read why:
  - *problems* (names, syntax): use the closest valid names it suggests, or `repozai_model_lookup`.
  - *different values*: the cells show where. A difference only on rows with missing values is almost always NULL
    vs BLANK (below). A difference everywhere on a sheet-like cell (`Shipment ID=…`) with a FIXED calculation is
    almost always the `ALLEXCEPT` pattern (below).
- Each new attempt must be a **different** fix; three at most.

## Ask the knowledge first

Before writing DAX for a construct you are unsure of (an LOD, a parameter, a date function, a NULL-sensitive test),
call `repozai_kg_lookup` with its name (`FIXED`, `DATEDIFF`, `COUNTD`, `parameter`). The answer gives the DAX pattern,
its evidence, the pitfalls and how many proven examples exist; `repozai_kg_examples` shows them. When
`repozai_dax_submit` reports different values, `repozai_kg_search` with the symptom ("blank date", "grand total") usually
names the pitfall and its fix.

## Column or measure (decided before the batch)

Build the kind the batch states. The rules behind it: aggregations, level-of-detail expressions and table calculations
are measures; anything that reads a parameter is a measure (a column is computed at refresh and never sees a slicer);
row-level expressions are columns. `role="measure"` in Tableau means numeric, not aggregated.

A row-level Tableau calculation that became a **measure** because it reads a parameter is evaluated per cell, not per
row: read its columns through an aggregation that keeps the row's value where the cell is one row, e.g.
`IF ( MAX ( 'T'[Days] ) > [Late Days], "Late", "On time" )`, and say in `note` that above one row it uses the largest
value.

## Table calculations

`RUNNING_SUM`, `WINDOW_*`, `RANK*`, `INDEX`, `LOOKUP`, `TOTAL`, `FIRST`/`LAST` depend on how the Tableau sheet is laid
out, so no proof can say what Tableau returns. Build the closest measure and put what a person must verify in `note`:

- rank: `RANKX ( ALLSELECTED ( 'T'[D] ), [Measure] )`
- running total: `CALCULATE ( SUM ( 'T'[x] ), FILTER ( ALLSELECTED ( 'T'[Date] ), 'T'[Date] <= MAX ( 'T'[Date] ) ) )`
- `TOTAL ( SUM ( [x] ) )`: `CALCULATE ( SUM ( 'T'[x] ), ALLSELECTED ( 'T' ) )`

## Parameters

Every parameter already has a table and a capture measure named exactly like the parameter. `[Parameters].[Name]`
becomes `[Name]`. Never create parameter tables or compare a column with a parameter table's column. A batch tells you
when a calculation is superseded by a field parameter (it only switches fields or truncates a date): record it SKIPPED
with the reason the batch gives.

## Sets, groups and bins

A set is never a measure: use `repozai_set_submit` (a members table plus an In Set / Out of Set column, so it works as a
slicer and a filter). Groups and bins are built before you see the batch.

## Not everything becomes DAX

Identity functions (`USERNAME()`, `ISMEMBEROF()` …) belong in a row-level security role, and "this year vs last year"
logic on `TODAY()` belongs to a date table with time intelligence. If a batch ever contains one, record it SKIPPED with
the reason; do not improvise.

## Aggregations and references

- **Never aggregate a measure, and never add an aggregation Tableau did not write.** Tableau nests
  aggregations freely: `SUM([Profit Ratio])` where `[Profit Ratio]` is itself aggregated. The DAX is
  `[Profit Ratio]` — the outer SUM has no equivalent and either errors at query time or, qualified
  with a table name, double-counts silently. In the other direction, `[dept_ID]` with no `SUM` in
  Tableau becomes `'T'[dept_ID]`, never `SUM ( 'T'[dept_ID] )`.
- **Measure** referencing a column needs an aggregation or iterator: `SUM ( 'T'[C] )`,
  `SUMX ( 'T', 'T'[A] * 'T'[B] )`, `MAX ( 'T'[C] )`. Tableau `ATTR([X])` → `SELECTEDVALUE ( 'T'[X] )`.
- **Column** is row context: reference columns of its own table directly; columns of a related
  table with `RELATED`; never an unaggregated column of an unrelated table.

## Row-level conditions that read a parameter

Tableau writes a date window as a row-level flag: `[Last 7 Days]` =
`[Date] >= DATEADD('day', -6, [Parameters].[P. End Date]) AND [Date] <= [Parameters].[P. End Date]`.
It reads a parameter, so in Power BI it is a **measure** (a calculated column is computed at refresh
and never sees the slicer). What is built on it is where literal translations break:

| Tableau | Wrong in DAX | Right in DAX |
|---|---|---|
| `IF [Yesterday Day] THEN [SLA Breaches] END` (summed on the view) | `IF ( [Yesterday Day], 'T'[SLA Breaches] )` - a column in a measure has no single value | `CALCULATE ( SUM ( 'T'[SLA Breaches] ), FILTER ( 'T', [Yesterday Day] ) )` |
| `SUM ( IF [Last 7 Days] THEN [On-Time Orders] END ) / SUM ( IF [Last 7 Days] THEN [Orders Completed] END )` | `CALCULATE ( SUM ( 'T'[On-Time Orders] ), [Last 7 Days] )` - a measure is not a CALCULATE filter | `DIVIDE ( CALCULATE ( SUM ( 'T'[On-Time Orders] ), FILTER ( 'T', [Last 7 Days] ) ), CALCULATE ( SUM ( 'T'[Orders Completed] ), FILTER ( 'T', [Last 7 Days] ) ) )` |
| The same flag inside a calculated column | `CALCULATE ( …, [Last 7 Days] )` in a column: it fails to calculate and every query on its table fails | Not a column: build it as the measure above, once |

- A **CALCULATE filter** is a condition on a column (`'T'[Status] = "Late"`) or a table
  (`FILTER ( 'T', … )`), never a measure. `FILTER ( 'T', [Flag] )` evaluates the flag on each row.
- In a **measure**, every column is inside an aggregation (`SUM`, `MAX`…), an iterator (`SUMX`,
  `FILTER`…) or a CALCULATE filter. `IF ( [Flag], 'T'[Col] )` is never valid in a measure.
- **One object per Tableau calculation.** Never a second copy with a suffix (`… (Last 7 Days)s`);
  if a name is taken, use the name the worklist or batch gives.
- A **category built from such flags** (`IF [Last 7 Days] THEN "Last 7 Days" ELSEIF [Prior 7 Days]
  THEN "Prior 7 Days" END`, used on Rows or Colour) cannot be a column for the same reason. Build a
  small disconnected table of its values and measures that switch on it:
  `SWITCH ( SELECTEDVALUE ( 'Period'[Period] ), "Last 7 Days", CALCULATE ( …, FILTER ( 'T', [Last 7 Days] ) ), … )`,
  and say so in the notes: the visual then uses `'Period'[Period]` as its category.

The static check fails each of the first three, with the fix.

## Translating Tableau functions

| Tableau | DAX |
|---|---|
| `IF c THEN a ELSEIF d THEN b ELSE e END` | `IF ( c, a, IF ( d, b, e ) )` or `SWITCH ( TRUE (), c, a, d, b, e )` |
| `CASE [x] WHEN 'a' THEN 1 … END` | `SWITCH ( 'T'[x], "a", 1, … )` |
| `IIF(c, a, b)` | `IF ( c, a, b )` |
| `ZN(x)` / `IFNULL(x, y)` / `ISNULL(x)` | `COALESCE ( x, 0 )` / `COALESCE ( x, y )` / `ISBLANK ( x )` |
| `COUNTD(x)` | `DISTINCTCOUNTNOBLANK ( 'T'[x] )` (Tableau's COUNTD ignores NULL; `DISTINCTCOUNT` counts BLANK as one more value) |
| `AVG(x)` | `AVERAGE ( 'T'[x] )` |
| `x / y` (any division) | `DIVIDE ( x, y )` |
| `DATEPART('year', d)` / `'month'` / `'quarter'` / `'week'` | `YEAR ( d )` / `MONTH ( d )` / `QUARTER ( d )` / `WEEKNUM ( d )` |
| `DATETRUNC('month', d)` | `DATE ( YEAR ( d ), MONTH ( d ), 1 )` |
| `DATEDIFF('day', a, b)` | `DATEDIFF ( a, b, DAY )` |
| `DATEADD('month', n, d)` | `EDATE ( d, n )` |
| `TODAY()` / `NOW()` | `TODAY ()` / `NOW ()` |
| `STR(x)` / `INT(x)` / `FLOAT(x)` | `FORMAT ( x, "0" )` or `x & ""` / `INT ( x )` / `VALUE ( x )` |
| `CONTAINS(s, t)` / `STARTSWITH(s, t)` | `CONTAINSSTRING ( s, t )` / `LEFT ( s, LEN ( t ) ) = t` |
| `LEFT/RIGHT/MID/LEN/UPPER/LOWER/TRIM/REPLACE` | same names (`MID` is 1-based in both) |
| `x IN (a, b)` | `x IN { a, b }` |
| String concatenation `+` | `&` |
| `'text'` (single quotes) | `"text"` |

## NULL in Tableau, BLANK in DAX

Tableau's NULL stays NULL through comparisons and date arithmetic; DAX turns BLANK into 0 (or 30 Dec 1899 in a
date). A literal translation therefore gives a different answer on every row with a missing value. The calculation
proof compares both on test rows that contain missing values, so these differences are reported, not hidden.

| Tableau (with a NULL `x`) | Tableau gives | Literal DAX gives | Write instead |
|---|---|---|---|
| `IF [x] <= 30 THEN 1 ELSE 0 END` | 0 (a NULL condition takes ELSE) | 1 (`BLANK () <= 30` is true) | `IF ( NOT ISBLANK ( 'T'[x] ) && 'T'[x] <= 30, 1, 0 )` |
| `IF [x] > 5 THEN "Late" ELSE "On time" END` | "On time" | "On time" (`BLANK () > 5` is false): same, by luck | the same guard keeps it right if the test changes |
| `DATEDIFF('day', [a], [b])` | NULL | about ±45,000 (a blank date is 30 Dec 1899) | `IF ( ISBLANK ( 'T'[a] ) \|\| ISBLANK ( 'T'[b] ), BLANK (), DATEDIFF ( 'T'[a], 'T'[b], DAY ) )` |
| `[a] + [b]`, `[a] * 2` | NULL | `b`, `0` (BLANK acts as 0 in arithmetic) | `IF ( ISBLANK ( 'T'[a] ), BLANK (), … )` when the result must stay empty |
| `IF … ELSEIF … ELSE "Red" END` on a NULL field | the ELSE value | the first branch whose test BLANK passes | test `ISBLANK ( … )` first: `SWITCH ( TRUE (), ISBLANK ( x ), "Red", x <= 2, "Green", … )` |
| `SUM`, `AVG`, `MIN`, `MAX`, `COUNT` | ignore NULL | ignore BLANK | no change |
| `ZN([x])` | 0 for NULL | — | `COALESCE ( 'T'[x], 0 )` |

## LOD expressions

| Tableau | DAX |
|---|---|
| `{ FIXED [D] : AGG([M]) }` | `SUMX ( VALUES ( 'T'[D] ), CALCULATE ( AGG ( 'T'[M] ), ALLEXCEPT ( 'T', 'T'[D] ) ) )`. Not `CALCULATE ( AGG, ALLEXCEPT ( 'T', 'T'[D] ) )` alone: `ALLEXCEPT` keeps only a filter on `D` that is already there, so on a sheet that does not show `D` (a row per order, say) it returns the grand total where Tableau shows that row's `D` total |
| `SUM([F])` where `[F]` is a FIXED calculation | `SUMX ( 'T', CALCULATE ( AGG ( 'T'[M] ), ALLEXCEPT ( 'T', 'T'[D] ) ) )`: Tableau adds the fixed value **once per row** (a well-known Tableau surprise); reproduce it, or keep the intended meaning only as a decision a person confirms |
| `{ FIXED : AGG([M]) }` | `CALCULATE ( AGG ( 'T'[M] ), ALL ( 'T' ) )` |
| `{ INCLUDE [D] : AGG([M]) }` | `AVERAGEX ( VALUES ( 'T'[D] ), CALCULATE ( AGG ( 'T'[M] ) ) )` |
| `{ EXCLUDE [D] : AGG([M]) }` | `CALCULATE ( AGG ( 'T'[M] ), ALL ( 'T'[D] ) )` |

More than one LOD, or nested: **one `VAR` per block** (inner first for nested), never merge the
filters of different blocks into one `CALCULATE`, combine the variables with the original
operators in the original order, `DIVIDE` for every division.

## When the Tableau formula itself is wrong

The proof compares with what Tableau **does**, even when the workbook's author made a mistake (the classic one: a `SUM`
of a FIXED value, which Tableau adds once per row). Reproduce Tableau by default. If the user wants the intended
meaning instead, submit that DAX with `accept_difference` set to the reason; it is recorded and listed for a person.
Never use `accept_difference` for a difference you have not explained.

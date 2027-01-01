---
name: tableau-extract-review
description: How to review RepozAI's reading of a Tableau workbook against the workbook's own XML (data model, calculations, Power Query plan) with repozai_review_next, repozai_review_submit and repozai_review_apply. Use right after repozai_tableau_inspect, before the model is built, and whenever asked to check the parser's output.
---
# Reviewing the parser's reading of the workbook

RepozAI's parsers read the workbook deterministically, but a workbook can hold what a parser misreads: an unusual join, a
caption, a custom SQL table, a calculation's type. Before anything is built, you compare the parser's output with the
workbook's own XML, chunk by chunk, and report only what is wrong. RepozAI applies a correction **only when the evidence
you quote is found verbatim in the chunk**, so a review can never invent a change.

Three kinds, in this order (each is optional only if the user says to skip reviews):

1. `datamodel`: tables, columns, captions, types, joins, connections.
2. `calculations`: formulas, parameters, groups, sets.
3. `transformation`: the Power Query plan against the corrected extract.

For each kind:

1. `repozai_review_next(session_id, kind)` gives the next chunk: a checklist, the source XML (verbatim; any stored
   credentials already removed) and the parser's output.
2. Compare. Report only what is wrong; objects you do not mention are recorded as verified; an empty list is a normal
   result. Copy `evidence` verbatim from the chunk.
3. `repozai_review_submit(session_id, chunk_id, summary, issues)` once per chunk. *NOT saved* lists structural problems
   only: fix exactly those and submit again.
4. When every chunk of the kind is reviewed, `repozai_review_apply(session_id, kind)`. Tell the user what was corrected.

## Power BI format table

When no correction fits, an issue carries a `resolution` with the Power BI format chosen from this table (the rules below call it "the Power BI
format table in the pipeline rules"):

| Tableau construct | Power BI format to choose |
|---|---|
| Group | Calculated column: `SWITCH` over the members; unlisted values keep their own value |
| Bin | Calculated column: `ROUNDDOWN ( value / size, 0 ) * size` |
| Set, of any kind | A members table plus an "In Set" / "Out of Set" column, so it works as a slicer (never a measure) |
| User filter (`ISMEMBEROF`, `USERNAME`) | A row-level security role, not a calculation |
| Parameter | A disconnected table plus a `SELECTEDVALUE` measure |
| LOD expression | `CALCULATE` with `ALLEXCEPT`, `ALL` or `VALUES` |
| Table calculation (running total, window, rank, percent of total) | The closest measure, marked for a person |
| Function with no DAX equivalent | The closest expression; say what differs |
| Field with no formula or source | Not built; say what to rebuild |
| Dashboard action | Power BI edit interactions, or a button for navigation |
| Mark with no native visual | The closest native visual (`tableEx` last) |
| Published data source (`sqlproxy`) | Tables, columns and types in the model, with no connection: the workbook does not record one |

The detailed rules for each kind follow (RepozAI's own review playbooks).

# Data model review: one chunk

Compare the **Source XML** with the **Parser output** in the chunk. The chunk lists what to check
under "Checklist for this chunk". Report only what is wrong, then call `repozai_review_submit` once.


## Join keys: real column or calculated?

Each join condition carries `left_source` / `right_source`: `column` (a real column of that table),
`calculated` (a Tableau calculated field), `expression` (computed in the join itself) or `unknown`.

Correct these only against the XML. A key the workbook computes is not a mistake to be renamed into a
nearby real column — it is a column the transformation step has to build in Power Query before the
merge, and the extract records it in `calculated_keys` for exactly that reason. If the parser called a
real column calculated, or the reverse, quote the `<column>` element that proves it.

## Reading the XML
- Physical table = `<relation type="table" name=…>` / metadata-record `parent-name`; `type="text"` is custom SQL.
- `connection class="sqlproxy"` is a published data source. Parser tables with `published_datasource`
  set are correct: one table named `sqlproxy` for a single logical table, or one per `<object>`
  caption when the source has several (fields placed by each metadata record's `object-id`). Never
  remove or rename them, and never propose a connection for them. A `Calculation_<id>` field with no
  formula in the workbook is calculated inside the source and is correctly kept as a column.
- Excel/CSV names end in `$` / `#csv`; `renamed_as` drops the suffix.
- Joins: `<relation type="join">` clauses; more than one condition means `requires_composite_key: true` (a flag: the join is merged on all its columns).
  Relationships (`object-graph`) are not joins.
- Column: `remote-name` = `original_name`. Name: caption → `remote-alias` → `remote-name` → generated.
  Type: `<column datatype>` → `local-type` → relation column type. **Never `remote-type`** (a database code).
  Keep the whole caption, parentheses included (`BIM (PM)`); only `[X (Table)]` with remote-name `X` is a
  Tableau duplicate suffix. A value listed under a column's `authoritative` cannot be corrected to
  something else — the correction is rejected. `role="measure"` means numeric, not a type problem.
  Redacted values are never issues.
- Custom SQL relations (`type="text"`) have no table path of their own: the path is `[<relation name>]`,
  never with a `$` — that suffix only belongs to Excel sheets.

## Severity
`error` changes what gets built (missing/extra/wrong table, column, type, join, composite flag);
`warning` metadata only (path, schema, connection detail, hidden flag); `info` worth knowing.

## Corrections (applied only if `evidence` is found verbatim in the chunk)
| op | fields |
|---|---|
| `set_table_field` | `table`, `datasource`, `field` (name, renamed_as, table_path, schema, datasource_name, logical_table_name, pbi_name), `value` |
| `add_table` / `remove_table` | `table` (object for add: name, renamed_as, datasource_name, column_details) / `table`, `datasource` |
| `set_column_field` | `table`, `datasource`, `column` (original_name), `field` (tableau_ui_name, renamed_as, type, role, is_hidden, pbi_name), `value` |
| `add_column` / `remove_column` | `table`, `datasource`, `column` ({original_name, tableau_ui_name, type, role} for add) |
| `add_join` / `set_join_field` / `remove_join` | `join` object / `left_table`, `right_table`, `datasource`, `field`, `value` |

No fitting op: use a `resolution` (below).

## When no correction fits: resolve, don't stop
Add `"resolution": {"power_bi": "<format chosen>", "decision": "<one line>"}` to the issue (keep the
evidence). It is applied as a decision, listed in the validation report, and the migration continues.
Use the Power BI format table in the pipeline rules (groups → calculated column, user filters → RLS
role, table calculations → closest measure, …).

## repozai_review_submit
```json
{"chunk_id": "dm-004", "summary": "Orders: 14 columns checked, 1 wrong caption",
 "issues": [{"severity": "error", "kind": "wrong_caption", "object": "table:Sales/Orders/column:CUST_NM",
   "parser_value": "CUST_NM", "source_value": "Customer Name",
   "evidence": "caption=\"Customer Name\"", "explanation": "The caption is the Power BI name.",
   "correction": {"op": "set_column_field", "table": "Orders", "datasource": "Sales", "column": "CUST_NM",
                  "field": "tableau_ui_name", "value": "Customer Name"}}]}
```
Kinds: missing_table, extra_table, wrong_table_name, wrong_table_path, wrong_datasource, wrong_logical_table,
missing_column, extra_column, wrong_column_name, wrong_caption, wrong_datatype, wrong_role, missing_join,
wrong_join, missing_union, wrong_union, missing_relationship, wrong_relationship, custom_sql,
published_datasource, wrong_connection, naming_rule, other.

Objects you don't mention are verified; `[]` is a normal result. `SAVED` means done: reply with one line.
`NOT SAVED` lists structural problems only: fix exactly those and submit once more. Notes after `SAVED` need no action.

# Calculation review: one chunk

Check each calculation, parameter, group and set in the chunk against its **Source XML** and the
**Field dictionary**, following "Checklist for this chunk". Report only what is wrong, then call
`repozai_review_submit` once.

## What correct parser output looks like
- `name` = the `<column caption>`; `formula_original` = the XML formula, unescaped.
- `formula` rewrites **every** bracketed reference to the referenced field's caption (parameters:
  `[Parameters].[<caption>]`); literals and functions never change. `unresolved_fields` is empty unless
  the dictionary has no such field.
- `calc_type` is `measure` when the formula aggregates (SUM, AVG, COUNT, COUNTD, MIN, MAX, ATTR, …), has an
  LOD (`{FIXED|INCLUDE|EXCLUDE …}`) or a table calculation (RUNNING_*, WINDOW_*, RANK*, INDEX, LOOKUP,
  TOTAL, …), or combines measures; otherwise `column`. `role="measure"` in XML only means numeric.
- A calculation with **no resolvable column reference** that aggregates or leans on other
  calculations is a measure, not a calculated column, whatever Tableau called it. The parser now
  reclassifies these; if you see one still marked `column` with a `_Measures` target, leave it.
  Forcing it onto a data table is what makes a report fail to open.
- `target_table` is one of the listed model tables: the table of the referenced columns; `_Measures`
  for a measure with no natural home.
  Keep the parser's table name spelling; never use a Tableau logical name or extract `pbi_name` such as
  `Sales.csv_Sales` (the model has no such table and the correction is rejected).
  **Where a join was implemented, the joined table wins.** `Orders_Sales` and `Customer_Sales` are
  staging inputs of `Sales`; a calculation those columns reach belongs on `Sales`. Moving one back onto
  a staging input is an error, not a correction: it evaluates over the staging rows and quietly changes
  the number.
- Parameters: `parameter_name`, `data_type`, `param_domain_type` (list/range/any), members in `table` ({value: alias}), current `value`.
- Groups fall through to the source value (not BLANK); `except` sets invert; top-N and condition sets are
  measures; `ISMEMBEROF` needs row-level security. A `(copy)_<id>` field resolves to the copy's caption.

## Severity
`error`: wrong/unrewritten reference, wrong object kind, wrong target table, missing calculation or
parameter, wrong formula, wrong LOD/table-calc or set shape. `warning`: datatype only. `info`: complex but correct.

## Corrections (applied only if `evidence` is found verbatim in the chunk)
| op | fields |
|---|---|
| `set_calc_field` | `calculation`, `datasource`, `field` (name, formula, datatype, calc_type, target_table, referenced_fields, unresolved_fields, is_table_calc, lod), `value`, `reason` |
| `add_calculation` / `remove_calculation` | `calculation_entry` {name, datasource_name, datatype, formula, formula_original, calc_type, target_table} / `calculation`, `datasource` |
| `set_parameter_field` / `add_parameter` | `parameter`, `field` (parameter_name, data_type, param_domain_type, `table` = members {value: alias}, value, range), `value` / `parameter_entry` |

For an unrewritten formula, set `formula` to the fully rewritten formula. No fitting op: use a `resolution` (below).

## When no correction fits: resolve, don't stop
Add `"resolution": {"power_bi": "<format chosen>", "decision": "<one line>"}` to the issue (keep the
evidence). It is applied as a decision, listed in the validation report, and the migration continues.
Use the Power BI format table in the pipeline rules (groups → calculated column, user filters → RLS
role, table calculations → closest measure, …).

## repozai_review_submit
```json
{"chunk_id": "calc-002", "summary": "8 calculations checked, 1 wrong object kind",
 "issues": [{"severity": "error", "kind": "wrong_calc_type", "object": "calc:Sales/Profit Ratio",
   "parser_value": "column", "source_value": "SUM([Profit]) / SUM([Sales])",
   "evidence": "formula=\"SUM([Profit]) / SUM([Sales])\"", "explanation": "It aggregates, so it is a measure.",
   "correction": {"op": "set_calc_field", "calculation": "Profit Ratio", "datasource": "Sales",
                  "field": "calc_type", "value": "measure", "reason": "aggregates with SUM"}}]}
```
Kinds: missing_calculation, extra_calculation, wrong_name, wrong_formula, unrewritten_reference,
wrong_reference, wrong_calc_type, wrong_target_table, wrong_datatype, missing_parameter, wrong_parameter,
lod, table_calc, group_or_set, duplicated_field, other.

Object ids: copy them from "Objects in this chunk" (the calculation name alone also works).
Objects you don't mention are verified; `[]` is a normal result. `SAVED` means done: reply with one line.
`NOT SAVED` lists structural problems only: fix exactly those and submit once more. Notes after `SAVED` need no action.

# Power Query plan review: one chunk

The plan was generated from the metadata extract, so it is never edited. Compare each plan block with
the extract columns shown under it (or, for a context chunk, apply the person's requested changes).
A wrong name, column, type or join is corrected **in the extract**; the plan is then regenerated.
Call `repozai_review_submit` once.

## Check
1. Expected model tables all have a block; no unexpected block (`missing_table`, `extra_table`, `wrong_table_name`).
2. `#table` / source columns = every extract `pbi_name`, no others (`missing_column`, `extra_column`, `wrong_column_name`).
   A block marked `TABLEAU PUBLISHED DATA SOURCE (definition only ...)` is an empty typed table on
   purpose: check its columns and types, never report `placeholder_data` for it and never propose a
   connection (the workbook does not record one).
3. Types: integer → `Int64.Type`, real → `type number`, string → `type text`, date → `type date`,
   datetime → `type datetime`, boolean → `type logical` (`wrong_type`). If the workbook type differs,
   correct the extract column `type`.
4. Joins use the extract's join kind and keys; multi-column joins merge on their column lists; multi-column relationships have `_CompositeKey_` columns built from the query's own column names.
   The joined output is a table in its own right, and it is the one calculations and visuals bind to;
   its staging inputs exist only to feed it and stay hidden.
5. A join whose key is `calculated` or `expression` (see `calculated_keys` on the join) has that column
   added in Power Query on the table that owns it, **before** the merge, and the merge uses it. A plan
   that merges on the calculated field's own name is wrong: Power Query has no such column, and a DAX
   calculated column is created too late to join on.

## Corrections to the extract (evidence must be copied from the chunk)
| op | fields |
|---|---|
| `set_column_field` | `table` (Tableau table or pbi_name), `datasource`, `column` (original_name), `field` (pbi_name, type, tableau_ui_name, renamed_as, role, is_hidden), `value` |
| `add_column` / `remove_column` | `table`, `datasource`, `column` |
| `set_table_field` | `table`, `datasource`, `field` (renamed_as, pbi_name, logical_table_name), `value` |
| `set_join_field` / `add_join` / `remove_join` | as in the data model review |

A requested change from the person (context chunk) is an issue with `kind: other`, severity `warning`,
the correction, and `evidence` quoted from the request text in the chunk.

## When no correction fits: resolve, don't stop
Add `"resolution": {"power_bi": "<format chosen>", "decision": "<one line>"}` to the issue (keep the
evidence). It is applied as a decision, listed in the validation report, and the migration continues.
Use the Power BI format table in the pipeline rules (groups → calculated column, user filters → RLS
role, table calculations → closest measure, …).

## repozai_review_submit
```json
{"chunk_id": "tp-002", "summary": "Orders: 12 columns checked, 1 type corrected",
 "issues": [{"severity": "error", "kind": "wrong_type", "object": "plan-table:Orders_Sales/column:Order Date",
   "parser_value": "type text", "source_value": "date", "evidence": "Order Date | Order Date | Order Date | string",
   "explanation": "The workbook declares a date.",
   "correction": {"op": "set_column_field", "table": "Orders", "datasource": "Sales", "column": "Order Date",
                  "field": "type", "value": "date"}}]}
```
Kinds: missing_table, extra_table, wrong_table_name, missing_column, extra_column, wrong_column_name,
wrong_type, wrong_join, missing_join, missing_composite_key, wrong_source_comment, placeholder_data,
relationship_language, invalid_m, other.

`SAVED` means done: reply with one line. `NOT SAVED` lists structural problems only: fix exactly those and submit once more. Notes after `SAVED` need no action.

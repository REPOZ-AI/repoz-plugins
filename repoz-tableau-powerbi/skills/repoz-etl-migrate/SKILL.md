---
name: repoz-etl-migrate
description: Migrate Alteryx workflows to Microsoft Fabric, or an Informatica PowerCenter export to Databricks, with Repoz's tools. Use when the user asks to migrate, convert or assess an Alteryx workflow (.yxmd, .yxzp) or a PowerCenter repository export (.xml), or a .zip of them.
---
# Migrating ETL with Repoz: Alteryx → Fabric, PowerCenter → Databricks

Repoz converts the workflow or mapping itself, deterministically, one Spark SQL view per Alteryx tool or PowerCenter
transformation. Where it has Spark, it runs every conversion over test rows and compares each output with an
independent evaluator of the source's semantics. You settle only what it would not guess.

## Order
1. `repoz_upload(path)` with the user's file (bridge). Only the XML and parameter files leave the machine; stored
   passwords are removed. It names the solution to use.
2. `repoz_etl_migrate(artifact_id, solution)`: `alteryx-fabric` or `informatica-databricks`. Read `summary`,
   `result.executed` and `open_items`.
3. For each review unit: `repoz_etl_unit_next(session_id)`, read the unit text (source text, ports, what to write),
   then `repoz_etl_unit_submit(session_id, unit, sql, evidence)`. If it is refused, read the error or the row
   difference, fix that one thing and submit again.
4. `repoz_etl_project_get(session_id)`, then `repoz_download(artifact_id)` into the user's folder.

## Writing an answer
- Spark SQL. Tables stay as the `${src:…}` / `${tgt:…}` placeholders the unit lists; parameters and workflow
  constants as `${NAME}`; a whole-tool answer reads its input as `${in}` and returns every output port plus `__ord`.
- Decide the source's semantics first. Alteryx: string `=` ignores case, `+` treats a NULL string as empty, Filter
  sends a NULL condition to False, Join matches NULL keys, Unique keeps the first record. PowerCenter: NULL
  propagates, Router groups are not exclusive, Lookup takes the first or last match as configured.
- `evidence` is one line naming the semantic decision.

## Reporting
- `result.executed = false` means the conversion was written and statically checked but **not run**: say so. Never
  call it proven or tested.
- Name every open item and review unit; a unit you could not settle stays open for a person.
- RecordID, Multi-Row Formula, Cross Tab, macros (Alteryx) and Java or custom transformations (PowerCenter) are review
  units by design: the engine never guesses them.

---
name: repozai-alteryx-to-fabric
description: Migrate Alteryx Designer workflows to Microsoft Fabric (PySpark notebooks and a data pipeline) with RepozAI's tools. Use when the user asks to migrate, convert or assess an Alteryx workflow (.yxmd, .yxzp), or a .zip of them.
---
# RepozAI: Alteryx to Microsoft Fabric

RepozAI converts the workflow itself, deterministically, one Spark SQL view per Alteryx tool. Where it has Spark, it runs every
conversion over test rows and compares each output with an independent evaluator of the source's semantics. You settle
only what it would not guess.

## Order
1. `repozai_upload(path)` with the user's file (.yxmd, .yxzp, or a .zip of them). Only the XML and parameter files leave the machine; stored
   passwords are removed.
2. `repozai_etl_migrate(artifact_id, solution)` with solution `alteryx-fabric`. Read `summary`, `result.executed` and
   `open_items`.
3. For each review unit: `repozai_etl_unit_next(session_id)`, read the unit text (source text, ports, what to write),
   then `repozai_etl_unit_submit(session_id, unit, sql, evidence)`. If it is refused, read the error or the row
   difference, fix that one thing and submit again.
4. `repozai_test(session_id)`: every check again on a copy. `not_executed` is not a pass.
5. Show the user the result and wait for their OK, then `repozai_etl_project_get(session_id)` and
   `repozai_download(artifact_id)` into their folder.

## Writing an answer
- Spark SQL. Tables stay as the `${src:…}` / `${tgt:…}` placeholders the unit lists; parameters and workflow
  constants as `${NAME}`; a whole-tool answer reads its input as `${in}` and returns every output port plus `__ord`.
- Decide the source's semantics first. String `=` ignores case, `+` treats a NULL string as empty, Filter sends a
  NULL condition to False, Join matches NULL keys, Unique keeps the first record.
- `evidence` is one line naming the semantic decision.

## Reporting
- `result.executed = false` means the conversion was written and statically checked but **not run**: say so. Never
  call it proven or tested.
- Name every open item and review unit; a unit you could not settle stays open for a person.
- RecordID, Multi-Row Formula, Cross Tab and macros are review units by design: the engine never guesses them.

This is for this one migration only. For another source or target, say that it has its own RepozAI plugin.

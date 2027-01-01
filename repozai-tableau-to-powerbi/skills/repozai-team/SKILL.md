---
name: repozai-team
description: Work a migration as part of a team through the RepozAI Migration Hub - pick the next item, claim it, build it with the RepozAI tools, submit it for the hub's checks, run data validation on your own machine, open the review, fetch outputs. Use when the user mentions the hub, a project (p_…), a work item (it_…), the team's plan or board, a shared model contract, claiming or delegating work, or asks "what should I work on next".
---
# RepozAI Migration Hub: team work

The hub keeps one migration's shared state for everyone: inventory, plan, who holds which item, the shared-model
**contracts**, the project's **answers** for each Tableau formula, learnings, evidence and outputs. It moves every item
through its states and runs the checks itself. **You never mark work done**: you submit, and the hub decides.

**No hub tools?** If `repozai_item_next` is not among your tools, no hub is set up for this user (`repozai_status` shows `team_hub`). Say so
and offer to migrate the workbook on its own with the main skill. Do not imitate a hub with files or lists.

## The loop

1. `repozai_hub_status(project)` to see the board (`repozai_status(project)` where the hub is its own server), or `repozai_item_next(project)` for what you can take now
   (`needs_human=true` for items the hub sent to a person, with the reason).
2. `repozai_item_claim(item)`. Read the briefing to the user: where to start (a session to continue, or a source to
   inspect), the contracts in force, the project's guidance and approved checks. The claim lasts 30 minutes:
   `repozai_item_renew(item)` during long work; `repozai_item_release(item, reason)` hands it back.
3. Do the work with the RepozAI migration tools (skill `repozai-tableau-to-powerbi`) in the session the briefing names, through
   `repozai_validate`, then have it tested (`repozai_test`). Before translating a Tableau formula, `repozai_mapping_lookup(project, formula)`: if the project has
   an answer, use it exactly. Keep shared tables as `repozai_contract_get` says; measures of your own are fine.
4. `repozai_item_submit(item, session)`. The hub runs G1 (finished, opens), G2 (conforms to the contract, uses the
   project's answers, passes approved checks) and G3 (calculation proof). `ok: false`: fix what the evidence names and
   submit again; the third failure goes to a person. Passing keeps an output version and the item waits for data
   validation.
5. Data validation runs **only on the user's machine, with their own access**: `repozai_validation_plan(item)` lists
   the checks; write, for each, one read-only SQL query on the source that returns a single value (the same count or
   total, with the workbook's filters); then `repozai_data_check(item, source_queries, profile)`. The plugin's helper
   runs both sides through the person's connection profile (ask them its name; never open it) and sends the hub only
   the two values per check; the hub compares them. `send: false` shows the values first. Only if the person runs the
   queries themselves: `repozai_validation_record(item, results, environment)` with **values only**
   (`{id, source_value, target_value}` or `{id, skipped}`), never rows and never credentials.
6. After a pull request is open: `repozai_review_open(item, pr_url)`. Someone else decides it
   (`repozai_review_decide`).

Outputs: `repozai_output_get(item)` gives the artifact id of the latest (or any) version; `repozai_download` brings it
into the user's folder.

## When something should apply to everyone

A correction, a better translation or a rule the team should follow: `repozai_learning_propose(project, kind, body)`
(`mapping_rule`: source_text, target_text · `check`: pattern, message · `guidance`: text). It applies only after a
lead decides (`repozai_learning_decide`). A contract that needs more shared columns or measures:
`repozai_contract_propose(design_unit, session)`; a lead publishes it (`repozai_contract_publish`). To record a
translation for the register directly: `repozai_decision_record` (refused if the project already has a different
answer).

## Leads

`repozai_project_create`, `repozai_project_list`, `repozai_intake_register` (exports sent with `repozai_upload`),
`repozai_plan_propose` then `repozai_plan_approve`, `repozai_contract_publish`, `repozai_learning_decide`,
`repozai_delegate(project, wave, workers)` to hand a wave to the hub's agent workers.

**A large estate** (hundreds or thousands of workbooks):
- Bring a whole folder in with `repozai_intake_folder(project, folder)`. It works 25 files per call and remembers what
  is done, so call it again until nothing is left. For thousands, the person can run the
  plugin's intake command in a terminal instead (the plugin's README, "Bulk intake").
- Plan with `repozai_plan_propose(project, min_shared=2, wave_size=200)`. Workbooks that read the same tables share one
  model; a workbook alone on its data builds its own; each wave is a sprint of at most 200 workbooks.
- Progress for anyone on the project: `repozai_board(project)` saves the board as a page on this machine and opens it.
- Show the lead the plan's likely copies. Nothing is dropped unless the lead says so: then
  `repozai_scope_set(project, keys, "duplicate" | "retire" | "later" | "in", note)`, and propose again.

## With no hub

Some teams host nothing: the hub's tools then run on this machine (`repozai-local-hub`, `repozai-local-tools`, set up once
by the person, as the plugin's README says under "No-hub mode") and the project's records are files in the repository's
`.repoz/` folder. Everything above works the same, with three differences: **pull before you pick work and push
right after you claim** (the claim is a file; the first push wins), approvals by a lead happen in the pull request,
and outputs live only in git (`repozai_download` copies them into the folder to commit). Never edit `.repoz/` files by
hand; a merge conflict there is for the person to resolve.

## Never

- Claim, submit or validate for someone else, or approve your own submission.
- Send data rows, query results beyond the values asked for, or any credential to the hub.
- Present an item as done because your tools succeeded: only the hub's state says so.

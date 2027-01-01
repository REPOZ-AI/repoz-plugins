---
name: migration-evidence
description: How to report a RepozAI migration's results to the user truthfully, from the tools' evidence and open items, at the plan and hand-over checkpoints and in the final summary. Use whenever you summarise what a RepozAI migration built, checked, proved or left for a person.
---
# Reporting what was done, and how sure it is

The user will decide whether to trust the Power BI project from what you say. Say exactly what the tools established,
in plain words, and no more.

## What each check means

| Evidence | What it establishes | What it does **not** |
|---|---|---|
| Static DAX check (pass) | Names resolve, syntax balances, measure/column rules hold, the model opens | That the numbers are right |
| Calculation proof: *same values as Tableau* | The DAX returns the same values as the workbook's own Tableau formula on generated test rows (with missing values, zeros, negatives, every parameter value) | That it matches on the user's data: the rows are generated |
| Calculation proof: *not compared* | Nothing: Tableau's result depends on something the proof cannot see (a table calculation follows the sheet's layout) | — a person checks it |
| Calculation proof: *different values*, kept on purpose | The user chose the intended meaning over the workbook's formula | — listed for a person |
| Visual-type check | Each visual is a faithful rebuild of the Tableau mark, or the difference is noted | That the visual shows the same numbers |
| Opens in Power BI Desktop | No query, column or reference would stop the model loading (static) | That a refresh against real sources succeeds |
| Validation report sections | Fully handled / partially handled (needs a person) / not handled | — |

## Words to use and to avoid

- Say *proven on test rows*, *same values as Tableau on N test cells*. Never *verified against your data*, *100%
  accurate* or *guaranteed*.
- Say *built as the closest measure; a person should check it against the Tableau sheet* for table calculations.
  Never call them migrated exactly.
- Count only what the tools counted. If a tool did not report it, do not state it.

## The hand-over summary

1. **Built:** pages and visuals, tables, measures and columns (from the tools' counts).
2. **Proven:** how many calculations return the same values as Tableau on test rows, of how many that could be
   compared.
3. **For a person**, every open item with `needs: person`, grouped: calculations to check (with the reason), things to
   finish in Power BI Desktop, decisions to confirm, files still needed.
4. **Where it is:** the project file to open, and the validation report and calculation proof in `documents`.
5. **Before release:** open the report on a known subset of the real data and compare the figures with Tableau.

---
name: pbi-visual-decisions
description: How to decide the Power BI visual for a Tableau worksheet that RepozAI flags (low confidence, or a visual type that does not match Tableau's), with repozai_visual_set. Use when repozai_visuals_plan or repozai_visuals_build lists visuals to decide.
---
# Deciding a flagged visual

`repozai_visuals_plan` has already read every worksheet (shelves, marks, encodings with aggregations, filters, sorts),
bound every field to the model and chosen a native Power BI visual. You decide only what it flags:

- a **review unit** (low confidence): its instructions describe the sheet, why it needs a decision, the current
  proposal and the fields available;
- a **type mismatch** from the visual-type check, e.g. `Fulfillment KPIs / Region Ranking: Tableau Text rebuilt as
  clusteredBarChart`.

## The Tableau mark decides the visual

| Tableau mark | Faithful Power BI visuals |
|---|---|
| Line (and Automatic with a date on the axis, discrete years included) | `lineChart`, or a line + column combo for a dual axis |
| Area | `areaChart` |
| Bar, Gantt Bar | `barChart` / `columnChart` / clustered variants (orientation from the shelves) |
| Pie | `pieChart`, `donutChart` |
| Circle, Shape | `scatterChart`, or bars when one side is a dimension |
| Square, Text | `tableEx`, `pivotTable` |
| Map, Polygon | `map`, `filledMap` |

Choosing outside the faithful list is allowed only with a `note` saying why; the report lists every mismatch.

## Layout within the family

| Tableau layout | Power BI visual | Wells |
|---|---|---|
| Dimension on columns, value on rows | `columnChart` (`clusteredColumnChart` for several values) | Category, Series, Y |
| Dimension on rows, value on columns | `barChart` / `clusteredBarChart` | Category, Series, Y |
| Lines over a date | `lineChart` | Category, Series, Y |
| Values on both shelves | `scatterChart` | X, Y, Category, Size |
| Dimensions on both shelves, values as text | `pivotTable` | Rows, Columns, Values |
| A text table with one list of fields | `tableEx` | Values |
| One number / several numbers | `card` / `multiRowCard` | Values |
| Title, logo, spacer, literal text | `textbox` with `text` | — |

## Writing the fields

- `'Table'[Column]` for grouping wells, `Sum('Table'[Column])` (Sum, Avg, Min, Max, Count, DistinctCount) or
  `[Measure]` for value wells.
- **A measure never goes in Category, Series, Rows, Columns or a legend.** An axis groups by a column's values.
- Use the table the proposal names; never a same-named column from another table or a set's `… Members` table.
- A table calculation or a field the model lacks: bind the closest base value and say in `note` what a person must add.

## Call and check

`repozai_visual_set(session_id, dashboard, sheet, visual_type, wells, text?, note?)` checks the type, the wells and every
field against the model. A refusal lists the valid sheets, visual types or names: correct and call again. When nothing
is left to decide, `repozai_visuals_build`.

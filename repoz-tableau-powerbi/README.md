# Repoz Migrate: Tableau to Power BI

Set-up and first steps are in the [main README](../README.md).

## What is inside

| Part | What it does |
|---|---|
| Agents | `repoz-analyzer` reads and assesses, `repoz-migrator` builds, `repoz-tester` tests again independently and changes nothing. The plan and the hand-over always wait for you |
| Skills | How to run a migration, translate calculations to DAX, choose visuals and report the evidence |
| Connector (`bridge/`) | Runs on your computer. Holds your key, sends files to Repoz and saves the finished project |
| Guard (`hooks/`) | Checks what the assistant is about to do before it does it |

## Your data and your key

- For Tableau files, only the workbook definition is sent. Data extracts and images stay on your computer, and stored credentials are removed first.
- Checks on real data run on your computer, with your own database access. Only the compared values are sent.
- Your key is kept in `~/.repoz/` and sent only to the Repoz address it was saved with, over HTTPS.

## What the guard stops

| Rule | Stops |
|---|---|
| R1 | Reading or showing passwords, keys and tokens |
| R2 | Deploying, or changing a database, from your computer |
| R3 | Sending your data anywhere else |
| R4 | Changing the plugin, its records or the assistant's settings, and hidden commands |
| R5 | Sending Repoz anything but source files |

It asks you before a database query. Decisions are logged on your computer, without their contents. An administrator can tighten the rules in
`.repoz/policy.json`.

| What differs | Claude Code | GitHub Copilot | Antigravity | Codex |
|---|---|---|---|---|
| Each agent limited to its own tools | yes | yes | by instruction | by instruction |
| The guard can ask you | yes | yes | yes | no, it refuses instead |

In Antigravity, a call goes ahead if the guard itself cannot run, so make sure `python3` works before you start.

## Good to know

- Reports need a person's look before use: the validation report lists what was proven and what to check.
- The team features (shared projects, boards, reviews) work only if Repoz has set up a team hub for you.
- After hand-over, Microsoft's Power BI skills can help with design and publishing (`microsoft/skills-for-fabric`).

# RepozAI: Tableau to Power BI

Migrate Tableau workbooks to Power BI from inside your coding assistant. RepozAI reads the workbook, shows you a plan, builds the Power BI
project, checks each calculation against the original Tableau formula and tests the result before you get it.

**Preview.** Sign in with your email. There is no key to ask for.

## What you get

A folder with a Power BI project (`.pbip`) you open in Power BI Desktop: the semantic model, the DAX measures, the report pages, a validation
report and a test report. They say what was proven, on what, and what a person still has to check.

It takes `.twb`, `.twbx`, `.tds` and `.tdsx` files.

## Where it works

| App | Works? |
|---|---|
| Claude Code, GitHub Copilot, Antigravity, Codex on your computer | Yes: they can start the plugin's connector |
| A chat on a website, or Microsoft 365 Copilot | No: they can read the instructions but cannot start the connector, so nothing is migrated |

This is a preview: tell us how it goes in your assistant.

## Set up

You need Python 3.10 or later that starts with the command `python3`. Nothing else is installed.

**1. Install the plugin.** In Claude Code:

```text
/plugin marketplace add REPOZ-AI/repozai-plugins
/plugin install repozai-tableau-to-powerbi@RepozAI
```

With Claude Code 2.1.275 or later, one line does both: `/plugin install repozai-tableau-to-powerbi --marketplace REPOZ-AI/repozai-plugins`.
For the other assistants, see the [main README](../README.md).

**2. Sign in.** Restart the assistant and ask it: *"Sign in to RepozAI."* It gives you a link and a code. Open the link, enter your email and the
one-time code sent to it, check that the page shows the same code as your assistant, and choose **Continue**. There is no password and no key.

A new account has a free trial: **2 reports a day for 14 days**. Assessing a workbook is free, and so is working on a report you already started.

**3. Restart the assistant**, open the folder with your workbooks and ask: *"Run the RepozAI set-up check."*

## Examples

| Ask | What happens |
|---|---|
| "Assess the Tableau files in this folder. Do not build anything." | Size, hard calculations, files that can share a model, and what needs a person |
| "Migrate C:\Reports\Sales.twbx to Power BI." | It reads the workbook, shows a plan and waits for your OK |
| "Go ahead with sample data." | It builds the model, calculations and report, tests them, shows the result and waits again |
| "Which calculations were not proven, and why?" | The list from the validation report |
| "Hand it over." | It saves the finished project in your folder |

Give the file's path on your computer. A file attached to the chat has no path the plugin can read.

## If it does not work

| What you see | Do this |
|---|---|
| "The RepozAI tools aren't available" | RepozAI needs Python 3.10 or later. On a Mac or Linux it finds one by itself, even if `python3` is older. If you have none, install it from python.org, then restart the assistant. On Windows, `python3 --version` must show 3.10 or later. In a website chat, move to a coding assistant |
| `python3` opens the Microsoft Store, or says it was not found | Get the plugin's files (`git clone https://github.com/REPOZ-AI/repozai-plugins.git`), run `python repozai-plugins/repozai-tableau-to-powerbi/bridge/repoz_connect.py setup`, sign in, and answer yes when it offers to make `python3` work. If it still fails, turn off `python3.exe` under Settings > Apps > Advanced app settings > App execution aliases |
| You want to sign out, or use another email | Ask the assistant: *"Sign out of RepozAI."* |
| "Nobody is signed in", or the sign-in has ended | Ask the assistant: *"Sign in to RepozAI."* |
| "Not reachable" | Check your internet connection, and that your company's network allows the RepozAI address |
| It asks for a `.tdsx` file | The workbook uses a published data source. Download it from Tableau Server or Cloud |

Still stuck? Write to contact@repoz.ai with the assistant's name and the exact message.

## Your data and your sign-in

- **Sent to RepozAI:** the workbook's definition (its XML): names of tables and fields, formulas, connection names, custom SQL and layout. The migration
  runs on the RepozAI server you were given, over HTTPS.
- **Not sent:** data extracts and images inside packaged files. Stored user names and passwords are removed first. Anything typed into a formula, a parameter or custom
  SQL is part of the definition, so it is sent.
- **Checks on real data** run on your computer with your own database access. Only the compared values are sent, and only for team projects.
- **Your sign-in** is saved in `~/.repoz/` on your computer and sent only to the RepozAI address it was made with. RepozAI gets your email address, never a password.
- Your assistant's own AI provider sees what the assistant reads, under your agreement with them. RepozAI's server makes no AI calls.
- **Kept for 15 days:** files nobody has changed for 15 days are deleted from the server. Download your project before then.

Privacy: https://repoz.ai/privacy · Terms: https://repoz.ai/terms

## What is inside

| Part | What it does |
|---|---|
| Agents | `repozai-analyzer` reads and assesses, `repozai-migrator` builds, `repozai-tester` tests again independently and changes nothing. The plan and the hand-over always wait for you |
| Skills | How to run a migration, check the reading of the workbook, translate calculations to DAX, choose visuals and report the evidence |
| Connector (`bridge/`) | A Python program on your computer. Holds your sign-in, sends files to RepozAI and saves the finished project |
| Guard (`hooks/`) | A Python program your assistant runs before and after each call to a RepozAI tool. It can refuse that call |

## What the guard does

The guard looks only at calls to RepozAI's own tools. It does not run for your other tools, commands, files or plugins, and it adds nothing
to your sessions.

| It refuses | Example |
|---|---|
| Sending RepozAI anything but source files | A `.csv` or a data extract |
| A password, key or token inside a call to RepozAI | A token pasted into a calculation |
| Rows of data in a check | `SELECT *`, where one total is enough |

RepozAI calls are logged on your computer, in the plugin's data folder or `~/.repoz/audit/`, without their contents. Antigravity
uses one name for most MCP calls, so there the guard is also started for other MCP tools and lets them pass unread. In Antigravity, a
RepozAI call goes ahead if the guard itself cannot run.

The analyzer, migrator and tester each use only their own tools. Claude Code and GitHub Copilot enforce that; in Antigravity and Codex it is an
instruction.

## Good to know

- Calculations are compared on generated test rows, not on your data. Compare the figures with Tableau before you publish.
- Table calculations (running totals, ranks) depend on the sheet's layout, so they are built as the closest measure and marked for a person.
- Team features (shared projects, boards, reviews) appear only if RepozAI has set up a team hub for you.
- After hand-over, Microsoft's Power BI skills can help with design and publishing (`microsoft/skills-for-fabric`).

## Licence

Free to use with the RepozAI service; not open source. See [LICENSE](LICENSE).

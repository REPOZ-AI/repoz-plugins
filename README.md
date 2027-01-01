<img src="repozai-tableau-to-powerbi/assets/logo.png" alt="RepozAI" width="140">

# RepozAI plugins

Migrate with RepozAI from inside your coding assistant: Claude Code, GitHub Copilot, Antigravity or Codex. There is one
plugin per migration; the main one is **Tableau to Power BI**. It reads the workbook, shows you a plan, builds the Power BI project, checks every calculation against the original Tableau formula and
tests the result before you get it.

**Preview, version 0.12.0.** You need a RepozAI key: from your company, or from contact@repoz.ai.

## Set up

**1. Get this repository.** You need Python 3.10 or later, answering to `python3`. Nothing else has to be installed.
On Windows, the set-up for company keys below can also make `python3` work.

```bash
git clone https://github.com/REPOZ-AI/repozai-plugins.git
```

**2. Install the plugin** in the assistant you use. These steps install Tableau to Power BI; for another migration, use its name from the
[list below](#plugins).

Claude Code:

```text
/plugin marketplace add REPOZ-AI/repozai-plugins
/plugin install repozai-tableau-to-powerbi@RepozAI
```

GitHub Copilot CLI:

```text
copilot plugin marketplace add REPOZ-AI/repozai-plugins
copilot plugin install repozai-tableau-to-powerbi@RepozAI
```

Antigravity:

```text
agy plugin install ./repozai-plugins/repozai-tableau-to-powerbi
```

Codex:

```text
codex plugin marketplace add REPOZ-AI/repozai-plugins
```

In Codex, then install the plugin from its plugin list and trust its hooks with `/hooks`: the safety guard does nothing before that. For the three
agents, copy `repozai-tableau-to-powerbi/com.openai/agents/*.toml` to `~/.codex/agents/`.

**3. Save your key.** You need a RepozAI key: ask your company, or write to contact@repoz.ai. Save it in your own terminal, never in the
assistant's chat:

```bash
python3 repozai-plugins/repozai-tableau-to-powerbi/bridge/repoz_connect.py setup
```

It asks for two things: the address, `https://mcp.repoz.ai`, and your key, which is not shown as you paste it.

On Windows, type `python` instead of `python3` in this step. Set-up checks the key with the server before it saves anything.

The address and key are saved in `~/.repoz/` on your computer, readable only by you, and used by every assistant.

**4. Start a new session** in the folder with your workbooks and ask: *"Run the RepozAI set-up check."*

If the RepozAI tools do not appear, see [If it does not work](repozai-tableau-to-powerbi/README.md#if-it-does-not-work). A chat on a website and
Microsoft 365 Copilot cannot run these plugins.

## Use it

| Ask | What happens |
|---|---|
| "Assess the Tableau files in this folder. Do not build anything." | Sizes, hard calculations and workbooks that can share a model |
| "Migrate Sales.twbx to Power BI." | A plan, then it waits for your OK |
| "Go ahead." | It builds and tests the project, shows the result and waits again |
| "Hand it over." | A folder with the Power BI project (`.pbip`), the validation report and the test report |

## Plugins

| Plugin | What it does |
|---|---|
| [repozai-tableau-to-powerbi](repozai-tableau-to-powerbi/README.md) | **Tableau to Power BI** |
| [repozai-alteryx-to-fabric](repozai-alteryx-to-fabric/README.md) | Alteryx to Microsoft Fabric |
| [repozai-informatica-to-databricks](repozai-informatica-to-databricks/README.md) | Informatica PowerCenter to Databricks |

Help: contact@repoz.ai

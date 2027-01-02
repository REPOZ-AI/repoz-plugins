# RepozAI: Alteryx to Microsoft Fabric

Migrate Alteryx Designer workflows (.yxmd, .yxzp) to Microsoft Fabric with RepozAI: a PySpark notebook per workflow and a data pipeline that runs it. Where Spark is available, every conversion is run on test rows and compared; a report says what was run, what was not and what needs a person.

Set-up is in the [main README](../README.md). This plugin has no browser sign-in yet: write to contact@repoz.ai for access. Then install `repozai-alteryx-to-fabric`, start a new session
in the folder with your files and ask: *"Migrate Orders.yxmd to Fabric."*

| | |
|---|---|
| Takes | .yxmd, .yxzp, or a .zip of them |
| Gives | PySpark notebooks and a data pipeline for Microsoft Fabric, with a report |
| Leaves your computer | Only the workflow XML, with stored passwords removed. Data files stay with you |
| Waits for you | Before it hands the result over, and for anything it will not guess |

**Preview.** The conversion rules are tested, but this plugin has not yet been used on a live project from an assistant. Where RepozAI's server cannot run
Spark, the result says `not_executed`: converted and checked, but not run. Test it in your own workspace before you use it.

The same guard as in RepozAI's other plugins checks calls to RepozAI's own tools, and no others: only source files are sent, and no credentials.

Help: contact@repoz.ai · Licence: free to use with the RepozAI service, not open source. See [LICENSE](LICENSE).

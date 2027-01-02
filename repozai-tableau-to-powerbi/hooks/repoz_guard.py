#!/usr/bin/env python3
"""RepozAI guard: the plugin's hooks. They check the calls an assistant makes to RepozAI's OWN tools, on the person's
machine, before anything is sent: only source exports, no credentials, no rows. Every other call (other tools, commands,
files, other plugins) is none of the guard's business: the hooks do not ask for those, and it lets them through unread.

    python3 repoz_guard.py pre        PreToolUse: allow (say nothing), or deny with the reason
    python3 repoz_guard.py post       PostToolUse: record each RepozAI tool call in the local audit trail
    … --host claude|codex|copilot|antigravity    whose event format to read and answer (default claude)

    … --full                          a company's own choice, never switched on by the plugin: the rules below on EVERY call
                                      (commands, files, other servers). An administrator adds it to the assistant's managed
                                      hooks. It may also ask the person.
    python3 repoz_guard.py session --full    SessionStart: tell the agent those rules before it starts

The rules are written once, on Claude Code's event shape; normalise() turns each assistant's event into it and emit()
answers in the assistant's own format. Codex cannot ask the person from a hook, so "ask" is a refusal there.

The rules (each refusal names its rule, so a person can see why). For RepozAI's own tools: credential values (R1), read-only
data-check queries (R2), values and never rows (R3), source exports only (R5). The rest applies with --full:

  R1 secrets       credentials never pass through the agent: no reading credential files or stores, no printing
                   secret variables or tokens, no credential values in any tool input or file written
  R2 no laptop     no deploying from the laptop (a customer may switch it to "ask" with
     deploys       deploy_from_laptop in the policy file): Power BI / Fabric / Databricks / Snowflake /
                   Looker deploy commands, SQL that changes a database, infrastructure apply, pushes to main or forced
  R3 data stays    rows never leave the machine or enter the agent's context: no uploads to hosts other than the
                   RepozAI hub, no copying data to cloud storage, no `SELECT *` through database clients; any other
                   database query needs the person's OK; data-validation results sent to the hub are values only
  R4 records       the agent cannot edit the hub's local records (.repoz/), this plugin, Claude Code's settings or
                   the project's MCP servers (.mcp.json),
                   and cannot hide commands (decode-and-run, eval, piping downloads into a shell)
  R5 sources only  only source exports (Tableau files) are sent to RepozAI

These hooks are defence in depth on the laptop. The hub enforces its own rules on the server whatever the agent does,
and the customer's own controls (network egress, database permissions, endpoint security) remain the boundary: a
determined person at the keyboard can always bypass a check that runs on their own machine.

Policy (optional, written by the customer's admin; the agent cannot change it, rule R4):
    $CLAUDE_PROJECT_DIR/.repoz/policy.json  or the file named by REPOZ_POLICY
    {"allowed_hosts": ["hub.customer.internal"], "db_clients": "ask" | "deny" | "allow",
     "deploy_from_laptop": false, "extra_deny": ["regex", ...], "third_party_writes": "deny" | "ask"}

Third-party MCP servers (Tableau MCP, Power BI authoring MCP, Fabric IQ MCP, GitHub MCP): metadata tools pass; tools
that return business data are refused (R3); tools that change or publish something are refused (R2), or asked about
with third_party_writes "ask"; tokens are refused (R1). Other MCP servers: Claude Code's own permissions apply.

Standard library only. Fails closed: if the guard breaks on a RepozAI call, that call is refused.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

# ------------------------------------------------------------------------------------------------ patterns
SECRET_FILE = re.compile(
    r"(\.repoz/toolkit-keys|\.repoz/connections\.json|\.aws/credentials|\.aws/config|\.azure/|\.config/gcloud|\.snowflake/|\.kube/config|\.ssh/"
    r"|\.docker/config\.json|(^|[\s/'\"=:])\.env(\.(?!example\b|sample\b|template\b)[\w-]+)?(?=$|[\s'\";|&)])"
    r"|\.pgpass\b|\.netrc\b|\.git-credentials\b|\.databrickscfg\b|\bconnections\.toml\b|\bcredentials\.json\b"
    r"|\bid_(rsa|ed25519|ecdsa)\b|\.npmrc\b|\.pypirc\b|\.p12\b|\.pfx\b|\.pem\b|\.key\b|\.keystore\b)", re.I)
SECRET_VALUE = re.compile(
    r"(rzk_[A-Za-z0-9_\-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}|xox[abpr]-[A-Za-z0-9-]{10,}|sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9]{32,}"
    r"|eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}|AccountKey=[A-Za-z0-9+/=]{20,}"
    r"|SharedAccessSignature=|\bsig=[A-Za-z0-9%+/=]{20,}"
    r"|\b(password|passwd|pwd|secret|api_?key|token)\s*[=:]\s*(['\"])(?!\s*[{$%<])[^'\"\s]{4,}\3"
    r"|(^|[;&?\s-])(password|passwd|pwd)=(?![$%{<]|[A-Za-z_][\w.]*[(\[])[^\s&;'\"]{4,}|://[^/\s:@]+:[^/\s@]{3,}@|dapi[0-9a-f]{32})", re.I)
SECRET_STORE = re.compile(
    r"(\bsecurity\s+(find-(generic|internet)-password|dump-keychain|export)\b|\bsecret-tool\s+lookup\b"
    r"|\bcmdkey\s+/list\b|\baz\s+account\s+get-access-token\b|\bgcloud\s+auth\s+(print-access-token|"
    r"print-identity-token|application-default\s+print-access-token)\b|\baws\s+(configure\s+get|"
    r"sts\s+get-session-token)\b|\bdatabricks\s+auth\s+token\b|\bkubectl\s+config\s+view\s+--raw\b"
    r"|\bgit\s+credential\s+fill\b|\bkeyring\s+get\b)", re.I)
SECRET_VAR = re.compile(r"\$\{?(?!PWD\b|OLDPWD\b)[A-Z0-9_]*(API_KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|ACCESS_KEY|CONN(ECTION)?_STR(ING)?)\b"
                        r"|^\s*(printenv|env|set|export\s+-p)\s*($|[|;&>])", re.I | re.M)

DEPLOY = re.compile(
    r"(\bdatabricks\s+(bundle\s+(deploy|run|destroy)|workspace\s+(import|delete|import-dir)|jobs\s+(create|reset|"
    r"run-now|delete|submit)|pipelines\s+(create|update|start-update|delete)|fs\s+(cp|rm|mv))\b"
    r"|\bfab\s+(import|deploy|cp|mv|rm|set|create|mkdir|assign)\b|\bfabric-cicd\b|\bpublish_all_items\b"
    r"|\bpbi-tools\s+deploy\b|\b(publish|new|remove|set)-powerbi\w*|\binvoke-powerbirestmethod\b"
    r"|api\.powerbi\.com/v1\.0/myorg/\S*(imports|updateparameters|refreshes|rebindreport|clone)"
    r"|api\.fabric\.microsoft\.com/\S*(items|deploy|updatedefinition)"
    r"|\bgzr\s+\S+\s+(import|cat\s+--trim\s+.*\|\s*gzr)|deploy_ref_to_production|deploy_to_production"
    r"|\bterraform\s+(apply|destroy|import)\b|\bpulumi\s+(up|destroy)\b|\bschemachange\b"
    r"|\bdbt\s+(run|build|seed|snapshot|run-operation)\b"
    r"|\bsnow\s+(object\s+create|stage\s+copy|app\s+(deploy|run)|streamlit\s+deploy|notebook\s+deploy|"
    r"spcs\s+service\s+create)\b|\baz\s+(webapp|functionapp|containerapp|sql)\s+\S*\s*(deploy|create|up)\b)", re.I)
DB_CLIENT = re.compile(r"\b(sqlcmd|osql|isql|psql|mysql|mariadb|snowsql|snow\s+sql|bq\s+query|databricks\s+sql|"
                       r"dbsqlcli|beeline|impala-shell|spark-sql|sqlplus|trino|presto|duckdb|sqlite3|clickhouse-client)\b",
                       re.I)
SQL_WRITE = re.compile(r"\b(create|alter|drop|truncate|insert|update|delete|merge|grant|revoke|copy\s+into|put|"
                       r"exec(ute)?|call)\b", re.I)
SELECT_STAR = re.compile(r"\bselect\s+(distinct\s+)?(top\s+\d+\s+)?\*", re.I)
NETWORK = re.compile(r"\b(curl|wget|http|https|httpie|xh|invoke-webrequest|invoke-restmethod|iwr|irm)\b", re.I)
UPLOAD_FLAG = re.compile(r"(\s-T\s|--upload-file|--data-binary\s+@|\s-d\s*@|--data(-raw|-urlencode|-ascii)?\s+@|"
                         r"\s-F\s+\S*=@|--form\s+\S*=@|-infile\b|\s@[\w./~-]+|\s<\s*[\w./~-]+)", re.I)
COPY_OUT = re.compile(r"(\b(scp|sftp|rsync)\b\s.*\S+:\S*|\b(nc|ncat|netcat|socat|telnet)\b|\baws\s+s3\s+(cp|sync|mv)\b"
                      r"|\bazcopy\b|\bgsutil\s+(cp|rsync|mv)\b|\bgcloud\s+storage\s+(cp|rsync)\b|\baz\s+storage\s+"
                      r"(blob|file)\s+(upload|copy)|\brclone\s+(copy|sync|move)\b|\bsmbclient\b|\bftp\b)", re.I)
HIDDEN = re.compile(r"(base64\s+(-d|--decode|-D)\b.*\|\s*(ba|z|da|k)?sh\b|\|\s*(ba|z|da|k)?sh\s*$|\|\s*(ba|z)?sh\s+-|"
                    r"\beval\b|\b(python3?|node|perl|ruby)\s+-(c|e)\s+.*(exec|eval|system|subprocess|child_process)|"
                    r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b|\bsource\s+<\()", re.I)
PROTECTED = re.compile(r"(\.claude/settings[\w.-]*\.json|\.codex/|\.copilot/|\.github/(hooks|agents)/|\.gemini/|\.antigravity(-plugin)?/"
                       r"|\.vscode/mcp\.json|\bmcp_config\.json|(^|[\s/'\"])\.mcp\.json|repoz_guard\.py|hooks/hooks\.json|\.claude-plugin/|"
                       r"(^|[\s/'\"])\.repoz/)", re.I)
WRITE_OP = re.compile(r"(\brm\b|\bmv\b|\bcp\b|\bsed\s+-i|\btee\b|(?<![0-9&])>(?!&)|\bchmod\b|\bchown\b|\btruncate\b|\bln\b|"
                      r"\bunlink\b|\binstall\b|\bdd\b|\bperl\s+-p?i)", re.I)
GIT_PUSH = re.compile(r"\bgit\s+push\b(?P<rest>[^;&|]*)", re.I)
SOURCE_EXPORTS = (".twb", ".twbx", ".tds", ".tdsx", ".tfl", ".tflx",
                  # ETL: Alteryx workflows and PowerCenter exports, or a zip of them (the bridge sends only their
                  # XML and parameter files; data files inside a zip stay on the machine)
                  ".yxmd", ".yxzp", ".yxwz", ".xml", ".zip")

# Third-party MCP servers a Tableau → Power BI migration may use (tool names read from each vendor's source or docs on
# 2026-12-13). Metadata tools pass; tools that return business data or change something do not.
# Tableau MCP (tableau/tableau-mcp), kebab-case names:
TABLEAU_DATA = {"query-datasource", "query-admin-insights", "get-view-data", "get-custom-view-data", "get-view-image",
                "get-custom-view-image", "render-interactive-viz", "generate-insight-cards", "generate-pulse-insight-brief",
                "generate-pulse-metric-value-insight-bundle"}
TABLEAU_WRITE = {"publish-workbook", "request-workbook-upload", "move-workbook", "publish-datasource",
                 "request-datasource-upload", "update-cloud-extract-refresh-task",
                 "confirm-update-cloud-extract-refresh-task", "run-flow", "run-flow-task", "cancel-flow-run",
                 "update-user", "reset-consent", "delete-content", "confirm-delete-content", "scaffold-data-app",
                 "manage-knowledge-context", "tableau-agent-start-conversation", "tableau-agent-ask"}
TABLEAU_SECRET = {"get-embed-token", "revoke-access-token"}
TABLEAU_ASK = {"download-workbook"}
# Power BI authoring MCP (microsoft/powerbi-modeling-mcp, local and hosted): each tool is a group of operations.
POWERBI_DATA = {"dax_query_operations", "trace_operations"}
POWERBI_GROUPS = {"database_operations", "transaction_operations", "model_operations", "table_operations",
                  "column_operations", "measure_operations", "relationship_operations", "partition_operations",
                  "user_hierarchy_operations", "calculation_group_operations", "security_role_operations",
                  "perspective_operations", "named_expression_operations", "function_operations", "culture_operations",
                  "object_translation_operations", "calendar_operations", "query_group_operations"}
READ_OPERATION = re.compile(r"^(get|list|describe|find|search|validate)\w*$", re.I)
# Fabric IQ MCP (consumption): exact names.
FABRIC_DATA = {"ValueSearch", "ExecuteQuery"}
# GitHub MCP (github/github-mcp-server), repos and pull_requests toolsets.
GITHUB_WRITE = {"merge_pull_request", "delete_file", "delete_repository", "create_repository", "fork_repository"}
GITHUB_BRANCH_WRITE = {"push_files", "create_or_update_file"}
GITHUB_ASK = {"pull_request_review_write"}
VALUE_KEYS = {"id", "source_value", "target_value", "skipped", "note"}

RULES = {
    "R1": "credentials never pass through the agent",
    "R2": "no deploying or changing a database from the laptop (rule 6, for now)",
    "R3": "data stays on this machine and out of the agent's context",
    "R4": "the agent cannot change RepozAI's records, this plugin, its settings, or hide what it runs",
    "R5": "only source exports are sent to RepozAI",
}


class Decision(Exception):
    def __init__(self, decision: str, rule: str, reason: str) -> None:
        super().__init__(reason)
        self.decision, self.rule, self.reason = decision, rule, reason


def deny(rule: str, reason: str) -> None:
    raise Decision("deny", rule, reason)


def ask(rule: str, reason: str) -> None:
    raise Decision("ask", rule, reason)


# ------------------------------------------------------------------------------------------------ policy and audit
def project_dir(event: dict) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or str(event.get("cwd") or "") or os.getcwd())


def policy(event: dict) -> dict:
    path = os.environ.get("REPOZ_POLICY") or str(project_dir(event) / ".repoz" / "policy.json")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    out = {"allowed_hosts": [str(h).lower() for h in data.get("allowed_hosts", [])],
           "db_clients": data.get("db_clients", "ask"), "deploy_from_laptop": bool(data.get("deploy_from_laptop")),
           "extra_deny": [re.compile(p, re.I) for p in data.get("extra_deny", [])],
           "third_party_writes": data.get("third_party_writes", "deny")}
    if out["db_clients"] not in ("ask", "deny", "allow"):
        raise ValueError("policy db_clients must be ask, deny or allow")
    if out["third_party_writes"] not in ("ask", "deny"):
        raise ValueError("policy third_party_writes must be ask or deny")
    for var in ("REPOZ_TOOLS_URL", "REPOZ_KNOWLEDGE_URL"):
        host = urlparse(os.environ.get(var, "")).hostname
        if host:
            out["allowed_hosts"].append(host.lower())
    try:
        home = Path(os.path.expanduser(os.environ.get("REPOZ_HOME") or "~/.repoz"))
        host = urlparse(str(json.loads((home / "client.json").read_text(encoding="utf-8")).get("url"))).hostname
        out["allowed_hosts"] += [host.lower()] if host else []
    except (OSError, ValueError, AttributeError):
        pass
    out["allowed_hosts"] += ["127.0.0.1", "localhost", "::1"]
    return out


def audit(event: dict, record: dict) -> None:
    """One line per decision or RepozAI tool call. Never the tool's input: it may hold data or names a customer
    considers sensitive. Stored outside the project, where the agent's file tools are refused (R4)."""
    root = Path(os.environ.get("REPOZ_AUDIT_DIR") or
                Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".repoz") / "audit")
    try:
        root.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        line = {"time": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "session": event.get("session_id"),
                "project": str(project_dir(event)), "tool": event.get("tool_name"), **record}
        with open(root / f"{now:%Y-%m-%d}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError:
        pass  # an unwritable audit folder must not stop the work; the hub keeps its own trail


# ------------------------------------------------------------------------------------------------ checks
def check_secret_values(text: str) -> None:
    m = SECRET_VALUE.search(text)
    if m:
        deny("R1", "this contains what looks like a credential (" + m.group(0)[:12] + "…). Never put keys, tokens or "
             "passwords in a command, a file or a tool input; the plugin's helpers read them from the person's own "
             "configuration.")


def check_bash(cmd: str, pol: dict, cwd: Path) -> None:
    if HIDDEN.search(cmd):
        deny("R4", "commands must be readable as written: no decode-and-run, eval, or piping into a shell.")
    if SECRET_STORE.search(cmd):
        deny("R1", "reading a credential store or printing a token brings a secret into the agent's context.")
    if SECRET_FILE.search(cmd):
        deny("R1", "this touches a credential file; credentials stay with the person and the tools that need them.")
    if SECRET_VAR.search(cmd):
        deny("R1", "this prints or uses a secret variable in a command the agent writes; only the plugin's helpers "
             "use credentials.")
    if PROTECTED.search(cmd) and WRITE_OP.search(cmd):
        deny("R4", "RepozAI's records (.repoz/), this plugin and the assistant's settings are changed only by their "
             "own tools or by the person.")
    for rx in pol["extra_deny"]:
        if rx.search(cmd):
            deny("R4", f"refused by the customer's policy ({rx.pattern}).")
    if DEPLOY.search(cmd):
        (ask if pol["deploy_from_laptop"] else deny)(
            "R2", "deploying from the laptop is not allowed: work merges to main and the hub deploys it to dev/test.")
    for m in GIT_PUSH.finditer(cmd):
        rest = m.group("rest")
        if re.search(r"(--force\b|--force-with-lease|\s-f\b|--mirror|--delete|\s-d\b|\s\+\S|\s:\S)", rest):
            deny("R2", "forced, mirrored or deleting pushes are not allowed; open a pull request.")
        refs = [w for w in rest.split() if not w.startswith("-")][1:]          # after the remote
        targets = [r.split(":")[-1] for r in refs] or ["HEAD"]
        current = None
        for target in targets:
            if target in ("HEAD", "@"):
                current = current if current is not None else _branch(cwd)
                target = current
            if target.split("/")[-1] in ("main", "master"):
                    deny("R2", "pushing to main is how work reaches deployment; push a branch and open a pull request.")
    if COPY_OUT.search(cmd):
        deny("R3", "copying files to another machine or cloud storage from the laptop is not allowed; only the "
             "plugin's helper sends source exports, and only to the RepozAI hub.")
    if NETWORK.search(cmd) and UPLOAD_FLAG.search(" " + cmd):
        hosts = {(urlparse(u).hostname or "").lower() for u in re.findall(r"https?://[^\s'\"<>|]+", cmd)}
        if not hosts or not hosts <= set(pol["allowed_hosts"]):
            deny("R3", "sending a file's contents over the network is allowed only to the RepozAI hub, through the "
                 "plugin's repozai_upload.")
    if DB_CLIENT.search(cmd):
        if SQL_WRITE.search(_sql_part(cmd)):
            (ask if pol["deploy_from_laptop"] else deny)(
                "R2", "this would change a database from the laptop; schema and data changes go through the hub's "
                "deploy and the customer's release process.")
        if SELECT_STAR.search(cmd):
            deny("R3", "row dumps never enter the agent's context: query counts and aggregates only (see "
                 "repozai_validation_plan).")
        if pol["db_clients"] == "deny":
            deny("R3", "database clients are switched off by the customer's policy.")
        if pol["db_clients"] == "ask":
            ask("R3", "this queries a database with your credentials. Approve only if it returns counts or "
                "aggregates for data validation, not rows.")


def _sql_part(cmd: str) -> str:
    """Ignore flags and paths so that e.g. `--output update.csv` is not read as SQL."""
    return " ".join(w for w in re.split(r"\s+", cmd) if not w.startswith("-") and "/" not in w)


def _branch(cwd: Path) -> str:
    try:
        r = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True,
                           timeout=3)
        return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _own_plugin() -> str:
    root = Path(__file__).resolve().parents[1]
    return str(root) if (root / ".claude-plugin" / "plugin.json").is_file() else ""


def check_path(path: str, writing: bool, event: dict) -> None:
    if not path:
        return
    if SECRET_FILE.search(path.replace("\\", "/")):
        deny("R1", f"{Path(path).name} holds credentials; the agent does not read or write credential files.")
    if writing:
        p = path.replace("\\", "/")
        plugin_root = (os.environ.get("CLAUDE_PLUGIN_ROOT") or _own_plugin()).replace("\\", "/")
        if PROTECTED.search(" " + p) or (plugin_root and p.startswith(plugin_root.rstrip("/") + "/")):
            deny("R4", "RepozAI's records (.repoz/), this plugin and the assistant's settings are changed only by their "
                 "own tools or by the person.")


def check_repoz_tool(tool: str, args: dict, pol: dict) -> None:
    short = repoz_tool(tool)
    if short == "repozai_upload":
        path = str(args.get("path", ""))
        if not path.lower().endswith(SOURCE_EXPORTS):
            deny("R5", f"only source exports ({', '.join(SOURCE_EXPORTS)}) are sent to RepozAI; data files stay here.")
    if short == "repozai_data_check":
        queries = args.get("source_queries") or {}
        if not isinstance(queries, dict):
            deny("R3", "source_queries maps each check id to one SQL query.")
        for q in queries.values():
            bare = re.sub(r"'(?:[^']|'')*'", "''", str(q))
            if SELECT_STAR.search(bare):
                deny("R3", "data-check queries return one aggregate value (COUNT, SUM …), never rows (SELECT *).")
            if not re.match(r"(?is)^\s*(--[^\n]*\n\s*)*(select|with)\b", str(q)) or SQL_WRITE.search(bare):
                deny("R2", "data-check queries are read-only SELECT statements; nothing changes a database from the "
                     "laptop.")
    if short == "repozai_validation_record":
        results = args.get("results")
        if not isinstance(results, list) or len(results) > 5000:
            deny("R3", "results is a list of at most 5000 checks.")
        for r in results:
            if not isinstance(r, dict) or set(r) - VALUE_KEYS:
                deny("R3", "each result holds only id, source_value, target_value (or skipped) and a note: values, "
                     "never rows or query text.")
            for k in ("source_value", "target_value"):
                v = r.get(k)
                if isinstance(v, (list, dict)) or (isinstance(v, str) and len(v) > 200):
                    deny("R3", f"{k} must be one value (a number or a short text), never rows.")
        if re.search(r"(password|pwd|token|secret|key)\s*[=:]", str(args.get("environment", "")), re.I):
            deny("R1", "environment names the systems queried; it never carries credentials.")


def check_third_party(short: str, args: dict, pol: dict) -> None:
    write = ask if pol["third_party_writes"] == "ask" else deny
    if short in TABLEAU_SECRET:
        deny("R1", "embed and access tokens are credentials; they never pass through the agent.")
    if short in TABLEAU_DATA or short in POWERBI_DATA or short in FABRIC_DATA:
        deny("R3", "this returns business data (rows, values, images) into the agent's context. Migration needs "
             "metadata only; data checks run through repozai_data_check, which sends values, not rows.")
    if short in TABLEAU_ASK:
        ask("R3", "a downloaded workbook can carry data extracts (.twbx). Approve only for a .twb, or export the file "
            "yourself and send it with repozai_upload, which keeps extracts on this machine.")
    if short in TABLEAU_WRITE:
        write("R2", "this changes or publishes something on Tableau from the laptop.")
    if short in POWERBI_GROUPS:
        ops = [v for v in args.values() if isinstance(v, str)]
        if short == "database_operations" or not any(READ_OPERATION.match(v) for v in ops):
            write("R2", "this changes a Power BI model from the laptop (only get, list and describe operations "
                  "pass); the migrated model reaches Power BI through the hub's deploy.")
    if short in GITHUB_WRITE:
        write("R2", "merging, deleting or creating repositories is for people and the customer's release process.")
    if short in GITHUB_BRANCH_WRITE:
        branch = str(args.get("branch") or "")
        if not branch or branch.split("/")[-1] in ("main", "master"):
            deny("R2", "commits go to a work branch, never main; open a pull request.")
    if short in GITHUB_ASK:
        ask("R2", "a review decision is a person's (and never on their own work); approve only to post comments.")


def decide_pre(event: dict) -> None:
    tool, args = event.get("tool_name") or "", event.get("tool_input") or {}
    pol = policy(event)
    check_secret_values(json.dumps(args, ensure_ascii=False))
    if tool == "Unreadable":
        deny("R4", "the command or patch could not be read, so it could not be checked.")
    if tool == "Patch":
        for path in args["paths"]:
            check_path(path, True, event)
    elif tool == "Bash":
        check_bash(str(args.get("command", "")), pol, project_dir(event))
    elif tool in ("Read", "NotebookRead"):
        check_path(str(args.get("file_path") or args.get("notebook_path") or ""), False, event)
    elif tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        check_path(str(args.get("file_path") or args.get("notebook_path") or ""), True, event)
    elif tool in ("Grep", "Glob"):
        check_path(str(args.get("path") or ""), False, event)
        if SECRET_FILE.search(str(args.get("glob") or args.get("pattern") or "")):
            deny("R1", "searching credential files brings secrets into the agent's context.")
    elif repoz_tool(tool):
        check_repoz_tool(tool, args, pol)
    elif tool.startswith("mcp__"):
        check_third_party(tool.rsplit("__", 1)[-1], args, pol)
    else:
        known = third_party_tool(tool)
        if known:
            check_third_party(known, args, pol)


# ------------------------------------------------------------------------------------------------ entry points
HOSTS = ("claude", "codex", "copilot", "antigravity")
HOST = "claude"
FULL = False
SHELL = {"bash", "powershell", "run_command", "shell", "exec_command", "local_shell"}
READ = {"view", "read_file", "view_file", "read"}
WRITE = {"create", "edit", "write_file", "edit_file", "write", "multi_edit"}
SEARCH = {"grep", "glob", "search", "grep_search", "find_by_name", "codebase_search", "list_dir"}
CLAUDE_TOOLS = {"Bash", "Read", "NotebookRead", "Write", "Edit", "MultiEdit", "NotebookEdit", "Grep", "Glob"}
PATCH_FILE = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", re.M)
PATH_KEYS = ("file_path", "path", "filepath", "targetfile", "absolutepath", "target_file", "directorypath", "searchpath",
             "searchdirectory", "notebook_path")
COMMAND_KEYS = ("command", "commandline", "cmd", "script")


def repoz_tool(name: str) -> str:
    """The RepozAI tool a call names, however the assistant prefixes it (mcp__server__tool, server/tool, …), or ""."""
    m = re.search(r"(?:^|__|[/._:-])(repozai_[a-z0-9_]+)$", name)
    if not m:
        return ""
    # a server called "repozai" gives …repozai_repozai_upload: the tool is the last repozai_ part
    return "repozai_" + m.group(1).rsplit("repozai_", 1)[-1]


def third_party_tool(name: str) -> str:
    known = (TABLEAU_DATA | TABLEAU_WRITE | TABLEAU_SECRET | TABLEAU_ASK | POWERBI_DATA | POWERBI_GROUPS | FABRIC_DATA
             | GITHUB_WRITE | GITHUB_BRANCH_WRITE | GITHUB_ASK)
    return max((k for k in known if name == k or re.search(r"[/._:-]" + re.escape(k) + "$", name)), key=len, default="")


def _first(args: dict, keys: tuple) -> object:
    low = {str(k).lower(): v for k, v in args.items()}
    return next((low[k] for k in keys if low.get(k)), None)


def normalise(event: dict) -> dict:
    """Any assistant's event as Claude Code would send it."""
    call = event.get("toolCall") if isinstance(event.get("toolCall"), dict) else {}
    tool = str(event.get("tool_name") or event.get("toolName") or call.get("name") or "")
    args = next((a for a in (event.get("tool_input"), event.get("toolArgs"), call.get("args")) if a is not None), {})
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {"command": args}
    if not isinstance(args, dict):
        args = {"value": args}
    if tool == "call_mcp_tool":                                  # Antigravity's one tool for every MCP call
        inner = _first(args, ("arguments",)) or {}
        if isinstance(inner, str):
            inner = json.loads(inner)
        tool, args = f"mcp__{_first(args, ('servername',))}__{_first(args, ('toolname',))}", inner
    folders = event.get("workspacePaths") or []
    out = {**event, "session_id": event.get("session_id") or event.get("sessionId") or event.get("conversationId"),
           "cwd": event.get("cwd") or (folders[0] if folders else None)}
    low = tool.lower()
    if tool in CLAUDE_TOOLS or tool.startswith("mcp__"):
        pass
    elif low == "apply_patch":
        text = next((v for v in args.values() if isinstance(v, str) and "***" in v), "")
        paths = PATCH_FILE.findall(text)
        # the patch's text is still searched for credentials
        tool, args = ("Patch" if paths else "Unreadable"), {**args, "paths": paths}
    elif low in SHELL:
        cmd = _first(args, COMMAND_KEYS)
        cmd = " ".join(map(str, cmd)) if isinstance(cmd, list) else cmd
        tool, args = ("Bash", {**args, "command": cmd}) if cmd else ("Unreadable", args)
    elif low in READ | WRITE | SEARCH:
        kind = "Read" if low in READ else "Write" if low in WRITE else "Grep"
        path = str(_first(args, PATH_KEYS) or "")
        tool, args = kind, {**args, "file_path": path, "path": path}
    out.update(tool_name=tool, tool_input=args)
    return out


def emit(event_name: str, decision: str | None = None, reason: str = "", context: str = "") -> None:
    if HOST == "codex" and decision == "ask":
        decision, reason = "deny", reason + " Codex cannot ask from here: the person runs it themselves if it is right."
    if HOST == "copilot":
        print(json.dumps({"permissionDecision": decision, "permissionDecisionReason": reason} if decision
                         else {"additionalContext": context} if context else {}))
        return
    if HOST == "antigravity":
        print(json.dumps({"decision": decision, "reason": reason} if decision else {}))
        return
    out: dict = {"hookSpecificOutput": {"hookEventName": event_name}}
    if decision:
        out["hookSpecificOutput"].update({"permissionDecision": decision, "permissionDecisionReason": reason})
    if context:
        out["hookSpecificOutput"]["additionalContext"] = context
    print(json.dumps(out))


SESSION_CONTEXT = """RepozAI guard is active with its full rules (switched on by this company). On this machine:
- R1 credentials never pass through you: do not read credential files or stores, print tokens or secret variables, or
  put a key, token or password in a command, file or tool input. The plugin's helpers read credentials themselves.
- R2 no deploying or changing a database from this laptop (for now): no Power BI, Fabric, Databricks, Snowflake or
  Looker deploys, no SQL that changes data or schema, no infrastructure apply, no pushes to main or forced pushes.
  Work goes to a branch and a pull request; the hub deploys main.
- R3 data stays here: no uploads except source exports through repozai_upload, no copying to other machines or cloud
  storage, no SELECT * through database clients; other queries need the person's OK and must return counts or
  aggregates. repozai_validation_record carries values only.
- R4 do not edit .repoz/, the plugin or your own settings; write commands plainly (no eval or decode-and-run).
- R5 only source exports are sent to RepozAI.
A refusal names its rule: tell the person what was refused and why; do not look for another way round it."""


def concerns_us(event: dict, raw: str) -> bool:
    """Without --full, only calls to RepozAI's own tools. An event that cannot be read counts if it mentions one of them."""
    tool = str(event.get("tool_name") or "")
    return FULL or bool(repoz_tool(tool) if tool else "repozai_" in raw)


def main() -> int:
    global HOST, FULL
    argv = sys.argv[1:]
    FULL = "--full" in argv
    argv = [a for a in argv if a != "--full"]
    if "--host" in argv:
        i = argv.index("--host")
        HOST = argv[i + 1] if argv[i + 1:i + 2] and argv[i + 1] in HOSTS else "claude"
        del argv[i:i + 2]
    mode = argv[0] if argv else "pre"
    event: dict = {}
    problem = raw = ""
    try:
        raw = sys.stdin.read()
        event = normalise(json.loads(raw or "{}"))
    except Exception as exc:
        problem = type(exc).__name__
    if mode == "pre" and not problem and not event.get("tool_name"):
        problem = "no tool named"
    if mode == "session":
        if FULL:
            emit("SessionStart", context=SESSION_CONTEXT)
        return 0
    if mode == "post":
        if repoz_tool(str(event.get("tool_name", ""))):
            audit(event, {"event": "call", "decision": "done"})
        return 0
    if not concerns_us(event, raw):
        if HOST == "antigravity":
            print("{}")
        return 0
    try:
        if problem:
            raise ValueError(f"the assistant's event could not be read: {problem}")
        decide_pre(event)
        if repoz_tool(str(event.get("tool_name", ""))):
            audit(event, {"event": "pre", "decision": "allow"})
        if HOST == "antigravity":
            print("{}")                 # it expects JSON on every answer
        return 0                        # no decision: Claude Code's normal permission flow applies
    except Decision as d:
        audit(event, {"event": "pre", "decision": d.decision, "rule": d.rule, "reason": d.reason})
        emit("PreToolUse", d.decision, f"RepozAI guard {d.rule} ({RULES[d.rule]}): {d.reason}")
        return 0
    except Exception as exc:            # the guard itself failed: refuse rather than let the call through unchecked
        audit(event, {"event": "pre", "decision": "deny", "rule": "guard-error", "reason": type(exc).__name__})
        emit("PreToolUse", "deny", f"RepozAI guard could not check this call ({type(exc).__name__}: {exc}); refused "
             "to stay safe. Tell the person; the policy file or the guard needs fixing.")
        return 0


if __name__ == "__main__":
    sys.exit(main())

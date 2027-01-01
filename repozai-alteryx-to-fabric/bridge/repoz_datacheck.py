#!/usr/bin/env python3
"""RepozAI data check (gate G4): the plugin helper that validates a migrated item against real data, on the developer's
machine, with the developer's own access. Data validation runs only here, never in the hub or a worker.

    1. ask the hub (or, with no hub, the local engine) for the item's checks: a DAX query per check for the deployed
       dev model, and what the matching source query must compute;
    2. run each target query on the deployed model and each source query (written by the coding agent from the
       workbook's sources) on the source database, through the person's own connection profile;
    3. send the hub the two values per check, nothing else; the hub compares them, records the evidence under the
       person's name and moves the item on (or to a person when anything differs).

What never happens: rows never leave the database client (a query must return one value, or the check is skipped);
no query changes anything (one SELECT/WITH statement; a read-only connection where the client allows it); the
connection profile, passwords and tokens never reach the coding agent or the hub (the profile names how to connect,
and the person's own tools hold the secrets: .pgpass, an ODBC DSN, `az login`, a keychain).

Connection profiles: REPOZ_CONNECTIONS or ~/.repoz/connections.json (outside the project; the plugin's guard refuses
the agent any access to it, rule R1). Written by the person:

    {"profiles": {"dev": {
        "source": {"kind": "command", "argv": ["psql", "-h", "pg-dev", "-d", "sales", "-Atq", "-v", "ON_ERROR_STOP=1",
                                                "-f", "-"], "env": {"PGOPTIONS": "-c default_transaction_read_only=on"}},
        "target": {"kind": "powerbi", "workspace_id": "<guid>", "dataset_id": "<guid>"}}}}

    kinds  sqlite   {"path": "..."}                       opened read-only
           command  {"argv": [...], "env": {}, "timeout"}  the query on standard input, one value on standard output
                                                          (env: settings such as read-only mode, never secrets)
           powerbi  {"workspace_id", "dataset_id",        Power BI executeQueries REST API (to verify against a live
                     "token_command": [...]}              tenant); token from `az account get-access-token` by default

Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

MAX_VALUE = 200
WRITE_WORDS = re.compile(r"\b(insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|copy|put|call|exec|"
                         r"execute|attach|detach|pragma|vacuum|set|use|lock|unload|load|into)\b", re.I)
POWERBI_TOKEN = ["az", "account", "get-access-token", "--resource", "https://analysis.windows.net/powerbi/api",
                 "--query", "accessToken", "-o", "tsv"]


class CheckError(Exception):
    """A check that could not produce one value: reported as skipped, with the reason (never the data)."""


# ------------------------------------------------------------------------------------------------ profiles
def profiles_path() -> Path:
    return Path(os.environ.get("REPOZ_CONNECTIONS") or Path.home() / ".repoz" / "connections.json")


def load_profiles_names() -> list[str]:
    """The profiles' names only (for the set-up check); nothing else in the file is read out."""
    path = profiles_path()
    if not path.is_file():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")).get("profiles", {}))


def load_profile(name: str) -> dict[str, Any]:
    path = profiles_path()
    if not path.is_file():
        raise CheckError(f"No connection profiles yet. The person (not the assistant) writes {path}; see the plugin "
                         "README, 'Data check'.")
    profiles = json.loads(path.read_text(encoding="utf-8")).get("profiles", {})
    if name not in profiles:
        raise CheckError(f"No profile {name!r} in {path} (profiles: {', '.join(sorted(profiles)) or 'none'}).")
    prof = profiles[name]
    for side in ("source", "target"):
        if not isinstance(prof.get(side), dict) or prof[side].get("kind") not in RUNNERS:
            raise CheckError(f"Profile {name!r} needs a {side} with kind one of {', '.join(RUNNERS)}.")
    return prof


def describe(prof: dict[str, Any], name: str) -> str:
    """What the evidence says was compared: kinds and ids, never paths with user names, hosts' secrets or commands."""
    def side(s: dict[str, Any]) -> str:
        if s["kind"] == "powerbi":
            return f"powerbi dataset {s.get('dataset_id', '?')}"
        if s["kind"] == "command":
            return f"{Path(str(s.get('argv', ['?'])[0])).name}"
        return s["kind"]
    return f"profile {name}: {side(prof['source'])} vs {side(prof['target'])}"[:200]


# ------------------------------------------------------------------------------------------------ query rules
def read_only_sql(sql: str) -> str:
    """One SELECT (or WITH … SELECT) statement that returns one value. Refused otherwise, before anything runs."""
    q = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql or "", flags=re.S).strip().rstrip(";").strip()
    if not q:
        raise CheckError("no source query")
    if ";" in re.sub(r"'(?:[^']|'')*'", "''", q):
        raise CheckError("one statement only")
    if not re.match(r"(?is)^(select|with)\b", q):
        raise CheckError("source queries start with SELECT or WITH")
    bare = re.sub(r"'(?:[^']|'')*'|\"[^\"]*\"|\[[^\]]*\]", "''", q)
    if WRITE_WORDS.search(bare):
        raise CheckError(f"read-only queries only ({WRITE_WORDS.search(bare).group(0).upper()} is not allowed)")
    if re.search(r"(?i)\bselect\s+(distinct\s+)?(top\s+\d+\s+)?\*", bare):
        raise CheckError("SELECT * returns rows; return one aggregate value (COUNT, SUM …)")
    return q


def one_value(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value).strip()
    if len(text) > MAX_VALUE:
        raise CheckError("the query returned a long value, not an aggregate")
    try:
        return int(text) if re.fullmatch(r"-?\d+", text) else float(text)
    except ValueError:
        return text


# ------------------------------------------------------------------------------------------------ runners
def run_sqlite(spec: dict[str, Any], query: str, language: str) -> Any:
    if language != "SQL":
        raise CheckError(f"a sqlite connection runs SQL, not {language}")
    path = Path(os.path.expanduser(spec["path"])).resolve()
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
        rows = db.execute(read_only_sql(query)).fetchmany(2)
    if len(rows) != 1 or len(rows[0]) != 1:
        raise CheckError("the query must return exactly one row with one value")
    return one_value(rows[0][0])


def run_command(spec: dict[str, Any], query: str, language: str) -> Any:
    if language == "SQL":
        query = read_only_sql(query)
    argv = [os.path.expanduser(a) for a in spec.get("argv", [])]
    if not argv:
        raise CheckError("the command profile has no argv")
    try:
        r = subprocess.run(argv, input=query, capture_output=True, text=True, timeout=int(spec.get("timeout", 120)),
                           env={**os.environ, **{str(k): str(v) for k, v in (spec.get("env") or {}).items()}})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(f"{Path(argv[0]).name} did not run ({type(exc).__name__})") from None
    if r.returncode != 0:
        raise CheckError(f"{Path(argv[0]).name} failed (exit {r.returncode})")    # stderr may echo data: not kept
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    if len(lines) != 1:
        raise CheckError(f"the query must print exactly one value ({len(lines)} lines came back; nothing was kept)")
    return one_value(lines[0])


def run_powerbi(spec: dict[str, Any], query: str, language: str) -> Any:
    if language != "DAX":
        raise CheckError(f"a Power BI connection runs DAX, not {language}")
    if not re.match(r"(?is)^\s*evaluate\s+row\s*\(", query):
        raise CheckError("Power BI checks are single-value EVALUATE ROW(...) queries")
    try:
        tok = subprocess.run(spec.get("token_command") or POWERBI_TOKEN, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise CheckError("could not get a Power BI token with the person's own sign-in (az login)") from None
    token = tok.stdout.strip()
    if tok.returncode != 0 or not token:
        raise CheckError("could not get a Power BI token with the person's own sign-in (az login)")
    base = os.environ.get("REPOZ_POWERBI_API", "https://api.powerbi.com/v1.0/myorg").rstrip("/")
    url = f"{base}/groups/{spec['workspace_id']}/datasets/{spec['dataset_id']}/executeQueries"
    body = json.dumps({"queries": [{"query": query}], "serializerSettings": {"includeNulls": True}}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=int(spec.get("timeout", 120))) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise CheckError(f"Power BI refused the query (HTTP {exc.code})") from None
    except (OSError, ValueError) as exc:
        raise CheckError(f"Power BI did not answer ({type(exc).__name__})") from None
    rows = (((data.get("results") or [{}])[0].get("tables") or [{}])[0]).get("rows") or []
    if len(rows) != 1 or len(rows[0]) != 1:
        raise CheckError("the DAX query must return exactly one row with one value")
    return one_value(next(iter(rows[0].values())))


RUNNERS = {"sqlite": run_sqlite, "command": run_command, "powerbi": run_powerbi}


# ------------------------------------------------------------------------------------------------ the hub
class HubClient:
    """The hub over HTTP (REPOZ_TOOLS_URL, the person's key), or the local engine with no hub (REPOZ_HUB_MODE=local:
    REPOZ_ENGINE_PYTHON -m repoz_hub.local, in the project folder)."""

    def __init__(self) -> None:
        self.local = os.environ.get("REPOZ_HUB_MODE", "").lower() == "local"
        self.url = os.environ.get("REPOZ_TOOLS_URL", "http://127.0.0.1:8450").rstrip("/")

    def _http(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        req = urllib.request.Request(self.url + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        import repoz_bridge                      # beside this file; imported here because it imports this module

        for name, value in repoz_bridge.auth_header(self.url).items():
            req.add_header(name, value)
        req.add_header("Content-Type", "application/json")
        try:
            with repoz_bridge.OPENER.open(req, timeout=300) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            try:
                return json.loads(exc.read())
            except ValueError:
                return {"ok": False, "summary": f"The hub refused ({exc.code})."}
        except OSError as exc:
            return {"ok": False, "summary": f"The hub is not reachable at {self.url}: {exc}"}

    def _engine(self, *args: str, stdin: dict | None = None) -> dict[str, Any]:
        python = os.environ.get("REPOZ_ENGINE_PYTHON", "python3")
        cwd = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        r = subprocess.run([python, "-m", "repoz_hub.local", *args], cwd=cwd, capture_output=True, text=True,
                           input=json.dumps(stdin) if stdin is not None else None, timeout=600)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"ok": False, "summary": "The local engine did not answer (is REPOZ_ENGINE_PYTHON set to the "
                                            "engine's Python?)."}

    def plan(self, item_id: str) -> dict[str, Any]:
        if self.local:
            return self._engine("plan", item_id)
        return self._http("GET", f"/hub/items/{item_id}/validation-plan")

    def record(self, item_id: str, results: list[dict], environment: str) -> dict[str, Any]:
        body = {"results": results, "environment": environment}
        if self.local:
            return self._engine("record", item_id, stdin=body)
        return self._http("POST", f"/hub/items/{item_id}/validation", body)


# ------------------------------------------------------------------------------------------------ the check
def data_check(item_id: str, source_queries: dict[str, str] | None = None, profile: str = "dev",
               send: bool = True) -> dict[str, Any]:
    """Run an item's data checks with the person's own access and send the values to the hub."""
    if not re.fullmatch(r"it_[0-9a-f]{16}", item_id or ""):
        return {"ok": False, "summary": f"Not a work item id: {item_id!r}"}
    source_queries = source_queries or {}
    try:
        prof = load_profile(profile)
    except (CheckError, ValueError) as exc:
        return {"ok": False, "summary": str(exc)}
    client = HubClient()
    plan = client.plan(item_id)
    if not plan.get("ok"):
        return {"ok": False, "summary": f"No checks: {plan.get('summary')}"}
    checks = plan["result"]["checks"]
    unknown = sorted(set(source_queries) - {c["id"] for c in checks})
    if unknown:
        return {"ok": False, "summary": f"Source queries for checks the item does not have: {', '.join(unknown)}."}
    results, table = [], []
    for ch in checks:
        row: dict[str, Any] = {"id": ch["id"]}
        try:
            row["target_value"] = RUNNERS[prof["target"]["kind"]](prof["target"], ch["target"]["query"],
                                                                   ch["target"]["language"])
            if ch["id"] not in source_queries:
                raise CheckError("no source query given for this check")
            row["source_value"] = RUNNERS[prof["source"]["kind"]](prof["source"], source_queries[ch["id"]], "SQL")
        except CheckError as exc:
            row = {"id": ch["id"], "skipped": str(exc)[:MAX_VALUE]}
        except (sqlite3.Error, KeyError, TypeError) as exc:
            row = {"id": ch["id"], "skipped": f"{type(exc).__name__}: {str(exc)[:120]}"}
        results.append(row)
        table.append({"check": ch["id"], **{k: v for k, v in row.items() if k != "id"}})
    if not send:
        return {"ok": True, "summary": f"Ran {len(results)} check(s); nothing sent (send=false).", "results": table}
    answer = client.record(item_id, results, describe(prof, profile))
    skipped = sum(1 for r in results if "skipped" in r)
    return {"ok": bool(answer.get("ok")),
            "summary": f"{len(results)} check(s) run with profile {profile!r}" +
                       (f", {skipped} skipped" if skipped else "") + f". Hub: {answer.get('summary')}",
            "results": table, "hub": answer.get("result")}


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("item_id")
    ap.add_argument("--queries", help="a JSON file: {check id: source SQL}")
    ap.add_argument("--profile", default="dev")
    ap.add_argument("--dry-run", action="store_true", help="run the checks but send nothing")
    a = ap.parse_args()
    queries = json.loads(Path(a.queries).read_text(encoding="utf-8")) if a.queries else {}
    print(json.dumps(data_check(a.item_id, queries, a.profile, send=not a.dry_run), indent=1, default=str))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""RepozAI Local Bridge: a small MCP server (stdio) that runs on the developer's machine, beside their assistant.

Why it exists: RepozAI's tools run on RepozAI's servers and cannot read the developer's files, and large
files must not travel through the model. The bridge moves files by handle:

  repozai_upload(path)              a Tableau workbook or data source → RepozAI, metadata only → an artifact id (a_…);
                                  also an ETL file: Alteryx workflows (.yxmd, .yxzp) or a PowerCenter export (.xml),
                                  or a .zip of them: only the workflow / export XML and parameter files are sent
  repozai_download(artifact_id)     a finished project → the developer's folder (unzipped)
  repozai_status()                  which RepozAI servers it reaches, and the versions they report
  repozai_data_check(item_id, …)    gate G4: the item's data checks with the person's own access (repoz_datacheck.py);
                                  only the values go to the hub

What it never does: upload anything but Tableau files (.twb, .twbx, .tds, .tdsx) and the ETL files above; upload data
extracts, images, data files or other contents of a packaged file (only the workbook, workflow or export XML and
parameter files leave the machine); upload credentials stored in them (password and username attributes, PWD=/UID=
in connection strings and password lines in parameter files are removed, and the answer says how many); overwrite
a folder unless asked.

It holds no RepozAI intellectual property, so it ships as readable code. Standard library only: no installs.

No-hub mode (REPOZ_HUB_MODE=local): uploads go into the local engine's store (REPOZ_ENGINE_PYTHON -m
repoz_hub.local), downloads come from it; nothing leaves the machine.

Settings (environment): REPOZ_TOOLS_URL (default http://127.0.0.1:8450), REPOZ_KNOWLEDGE_URL (default
http://127.0.0.1:8440), REPOZ_API_KEY (sent as a bearer token when set).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

VERSION = "0.13.2"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repoz_datacheck  # noqa: E402  (beside this file in the plugin)
TABLEAU = {".twb": None, ".tds": None, ".twbx": ".twb", ".tdsx": ".tds"}
CREDENTIALS = re.compile(r"""\s(password|username)\s*=\s*(['"])(.*?)\2""", re.I | re.S)
# In a <connection …> tag: attributes that hold a secret, and secrets inside a connection string (ODBC extras).
CONNECTION = re.compile(r"""<(?:[\w.-]+:)?connection\b(?:[^>"']|"[^"]*"|'[^']*')*>""", re.I)
SECRET_ATTR = re.compile(r"""\s(?:[\w:.-]*(?:password|passwd|secret|token|api-?key|private-?key)[\w:.-]*|username)\s*=\s*(?:"[^"]*"|'[^']*')""", re.I)
SECRET_PAIR = re.compile(r"""\b(pwd|password|uid|user id|accesstoken|access_token|client_?secret|token)\s*=\s*(?:&quot;(?:(?!&quot;)[^<>"'])*&quot;|\{[^}"'<]*\}|(?:&(?:amp|lt|gt|apos|#\d+);|[^;"'<>&])+)""", re.I)
TABLEAU_ROOT = re.compile(r"<(?:workbook|datasource)[\s/>]")
HIDDEN = re.compile("[\u200b\u2060\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")    # characters that do not show on screen
# ETL uploads (Alteryx → Fabric, PowerCenter → Databricks): the XML and parameter files only.
ETL_SINGLE = {".yxmd", ".yxwz", ".xml"}
ETL_ZIPS = {".yxzp", ".zip"}
ETL_KEEP = {".yxmd", ".yxwz", ".yxmc", ".xml", ".par", ".prm"}
# A password in a connection string (PWD=…; Password=…), an XML element or attribute, or a parameter file line.
ETL_SECRETS = [
    re.compile(r"(?i)\b(pwd|password|uid|user id)\s*=\s*[^;|\"'<\s][^;|\"'<\r\n]*"),
    re.compile(r"(?i)(<(\w*password\w*)>)[^<]*(</\2>)"),
    re.compile(r"""(?i)(\s\w*password\w*\s*=\s*)(['"])(.*?)\2""", re.S),
    re.compile(r"(?im)^(\s*\$*\w*(?:passw|pwd)\w*\s*=).*$"),
]
MAX_BYTES = 50 * 1024 * 1024
MAX_ANSWER = 200 * 1024 * 1024          # the largest answer or download taken from a server
MAX_UNPACKED = 500 * 1024 * 1024        # a downloaded project, unzipped
SAVED_TYPES = {".zip", ".md", ".pdf", ".json", ".csv", ".html", ".txt", ".twb", ".tds", ".xml", ".yxmd"}   # what a result can be
# A plugin is for one migration: the connector is started with its name and takes only that migration's files.
SCOPES = {
    "tableau-powerbi": {"files": set(TABLEAU), "label": "Tableau to Power BI", "skill": "repozai-tableau-to-powerbi",
                        "upload": "Send a Tableau workbook (.twb, .twbx) or data source (.tds, .tdsx) from this machine to RepozAI "
                                  "and get its artifact id for repozai_tableau_inspect. Only the XML is sent: data extracts and "
                                  "images stay here, and stored credentials are removed. A path may be relative to the project "
                                  "folder."},
    "alteryx-fabric": {"files": {".yxmd", ".yxwz", ".yxzp", ".zip"}, "label": "Alteryx to Microsoft Fabric",
                       "skill": "repozai-alteryx-to-fabric",
                       "upload": "Send an Alteryx workflow (.yxmd, .yxzp, or a .zip of them) from this machine to RepozAI and get its "
                                 "artifact id for repozai_etl_migrate. Only the workflow XML is sent: data files stay here, and "
                                 "stored credentials are removed. A path may be relative to the project folder."},
    "informatica-databricks": {"files": {".xml", ".zip"}, "label": "Informatica PowerCenter to Databricks",
                               "skill": "repozai-informatica-to-databricks",
                               "upload": "Send a PowerCenter repository export (.xml, or a .zip of them) from this machine to RepozAI "
                                         "and get its artifact id for repozai_etl_migrate. Only the XML and parameter files are sent: "
                                         "data files stay here, and stored credentials are removed. A path may be relative to the "
                                         "project folder."},
}
SCOPE = ""                      # set by the connector; "" takes every kind of file


def repoz_home() -> Path:
    return Path(os.path.expanduser(os.environ.get("REPOZ_HOME") or "~/.repoz"))


def _env(name: str) -> str:
    """A setting, or "" when it is unset or an assistant passed its placeholder on unfilled ("${NAME}")."""
    value = os.environ.get(name, "").strip()
    return "" if value.startswith("${") else value


def address_problem(url: str) -> str:
    """Why this is not an address a key may be sent to, or ""."""
    u = urllib.parse.urlparse(url)
    if u.scheme == "https" and u.hostname and not u.username:
        return ""
    if u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"):
        return ""
    return "The RepozAI address must start with https:// (http:// only for this machine)."


def load_client() -> None:
    """The person's own set-up (repoz_connect.py setup), for assistants that pass no environment on: the address from
    ~/.repoz/client.json and the key from ~/.repoz/client.key. The environment wins. The saved key belongs to the
    saved address: if a project or a setting names another one, the key is not used there."""
    for name in ("REPOZ_TOOLS_URL", "REPOZ_KNOWLEDGE_URL", "REPOZ_API_KEY", "CLAUDE_PROJECT_DIR"):
        if name in os.environ and not _env(name):
            del os.environ[name]
    home = repoz_home()
    try:
        saved = str(json.loads((home / "client.json").read_text(encoding="utf-8"))["url"]).rstrip("/")
    except (OSError, ValueError, KeyError, TypeError):
        return
    if _env("REPOZ_TOOLS_URL").rstrip("/") not in ("", saved):
        return
    os.environ["REPOZ_TOOLS_URL"] = saved
    os.environ.setdefault("REPOZ_KNOWLEDGE_URL", saved + "/knowledge")
    if _env("REPOZ_API_KEY"):
        return
    key = home / "client.key"
    try:
        if os.name == "posix" and key.stat().st_mode & 0o077:
            os.environ["REPOZ_KEY_PROBLEM"] = f"{key} can be read by other people on this machine: run chmod 600 on it."
            return
        os.environ["REPOZ_API_KEY"] = key.read_text(encoding="utf-8").strip()
    except OSError:
        pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address, so none is followed."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def auth_header(url: str) -> dict[str, str]:
    """The key, only for a RepozAI address over an encrypted connection (or this machine)."""
    key = _env("REPOZ_API_KEY")
    known = {urllib.parse.urlparse(u).netloc for u in (_tools_url(), _knowledge_url())}
    if key and not address_problem(url) and urllib.parse.urlparse(url).netloc in known:
        return {"Authorization": f"Bearer {key}"}
    return {}


HOSTED = "https://mcp.repoz.ai"      # RepozAI's own server, where anyone can sign in


def by_link() -> bool:
    """Whether this plugin offers sign-in by link: a person's own account is for Tableau to Power BI."""
    return SCOPE in ("", "tableau-powerbi") and not _public()


def nobody() -> str:
    """What to do when nobody is signed in."""
    if not by_link():
        return ("No RepozAI key is saved on this computer. The person saves it once in their own terminal: "
                f"{setup_command()} --key. A key: contact@repoz.ai. Never paste a key into the chat.")
    return "Nobody is signed in. Call repozai_sign_in and show the person its link: they sign in or make a free account in the browser."


def configured() -> bool:
    """Whether this computer was ever told where RepozAI is, or given a key. Until then nothing is contacted."""
    return bool(_env("REPOZ_TOOLS_URL") or _env("REPOZ_API_KEY") or _env("REPOZ_KEY_PROBLEM"))


def sign_in_address() -> str:
    """Where a person signs in: the address they or their project chose, or RepozAI's own server."""
    return (_env("REPOZ_TOOLS_URL") or HOSTED).rstrip("/")


def _tools_url() -> str:
    return os.environ.get("REPOZ_TOOLS_URL", "http://127.0.0.1:8450").rstrip("/")


def _knowledge_url() -> str:
    return os.environ.get("REPOZ_KNOWLEDGE_URL", "http://127.0.0.1:8440").rstrip("/")


def _public() -> bool:
    """A public RepozAI plugin (one per migration, free key from repoz.ai): no guard, no hub, a key per person."""
    return os.environ.get("REPOZ_BRIDGE_PROFILE", "").strip().lower() == "public"


def _plugin_ref() -> str:
    return os.environ.get("REPOZ_PLUGIN_REF", "").strip() or "<plugin>@RepozAI"


def setup_command() -> str:
    """What the person types in their own terminal to sign in there (with --key: to save an address and key)."""
    return f"{'python' if os.name == 'nt' else 'python3'} \"{Path(__file__).resolve().with_name('repoz_connect.py')}\" setup"


def _refused(what: str, status: int, body: bytes) -> dict[str, Any]:
    """A refusal from the server, in words the person can act on."""
    text = body[:300].decode("utf-8", "replace")
    if status == 401 and by_link():
        return {"ok": False, "summary": f"{what} refused: nobody is signed in on this computer, or the sign-in has ended, so nothing was "
                                        "sent on. Trying again will not help. Call repozai_sign_in and show the person its link."}
    if status == 401 and not _public():
        return {"ok": False, "summary": f"{what} refused: the RepozAI key is missing or not valid, so nothing was sent on. Trying "
                                        f"again will not help. The person saves their key in their own terminal: "
                                        f"{setup_command()} --key - then restarts the assistant. A new key: contact@repoz.ai. "
                                        "Never paste a key into the chat."}
    if status == 401:
        return {"ok": False, "summary": f"{what} refused: the RepozAI key is missing or not valid. Get a free key at "
                                        f"https://repoz.ai (Try for free), then add it with /plugin configure "
                                        f"{_plugin_ref()}. Never paste a key into the chat."}
    if status in (402, 429):
        return {"ok": False, "summary": f"{what} refused ({status}): {text} For more usage, contact contact@repoz.ai."}
    return {"ok": False, "summary": f"{what} refused ({status}): {text}"}


def read_all(r) -> bytes:
    """A server's answer, never more than MAX_ANSWER of it."""
    body = r.read(MAX_ANSWER + 1)
    if len(body) > MAX_ANSWER:
        raise OSError(f"the answer is larger than {MAX_ANSWER // 1048576} MB")
    return body


def _member(z: zipfile.ZipFile, name) -> bytes:
    """One file out of a zip of the person's; a small zip that unpacks to something huge is refused, not unpacked."""
    info = name if isinstance(name, zipfile.ZipInfo) else z.getinfo(name)
    if info.file_size > MAX_BYTES:
        raise ValueError(f"{Path(info.filename).name} inside it is larger than {MAX_BYTES // 1048576} MB")
    return z.read(info)


def _request(url: str, data: bytes | None = None, timeout: int = 120) -> tuple[int, bytes, dict]:
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    for name, value in auth_header(url).items():
        req.add_header(name, value)
    if data is not None:
        req.add_header("Content-Type", "application/octet-stream")
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, read_all(r), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(65536), dict(e.headers or {})


class NeedFullPath(Exception):
    pass


def _base_folder() -> Path:
    """The project folder. Some assistants start this helper in the plugin's own folder or the home folder: a relative
    path would then point at the wrong place, so a full one is asked for."""
    named = _env("CLAUDE_PROJECT_DIR") or _env("REPOZ_PROJECT_DIR")
    if named:
        return Path(named)
    here = Path.cwd().resolve()
    plugin = Path(__file__).resolve().parents[1]
    if here in (Path.home().resolve(), Path(here.anchor)) or ((plugin / "plugin.json").is_file()
                                                             and (here == plugin or plugin in here.parents)):
        raise NeedFullPath("This assistant did not say which folder the project is in: give the full path (for a "
                           "download, the full path of the folder to put it in).")
    return here


def _resolve(path: str) -> Path:
    p = Path(os.path.expanduser(path))
    return p if p.is_absolute() else _base_folder() / p


def tableau_scrub(text: str) -> tuple[str, int]:
    """Tableau XML without stored credentials, and how many were removed."""
    count = 0

    def clean(m: re.Match) -> str:
        nonlocal count
        tag, a = SECRET_ATTR.subn("", m.group(0))
        tag, b = SECRET_PAIR.subn(lambda p: p.group(1) + "=", tag)
        count += a + b
        return tag

    text, n = CREDENTIALS.subn("", CONNECTION.sub(clean, text))
    return text, count + n


def metadata_only(path: Path) -> tuple[str, bytes, dict[str, int]]:
    """The workbook XML to upload, with credentials removed; for a packaged file, only its root XML document."""
    suffix = path.suffix.lower()
    inner = TABLEAU[suffix]
    removed = {"files_left_out": 0, "credentials_removed": 0}
    if inner:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            docs = [n for n in names if n.lower().endswith(inner) and "/" not in n.strip("/")] or \
                   [n for n in names if n.lower().endswith(inner)]
            if not docs:
                raise ValueError(f"no {inner} document inside {path.name}")
            text = _member(z, docs[0]).decode("utf-8")
            removed["files_left_out"] = len(names) - 1
        name = path.stem + inner
    else:
        text = path.read_text(encoding="utf-8")
        name = path.name
    if not TABLEAU_ROOT.search(text[:20000]):       # a file of another kind under a Tableau name never leaves the machine
        raise ValueError("it is not a Tableau workbook or data source, so it was not sent")
    text, n = tableau_scrub(text)
    removed["credentials_removed"] = n
    return name, text.encode("utf-8"), removed


def _etl_scrub(text: str) -> tuple[str, int]:
    total = 0
    for i, rx in enumerate(ETL_SECRETS):
        repl = {0: lambda m: m.group(1) + "=", 1: lambda m: m.group(1) + m.group(3),
                2: lambda m: m.group(1) + m.group(2) + m.group(2), 3: lambda m: m.group(1)}[i]
        text, n = rx.subn(repl, text)
        total += n
    return text, total


def etl_metadata_only(path: Path) -> tuple[str, bytes, dict[str, int], str]:
    """An ETL upload: the workflow / export XML and parameter files only, with stored credentials removed. A zip
    (.yxzp, .zip) is rebuilt holding just those files; data files, macros' assets and anything else stay here.
    Returns (name, bytes, counts, the solution it suits)."""
    removed = {"files_left_out": 0, "credentials_removed": 0}
    if path.suffix.lower() in ETL_SINGLE:
        text, n = _etl_scrub(path.read_text(encoding="utf-8-sig", errors="replace"))
        removed["credentials_removed"] = n
        kind = "alteryx-fabric" if path.suffix.lower() != ".xml" else "informatica-databricks"
        return path.name, text.encode("utf-8"), removed, kind
    buf = io.BytesIO()
    kept: list[str] = []
    with zipfile.ZipFile(path) as z, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
        for info in z.infolist():
            inner = Path(info.filename)
            if info.is_dir():
                continue
            if inner.suffix.lower() not in ETL_KEEP or inner.is_absolute() or ".." in inner.parts:
                removed["files_left_out"] += 1
                continue
            text, n = _etl_scrub(_member(z, info).decode("utf-8-sig", errors="replace"))
            removed["credentials_removed"] += n
            out.writestr(inner.as_posix(), text)
            kept.append(inner.suffix.lower())
    if not kept:
        raise ValueError(f"no workflow (.yxmd) or PowerCenter export (.xml) inside {path.name}")
    kind = "alteryx-fabric" if any(k in (".yxmd", ".yxwz") for k in kept) else "informatica-databricks"
    return path.stem + ".zip", buf.getvalue(), removed, kind


def _upload_etl(p: Path) -> dict[str, Any]:
    if _local():
        return {"ok": False, "summary": "ETL migrations run on RepozAI's tools server; local (no-hub) mode takes Tableau "
                                        "files only."}
    try:
        name, data, removed, kind = etl_metadata_only(p)
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        return {"ok": False, "summary": f"Could not read {p.name}: {exc}"}
    if SCOPE and kind != SCOPE:
        return _other_migration(p)
    if len(data) > MAX_BYTES:
        return {"ok": False, "summary": f"{p.name} is larger than {MAX_BYTES // 1048576} MB of XML."}
    try:
        status, body, _ = _request(f"{_tools_url()}/artifacts?" + urllib.parse.urlencode({"name": name}), data)
    except OSError as exc:
        return {"ok": False, "summary": f"RepozAI's tools server is not reachable at {_tools_url()}: {exc}"}
    if status != 200:
        return _refused("Upload", status, body)
    art = json.loads(body)
    left = f"; {removed['files_left_out']} other file(s) (data, assets) stayed on this machine" if removed["files_left_out"] else ""
    creds = f"; {removed['credentials_removed']} stored credential(s) removed" if removed["credentials_removed"] else ""
    return {"ok": True, "summary": f"Uploaded {name} as {art['id']} ({len(data):,} bytes{left}{creds}). Next: "
                                   f"repozai_etl_migrate(artifact_id='{art['id']}', solution='{kind}').",
            "artifact_id": art["id"], "name": name, "bytes": len(data), "solution": kind, **removed}


def _local() -> bool:
    """No-hub mode: the engine runs on this machine (python -m repoz_hub.local); nothing is sent anywhere."""
    return os.environ.get("REPOZ_HUB_MODE", "").lower() == "local"


def _engine(*args: str) -> dict[str, Any]:
    import subprocess

    r = subprocess.run([os.environ.get("REPOZ_ENGINE_PYTHON", "python3"), "-m", "repoz_hub.local", *args],
                       cwd=str(_base_folder()), capture_output=True, text=True, timeout=600)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"ok": False, "summary": "The local engine did not answer (is REPOZ_ENGINE_PYTHON set to the engine's "
                                        "Python?)."}


def _other_migration(p: Path) -> dict[str, Any]:
    return {"ok": False, "summary": f"This plugin is for {SCOPES[SCOPE]['label']} ({', '.join(sorted(SCOPES[SCOPE]['files']))}); "
                                    f"{p.name} was not sent. Other migrations have their own RepozAI plugins."}


def repozai_upload(path: str) -> dict[str, Any]:
    p = _resolve(path)
    etl = p.suffix.lower() in ETL_SINGLE | ETL_ZIPS
    if p.suffix.lower() not in TABLEAU and not etl:
        return {"ok": False, "summary": f"Only Tableau workbooks and data sources ({', '.join(TABLEAU)}), Alteryx "
                                        "workflows (.yxmd, .yxzp), PowerCenter exports (.xml) or a .zip of them can be "
                                        f"sent to RepozAI; {p.name} was not sent."}
    if SCOPE and p.suffix.lower() not in SCOPES[SCOPE]["files"]:
        return _other_migration(p)
    if not p.is_file():
        return {"ok": False, "summary": f"No file at {p}."}
    if etl:
        return _upload_etl(p)
    if _local():
        out = _engine("put", str(p))
        if out.get("ok"):
            out["summary"] += (f" Next: repozai_intake_register(project_id, artifact_id='{out['artifact_id']}') "
                               "(its repository path is its key), or repozai_tableau_inspect.")
        return out
    try:
        name, data, removed = metadata_only(p)
    except (zipfile.BadZipFile, ValueError, UnicodeDecodeError) as exc:
        return {"ok": False, "summary": f"Could not read {p.name}: {exc}"}
    if len(data) > MAX_BYTES:
        return {"ok": False, "summary": f"{p.name} is larger than {MAX_BYTES // 1048576} MB of workbook XML."}
    try:
        status, body, _ = _request(f"{_tools_url()}/artifacts?" + urllib.parse.urlencode({"name": name}), data)
    except OSError as exc:
        return {"ok": False, "summary": f"RepozAI's tools server is not reachable at {_tools_url()}: {exc}"}
    if status != 200:
        return _refused("Upload", status, body)
    art = json.loads(body)
    left = (f"; {removed['files_left_out']} other file(s) in the package (data extracts, images) stayed on this machine"
            if removed["files_left_out"] else "")
    creds = f"; {removed['credentials_removed']} stored credential(s) removed" if removed["credentials_removed"] else ""
    return {"ok": True, "summary": f"Uploaded {name} as {art['id']} ({len(data):,} bytes of workbook XML{left}{creds}). "
                                   f"Next: repozai_tableau_inspect(artifact_id='{art['id']}').",
            "artifact_id": art["id"], "name": name, "bytes": len(data), **removed}


def repozai_download(artifact_id: str, folder: str = "", overwrite: bool = False) -> dict[str, Any]:
    if not re.fullmatch(r"a_[0-9a-f]{16}", artifact_id or ""):
        return {"ok": False, "summary": f"Not an artifact id: {artifact_id!r}"}
    if _local():
        found = _engine("path", artifact_id)
        if not found.get("ok"):
            return {"ok": False, "summary": f"Not on this machine: {found.get('summary')}"}
        body, name = Path(found["path"]).read_bytes(), Path(found["name"]).name
    else:
        try:
            status, body, headers = _request(f"{_tools_url()}/artifacts/{artifact_id}")
        except OSError as exc:
            return {"ok": False, "summary": f"RepozAI's tools server is not reachable at {_tools_url()}: {exc}"}
        if status != 200:
            return {"ok": False, "summary": f"Download refused ({status})."}
        m = re.search(r'filename="?([^";]+)"?', headers.get("content-disposition",
                                                            headers.get("Content-Disposition", "")))
        name = m.group(1) if m else f"{artifact_id}.zip"
        # The server names the file, so the name is not trusted: no folders, no leading dots, a result's kind of file.
        name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name.replace("\\", "/").rsplit("/", 1)[-1]).rstrip(" .")
        if name.startswith((".", " ")) or Path(name).suffix.lower() not in SAVED_TYPES:
            return {"ok": False, "summary": "Refused: the server named the file in a way a result never is; nothing was saved."}
    base = _resolve(folder) if folder else _base_folder()
    base.mkdir(parents=True, exist_ok=True)
    if not name.lower().endswith(".zip"):
        target = base / name
        if target.exists() and not overwrite:
            return {"ok": False, "summary": f"{target} exists; call again with overwrite=true to replace it."}
        target.write_bytes(body)
        return {"ok": True, "summary": f"Saved {target}.", "path": str(target)}
    dest = base / Path(name).stem
    if dest.exists() and not overwrite:
        return {"ok": False, "summary": f"{dest} exists; call again with overwrite=true to replace its files."}
    root = dest.resolve()
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            return {"ok": False, "summary": f"Refused: the archive is larger than {MAX_UNPACKED // 1048576} MB once unzipped."}
        for info in z.infolist():
            target = (dest / info.filename).resolve()
            if root != target and root not in target.parents:
                return {"ok": False, "summary": f"Refused: the archive tries to write outside {dest} ({info.filename})."}
        z.extractall(dest)
        files = len([i for i in z.infolist() if not i.is_dir()])
    pbip = sorted(dest.glob("*.pbip"))
    return {"ok": True, "summary": f"Unzipped {files} file(s) into {dest}." +
            (f" Open {pbip[0].name} in Power BI Desktop; the documents folder holds the validation report." if pbip else ""),
            "path": str(dest), "files": files, "pbip": str(pbip[0]) if pbip else None}


def repozai_status() -> dict[str, Any]:
    """The set-up check: what this machine reaches and how it is set up, with what to fix. Never shows a key."""
    key = os.environ.get("REPOZ_API_KEY", "").strip()
    key_set = bool(key) and not key.startswith("${")
    out: dict[str, Any] = {"bridge": VERSION, "python": sys.version.split()[0],
                           "mode": "no hub (local engine)" if _local() else "hub", "saved_sign_in": key_set}
    fixes: list[str] = []
    if sys.version_info < (3, 10):
        fixes.append(f"Python 3.10 or later is needed, and only {sys.version.split()[0]} was found: install it from "
                     "https://www.python.org/downloads/, then restart the assistant.")
    guard = Path(__file__).resolve().parent.parent / "hooks" / "hooks.json"
    if _public():
        out["profile"] = "public plugin (free key from repoz.ai)"
    else:
        out["guard"] = "installed" if guard.is_file() else "missing"
        if not guard.is_file():
            fixes.append("The guard hooks are missing from the plugin: reinstall the plugin.")
    try:
        names = sorted(repoz_datacheck.load_profiles_names())
    except Exception:
        names = []
    out["connection_profiles"] = names or "none (needed only for data checks; the person writes them)"
    if _local():
        eng = _engine("path", "a_0000000000000000")
        ready = "No artifact" in str(eng.get("summary", "")) or eng.get("ok")
        out["local_engine"] = "ready" if ready else eng.get("summary")
        if not ready:
            fixes.append("Set REPOZ_ENGINE_PYTHON (and PYTHONPATH until the engine is packaged); see the README.")
    elif not configured() and not _public():
        fixes.append(nobody())
    else:
        out["tools_url"], out["knowledge_url"] = _tools_url(), _knowledge_url()
        # Hosted, both are one server, which has one health page.
        same = _knowledge_url() == _tools_url() + "/knowledge"
        for label, url in (("tools", _tools_url()), ("knowledge", _tools_url() if same else _knowledge_url())):
            try:
                status, body, _ = _request(f"{url}/healthz", timeout=5)
                out[label] = json.loads(body) if status == 200 else {"status": f"HTTP {status}"}
            except (OSError, ValueError) as exc:
                out[label] = {"status": f"not reachable: {exc}"}
            if not (isinstance(out[label], dict) and out[label].get("status") == "ok"):
                fixes.append(f"RepozAI {label} is not reachable at {url}: check REPOZ_TOOLS_URL / REPOZ_KNOWLEDGE_URL "
                             "and the network.")
        if not key_set and _public():
            fixes.append(f"Add your RepozAI key: get a free one at https://repoz.ai (Try for free), then run /plugin "
                         f"configure {_plugin_ref()}. Never paste it into the chat.")
        elif not key_set:
            fixes.append(os.environ.get("REPOZ_KEY_PROBLEM") or
                         nobody())
        else:
            try:
                status, body, _ = _request(f"{_tools_url()}/hub/whoami", timeout=10)
                who = json.loads(body)
                if status == 200:
                    out["signed_in_as"] = {k: who.get(k) for k in ("customer", "user", "role")}
                    if isinstance(who.get("account"), dict):      # a person's own account: the trial's last day, reports left
                        out["signed_in_as"] = {k: who["account"].get(k) for k in (
                            "email", "plan", "trial_ends", "trial_over", "reports_a_day", "reports_left_today")}
                    if not _public():                         # the team hub is extra: a migration works without it
                        out["team_hub"] = "ready" if who.get("ok") else "not set up (only team projects need it)"
                else:
                    out["signed_in_as"] = None
                    fixes.append(_refused("The saved sign-in", status, body)["summary"])
            except (OSError, ValueError) as exc:
                out["signed_in_as"] = f"not checked: {exc}"
    out["ok"] = not fixes
    out["fixes"] = fixes
    out["summary"] = "Set up and ready." if not fixes else f"{len(fixes)} thing(s) to fix: " + " ".join(fixes)
    return out


def repozai_data_check(item_id: str, source_queries: dict | None = None, profile: str = "dev",
                     send: bool = True) -> dict[str, Any]:
    return repoz_datacheck.data_check(item_id, source_queries or {}, profile, send)


# ───────────────────────────────────────────── bulk intake (a whole estate, in steps that can stop and resume) ──
PROJECT_ID = re.compile(r"^p_[0-9a-f]{16}$")
SKIP_DIRS = {".git", ".repoz", "node_modules", "__pycache__"}


def _intake_state(project_id: str) -> Path:
    return repoz_home() / "intake" / f"{project_id}.json"


def _register(project_id: str, artifact_id: str, key: str) -> dict[str, Any]:
    if _local():
        return _engine("register", project_id, artifact_id)          # its repository path is its key
    body = json.dumps({"artifact_id": artifact_id, "logical_key": key}).encode()
    try:
        status, raw, _ = _request(f"{_tools_url()}/hub/projects/{project_id}/intake", body)
    except OSError as exc:
        return {"ok": False, "summary": f"The hub is not reachable at {_tools_url()}: {exc}"}
    try:
        return json.loads(raw)
    except ValueError:
        return {"ok": False, "summary": f"The hub refused ({status})."}


def repozai_intake_folder(project_id: str, folder: str, limit: int = 25) -> dict[str, Any]:
    """The agent's tool: between 1 and 200 files per call (an MCP call must not run for an hour)."""
    try:
        limit = max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        limit = 25
    return intake_folder(project_id, folder, limit)


def intake_folder(project_id: str, folder: str, limit: int = 25) -> dict[str, Any]:
    """Send and register every Tableau export under a folder, `limit` at a time (0: all, for the command line). The
    path inside the folder is each workbook's key (Tableau project folders included). What is done is remembered on
    this machine (~/.repoz/intake/<project>.json): a call carries on where the last stopped, and a file is sent
    again only when its content changed."""
    if not PROJECT_ID.match(project_id or ""):
        return {"ok": False, "summary": "project_id looks like p_ and 16 hex characters (repozai_project_list)."}
    root = _resolve(folder)
    if not root.is_dir():
        return {"ok": False, "summary": f"No folder at {root}."}
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in TABLEAU
                   and not SKIP_DIRS.intersection(p.relative_to(root).parts[:-1]))
    state_file = _intake_state(project_id)
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    done = failed = 0
    problems: list[str] = []
    pending = []
    for f in files:
        key = f.relative_to(root).as_posix()
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        if state.get(key, {}).get("sha256") == digest and state[key].get("status") == "registered":
            continue
        pending.append((f, key, digest))
    for f, key, digest in pending[:limit or None]:
        up = repozai_upload(str(f))
        reg = _register(project_id, up["artifact_id"], key) if up.get("ok") else up
        ok = bool(up.get("ok")) and (reg.get("ok") or (reg.get("result") or {}).get("duplicate") is True
                                     or bool((reg.get("result") or {}).get("artifact")))
        state[key] = {"sha256": digest, "status": "registered" if ok else "failed",
                      "artifact": up.get("artifact_id"), "summary": str(reg.get("summary", ""))[:300]}
        if ok:
            done += 1
        else:
            failed += 1
            problems.append(f"{key}: {str(reg.get('summary', ''))[:200]}")
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, state_file)
        if limit == 0:
            print(f"  {'ok  ' if ok else 'FAIL'} {key}", file=sys.stderr, flush=True)
    registered = sum(1 for k in (f.relative_to(root).as_posix() for f in files)
                     if state.get(k, {}).get("status") == "registered")
    left = len(files) - registered
    summary = (f"{done} registered now, {failed} failed; {registered} of {len(files)} export(s) in {root.name} are "
               f"registered." + (f" {left} left: call again to carry on." if left else " All done: next, "
                                 "repozai_plan_propose."))
    return {"ok": failed == 0, "summary": summary, "registered_now": done, "failed_now": failed,
            "registered": registered, "total": len(files), "left": left, "problems": problems[:20]}


def repozai_board(project_id: str, open_it: bool = True) -> dict[str, Any]:
    """Fetch the project's progress board with the person's key and save it on this machine
    (~/.repoz/boards/<project>.html), then open it in the browser. The key never goes into the browser."""
    if not PROJECT_ID.match(project_id or ""):
        return {"ok": False, "summary": "project_id looks like p_ and 16 hex characters (repozai_project_list)."}
    if _local():
        out = _engine("board", project_id)
        if not out.get("ok"):
            return out
        html = out["html"].encode("utf-8")
    else:
        try:
            status, html, _ = _request(f"{_tools_url()}/hub/projects/{project_id}/board")
        except OSError as exc:
            return {"ok": False, "summary": f"The hub is not reachable at {_tools_url()}: {exc}"}
        if status != 200:
            try:
                return {"ok": False, "summary": json.loads(html).get("summary", f"Refused ({status}).")}
            except ValueError:
                return {"ok": False, "summary": f"The hub refused ({status})."}
    folder = repoz_home() / "boards"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{project_id}.html"
    path.write_bytes(html)
    opened = False
    if open_it:
        import webbrowser

        opened = webbrowser.open(path.as_uri())
    return {"ok": True, "summary": f"Board saved at {path}" + (" and opened in the browser." if opened else "."),
            "path": str(path)}


TOOLS = {
    "repozai_upload": (repozai_upload, "Send a Tableau workbook (.twb, .twbx) or data source (.tds, .tdsx) from this machine "
                     "to RepozAI and get its artifact id for repozai_tableau_inspect; or an ETL file (Alteryx .yxmd/.yxzp, "
                     "PowerCenter export .xml, or a .zip of them) for repozai_etl_migrate. Only the XML (and parameter "
                     "files) is sent: data extracts, data files and images stay here, and stored credentials are "
                     "removed. A path may be relative to the project folder.",
                     {"type": "object", "properties": {"path": {"type": "string", "description": "The file's path"}},
                      "required": ["path"]}),
    "repozai_download": (repozai_download, "Download a finished artifact (the Power BI project zip from repozai_project_get, or a "
                       "report) into the developer's folder; a zip is unzipped into a folder of its name. Never "
                       "overwrites unless overwrite is true.",
                       {"type": "object", "properties": {
                           "artifact_id": {"type": "string"},
                           "folder": {"type": "string", "description": "Where to put it (default: the project folder)"},
                           "overwrite": {"type": "boolean", "default": False}}, "required": ["artifact_id"]}),
    "repozai_data_check": (repozai_data_check, "Gate G4, data validation, on this machine with the person's own access: "
                         "runs the item's checks (from repozai_validation_plan) on the deployed dev model and your "
                         "source queries on the source database, through the person's connection profile, and sends "
                         "the hub only the two values per check; the hub compares them. Write one read-only SQL query "
                         "per check that returns a single aggregate (COUNT, SUM …) with the workbook's filters; never "
                         "SELECT *. You never see or need passwords or the profile file.",
                         {"type": "object", "properties": {
                             "item_id": {"type": "string"},
                             "source_queries": {"type": "object", "additionalProperties": {"type": "string"},
                                                "description": "check id → one SQL query returning one value"},
                             "profile": {"type": "string", "default": "dev",
                                         "description": "the connection profile's name (the person tells you)"},
                             "send": {"type": "boolean", "default": True,
                                      "description": "false: run and show the values, send nothing"}},
                          "required": ["item_id", "source_queries"]}),
    "repozai_intake_folder": (repozai_intake_folder, "Bring a whole folder of Tableau exports into a hub project: each "
                            ".twb/.twbx/.tds/.tdsx under it is sent (workbook XML only, as repozai_upload) and registered, "
                            "with its path in the folder as its key. Works `limit` files per call and remembers what is "
                            "done on this machine: call again until nothing is left. For thousands of files the person "
                            "can run it in a terminal instead: python repoz_bridge.py intake <project_id> <folder>.",
                            {"type": "object", "properties": {
                                "project_id": {"type": "string"},
                                "folder": {"type": "string", "description": "the exports' folder (relative to the "
                                                                            "project folder, or absolute)"},
                                "limit": {"type": "integer", "default": 25, "minimum": 1, "maximum": 200}},
                             "required": ["project_id", "folder"]}),
    "repozai_board": (repozai_board, "The project's progress board: counts, waves, shared models, who holds what, what needs "
                    "a person, and every item with a filter. Saved as a page on this machine and opened in the "
                    "browser; ask again to refresh. Your key never goes into the browser.",
                    {"type": "object", "properties": {
                        "project_id": {"type": "string"},
                        "open_it": {"type": "boolean", "default": True, "description": "open it in the browser"}},
                     "required": ["project_id"]}),
    "repozai_status": (repozai_status, "The set-up check: whether this machine reaches RepozAI (or, with no hub, the local "
                     "engine), who the key signs in as and with which role, whether the guard hooks are installed and "
                     "which data-check profiles exist (names only), with what to fix. Run it first after installing.",
                     {"type": "object", "properties": {}}),
}


def _hints(title: str, read_only: bool = False, destructive: bool = False, outside: bool = True) -> dict[str, Any]:
    return {"title": title, "readOnlyHint": read_only, "destructiveHint": destructive, "openWorldHint": outside}


ANNOTATIONS = {
    "repozai_upload": _hints("Send a source file to RepozAI"),
    "repozai_download": _hints("Save a result in the user's folder", destructive=True),      # overwrite=true replaces files
    "repozai_data_check": _hints("Compare figures with real data"),
    "repozai_intake_folder": _hints("Send a folder of Tableau files to a team project"),
    "repozai_board": _hints("Open the team project's board"),
    "repozai_status": _hints("Check the RepozAI set-up", read_only=True),
}


# ───────────────────────────────────────────── MCP over stdio (JSON-RPC 2.0, one message per line) ──
def handle(msg: dict) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:                                  # a notification (e.g. notifications/initialized)
        return None
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
        result = {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "repozai-bridge", "version": VERSION},
                  "instructions": "Moves Tableau files to RepozAI and finished projects back, by artifact id."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s, "annotations": ANNOTATIONS[n]}
                            for n, (_, d, s) in TOOLS.items()]}
    elif method == "tools/call":
        params = msg.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
        try:
            out = TOOLS[name][0](**args)
        except NeedFullPath as exc:
            out = {"ok": False, "summary": str(exc)}
        except TypeError as exc:
            out = {"ok": False, "summary": f"Bad arguments: {exc}"}
        result = {"content": [{"type": "text", "text": json.dumps(out, default=str)}], "structuredContent": out,
                  "isError": False}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "intake":
        if len(sys.argv) != 4:
            print("usage: repoz_bridge.py intake <project_id> <folder>", file=sys.stderr)
            sys.exit(2)
        out = intake_folder(sys.argv[2], sys.argv[3], limit=0)
        print(out["summary"] + "".join(f"\n  {p}" for p in out["problems"]))
        sys.exit(0 if out["ok"] else 1)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

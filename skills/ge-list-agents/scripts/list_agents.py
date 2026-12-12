#!/usr/bin/env python3
"""Zero-dependency CLI to list Gemini Enterprise agents and resolve creators from Cloud Audit Logs.

Combines inline payload owner extraction, clustered createTime Admin Activity log
windows (fast, avoids sparse-query cursor timeouts), Cloud Identity + WIF subject
support, and optional Microsoft Graph Entra ID UUID resolution.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

LOGGING_URL = "https://logging.googleapis.com/v2/entries:list"
LOCATION_RE = re.compile(r"^[a-z0-9-]+$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

DEFAULT_AGENT_TYPES = {"Low-Code", "No-Code", "Workflow", "Agent Designer"}

AGENT_DEFINITIONS = [
    ("adkAgentDefinition", "ADK"),
    ("a2aAgentDefinition", "A2A"),
    ("managedAgentDefinition", "Managed (1P)"),
    ("lowCodeAgentDefinition", "Low-Code"),
    ("noCodeAgentDefinition", "No-Code"),
    ("workflowAgentDefinition", "Workflow"),
    ("skillAgentDefinition", "Skill"),
    ("agentDesignerAgentDefinition", "Agent Designer"),
    ("dialogflowAgentDefinition", "Dialogflow"),
    ("iframeAgentDefinition", "Iframe"),
    ("httpAgentDefinition", "HTTP"),
    ("appAgentDefinition", "App"),
    ("longRunningAgentDefinition", "Long-Running"),
]


def get_gcp_token() -> str:
    for cmd in (
        ["gcloud", "auth", "application-default", "print-access-token"],
        ["gcloud", "auth", "print-access-token"],
    ):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            continue
    raise RuntimeError(
        "Unable to obtain Google Cloud access token. Run 'gcloud auth application-default login' or 'gcloud auth login'."
    )


def default_http_request(
    method: str,
    url: str,
    headers: dict[str, str],
    *,
    params: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    form_body: dict[str, str] | None = None,
    timeout: int = 60,
) -> tuple[int, dict[str, Any]]:
    if params:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{urllib.parse.urlencode(params)}"
    data: bytes | None = None
    req_headers = dict(headers)
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif form_body is not None:
        data = urllib.parse.urlencode(form_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    req = urllib.request.Request(url=url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            return err.code, (json.loads(raw) if raw else {})
        except ValueError:
            return err.code, {"rawText": raw}


def parse_locations(raw_value: str) -> list[str]:
    locations: list[str] = []
    for item in raw_value.split(","):
        loc = item.strip()
        if not loc:
            continue
        if not LOCATION_RE.match(loc):
            raise ValueError(f"Invalid location '{loc}'. Expected lowercase letters, digits, and hyphens.")
        if loc not in locations:
            locations.append(loc)
    if not locations:
        raise ValueError("At least one location is required.")
    return locations


def parse_iso(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    main = text.rstrip("Z").split("+")[0]
    try:
        if "." in main:
            head, frac = main.split(".", 1)
            main = f"{head}.{(frac + '000000')[:6]}"
            parsed = dt.datetime.strptime(main, "%Y-%m-%dT%H:%M:%S.%f")
        else:
            parsed = dt.datetime.strptime(main, "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None
    return parsed.replace(tzinfo=dt.timezone.utc)


def to_filter_stamp(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_agent_type(agent: dict[str, Any]) -> str:
    for field, label in AGENT_DEFINITIONS:
        if field in agent:
            return label
    return "Unknown"


def get_payload_owner(agent: dict[str, Any], agent_type: str) -> str | None:
    author = None
    if agent_type == "Low-Code":
        author = (agent.get("lowCodeAgentDefinition") or {}).get("ownerName")
    elif agent_type == "Agent Designer":
        chat = (agent.get("agentDesignerAgentDefinition") or {}).get("chatAgentDefinition") or {}
        author = chat.get("owner")
    elif agent_type == "Workflow":
        author = (agent.get("workflowAgentDefinition") or {}).get("owner")
    elif agent_type == "Skill":
        author = (agent.get("skillAgentDefinition") or {}).get("owner")
    elif agent_type == "No-Code":
        author = (agent.get("noCodeAgentDefinition") or {}).get("owner")

    if author and not str(author).startswith("SPIFFE"):
        return str(author)
    return None


def extract_creator_identity(auth_info: dict[str, Any]) -> str | None:
    """Extract Cloud Identity principalEmail or WIF principalSubject suffix."""
    email = (auth_info.get("principalEmail") or "").strip()
    if email:
        return email
    subject = (auth_info.get("principalSubject") or "").strip()
    if subject:
        if "/subject/" in subject:
            return subject.rsplit("/subject/", 1)[1]
        return subject
    return None


def creator_from_entry(entry: dict[str, Any]) -> tuple[str | None, str | None]:
    proto = entry.get("protoPayload") or {}
    response = proto.get("response") or {}
    name = response.get("name", "")
    if not name:
        return None, None
    identity = extract_creator_identity(proto.get("authenticationInfo") or {})
    if not identity:
        return None, None
    return name.split("/")[-1], identity


def build_windows(
    targets: list[dict[str, Any]],
    *,
    gap: dt.timedelta = dt.timedelta(hours=24),
    buffer_span: dt.timedelta = dt.timedelta(hours=1),
    max_windows: int = 400,
) -> list[dict[str, Any]]:
    """Cluster agent creation timestamps into narrow Cloud Logging windows."""
    if not targets:
        return []
    ordered = sorted(targets, key=lambda item: item["created"])
    groups: list[list[dict[str, Any]]] = [[ordered[0]]]
    for target in ordered[1:]:
        if target["created"] - groups[-1][-1]["created"] > gap:
            groups.append([target])
        else:
            groups[-1].append(target)

    windows = [
        {
            "start": group[0]["created"] - buffer_span,
            "end": group[-1]["created"] + buffer_span,
            "ids": {item["id"] for item in group},
        }
        for group in groups
    ]

    while len(windows) > max_windows:
        closest = min(
            range(len(windows) - 1),
            key=lambda i: windows[i + 1]["start"] - windows[i]["end"],
        )
        windows[closest : closest + 2] = [
            {
                "start": windows[closest]["start"],
                "end": windows[closest + 1]["end"],
                "ids": windows[closest]["ids"] | windows[closest + 1]["ids"],
            }
        ]
    return windows


def build_window_filter(project_id: str, start: dt.datetime, end: dt.datetime) -> str:
    activity_log = f"projects/{project_id}/logs/cloudaudit.googleapis.com%2Factivity"
    return (
        f'logName="{activity_log}" AND '
        'protoPayload.serviceName="discoveryengine.googleapis.com" AND '
        'protoPayload.methodName:"AgentService.CreateAgent" AND '
        f'timestamp >= "{to_filter_stamp(start)}" AND '
        f'timestamp <= "{to_filter_stamp(end)}"'
    )


def _fetch_log_page_with_retry(
    transport: Callable[..., tuple[int, dict[str, Any]]],
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    max_attempts: int = 5,
    base_delay: float = 2.0,
) -> dict[str, Any] | None:
    delay = base_delay
    for attempt in range(1, max_attempts + 1):
        status, data = transport("POST", LOGGING_URL, headers, json_body=payload)
        if status == 200:
            return data
        if status < 500:
            print(f"Error fetching audit logs (HTTP {status}): {json.dumps(data)[:300]}", file=sys.stderr)
            return None
        if attempt < max_attempts:
            time.sleep(delay)
            delay *= 2
    return None


def list_project_agents(
    project_id: str,
    locations: list[str],
    *,
    include_all_types: bool = False,
    resolve_audit_logs: bool = True,
    gap_hours: int = 24,
    buffer_hours: int = 1,
    max_pages_per_window: int = 20,
    token: str | None = None,
    transport: Callable[..., tuple[int, dict[str, Any]]] = default_http_request,
) -> list[dict[str, Any]]:
    tok = token or get_gcp_token()
    headers = {
        "Authorization": f"Bearer {tok}",
        "X-Goog-User-Project": project_id,
    }

    rows: list[dict[str, Any]] = []
    for loc in locations:
        engines_url = (
            f"https://{loc}-discoveryengine.googleapis.com/v1alpha/projects/"
            f"{project_id}/locations/{loc}/collections/default_collection/engines"
        )
        engines: list[dict[str, Any]] = []
        page_token = ""
        while True:
            params = {"pageToken": page_token} if page_token else None
            status, data = transport("GET", engines_url, headers, params=params)
            if status != 200:
                print(
                    f"Warning: cannot list engines in '{loc}' (HTTP {status}): {json.dumps(data)[:200]}",
                    file=sys.stderr,
                )
                break
            engines.extend(data.get("engines") or [])
            page_token = data.get("nextPageToken") or ""
            if not page_token:
                break

        for eng in engines:
            eng_name = eng.get("name", "")
            eng_id = eng_name.split("/")[-1] if eng_name else ""
            eng_display = eng.get("displayName") or eng_id
            agents_url = (
                f"https://{loc}-discoveryengine.googleapis.com/v1alpha/projects/"
                f"{project_id}/locations/{loc}/collections/default_collection/engines/"
                f"{eng_id}/assistants/default_assistant/agents"
            )
            a_token = ""
            while True:
                params = {"pageToken": a_token} if a_token else None
                status, data = transport("GET", agents_url, headers, params=params)
                if status != 200:
                    print(
                        f"Warning: cannot list agents for engine '{eng_id}' in '{loc}' (HTTP {status})",
                        file=sys.stderr,
                    )
                    break
                for agent in data.get("agents") or []:
                    a_type = get_agent_type(agent)
                    if not include_all_types and a_type not in DEFAULT_AGENT_TYPES:
                        continue
                    a_name = agent.get("name", "")
                    a_id = a_name.split("/")[-1] if a_name else ""
                    owner = get_payload_owner(agent, a_type)
                    create_time = agent.get("createTime") or ""
                    rows.append(
                        {
                            "location": loc,
                            "engine_id": eng_id,
                            "engine_name": eng_display,
                            "agent_id": a_id,
                            "display_name": agent.get("displayName") or a_id,
                            "agent_type": a_type,
                            "state": agent.get("state") or "",
                            "create_time": create_time,
                            "creator": owner or "",
                            "creator_source": "definition" if owner else "pending",
                        }
                    )
                a_token = data.get("nextPageToken") or ""
                if not a_token:
                    break

    if resolve_audit_logs:
        targets = []
        for row in rows:
            if not row["creator"]:
                parsed = parse_iso(row["create_time"])
                if parsed is not None:
                    targets.append({"id": row["agent_id"], "created": parsed})

        windows = build_windows(
            targets,
            gap=dt.timedelta(hours=gap_hours),
            buffer_span=dt.timedelta(hours=buffer_hours),
        )
        found_creators: dict[str, str] = {}
        for win in windows:
            wanted = win["ids"]
            log_filter = build_window_filter(project_id, win["start"], win["end"])
            p_token = ""
            pages = 0
            while pages < max_pages_per_window:
                payload: dict[str, Any] = {
                    "resourceNames": [f"projects/{project_id}"],
                    "filter": log_filter,
                    "pageSize": 1000,
                    "orderBy": "timestamp desc",
                }
                if p_token:
                    payload["pageToken"] = p_token
                data = _fetch_log_page_with_retry(transport, headers, payload)
                if data is None:
                    break
                pages += 1
                for entry in data.get("entries") or []:
                    aid, ident = creator_from_entry(entry)
                    if aid in wanted and aid not in found_creators and ident:
                        found_creators[aid] = ident
                if all(aid in found_creators for aid in wanted):
                    break
                p_token = data.get("nextPageToken") or ""
                if not p_token:
                    break

        for row in rows:
            if not row["creator"]:
                if row["agent_id"] in found_creators:
                    row["creator"] = found_creators[row["agent_id"]]
                    row["creator_source"] = "audit_log"
                else:
                    row["creator"] = "N/A (No log entry found)"
                    row["creator_source"] = "unresolved"

    return rows


def resolve_entra_uuids(
    uuids: list[str],
    *,
    tenant_id: str,
    client_id: str,
    client_secret: str,
    transport: Callable[..., tuple[int, dict[str, Any]]] = default_http_request,
) -> list[dict[str, Any]]:
    token_url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
    status, tok_data = transport(
        "POST",
        token_url,
        {},
        form_body={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    if status != 200 or not tok_data.get("access_token"):
        raise RuntimeError(f"Entra token request failed (HTTP {status}): {json.dumps(tok_data)[:200]}")
    access_token = tok_data["access_token"]
    headers = {"Authorization": f"Bearer {access_token}"}

    results: list[dict[str, Any]] = []
    for uid in uuids:
        g_status, g_data = transport("GET", f"https://graph.microsoft.com/v1.0/users/{uid}", headers)
        if g_status == 200:
            results.append(
                {
                    "uuid": uid,
                    "email": g_data.get("mail") or g_data.get("userPrincipalName") or "N/A",
                    "display_name": g_data.get("displayName") or "N/A",
                    "status": "OK",
                }
            )
        else:
            results.append({"uuid": uid, "email": "", "display_name": "", "status": f"HTTP {g_status}"})
    return results


def rows_to_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    fields = [
        "location",
        "engine_id",
        "engine_name",
        "agent_id",
        "display_name",
        "agent_type",
        "state",
        "create_time",
        "creator",
        "creator_source",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in fields})
    return buf.getvalue()


def cmd_list(args: argparse.Namespace) -> int:
    locations = parse_locations(args.locations)
    rows = list_project_agents(
        args.project,
        locations,
        include_all_types=args.all_types,
        resolve_audit_logs=not args.skip_audit_logs,
        gap_hours=args.gap_hours,
        buffer_hours=args.buffer_hours,
    )
    if args.format == "json":
        rendered = json.dumps(rows, indent=2)
    elif args.format == "csv":
        rendered = rows_to_csv(rows)
    else:
        if not rows:
            rendered = f"No matching agents found in project={args.project} locations={','.join(locations)}"
        else:
            lines = [f"Found {len(rows)} agent(s) in {args.project}:"]
            for r in rows:
                lines.append(
                    f"  [{r['location']}] {r['display_name']} ({r['agent_type']}) | "
                    f"engine={r['engine_id']} | creator={r['creator']} ({r['creator_source']})"
                )
            rendered = "\n".join(lines)

    if args.out:
        pathlib.Path(args.out).write_text(rendered, encoding="utf-8")
        print(f"Wrote {len(rows)} row(s) to {args.out}")
    else:
        print(rendered)
    return 0


def cmd_resolve_entra(args: argparse.Namespace) -> int:
    tenant = os.environ.get("AZURE_TENANT_ID", "").strip()
    client_id = os.environ.get("AZURE_CLIENT_ID", "").strip()
    secret = os.environ.get("AZURE_CLIENT_SECRET", "").strip()
    if not (tenant and client_id and secret):
        raise RuntimeError(
            "Set AZURE_TENANT_ID, AZURE_CLIENT_ID, and AZURE_CLIENT_SECRET in your environment first."
        )
    uuids: list[str] = list(args.uuids or [])
    if args.input_file:
        for line in pathlib.Path(args.input_file).read_text(encoding="utf-8").splitlines():
            v = line.strip()
            if v:
                uuids.append(v)
    if not uuids:
        raise RuntimeError("Provide --uuids or --input-file.")
    results = resolve_entra_uuids(uuids, tenant_id=tenant, client_id=client_id, client_secret=secret)
    print(json.dumps(results, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only Gemini Enterprise agent lister and creator resolver."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List agents and resolve creators across locations.")
    p_list.add_argument("--project", required=True, help="Target GCP project ID.")
    p_list.add_argument("--locations", default="global,us,eu", help="Comma-separated locations.")
    p_list.add_argument("--all-types", action="store_true", help="Include ADK, A2A, and Managed (1P) agents.")
    p_list.add_argument("--skip-audit-logs", action="store_true", help="Skip Cloud Audit Logs creator lookup.")
    p_list.add_argument("--gap-hours", type=int, default=24)
    p_list.add_argument("--buffer-hours", type=int, default=1)
    p_list.add_argument("--format", choices=["table", "csv", "json"], default="table")
    p_list.add_argument("--out", default="", help="Optional output file path.")
    p_list.set_defaults(func=cmd_list)

    p_entra = sub.add_parser("resolve-entra", help="Resolve Entra ID user UUIDs via Microsoft Graph.")
    p_entra.add_argument("--uuids", nargs="*", help="One or more Entra ID user UUIDs.")
    p_entra.add_argument("--input-file", default="", help="Optional text file with one UUID per line.")
    p_entra.set_defaults(func=cmd_resolve_entra)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

---
name: ge-list-agents
description: List Gemini Enterprise no-code, low-code, workflow, and Agent Designer agents across regions and resolve creator identities (Cloud Identity emails or Workforce Identity Federation subjects) from Cloud Audit Logs. Optionally resolves Entra ID user UUIDs via Microsoft Graph. Use when auditing who created Gemini Enterprise agents in a project.
---

# Gemini Enterprise Agent Lister and Creator Resolver

Use this read-only skill to list Gemini Enterprise (Discovery Engine) agents and resolve their creator identities.

## How Creator Resolution Works

1. Reads owner metadata directly from the agent definition when present (no Cloud Logging query needed).
2. For remaining agents, clusters `createTime` values into narrow time windows and queries Admin Activity Cloud Audit Logs (`AgentService.CreateAgent`) to avoid slow sparse log scans and cursor timeouts.
3. Extracts either `principalEmail` (Cloud Identity / Google Workspace) or the WIF subject from `principalSubject` (`.../subject/<id>`).
4. Admin Activity audit logs retain 400 days of history. Agents older than 400 days without an inline owner report `N/A (No log entry found)`.

## Prerequisites

- Python 3.10 or later (standard library only; no `pip install` required).
- Active `gcloud` login or Application Default Credentials (`gcloud auth application-default login`).
- IAM roles on the target project: `roles/discoveryengine.viewer` (or `roles/discoveryengine.admin`) and `roles/logging.viewer`.
- For optional `resolve-entra`: environment variables `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` with Microsoft Graph application permission `User.ReadBasic.All` (admin consented). Never store secrets in repo files.

## Commands (All Read-Only)

Run `scripts/list_agents.py` from this skill directory (replace `<SKILL_DIR>` with this folder path).

List agents across `global,us,eu` and print a table:

```bash
python3 <SKILL_DIR>/scripts/list_agents.py list \
  --project PROJECT_ID \
  --locations global,us,eu
```

Export results to CSV (or `--format json`) and include all agent types (`--all-types` includes ADK, A2A, and Managed 1P):

```bash
python3 <SKILL_DIR>/scripts/list_agents.py list \
  --project PROJECT_ID \
  --locations global,us,eu \
  --format csv \
  --out agents.csv
```

Resolve opaque WIF Entra ID user UUIDs to email addresses via Microsoft Graph (reads `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` from environment):

```bash
python3 <SKILL_DIR>/scripts/list_agents.py resolve-entra \
  --uuids 00000000-0000-0000-0000-000000000001
```

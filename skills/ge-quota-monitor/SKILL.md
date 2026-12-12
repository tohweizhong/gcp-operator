---
name: ge-quota-monitor
description: Check Gemini Enterprise and Google Antigravity weekly pooled Weighted Token Unit (WTU) quota usage from Cloud Monitoring using local gcloud credentials. Use when asked how much weekly WTU quota remains, when a weekly window resets, or whether a project is near or over quota.
---

# Gemini Enterprise Weekly Pooled WTU Quota Monitor

Use this read-only skill to inspect weekly pooled Weighted Token Unit (WTU) quota usage and limits from Cloud Monitoring (`monitoring.googleapis.com/v3`).

## Prerequisites

- Python 3.10 or later (standard library only; no `pip install` required).
- Active `gcloud` login or Application Default Credentials (`gcloud auth application-default login`).
- IAM role `roles/monitoring.viewer` (or `roles/discoveryengine.agentspaceAdmin`) on the target project.

## Commands (All Read-Only)

Run `scripts/quota_monitor.py` from this skill directory (replace `<SKILL_DIR>` with this folder path).

Check one tier (default region `global`, default tier `enterprise_standard`):

```bash
python3 <SKILL_DIR>/scripts/quota_monitor.py check \
  --project PROJECT_ID \
  --region global \
  --tier enterprise_standard
```

Check all four tiers (`enterprise_standard`, `enterprise_plus`, `business`, `consumption_only`) in one call:

```bash
python3 <SKILL_DIR>/scripts/quota_monitor.py check \
  --project PROJECT_ID \
  --region global \
  --all-tiers
```

Add `--json` for structured machine-readable output.

## Status Values

| Status | Meaning |
|---|---|
| `OK` | Utilization is below 80 percent of the weekly pool. |
| `WARNING` | Utilization is 80 percent or higher. |
| `EXHAUSTED` | Weekly pool usage reached 100 percent or higher. |
| `IDLE` | No usage samples exist in the last 7 days. |
| `RESET / IDLE` | The last 7-day window expired. The next request starts a new window. |
| `UNLIMITED` | Pay-as-you-go or consumption mode with no fixed weekly ceiling (`-1`). |
| `NO LIMIT DATA` | Cloud Monitoring returned no limit series. Verify project, tier, region, and active licenses. |

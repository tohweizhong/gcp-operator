---
name: ge-wif-scim-check
description: Inspect Google Cloud Workforce Identity Federation (WIF) pools, providers, SCIM tenants, and google.subject case sensitivity using local gcloud credentials. Use when debugging Gemini Enterprise WIF share-dialog suggestions, SCIM provisioning, or case-sensitive subject mismatches.
---

# Workforce Identity Federation SCIM and Subject Case Check

Use this read-only skill to inspect Workforce Identity Federation (WIF) pools, providers, SCIM tenants, and `google.subject` attribute mappings.

## Why This Check Matters

- A SCIM tenant belongs to a **provider**, not to a workforce pool. Without an active SCIM tenant, the Gemini Enterprise Share dialog shows no user suggestions.
- If `google.subject` does not apply `lowerAscii()`, Cloud IAM compares subjects with case sensitivity. Sharing to `jane_doe@example.com` gives no access to `Jane_Doe@example.com` with no visible error.
- If only one of the provider `attributeMapping` or SCIM tenant `claimMapping` uses `lowerAscii()`, sign-in subjects and SCIM subjects can differ in case.

## Prerequisites

- Python 3.10 or later (standard library only; no `pip install` required).
- `gcloud` CLI signed in as an organization account (`gcloud auth login`).
- Organization-level IAM role able to read workforce pools, providers, and SCIM tenants (for example `roles/iam.workforcePoolAdmin`). A project role is not enough because workforce pools are organization resources.

## Commands (All Read-Only)

Run `scripts/wif_scim_check.py` from this skill directory (replace `<SKILL_DIR>` with this folder path).

List visible organizations and workforce pools:

```bash
python3 <SKILL_DIR>/scripts/wif_scim_check.py pools --org ORG_ID
```

List providers in one workforce pool:

```bash
python3 <SKILL_DIR>/scripts/wif_scim_check.py providers --pool POOL_ID
```

Audit SCIM tenants and `google.subject` case sensitivity for all providers in a pool (or pass `--provider PROVIDER_ID` for one provider):

```bash
python3 <SKILL_DIR>/scripts/wif_scim_check.py check --pool POOL_ID
python3 <SKILL_DIR>/scripts/wif_scim_check.py check --pool POOL_ID --provider PROVIDER_ID --json
```

Optional flags:
- `--location LOCATION` (default: `global`).
- `--json`: prints structured JSON for automated analysis.

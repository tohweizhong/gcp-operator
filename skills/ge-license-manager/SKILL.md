---
name: ge-license-manager
description: List, assign, remove, distribute, and reclaim Gemini Enterprise user and billing-account licenses using local gcloud credentials. Use when managing Discovery Engine userLicenses or billingAccountLicenseConfigs without maintaining local env.sh files.
---

# Gemini Enterprise License Manager

Use this stateless skill to inspect and manage Gemini Enterprise licenses across projects and billing accounts.

## Safety Gate (Mandatory)

- **Read-only commands (`get-subscriptions`, `list-users`):** Safe to run directly.
- **Write commands (`assign-users`, `remove-users`, `distribute`, `reclaim`):** Always run with `--dry-run` first, show the exact endpoint and JSON payload to the user, and wait for explicit approval before executing without `--dry-run`.
- **Daily limit on `reclaim`:** Google Cloud allows `:retractLicenseConfig` only once per day per billing account license config.

## Prerequisites

- Python 3.10 or later (standard library only; no `pip install` required).
- Active `gcloud` login (`gcloud auth login`).
- IAM roles: `roles/discoveryengine.admin` on the target project for user license management, and billing account license admin permissions for `get-subscriptions`, `distribute`, and `reclaim`.

## Commands

Run `scripts/license_manager.py` from this skill directory (replace `<SKILL_DIR>` with this folder path).

### Read-Only Commands

List user licenses in a project:

```bash
python3 <SKILL_DIR>/scripts/license_manager.py list-users \
  --project PROJECT_ID \
  --location global \
  --endpoint-location global
```

List billing account license configs and distribution state:

```bash
python3 <SKILL_DIR>/scripts/license_manager.py get-subscriptions \
  --billing-account BILLING_ACCOUNT_ID \
  --quota-project USER_PROJECT_NUMBER
```

### Approval-Gated Write Commands (Run `--dry-run` First)

Assign a license config to one or more users:

```bash
python3 <SKILL_DIR>/scripts/license_manager.py assign-users \
  --project PROJECT_ID \
  --project-number PROJECT_NUMBER \
  --license-config LICENSE_CONFIG_ID \
  --users alice@example.com bob@example.com \
  --dry-run
```

Remove user licenses (unassign):

```bash
python3 <SKILL_DIR>/scripts/license_manager.py remove-users \
  --project PROJECT_ID \
  --users alice@example.com \
  --dry-run
```

Distribute licenses from a billing account to a project:

```bash
python3 <SKILL_DIR>/scripts/license_manager.py distribute \
  --billing-account BILLING_ACCOUNT_ID \
  --billing-license-config BILLING_LICENSE_CONFIG_ID \
  --quota-project USER_PROJECT_NUMBER \
  --target-project-number TARGET_PROJECT_NUMBER \
  --location global \
  --count 5 \
  --dry-run
```

Reclaim licenses from a project back to the billing account (once per day limit):

```bash
python3 <SKILL_DIR>/scripts/license_manager.py reclaim \
  --billing-account BILLING_ACCOUNT_ID \
  --billing-license-config BILLING_LICENSE_CONFIG_ID \
  --quota-project USER_PROJECT_NUMBER \
  --target-project-number TARGET_PROJECT_NUMBER \
  --license-config PROJECT_LICENSE_CONFIG_ID \
  --location global \
  --count 2 \
  --dry-run
```

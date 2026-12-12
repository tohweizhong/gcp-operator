# gcp-operator

Agent skills and zero-dependency Python CLIs for **Cloud Admins, Platform Operators, and Security Teams** running Google Cloud outer-loop operations, security checks, and Day-2 diagnostics.

## Why this repository exists

Cloud admins and platform engineers already work inside agent harnesses such as **Antigravity (`agy`)**, **Jetski**, **Gemini CLI**, and **Claude Code**. Instead of building throwaway web UIs or editing local `.env` files for single Google Cloud tasks, each skill in this repository pairs:

1. **`SKILL.md`**: Prerequisites, IAM roles, verdict rules, write approval gates, and copy-pasteable commands.
2. **A stateless Python stdlib CLI (`scripts/`)**: Handles regional API routing, pagination, and exact JSON or CSV output using only the Python 3.10+ standard library and local `gcloud` credentials.
3. **Offline unit tests (`tests/`)**: Runs without cloud credentials.

```mermaid
flowchart LR
    H["Cloud Admin in agy, Jetski, Gemini CLI, or Claude Code"] -->|"Reads workflow and limits"| S["SKILL.md"]
    H -->|"Runs subcommand"| C["scripts/*.py (Python stdlib)"]
    A["Local gcloud Auth / ADC"] -->|"OAuth bearer token"| C
    C -->|"Regional or Global REST API"| G["Google Cloud APIs"]
    C -->|"Structured output"| O["Verdict, JSON, or CSV"]
```

## Prerequisites

- Python 3.10 or later (standard library only; no `pip install` required)
- `gcloud` CLI authenticated with `gcloud auth login` or `gcloud auth application-default login`
- IAM role required by each skill (listed in the table below)

## Quick Start

### Option 1: Open directly in Antigravity (`agy`) or Claude Code

Clone the repository and open it as a workspace. Root `AGENTS.md`, `CLAUDE.md`, `.agents/skills`, and `.claude/skills` expose all skills automatically:

```bash
git clone https://github.com/tohweizhong/gcp-operator.git
cd gcp-operator
```

### Option 2: Install globally into your harness

Symlink every skill into your user-level skills directory so they work from any folder:

```bash
./install.sh --dry-run
./install.sh --harness agy     # ~/.gemini/antigravity/skills
./install.sh --harness jetski  # ~/.gemini/config/skills
./install.sh --harness gemini  # ~/.gemini/skills
./install.sh --harness claude  # ~/.claude/skills
```

## Skills Catalog

| Skill | Mode | Purpose | Required IAM Role |
|---|---|---|---|
| [`model-armor-template-tester`](skills/model-armor-template-tester/SKILL.md) | Read-only | Discover Model Armor templates across regions, test single prompts or model responses, run CSV batches, and classify `ALLOWED`, `BLOCKED`, and `INSPECT_ONLY_ASYNC` verdicts. | `roles/modelarmor.user` |
| [`ge-wif-scim-check`](skills/ge-wif-scim-check/SKILL.md) | Read-only | Audit Workforce Identity Federation pools, providers, SCIM tenants, and `google.subject` `lowerAscii()` case sensitivity. | `roles/iam.workforcePoolAdmin` (org) |
| [`ge-quota-monitor`](skills/ge-quota-monitor/SKILL.md) | Read-only | Check Gemini Enterprise and Antigravity weekly pooled Weighted Token Unit (WTU) quota usage and reset windows from Cloud Monitoring. | `roles/monitoring.viewer` |
| [`ge-license-manager`](skills/ge-license-manager/SKILL.md) | Read + write (`--dry-run` gate) | List, assign, remove, distribute, and reclaim Gemini Enterprise user and billing-account licenses without local `env.sh` files. | `roles/discoveryengine.admin` / billing license admin |
| [`ge-list-agents`](skills/ge-list-agents/SKILL.md) | Read-only | List Gemini Enterprise no-code, low-code, workflow, and Agent Designer agents across regions and resolve Cloud Identity or WIF creators from clustered Admin Activity audit log windows. | `roles/discoveryengine.viewer`, `roles/logging.viewer` |

## Stateful Operator Packs

Stateful packs manage Terraform state, local configuration (`terraform.tfvars`), and sample infrastructure. Open them directly as a workspace in Antigravity (`agy`), Jetski, or Claude Code rather than installing their skills globally via `./install.sh`.

| Pack | Scope | Purpose |
|---|---|---|
| [`agent_governance_starter_pack`](https://github.com/tohweizhong/agentic-demos/tree/main/agent_governance_starter_pack) | Workspace-scoped (`AGENTS.md`, `agy_guard.sh`, 11 `geap-*` skills) | Progressive GEAP governance tiers (`T1` to `T5`: Agent Identity, Agent Registry, Egress Gateway + IAP Policy V2, Model Armor, and Ingress Gateway) operated tier-by-tier through `agy` or Claude Code. |

## Run Tests

```bash
for test_dir in skills/*/tests; do
  python3 -m unittest discover -s "${test_dir}" -v
done
```

## License

Apache License 2.0. See [LICENSE](LICENSE).

# Agent Operating Rules for `gcp-operator`

This repository provides stateless Google Cloud operator skills and zero-dependency Python CLIs for Antigravity (`agy`), Jetski, Gemini CLI, and Claude Code.

## Core Rules

1. **Discover skills first:** Read `skills/<name>/SKILL.md` (also exposed at `.agents/skills/` and `.claude/skills/`) before invoking any CLI script.
2. **Stateless execution:** Pass explicit flags (`--project`, `--location`, `--org`, `--billing-account`, `--template`). Never assume a local `.env`, `env.sh`, or `terraform.tfvars` file exists.
3. **Read-only vs write approval gate:**
   - **Safe to run read-only commands directly:** `list`, `get`, `test`, `batch`, `orgs`, `pools`, `providers`, `check`, `get-subscriptions`, `list-users`, and `--dry-run`.
   - **Ask for explicit user approval before every write command:** `assign-users`, `remove-users`, `distribute`, `reclaim`, or any command that modifies Google Cloud resources. Always run `--dry-run` first and show the planned payload.
4. **Credential safety:** Never print OAuth access tokens (`ya29...`) in chat or logs. On authentication errors, stop and print the exact `gcloud auth login` or `gcloud auth application-default login` command.
5. **No external dependencies:** Keep every CLI under `skills/*/scripts/` runnable with Python 3.10+ standard library and local `gcloud` credentials.

## Offline Verification

Run all offline unit tests from the repository root:

```bash
for test_dir in skills/*/tests; do
  python3 -m unittest discover -s "${test_dir}" -v
done
```

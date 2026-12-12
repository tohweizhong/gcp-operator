#!/usr/bin/env python3
"""Read-only CLI to audit Google Cloud Workforce Identity Federation SCIM tenants and google.subject case mapping."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from typing import Any, Callable


def default_gcloud_runner(args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["gcloud", *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _run_gcloud_json(
    args: list[str],
    runner: Callable[[list[str]], tuple[int, str, str]] = default_gcloud_runner,
) -> Any:
    rc, stdout, stderr = runner([*args, "--format=json"])
    if rc != 0:
        msg = (stderr or stdout).strip()
        raise RuntimeError(f"gcloud {' '.join(args)} failed (rc={rc}): {msg}")
    text = stdout.strip()
    if not text:
        return []
    return json.loads(text)


def _basename(resource_name: str) -> str:
    return resource_name.rstrip("/").split("/")[-1] if resource_name else ""


def evaluate_provider_audit(
    provider_obj: dict[str, Any],
    scim_tenants: list[dict[str, Any]],
) -> dict[str, Any]:
    """Analyze one WIF provider and its SCIM tenants for case sensitivity and mismatches."""
    provider_name = provider_obj.get("name", "")
    provider_id = _basename(provider_name)
    attr_map = provider_obj.get("attributeMapping") or {}
    provider_subject = str(attr_map.get("google.subject") or "")
    provider_lower = "lowerAscii" in provider_subject

    active_tenants = [t for t in scim_tenants if t.get("state") == "ACTIVE"]
    tenant_summaries: list[dict[str, Any]] = []
    warnings: list[str] = []

    if not active_tenants:
        warnings.append(
            "No active SCIM tenant found. Share dialogs will not suggest users automatically."
        )

    if not provider_subject:
        warnings.append("Provider attributeMapping does not define google.subject.")
    elif not provider_lower:
        warnings.append(
            "Provider google.subject does not use lowerAscii(); Cloud IAM compares subjects with case sensitivity."
        )

    for tenant in scim_tenants:
        claim_map = tenant.get("claimMapping") or {}
        t_subject = str(claim_map.get("google.subject") or "")
        t_lower = "lowerAscii" in t_subject
        t_state = tenant.get("state", "UNKNOWN")
        tenant_summaries.append(
            {
                "id": _basename(tenant.get("name", "")),
                "name": tenant.get("name", ""),
                "state": t_state,
                "google_subject": t_subject,
                "uses_lower_ascii": t_lower,
            }
        )
        if t_state == "ACTIVE" and provider_subject and (provider_lower != t_lower):
            warnings.append(
                f"Case mismatch: provider google.subject lowerAscii={provider_lower} "
                f"but active SCIM tenant '{_basename(tenant.get('name', ''))}' lowerAscii={t_lower}."
            )

    return {
        "provider_id": provider_id,
        "name": provider_name,
        "state": provider_obj.get("state", ""),
        "scim_usage": provider_obj.get("scimUsage", ""),
        "provider_google_subject": provider_subject or None,
        "provider_uses_lower_ascii": provider_lower,
        "active_scim_tenant_count": len(active_tenants),
        "scim_tenants": tenant_summaries,
        "warnings": warnings,
        "status": "WARN" if warnings else "OK",
    }


def list_pools(
    org_id: str | None,
    location: str = "global",
    runner: Callable[[list[str]], tuple[int, str, str]] = default_gcloud_runner,
) -> dict[str, Any]:
    resolved_org = (org_id or "").strip()
    if not resolved_org:
        orgs = _run_gcloud_json(["organizations", "list"], runner=runner)
        if not orgs:
            raise RuntimeError(
                "No visible organizations found. Sign in with an organization account using 'gcloud auth login'."
            )
        if len(orgs) > 1:
            ids = ", ".join(_basename(o.get("name", "")) for o in orgs)
            raise RuntimeError(f"Multiple organizations visible ({ids}). Pass --org ORG_ID explicitly.")
        resolved_org = _basename(orgs[0].get("name", ""))

    pools = _run_gcloud_json(
        ["iam", "workforce-pools", "list", f"--organization={resolved_org}", f"--location={location}"],
        runner=runner,
    )
    return {
        "organization_id": resolved_org,
        "location": location,
        "pools": [
            {
                "pool_id": _basename(p.get("name", "")),
                "name": p.get("name", ""),
                "display_name": p.get("displayName", ""),
                "state": p.get("state", ""),
                "session_duration": p.get("sessionDuration", ""),
            }
            for p in pools
        ],
    }


def list_providers(
    pool_id: str,
    location: str = "global",
    runner: Callable[[list[str]], tuple[int, str, str]] = default_gcloud_runner,
) -> list[dict[str, Any]]:
    providers = _run_gcloud_json(
        ["iam", "workforce-pools", "providers", "list", f"--workforce-pool={pool_id}", f"--location={location}"],
        runner=runner,
    )
    out: list[dict[str, Any]] = []
    for p in providers:
        oidc = p.get("oidc") or {}
        saml = p.get("saml") or {}
        ptype = "OIDC" if oidc else ("SAML" if saml else "OTHER")
        out.append(
            {
                "provider_id": _basename(p.get("name", "")),
                "name": p.get("name", ""),
                "state": p.get("state", ""),
                "type": ptype,
                "issuer_uri": oidc.get("issuerUri", ""),
            }
        )
    return out


def check_pool(
    pool_id: str,
    provider_id: str | None = None,
    location: str = "global",
    runner: Callable[[list[str]], tuple[int, str, str]] = default_gcloud_runner,
) -> dict[str, Any]:
    pool_obj = _run_gcloud_json(
        ["iam", "workforce-pools", "describe", pool_id, f"--location={location}"],
        runner=runner,
    )
    if provider_id:
        provider_ids = [provider_id]
    else:
        listed = list_providers(pool_id, location=location, runner=runner)
        provider_ids = [p["provider_id"] for p in listed]

    audits: list[dict[str, Any]] = []
    for pid in provider_ids:
        p_obj = _run_gcloud_json(
            [
                "iam",
                "workforce-pools",
                "providers",
                "describe",
                pid,
                f"--workforce-pool={pool_id}",
                f"--location={location}",
            ],
            runner=runner,
        )
        tenants = _run_gcloud_json(
            [
                "iam",
                "workforce-pools",
                "providers",
                "scim-tenants",
                "list",
                f"--provider={pid}",
                f"--workforce-pool={pool_id}",
                f"--location={location}",
                "--show-deleted",
            ],
            runner=runner,
        )
        audits.append(evaluate_provider_audit(p_obj, tenants))

    return {
        "pool": {
            "pool_id": pool_id,
            "name": pool_obj.get("name", ""),
            "parent": pool_obj.get("parent", ""),
            "state": pool_obj.get("state", ""),
            "location": location,
        },
        "providers": audits,
    }


def cmd_pools(args: argparse.Namespace) -> int:
    res = list_pools(args.org, location=args.location)
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Organization: {res['organization_id']} ({res['location']})")
    if not res["pools"]:
        print("No workforce pools found.")
        return 0
    for p in res["pools"]:
        print(f"  {p['pool_id']} | {p['state']} | {p['display_name']}")
    return 0


def cmd_providers(args: argparse.Namespace) -> int:
    items = list_providers(args.pool, location=args.location)
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    if not items:
        print(f"No providers found in pool {args.pool}.")
        return 0
    for p in items:
        extra = f" | {p['issuer_uri']}" if p["issuer_uri"] else ""
        print(f"  {p['provider_id']} | {p['type']} | {p['state']}{extra}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    res = check_pool(args.pool, provider_id=args.provider or None, location=args.location)
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    pool = res["pool"]
    print(f"Workforce Pool: {pool['pool_id']} ({pool['state']}, parent={pool['parent']})")
    if not res["providers"]:
        print("No providers found in this pool.")
        return 0
    for p in res["providers"]:
        print(f"\nProvider: {p['provider_id']} [{p['status']}]")
        print(f"  SCIM tenants active    : {p['active_scim_tenant_count']}")
        print(f"  Provider google.subject: {p['provider_google_subject'] or '(not set)'}")
        print(f"  Uses lowerAscii()      : {'YES' if p['provider_uses_lower_ascii'] else 'NO'}")
        for t in p["scim_tenants"]:
            print(
                f"  SCIM tenant {t['id']} ({t['state']}): google.subject={t['google_subject'] or '(not set)'}"
            )
        for w in p["warnings"]:
            print(f"  WARNING: {w}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only audit of Google Cloud Workforce Identity Federation SCIM tenants and subject case mapping."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pools = sub.add_parser("pools", help="List workforce pools in an organization.")
    p_pools.add_argument("--org", default="", help="Organization ID (auto-detected if only one is visible).")
    p_pools.add_argument("--location", default="global")
    p_pools.add_argument("--json", action="store_true")
    p_pools.set_defaults(func=cmd_pools)

    p_prov = sub.add_parser("providers", help="List providers inside a workforce pool.")
    p_prov.add_argument("--pool", required=True, help="Workforce pool ID.")
    p_prov.add_argument("--location", default="global")
    p_prov.add_argument("--json", action="store_true")
    p_prov.set_defaults(func=cmd_providers)

    p_chk = sub.add_parser("check", help="Check SCIM tenants and google.subject case mapping.")
    p_chk.add_argument("--pool", required=True, help="Workforce pool ID.")
    p_chk.add_argument("--provider", default="", help="Optional single provider ID.")
    p_chk.add_argument("--location", default="global")
    p_chk.add_argument("--json", action="store_true")
    p_chk.set_defaults(func=cmd_check)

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

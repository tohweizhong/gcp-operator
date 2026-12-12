#!/usr/bin/env python3
"""Stateless zero-dependency CLI for Gemini Enterprise user and billing-account license operations."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Callable


def get_access_token() -> str:
    proc = subprocess.run(
        ["gcloud", "auth", "print-access-token"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    raise RuntimeError("Unable to obtain access token. Run 'gcloud auth login' first.")


def discovery_endpoint(endpoint_location: str) -> str:
    prefix = endpoint_location.strip()
    if not prefix or prefix == "global":
        return "https://global-discoveryengine.googleapis.com"
    return f"https://{prefix}-discoveryengine.googleapis.com"


def default_http_request(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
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


def build_assign_users_request(
    *,
    project: str,
    project_number: str,
    license_config_id: str,
    users: list[str],
    location: str = "global",
    endpoint_location: str = "global",
) -> tuple[str, dict[str, Any]]:
    base = discovery_endpoint(endpoint_location)
    url = f"{base}/v1/projects/{project}/locations/{location}/userStores/default_user_store:batchUpdateUserLicenses"
    cfg_path = f"projects/{project_number}/locations/{location}/licenseConfigs/{license_config_id}"
    payload = {
        "inlineSource": {
            "userLicenses": [{"userPrincipal": u, "licenseConfig": cfg_path} for u in users],
            "updateMask": {"paths": ["userPrincipal", "licenseConfig"]},
        },
        "deleteUnassignedUserLicenses": False,
    }
    return url, payload


def build_remove_users_request(
    *,
    project: str,
    users: list[str],
    location: str = "global",
    endpoint_location: str = "global",
) -> tuple[str, dict[str, Any]]:
    base = discovery_endpoint(endpoint_location)
    url = f"{base}/v1/projects/{project}/locations/{location}/userStores/default_user_store:batchUpdateUserLicenses"
    payload = {
        "inlineSource": {
            "userLicenses": [{"userPrincipal": u} for u in users],
            "updateMask": {"paths": ["userPrincipal", "licenseConfig"]},
        },
        "deleteUnassignedUserLicenses": True,
    }
    return url, payload


def build_distribute_request(
    *,
    billing_account: str,
    billing_license_config: str,
    target_project_number: str,
    count: int,
    location: str = "global",
    endpoint_location: str = "global",
    license_config_id: str = "",
) -> tuple[str, dict[str, Any]]:
    base = discovery_endpoint(endpoint_location)
    url = (
        f"{base}/v1alpha/billingAccounts/{billing_account}/"
        f"billingAccountLicenseConfigs/{billing_license_config}:distributeLicenseConfig"
    )
    payload: dict[str, Any] = {
        "projectNumber": target_project_number,
        "location": location,
        "licenseCount": count,
    }
    if license_config_id.strip():
        payload["licenseConfigId"] = license_config_id.strip()
    return url, payload


def build_reclaim_request(
    *,
    billing_account: str,
    billing_license_config: str,
    target_project_number: str,
    license_config_id: str,
    count: int,
    location: str = "global",
    endpoint_location: str = "global",
) -> tuple[str, dict[str, Any]]:
    base = discovery_endpoint(endpoint_location)
    url = (
        f"{base}/v1alpha/billingAccounts/{billing_account}/"
        f"billingAccountLicenseConfigs/{billing_license_config}:retractLicenseConfig"
    )
    payload = {
        "licenseConfig": f"projects/{target_project_number}/locations/{location}/licenseConfigs/{license_config_id}",
        "licenseCount": count,
    }
    return url, payload


def execute_api(
    method: str,
    url: str,
    quota_project: str,
    payload: dict[str, Any] | None = None,
    *,
    dry_run: bool = False,
    token: str | None = None,
    transport: Callable[..., tuple[int, dict[str, Any]]] = default_http_request,
) -> dict[str, Any]:
    if dry_run:
        return {
            "dry_run": True,
            "method": method,
            "url": url,
            "x_goog_user_project": quota_project,
            "payload": payload,
        }
    tok = token or get_access_token()
    headers = {
        "Authorization": f"Bearer {tok}",
        "Content-Type": "application/json",
        "X-Goog-User-Project": quota_project,
    }
    status, data = transport(method, url, headers, payload)
    if status >= 400:
        msg = (data.get("error") or {}).get("message") or json.dumps(data)
        raise RuntimeError(f"HTTP {status}: {msg}")
    return {"http_status": status, "response": data}


def cmd_list_users(args: argparse.Namespace) -> int:
    base = discovery_endpoint(args.endpoint_location)
    url = f"{base}/v1/projects/{args.project}/locations/{args.location}/userStores/default_user_store/userLicenses"
    res = execute_api("GET", url, args.project)
    print(json.dumps(res["response"], indent=2))
    return 0


def cmd_get_subscriptions(args: argparse.Namespace) -> int:
    url = f"https://discoveryengine.googleapis.com/v1alpha/billingAccounts/{args.billing_account}/billingAccountLicenseConfigs"
    res = execute_api("GET", url, args.quota_project)
    print(json.dumps(res["response"], indent=2))
    return 0


def cmd_assign_users(args: argparse.Namespace) -> int:
    url, payload = build_assign_users_request(
        project=args.project,
        project_number=args.project_number,
        license_config_id=args.license_config,
        users=args.users,
        location=args.location,
        endpoint_location=args.endpoint_location,
    )
    res = execute_api("POST", url, args.project, payload, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    return 0


def cmd_remove_users(args: argparse.Namespace) -> int:
    url, payload = build_remove_users_request(
        project=args.project,
        users=args.users,
        location=args.location,
        endpoint_location=args.endpoint_location,
    )
    res = execute_api("POST", url, args.project, payload, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    return 0


def cmd_distribute(args: argparse.Namespace) -> int:
    url, payload = build_distribute_request(
        billing_account=args.billing_account,
        billing_license_config=args.billing_license_config,
        target_project_number=args.target_project_number,
        count=args.count,
        location=args.location,
        endpoint_location=args.endpoint_location,
        license_config_id=args.license_config,
    )
    res = execute_api("POST", url, args.quota_project, payload, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    return 0


def cmd_reclaim(args: argparse.Namespace) -> int:
    url, payload = build_reclaim_request(
        billing_account=args.billing_account,
        billing_license_config=args.billing_license_config,
        target_project_number=args.target_project_number,
        license_config_id=args.license_config,
        count=args.count,
        location=args.location,
        endpoint_location=args.endpoint_location,
    )
    res = execute_api("POST", url, args.quota_project, payload, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stateless CLI for Gemini Enterprise user and billing-account licenses."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_lu = sub.add_parser("list-users", help="List user licenses in a project (read-only).")
    p_lu.add_argument("--project", required=True)
    p_lu.add_argument("--location", default="global")
    p_lu.add_argument("--endpoint-location", default="global")
    p_lu.set_defaults(func=cmd_list_users)

    p_sub = sub.add_parser("get-subscriptions", help="List billing account license configs (read-only).")
    p_sub.add_argument("--billing-account", required=True)
    p_sub.add_argument("--quota-project", required=True)
    p_sub.set_defaults(func=cmd_get_subscriptions)

    p_au = sub.add_parser("assign-users", help="Assign a license config to users (write).")
    p_au.add_argument("--project", required=True)
    p_au.add_argument("--project-number", required=True)
    p_au.add_argument("--license-config", required=True)
    p_au.add_argument("--users", nargs="+", required=True)
    p_au.add_argument("--location", default="global")
    p_au.add_argument("--endpoint-location", default="global")
    p_au.add_argument("--dry-run", action="store_true")
    p_au.set_defaults(func=cmd_assign_users)

    p_ru = sub.add_parser("remove-users", help="Remove licenses from users (write).")
    p_ru.add_argument("--project", required=True)
    p_ru.add_argument("--users", nargs="+", required=True)
    p_ru.add_argument("--location", default="global")
    p_ru.add_argument("--endpoint-location", default="global")
    p_ru.add_argument("--dry-run", action="store_true")
    p_ru.set_defaults(func=cmd_remove_users)

    p_dist = sub.add_parser("distribute", help="Distribute billing account licenses to a project (write).")
    p_dist.add_argument("--billing-account", required=True)
    p_dist.add_argument("--billing-license-config", required=True)
    p_dist.add_argument("--quota-project", required=True)
    p_dist.add_argument("--target-project-number", required=True)
    p_dist.add_argument("--count", type=int, required=True)
    p_dist.add_argument("--location", default="global")
    p_dist.add_argument("--endpoint-location", default="global")
    p_dist.add_argument("--license-config", default="")
    p_dist.add_argument("--dry-run", action="store_true")
    p_dist.set_defaults(func=cmd_distribute)

    p_rec = sub.add_parser("reclaim", help="Reclaim licenses back to billing account (write, 1x/day limit).")
    p_rec.add_argument("--billing-account", required=True)
    p_rec.add_argument("--billing-license-config", required=True)
    p_rec.add_argument("--quota-project", required=True)
    p_rec.add_argument("--target-project-number", required=True)
    p_rec.add_argument("--license-config", required=True)
    p_rec.add_argument("--count", type=int, required=True)
    p_rec.add_argument("--location", default="global")
    p_rec.add_argument("--endpoint-location", default="global")
    p_rec.add_argument("--dry-run", action="store_true")
    p_rec.set_defaults(func=cmd_reclaim)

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

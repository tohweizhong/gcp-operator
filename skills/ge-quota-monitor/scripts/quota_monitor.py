#!/usr/bin/env python3
"""Zero-dependency CLI to check Gemini Enterprise weekly pooled WTU quota from Cloud Monitoring."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

TIERS = ("enterprise_standard", "enterprise_plus", "business", "consumption_only")
SVC = "discoveryengine.googleapis.com"
WEEK_SECONDS = 604800


def get_access_token() -> str:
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


def default_http_get(
    url: str,
    headers: dict[str, str],
    params: dict[str, str],
    timeout: int = 120,
) -> tuple[int, dict[str, Any]]:
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full_url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            return err.code, (json.loads(raw) if raw else {})
        except ValueError:
            return err.code, {"error": {"code": err.code, "message": raw}}


def _fmt_duration(seconds: int) -> str:
    secs = max(0, int(seconds))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    return f"{days}d {hours}h {minutes}m"


def _iso_utc(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate_quota_series(
    project: str,
    region: str,
    tier: str,
    usage_json: dict[str, Any],
    limit_json: dict[str, Any],
    *,
    now_epoch: int | None = None,
) -> dict[str, Any]:
    """Compute weekly pooled WTU status, utilization, and reset countdown from Cloud Monitoring series."""
    if usage_json.get("error") or limit_json.get("error"):
        return {
            "project": project,
            "region": region,
            "tier": tier,
            "status": "ERROR",
            "usage_error": usage_json.get("error"),
            "limit_error": limit_json.get("error"),
        }

    now = int(now_epoch if now_epoch is not None else dt.datetime.now(tz=dt.timezone.utc).timestamp())

    u_series = usage_json.get("timeSeries") or []
    l_series = limit_json.get("timeSeries") or []

    us = (
        sorted(u_series, key=lambda s: int((s.get("metric") or {}).get("labels", {}).get("window_start_time") or 0))[-1]
        if u_series
        else None
    )
    ls = (
        sorted(l_series, key=lambda s: (((s.get("points") or [{}])[0].get("interval") or {}).get("endTime") or ""))[-1]
        if l_series
        else None
    )

    def _int_val(series: dict[str, Any] | None) -> int | None:
        if not series:
            return None
        pts = series.get("points") or []
        if not pts:
            return None
        val = (pts[0].get("value") or {}).get("int64Value")
        return int(val) if val is not None else None

    raw_used = _int_val(us)
    limit = _int_val(ls)
    wstart_raw = (us.get("metric") or {}).get("labels", {}).get("window_start_time") if us else None
    wstart = int(wstart_raw) if wstart_raw is not None else None
    wreset = (wstart + WEEK_SECONDS) if wstart is not None else None
    expired = bool(wreset is not None and wreset <= now)
    used = 0 if expired else raw_used
    remaining = max(limit - used, 0) if (used is not None and limit is not None and limit > 0) else None
    utilization_pct = round((used * 100.0) / limit, 2) if (used is not None and limit is not None and limit > 0) else None

    if limit is None:
        status = "NO LIMIT DATA"
        status_detail = "NO LIMIT DATA (verify tier, region, or active licenses)"
    elif limit < 0:
        status = "UNLIMITED"
        status_detail = "UNLIMITED (PAYG / Consumption)"
    elif raw_used is None:
        status = "IDLE"
        status_detail = "IDLE (no usage recorded in last 7 days)"
    elif expired:
        status = "RESET / IDLE"
        status_detail = "RESET / IDLE (last 7d window expired; next request starts a new window)"
    elif used is not None and used >= limit:
        status = "EXHAUSTED"
        status_detail = "EXHAUSTED (100%+ of weekly pool used)"
    elif used is not None and (used / limit) >= 0.8:
        status = "WARNING"
        status_detail = "WARNING (>=80% of weekly pool used)"
    else:
        status = "OK"
        status_detail = "OK"

    limit_name = (
        ((ls or {}).get("metric") or {}).get("labels", {}).get("limit_name")
        or ((us or {}).get("metric") or {}).get("labels", {}).get("limit_name")
        or "N/A"
    )
    last_sample = (
        ((((us or {}).get("points") or [{}])[0].get("interval") or {}).get("endTime"))
        or ((((ls or {}).get("points") or [{}])[0].get("interval") or {}).get("endTime"))
        or "N/A"
    )

    return {
        "project": project,
        "region": region,
        "tier": tier,
        "limit_name": limit_name,
        "status": status,
        "status_detail": status_detail,
        "used_wtus": used,
        "raw_used_wtus": raw_used,
        "limit_wtus": limit,
        "remaining_wtus": remaining,
        "utilization_pct": utilization_pct,
        "window_start_utc": _iso_utc(wstart) if wstart is not None else None,
        "window_reset_utc": _iso_utc(wreset) if wreset is not None else None,
        "window_expired": expired,
        "reset_in": _fmt_duration(wreset - now) if (wreset is not None and not expired) else None,
        "last_sample": last_sample,
        "windows_found": len(u_series),
    }


def fetch_tier_quota(
    project: str,
    region: str,
    tier: str,
    *,
    token: str | None = None,
    http_get: Callable[..., tuple[int, dict[str, Any]]] = default_http_get,
    now_dt: dt.datetime | None = None,
) -> dict[str, Any]:
    tok = token or get_access_token()
    now = now_dt or dt.datetime.now(tz=dt.timezone.utc)
    start = now - dt.timedelta(days=7)
    start_iso = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    url = f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries"
    headers = {
        "Authorization": f"Bearer {tok}",
        "X-Goog-User-Project": project,
    }
    metric_base = f"agentic_wtu_tier_{tier}_pp_weekly_regional"

    _, usage_json = http_get(
        url,
        headers,
        {
            "filter": f'metric.type="{SVC}/quota/ratev2/{metric_base}/net_usage" AND metric.labels.regional_location="{region}"',
            "interval.startTime": start_iso,
            "interval.endTime": end_iso,
        },
    )
    _, limit_json = http_get(
        url,
        headers,
        {
            "filter": f'metric.type="{SVC}/quota/ratev2/{metric_base}/limit" AND metric.labels.regional_location="{region}"',
            "interval.startTime": start_iso,
            "interval.endTime": end_iso,
        },
    )
    return evaluate_quota_series(
        project, region, tier, usage_json, limit_json, now_epoch=int(now.timestamp())
    )


def _format_human(rec: dict[str, Any]) -> str:
    if rec.get("status") == "ERROR":
        return f"ERROR ({rec['tier']}): usage={rec.get('usage_error')} limit={rec.get('limit_error')}"

    lim = rec["limit_wtus"]
    lim_str = "N/A" if lim is None else ("Unlimited (-1)" if lim < 0 else f"{lim:,}")
    if rec["window_expired"] and rec["raw_used_wtus"] is not None:
        used_str = f"0 active (prior window ended at {rec['raw_used_wtus']:,})"
    elif rec["used_wtus"] is not None:
        used_str = f"{rec['used_wtus']:,}"
    else:
        used_str = "0 (no samples in last 7d)"
    rem_str = (
        f"{rec['remaining_wtus']:,} WTUs"
        if rec["remaining_wtus"] is not None
        else ("Unlimited" if (lim is not None and lim < 0) else "N/A")
    )
    util_str = f"{rec['utilization_pct']}%" if rec["utilization_pct"] is not None else "N/A"
    reset_str = "N/A"
    if rec["window_reset_utc"]:
        suffix = "[expired]" if rec["window_expired"] else f"[in {rec['reset_in']}]"
        reset_str = f"{rec['window_reset_utc']}  {suffix}"

    lines = [
        "=" * 66,
        f"Gemini Enterprise Weekly Pooled WTU Quota ({rec['tier']})",
        "=" * 66,
        f"  Project      : {rec['project']}",
        f"  Region       : {rec['region']}",
        f"  Limit Name   : {rec['limit_name']}",
        f"  Status       : {rec['status_detail']}",
        "-" * 66,
        f"  Used (WTUs)  : {used_str}",
        f"  Limit (WTUs) : {lim_str}",
        f"  Remaining    : {rem_str}",
        f"  Utilization  : {util_str}",
        "-" * 66,
        f"  Window Start : {rec['window_start_utc'] or 'N/A'}",
        f"  Window Reset : {reset_str}",
        f"  Last Sample  : {rec['last_sample']}",
        "=" * 66,
    ]
    return "\n".join(lines)


def cmd_check(args: argparse.Namespace) -> int:
    tiers = list(TIERS) if args.all_tiers else [args.tier]
    results = [fetch_tier_quota(args.project, args.region, t) for t in tiers]
    if args.json:
        print(json.dumps(results if args.all_tiers else results[0], indent=2))
        return 0
    for rec in results:
        print(_format_human(rec))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only Gemini Enterprise weekly pooled WTU quota monitor."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check weekly pooled WTU usage and limits.")
    p_check.add_argument("--project", required=True, help="Target Google Cloud project ID.")
    p_check.add_argument("--region", default="global", help="Regional location: global, us, or eu.")
    p_check.add_argument(
        "--tier",
        choices=list(TIERS),
        default="enterprise_standard",
        help="Quota tier (ignored if --all-tiers is set).",
    )
    p_check.add_argument("--all-tiers", action="store_true", help="Check all four quota tiers.")
    p_check.add_argument("--json", action="store_true", help="Output structured JSON.")
    p_check.set_defaults(func=cmd_check)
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

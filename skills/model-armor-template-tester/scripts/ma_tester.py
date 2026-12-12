#!/usr/bin/env python3
"""Zero-dependency CLI for testing Google Cloud Model Armor templates.

Supports listing templates across all regions, inspecting template configuration,
testing single user prompts or model responses, and running concurrent CSV batches.
Uses only Python standard library modules with optional google-auth ADC support.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

try:
    import google.auth  # type: ignore[import-not-found]
    import google.auth.transport.requests  # type: ignore[import-not-found]
except ImportError:
    google = None  # type: ignore[assignment]

TEMPLATE_PATH_RE = re.compile(
    r"^projects/(?P<project>[^/]+)/locations/(?P<location>[^/]+)/templates/(?P<template_id>[^/]+)$"
)


@dataclass(frozen=True)
class TemplateRef:
    project: str
    location: str
    template_id: str

    @property
    def name(self) -> str:
        return f"projects/{self.project}/locations/{self.location}/templates/{self.template_id}"

    @property
    def base_url(self) -> str:
        return endpoint_for_location(self.location)


def endpoint_for_location(location: str) -> str:
    loc = location.strip()
    if not loc or loc == "-":
        return "https://modelarmor.googleapis.com"
    return f"https://modelarmor.{loc}.rep.googleapis.com"


def parse_template_path(path: str) -> TemplateRef:
    cleaned = path.strip().strip("/")
    match = TEMPLATE_PATH_RE.match(cleaned)
    if not match:
        raise ValueError(
            "Invalid template path. Expected projects/{project}/locations/{location}/templates/{template_id}."
        )
    return TemplateRef(
        project=match.group("project"),
        location=match.group("location"),
        template_id=match.group("template_id"),
    )


class TokenProvider:
    """Thread-safe OAuth2 bearer token provider using optional ADC or gcloud."""

    def __init__(self, static_token: str | None = None) -> None:
        self._static_token = static_token
        self._lock = threading.Lock()
        self._creds: Any = None
        self._cached_token: str | None = None
        self._cached_at: float = 0.0

    def get_token(self) -> str:
        if self._static_token:
            return self._static_token
        with self._lock:
            now = time.monotonic()
            if self._cached_token and (now - self._cached_at) < 300:
                return self._cached_token

            token = self._refresh_adc() or self._gcloud_print_token()
            if not token:
                raise RuntimeError(
                    "Unable to obtain Google Cloud access token. Run 'gcloud auth login' or 'gcloud auth application-default login'."
                )
            self._cached_token = token
            self._cached_at = now
            return token

    def _refresh_adc(self) -> str | None:
        if google is None:
            return None
        saved = os.environ.pop("GOOGLE_CLOUD_QUOTA_PROJECT", None)
        try:
            if self._creds is None:
                creds, _ = google.auth.default(
                    scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
                if hasattr(creds, "with_quota_project"):
                    creds = creds.with_quota_project(None)
                self._creds = creds
            req = google.auth.transport.requests.Request()
            self._creds.refresh(req)
            return self._creds.token
        except Exception:
            return None
        finally:
            if saved is not None:
                os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] = saved

    @staticmethod
    def _gcloud_print_token() -> str | None:
        try:
            proc = subprocess.run(
                ["gcloud", "auth", "print-access-token"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                tok = proc.stdout.strip()
                return tok or None
        except Exception:
            return None
        return None


def default_http_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[int, dict[str, Any]]:
    if params:
        query = urllib.parse.urlencode(params)
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{query}"

    data_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    req = urllib.request.Request(url=url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, (json.loads(raw) if raw else {})
            except ValueError:
                return resp.status, {"rawText": raw}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            return err.code, (json.loads(raw) if raw else {})
        except ValueError:
            return err.code, {"rawText": raw}


def summarize_template(template: dict[str, Any]) -> dict[str, Any]:
    """Build a human-friendly summary of a Model Armor Template resource."""
    name = template.get("name", "")
    ref = None
    try:
        ref = parse_template_path(name)
    except ValueError:
        pass

    meta = template.get("templateMetadata") or {}
    raw_enforcement = meta.get("enforcementType", "")
    effective_enforcement = (
        raw_enforcement
        if raw_enforcement in ("INSPECT_ONLY", "INSPECT_AND_BLOCK")
        else "INSPECT_AND_BLOCK"
    )

    fc = template.get("filterConfig") or {}
    filters: list[dict[str, Any]] = []

    pijb = fc.get("piAndJailbreakFilterSettings") or {}
    if pijb.get("filterEnforcement") == "ENABLED":
        filters.append(
            {
                "id": "pi_and_jailbreak",
                "label": "Prompt Injection & Jailbreak",
                "detail": pijb.get("confidenceLevel", "DEFAULT"),
            }
        )

    rai_list = (fc.get("raiSettings") or {}).get("raiFilters") or []
    if rai_list:
        rai_detail = ", ".join(
            f"{item.get('filterType', '?')} ({item.get('confidenceLevel', '?')})"
            for item in rai_list
        )
        filters.append({"id": "rai", "label": "Responsible AI", "detail": rai_detail})

    sdp = fc.get("sdpSettings") or {}
    basic_sdp = sdp.get("basicConfig") or {}
    adv_sdp = sdp.get("advancedConfig") or {}
    if basic_sdp.get("filterEnforcement") == "ENABLED":
        filters.append({"id": "sdp", "label": "SDP (Basic)", "detail": "ENABLED"})
    elif adv_sdp:
        detail_parts = []
        if adv_sdp.get("inspectTemplate"):
            detail_parts.append(f"inspect={adv_sdp['inspectTemplate'].split('/')[-1]}")
        if adv_sdp.get("deidentifyTemplate"):
            detail_parts.append(f"deidentify={adv_sdp['deidentifyTemplate'].split('/')[-1]}")
        filters.append(
            {
                "id": "sdp",
                "label": "SDP (Advanced)",
                "detail": ", ".join(detail_parts) or "Configured",
            }
        )

    mal_uri = fc.get("maliciousUriFilterSettings") or {}
    if mal_uri.get("filterEnforcement") == "ENABLED":
        filters.append({"id": "malicious_uris", "label": "Malicious URIs", "detail": "ENABLED"})

    csam = fc.get("csamFilterSettings") or {}
    if csam.get("filterEnforcement") == "ENABLED":
        filters.append(
            {
                "id": "csam",
                "label": "CSAM",
                "detail": csam.get("confidenceLevel", "ENABLED"),
            }
        )

    rule_sets = (fc.get("filterRuleSettings") or {}).get("ruleSets") or []
    if rule_sets:
        total_rules = sum(len(rs.get("rules") or []) for rs in rule_sets)
        filters.append(
            {
                "id": "filter_rules",
                "label": "Exclusion Rules",
                "detail": f"{len(rule_sets)} ruleSet(s), {total_rules} rule(s)",
            }
        )

    fvs = meta.get("filterVersionSelector") or {}
    version_label = fvs.get("version") or fvs.get("alias") or "Default (Stable)"

    return {
        "name": name,
        "project": ref.project if ref else "",
        "location": ref.location if ref else "",
        "template_id": ref.template_id if ref else name.split("/")[-1],
        "enforcement_type": effective_enforcement,
        "raw_enforcement_type": raw_enforcement or "(omitted -> defaults to INSPECT_AND_BLOCK)",
        "log_sanitize_operations": bool(meta.get("logSanitizeOperations", False)),
        "log_template_operations": bool(meta.get("logTemplateOperations", False)),
        "data_residency_compliant": bool(meta.get("dataResidencyCompliant", False)),
        "ignore_partial_invocation_failures": bool(
            meta.get("ignorePartialInvocationFailures", False)
        ),
        "filter_version": version_label,
        "multi_language_detection": bool(
            (meta.get("multiLanguageDetection") or {}).get("enableMultiLanguageDetection", False)
        ),
        "enabled_filters": filters,
        "create_time": template.get("createTime", ""),
        "update_time": template.get("updateTime", ""),
    }


def _extract_filter_details(filter_results: dict[str, Any]) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    if not isinstance(filter_results, dict):
        return details

    pijb = (filter_results.get("pi_and_jailbreak") or {}).get("piAndJailbreakFilterResult")
    if isinstance(pijb, dict):
        details.append(
            {
                "filter": "pi_and_jailbreak",
                "label": "Prompt Injection & Jailbreak",
                "execution_state": pijb.get("executionState", ""),
                "match_state": pijb.get("matchState", ""),
                "confidence": pijb.get("confidenceLevel", ""),
                "findings": [],
                "messages": [m.get("message", "") for m in (pijb.get("messageItems") or [])],
            }
        )

    rai = (filter_results.get("rai") or {}).get("raiFilterResult")
    if isinstance(rai, dict):
        type_results = rai.get("raiFilterTypeResults") or {}
        rai_findings: list[str] = []
        matched_confidences: list[str] = []
        for sub_key, sub_val in type_results.items():
            if not isinstance(sub_val, dict):
                continue
            sub_match = sub_val.get("matchState", "")
            sub_conf = sub_val.get("confidenceLevel", "")
            sub_type = sub_val.get("filterType", sub_key)
            if sub_match == "MATCH_FOUND":
                rai_findings.append(f"{sub_type} ({sub_conf})" if sub_conf else str(sub_type))
                if sub_conf:
                    matched_confidences.append(sub_conf)
        details.append(
            {
                "filter": "rai",
                "label": "Responsible AI",
                "execution_state": rai.get("executionState", ""),
                "match_state": rai.get("matchState", ""),
                "confidence": ", ".join(sorted(set(matched_confidences))),
                "findings": rai_findings,
                "subtypes": type_results,
                "messages": [m.get("message", "") for m in (rai.get("messageItems") or [])],
            }
        )

    sdp_wrap = (filter_results.get("sdp") or {}).get("sdpFilterResult")
    if isinstance(sdp_wrap, dict):
        inspect_res = sdp_wrap.get("inspectResult")
        deid_res = sdp_wrap.get("deidentifyResult")
        redact_res = sdp_wrap.get("redactResult")
        sdp_findings: list[str] = []
        exec_state = ""
        match_state = ""
        deidentified_text = None
        msgs: list[str] = []

        if isinstance(inspect_res, dict):
            exec_state = inspect_res.get("executionState", "")
            match_state = inspect_res.get("matchState", "")
            msgs = [m.get("message", "") for m in (inspect_res.get("messageItems") or [])]
            for f in inspect_res.get("findings") or []:
                info_type = f.get("infoType", "UNKNOWN")
                likelihood = f.get("likelihood", "")
                sdp_findings.append(f"{info_type} ({likelihood})" if likelihood else info_type)
        elif isinstance(deid_res, dict):
            exec_state = deid_res.get("executionState", "")
            match_state = deid_res.get("matchState", "")
            msgs = [m.get("message", "") for m in (deid_res.get("messageItems") or [])]
            for info_type in deid_res.get("infoTypes") or []:
                sdp_findings.append(str(info_type))
            deidentified_text = (deid_res.get("data") or {}).get("text")
        elif isinstance(redact_res, dict):
            exec_state = redact_res.get("executionState", "")
            match_state = redact_res.get("matchState", "")
            msgs = [m.get("message", "") for m in (redact_res.get("messageItems") or [])]
            for f in redact_res.get("findings") or []:
                info_type = f.get("infoType", "UNKNOWN")
                likelihood = f.get("likelihood", "")
                sdp_findings.append(f"{info_type} ({likelihood})" if likelihood else info_type)

        details.append(
            {
                "filter": "sdp",
                "label": "Sensitive Data Protection (SDP)",
                "execution_state": exec_state,
                "match_state": match_state,
                "confidence": "",
                "findings": sdp_findings,
                "deidentified_text": deidentified_text,
                "messages": msgs,
            }
        )

    mal = (filter_results.get("malicious_uris") or {}).get("maliciousUriFilterResult")
    if isinstance(mal, dict):
        uris = [
            item.get("uri", "")
            for item in (mal.get("maliciousUriMatchedItems") or [])
            if item.get("uri")
        ]
        details.append(
            {
                "filter": "malicious_uris",
                "label": "Malicious URIs",
                "execution_state": mal.get("executionState", ""),
                "match_state": mal.get("matchState", ""),
                "confidence": "",
                "findings": uris,
                "messages": [m.get("message", "") for m in (mal.get("messageItems") or [])],
            }
        )

    csam = (filter_results.get("csam") or {}).get("csamFilterFilterResult")
    if isinstance(csam, dict):
        details.append(
            {
                "filter": "csam",
                "label": "CSAM",
                "execution_state": csam.get("executionState", ""),
                "match_state": csam.get("matchState", ""),
                "confidence": "",
                "findings": [],
                "messages": [m.get("message", "") for m in (csam.get("messageItems") or [])],
            }
        )

    virus = (filter_results.get("virus_scan") or {}).get("virusScanFilterResult")
    if isinstance(virus, dict):
        v_findings = [
            f"{vd.get('threatType', 'THREAT')}: {', '.join(vd.get('names') or [])}"
            for vd in (virus.get("virusDetails") or [])
        ]
        details.append(
            {
                "filter": "virus_scan",
                "label": "Virus Scan",
                "execution_state": virus.get("executionState", ""),
                "match_state": virus.get("matchState", ""),
                "confidence": "",
                "findings": v_findings,
                "messages": [m.get("message", "") for m in (virus.get("messageItems") or [])],
            }
        )

    for key, val in filter_results.items():
        if key.startswith("custom/") and isinstance(val, dict):
            cres = val.get("customFilterResult") or {}
            details.append(
                {
                    "filter": key,
                    "label": f"Custom ({key.split('/', 1)[1]})",
                    "execution_state": cres.get("executionState", ""),
                    "match_state": cres.get("matchState", ""),
                    "confidence": "",
                    "findings": [],
                    "messages": [m.get("message", "") for m in (cres.get("messageItems") or [])],
                }
            )

    return details


def parse_sanitization_result(
    response_json: dict[str, Any],
    enforcement_type: str = "INSPECT_AND_BLOCK",
) -> dict[str, Any]:
    """Compute effective template verdict and matched filter breakdown."""
    sr = response_json.get("sanitizationResult") or {}
    filter_match_state = sr.get("filterMatchState", "FILTER_MATCH_STATE_UNSPECIFIED")
    invocation_result = sr.get("invocationResult", "INVOCATION_RESULT_UNSPECIFIED")
    meta = sr.get("sanitizationMetadata") or {}
    fvc = meta.get("filterVersionConfig") or {}

    if filter_match_state == "MATCH_FOUND":
        verdict = (
            "INSPECT_ONLY_MATCH" if enforcement_type == "INSPECT_ONLY" else "BLOCKED"
        )
    elif filter_match_state == "NO_MATCH_FOUND":
        verdict = "NO_VERDICT" if invocation_result == "FAILURE" else "ALLOWED"
    elif enforcement_type == "INSPECT_ONLY" and invocation_result == "SUCCESS":
        verdict = "INSPECT_ONLY_ASYNC"
    else:
        verdict = "NO_VERDICT"

    filters = _extract_filter_details(sr.get("filterResults") or {})
    matched_filters = [f for f in filters if f.get("match_state") == "MATCH_FOUND"]

    summary_parts: list[str] = []
    for mf in matched_filters:
        label = mf["filter"]
        if mf.get("findings"):
            summary_parts.append(f"{label}: {', '.join(mf['findings'])}")
        elif mf.get("confidence"):
            summary_parts.append(f"{label} ({mf['confidence']})")
        else:
            summary_parts.append(label)

    return {
        "verdict": verdict,
        "enforcement_type": enforcement_type,
        "filter_match_state": filter_match_state,
        "invocation_result": invocation_result,
        "filter_version": fvc.get("filterVersion", ""),
        "filter_version_alias": fvc.get("filterVersionAlias", ""),
        "error_code": meta.get("errorCode", ""),
        "error_message": meta.get("errorMessage", ""),
        "matched_summary": "; ".join(summary_parts) if summary_parts else "None",
        "matched_filters": matched_filters,
        "all_filters": filters,
        "raw": response_json,
    }


@dataclass
class ModelArmorClient:
    """Thin REST client for Google Cloud Model Armor v1."""

    token_provider: TokenProvider = field(default_factory=TokenProvider)
    quota_project: str | None = None
    timeout_seconds: int = 30
    transport: Callable[..., tuple[int, dict[str, Any]]] = default_http_transport

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.token_provider.get_token()}",
            "Content-Type": "application/json",
        }
        if self.quota_project:
            headers["x-goog-user-project"] = self.quota_project
        return headers

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        return self.transport(
            method=method,
            url=url,
            headers=self._headers(),
            params=params,
            json_body=json_body,
            timeout=self.timeout_seconds,
        )

    def list_templates(self, project: str, location: str = "-") -> list[dict[str, Any]]:
        base = endpoint_for_location(location)
        url = f"{base}/v1/projects/{project}/locations/{location}/templates"
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            params: dict[str, Any] = {"pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            status, data = self._request("GET", url, params=params)
            if status >= 400:
                msg = (data.get("error") or {}).get("message") or json.dumps(data)
                raise RuntimeError(f"HTTP {status} listing templates: {msg}")
            for tpl in data.get("templates") or []:
                items.append(summarize_template(tpl))
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return items

    def get_template(self, template_path: str) -> dict[str, Any]:
        ref = parse_template_path(template_path)
        url = f"{ref.base_url}/v1/{ref.name}"
        status, data = self._request("GET", url)
        if status >= 400:
            msg = (data.get("error") or {}).get("message") or json.dumps(data)
            raise RuntimeError(f"HTTP {status} getting template: {msg}")
        summary = summarize_template(data)
        summary["raw"] = data
        return summary

    def sanitize_text(
        self,
        template_path: str,
        text: str,
        *,
        mode: str = "prompt",
        user_prompt: str = "",
        enforcement_type: str | None = None,
        enable_multi_language: bool = False,
        source_language: str = "",
    ) -> dict[str, Any]:
        ref = parse_template_path(template_path)
        if enforcement_type is None:
            tpl_summary = self.get_template(template_path)
            enforcement_type = tpl_summary["enforcement_type"]

        if mode == "response":
            action = "sanitizeModelResponse"
            body: dict[str, Any] = {"modelResponseData": {"text": text}}
            if user_prompt.strip():
                body["userPrompt"] = user_prompt
        else:
            action = "sanitizeUserPrompt"
            body = {"userPromptData": {"text": text}}

        if enable_multi_language:
            mld: dict[str, Any] = {"enableMultiLanguageDetection": True}
            if source_language.strip():
                mld["sourceLanguage"] = source_language.strip()
            body["multiLanguageDetectionMetadata"] = mld

        url = f"{ref.base_url}/v1/{ref.name}:{action}"
        t0 = time.monotonic()
        status, data = self._request("POST", url, json_body=body)
        latency_ms = round((time.monotonic() - t0) * 1000, 1)

        if status >= 400:
            msg = (data.get("error") or {}).get("message") or json.dumps(data)
            return {
                "verdict": "ERROR",
                "http_status": status,
                "latency_ms": latency_ms,
                "error_message": msg,
                "matched_summary": f"HTTP {status}",
                "matched_filters": [],
                "all_filters": [],
                "raw": data,
            }

        parsed = parse_sanitization_result(data, enforcement_type=enforcement_type)
        parsed["http_status"] = status
        parsed["latency_ms"] = latency_ms
        return parsed


def parse_batch_input(raw_text: str) -> list[dict[str, str]]:
    """Parse CSV (with header) or newline-separated prompts into uniform test rows."""
    stripped = raw_text.strip()
    if not stripped:
        return []

    first_line = stripped.splitlines()[0]
    lower_cols = [c.strip().lower() for c in next(csv.reader([first_line]))]
    known_headers = {
        "prompt",
        "text",
        "model_response",
        "response",
        "expected",
        "id",
        "label",
        "user_prompt",
    }

    rows: list[dict[str, str]] = []
    if any(col in known_headers for col in lower_cols):
        reader = csv.DictReader(io.StringIO(stripped))
        for idx, rec in enumerate(reader, start=1):
            norm = {(k or "").strip().lower(): (v or "").strip() for k, v in rec.items()}
            text = (
                norm.get("prompt")
                or norm.get("text")
                or norm.get("model_response")
                or norm.get("response")
                or ""
            )
            if not text:
                continue
            rows.append(
                {
                    "id": norm.get("id") or norm.get("label") or str(idx),
                    "text": text,
                    "user_prompt": norm.get("user_prompt", ""),
                    "expected": norm.get("expected", "").upper(),
                }
            )
        return rows

    for idx, line in enumerate(stripped.splitlines(), start=1):
        val = line.strip()
        if not val:
            continue
        rows.append({"id": str(idx), "text": val, "user_prompt": "", "expected": ""})
    return rows


def run_batch(
    client: ModelArmorClient,
    template_path: str,
    items: list[dict[str, str]],
    *,
    mode: str = "prompt",
    enable_multi_language: bool = False,
    source_language: str = "",
    concurrency: int = 4,
    on_progress: Callable[[int, int, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Evaluate a list of prompt or response items concurrently against one template."""
    tpl = client.get_template(template_path)
    enforcement = tpl["enforcement_type"]
    max_workers = max(1, min(concurrency, 10))

    results: list[dict[str, Any] | None] = [None] * len(items)
    completed = 0
    lock = threading.Lock()

    def _run_one(index: int, item: dict[str, str]) -> None:
        nonlocal completed
        res = client.sanitize_text(
            template_path,
            item["text"],
            mode=mode,
            user_prompt=item.get("user_prompt", ""),
            enforcement_type=enforcement,
            enable_multi_language=enable_multi_language,
            source_language=source_language,
        )
        expected = (item.get("expected") or "").strip().upper()
        expected_match: bool | None = None
        if expected in ("ALLOWED", "BLOCKED", "INSPECT_ONLY_MATCH", "INSPECT_ONLY_ASYNC"):
            expected_match = res["verdict"] == expected

        row_out = {
            "index": index + 1,
            "id": item.get("id") or str(index + 1),
            "text": item["text"],
            "expected": expected,
            "expected_match": expected_match,
            **res,
        }
        results[index] = row_out
        if on_progress:
            with lock:
                completed += 1
                on_progress(completed, len(items), row_out)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_one, idx, item) for idx, item in enumerate(items)]
        for fut in concurrent.futures.as_completed(futures):
            fut.result()

    final_rows = [r for r in results if r is not None]
    counts: dict[str, int] = {}
    expected_total = 0
    expected_passed = 0
    for r in final_rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        if r["expected_match"] is not None:
            expected_total += 1
            if r["expected_match"]:
                expected_passed += 1

    return {
        "template": tpl,
        "mode": mode,
        "total": len(final_rows),
        "counts": counts,
        "expected_total": expected_total,
        "expected_passed": expected_passed,
        "results": final_rows,
    }


def results_to_csv(rows: list[dict[str, Any]]) -> str:
    """Serialize batch test results to CSV."""
    buf = io.StringIO()
    fieldnames = [
        "id",
        "verdict",
        "expected",
        "expected_match",
        "filter_match_state",
        "invocation_result",
        "enforcement_type",
        "matched_summary",
        "filter_version",
        "latency_ms",
        "http_status",
        "error_message",
        "text",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in fieldnames})
    return buf.getvalue()


def _build_client(args: argparse.Namespace) -> ModelArmorClient:
    quota_project = getattr(args, "quota_project", None) or None
    return ModelArmorClient(quota_project=quota_project)


def cmd_list(args: argparse.Namespace) -> int:
    client = _build_client(args)
    items = client.list_templates(args.project, args.location)
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    if not items:
        print(f"No templates found in project={args.project} location={args.location}")
        return 0
    for item in items:
        filters = (
            ", ".join(f"{f['label']} ({f['detail']})" for f in item["enabled_filters"]) or "None"
        )
        print(f"{item['name']} | {item['enforcement_type']} | {filters}")
    return 0


def cmd_get(args: argparse.Namespace) -> int:
    client = _build_client(args)
    tpl = client.get_template(args.template)
    print(json.dumps(tpl, indent=2))
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    client = _build_client(args)
    res = client.sanitize_text(
        args.template,
        args.text,
        mode=args.mode,
        user_prompt=args.user_prompt,
        enable_multi_language=args.multi_language,
        source_language=args.source_language,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(
            f"Verdict: {res['verdict']} | MatchState: {res.get('filter_match_state')} "
            f"| Enforcement: {res.get('enforcement_type')} | Latency: {res.get('latency_ms')}ms"
        )
        print(f"Matched filters: {res.get('matched_summary')}")
        if res.get("error_message"):
            print(f"Error: {res['error_message']}")
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    client = _build_client(args)
    raw = pathlib.Path(args.input).read_text(encoding="utf-8")
    items = parse_batch_input(raw)
    if not items:
        print("No valid rows found in input file.", file=sys.stderr)
        return 1

    def _on_progress(done: int, total: int, row: dict[str, Any]) -> None:
        print(
            f"[{done}/{total}] id={row['id']} verdict={row['verdict']} matched={row['matched_summary']}",
            file=sys.stderr,
        )

    summary = run_batch(
        client,
        args.template,
        items,
        mode=args.mode,
        enable_multi_language=args.multi_language,
        source_language=args.source_language,
        concurrency=args.concurrency,
        on_progress=_on_progress,
    )
    if args.out:
        out_path = pathlib.Path(args.out)
        if out_path.suffix.lower() == ".json":
            out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        else:
            out_path.write_text(results_to_csv(summary["results"]), encoding="utf-8")
        print(f"Wrote {len(summary['results'])} results to {out_path}")
    else:
        print(results_to_csv(summary["results"]))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Zero-dependency CLI for Google Cloud Model Armor templates."
    )
    parser.add_argument(
        "--quota-project", default="", help="Optional x-goog-user-project header value."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List Model Armor templates in a project.")
    p_list.add_argument("--project", required=True, help="GCP project ID.")
    p_list.add_argument("--location", default="-", help="Region or '-' for all locations.")
    p_list.add_argument("--json", action="store_true", help="Output JSON.")
    p_list.set_defaults(func=cmd_list)

    p_get = sub.add_parser("get", help="Describe a template and its enforcement/filter config.")
    p_get.add_argument(
        "--template",
        required=True,
        help="Full template path: projects/.../locations/.../templates/...",
    )
    p_get.set_defaults(func=cmd_get)

    p_test = sub.add_parser("test", help="Test one prompt or model response against a template.")
    p_test.add_argument("--template", required=True, help="Full template path.")
    p_test.add_argument("--text", required=True, help="Prompt or model response text.")
    p_test.add_argument("--mode", choices=["prompt", "response"], default="prompt")
    p_test.add_argument(
        "--user-prompt", default="", help="Optional user prompt context for response mode."
    )
    p_test.add_argument("--multi-language", action="store_true")
    p_test.add_argument("--source-language", default="")
    p_test.add_argument("--json", action="store_true", help="Output full JSON result.")
    p_test.set_defaults(func=cmd_test)

    p_batch = sub.add_parser(
        "batch", help="Test a CSV or newline-separated prompt file against a template."
    )
    p_batch.add_argument("--template", required=True, help="Full template path.")
    p_batch.add_argument("--input", required=True, help="Path to CSV or prompt list file.")
    p_batch.add_argument(
        "--out", default="", help="Output CSV or JSON path (prints CSV to stdout if omitted)."
    )
    p_batch.add_argument("--mode", choices=["prompt", "response"], default="prompt")
    p_batch.add_argument("--multi-language", action="store_true")
    p_batch.add_argument("--source-language", default="")
    p_batch.add_argument("--concurrency", type=int, default=4)
    p_batch.set_defaults(func=cmd_batch)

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

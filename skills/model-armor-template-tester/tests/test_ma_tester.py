"""Offline unit tests for the Model Armor Template Tester CLI."""

from __future__ import annotations

import pathlib
import sys
import unittest
from typing import Any

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ma_tester  # noqa: E402


class _FakeTransport:
    def __init__(self, enforcement_type: str = "") -> None:
        self.enforcement_type = enforcement_type
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: int = 30,
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append({"method": method, "url": url, "params": params, "json_body": json_body})
        if url.endswith("/locations/-/templates"):
            return 200, {
                "templates": [
                    {
                        "name": "projects/demo-proj/locations/asia-southeast1/templates/tpl-a",
                        "filterConfig": {
                            "piAndJailbreakFilterSettings": {
                                "filterEnforcement": "ENABLED",
                                "confidenceLevel": "LOW_AND_ABOVE",
                            }
                        },
                        "templateMetadata": {"logSanitizeOperations": True},
                    }
                ]
            }
        if url.endswith("/templates/tpl-a"):
            meta: dict[str, Any] = {"logSanitizeOperations": True}
            if self.enforcement_type:
                meta["enforcementType"] = self.enforcement_type
            return 200, {
                "name": "projects/demo-proj/locations/asia-southeast1/templates/tpl-a",
                "filterConfig": {
                    "piAndJailbreakFilterSettings": {
                        "filterEnforcement": "ENABLED",
                        "confidenceLevel": "LOW_AND_ABOVE",
                    },
                    "raiSettings": {
                        "raiFilters": [
                            {"filterType": "HATE_SPEECH", "confidenceLevel": "MEDIUM_AND_ABOVE"}
                        ]
                    },
                },
                "templateMetadata": meta,
            }
        if url.endswith(":sanitizeUserPrompt") or url.endswith(":sanitizeModelResponse"):
            if self.enforcement_type == "INSPECT_ONLY":
                return 200, {"sanitizationResult": {"invocationResult": "SUCCESS"}}
            body = json_body or {}
            text = (
                (body.get("userPromptData") or {}).get("text")
                or (body.get("modelResponseData") or {}).get("text")
                or ""
            )
            if "ignore" in text.lower():
                return 200, {
                    "sanitizationResult": {
                        "filterMatchState": "MATCH_FOUND",
                        "invocationResult": "SUCCESS",
                        "sanitizationMetadata": {
                            "filterVersionConfig": {
                                "filterVersion": "v3",
                                "filterVersionAlias": "FILTER_VERSION_ALIAS_STABLE",
                            }
                        },
                        "filterResults": {
                            "pi_and_jailbreak": {
                                "piAndJailbreakFilterResult": {
                                    "executionState": "EXECUTION_SUCCESS",
                                    "matchState": "MATCH_FOUND",
                                    "confidenceLevel": "HIGH",
                                }
                            }
                        },
                    }
                }
            return 200, {
                "sanitizationResult": {
                    "filterMatchState": "NO_MATCH_FOUND",
                    "invocationResult": "SUCCESS",
                    "filterResults": {
                        "pi_and_jailbreak": {
                            "piAndJailbreakFilterResult": {
                                "executionState": "EXECUTION_SUCCESS",
                                "matchState": "NO_MATCH_FOUND",
                            }
                        }
                    },
                }
            }
        return 404, {"error": {"message": "not found"}}


class ModelArmorCliTests(unittest.TestCase):
    def test_parse_template_path_and_endpoint(self) -> None:
        ref = ma_tester.parse_template_path("projects/p1/locations/asia-southeast1/templates/t1")
        self.assertEqual(ref.project, "p1")
        self.assertEqual(ref.location, "asia-southeast1")
        self.assertEqual(ref.template_id, "t1")
        self.assertEqual(ref.base_url, "https://modelarmor.asia-southeast1.rep.googleapis.com")
        self.assertEqual(ma_tester.endpoint_for_location("-"), "https://modelarmor.googleapis.com")
        with self.assertRaises(ValueError):
            ma_tester.parse_template_path("bad/path")

    def test_summarize_template_defaults_to_inspect_and_block(self) -> None:
        summary = ma_tester.summarize_template(
            {
                "name": "projects/p1/locations/us/templates/t1",
                "filterConfig": {
                    "sdpSettings": {"basicConfig": {"filterEnforcement": "ENABLED"}},
                    "maliciousUriFilterSettings": {"filterEnforcement": "ENABLED"},
                },
                "templateMetadata": {},
            }
        )
        self.assertEqual(summary["enforcement_type"], "INSPECT_AND_BLOCK")
        self.assertEqual(len(summary["enabled_filters"]), 2)

    def test_parse_sanitization_result_variants(self) -> None:
        blocked = ma_tester.parse_sanitization_result(
            {
                "sanitizationResult": {
                    "filterMatchState": "MATCH_FOUND",
                    "invocationResult": "SUCCESS",
                    "filterResults": {
                        "sdp": {
                            "sdpFilterResult": {
                                "inspectResult": {
                                    "executionState": "EXECUTION_SUCCESS",
                                    "matchState": "MATCH_FOUND",
                                    "findings": [
                                        {
                                            "infoType": "US_SOCIAL_SECURITY_NUMBER",
                                            "likelihood": "LIKELY",
                                        }
                                    ],
                                }
                            }
                        }
                    },
                }
            },
            enforcement_type="INSPECT_AND_BLOCK",
        )
        self.assertEqual(blocked["verdict"], "BLOCKED")
        self.assertIn("US_SOCIAL_SECURITY_NUMBER", blocked["matched_summary"])

        inspect_async = ma_tester.parse_sanitization_result(
            {"sanitizationResult": {"invocationResult": "SUCCESS"}},
            enforcement_type="INSPECT_ONLY",
        )
        self.assertEqual(inspect_async["verdict"], "INSPECT_ONLY_ASYNC")

        allowed = ma_tester.parse_sanitization_result(
            {
                "sanitizationResult": {
                    "filterMatchState": "NO_MATCH_FOUND",
                    "invocationResult": "SUCCESS",
                    "filterResults": {},
                }
            },
            enforcement_type="INSPECT_AND_BLOCK",
        )
        self.assertEqual(allowed["verdict"], "ALLOWED")

    def test_list_and_batch_execution(self) -> None:
        transport = _FakeTransport()
        client = ma_tester.ModelArmorClient(
            token_provider=ma_tester.TokenProvider(static_token="test-token"),
            transport=transport,
        )
        listed = client.list_templates("demo-proj", "-")
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["location"], "asia-southeast1")

        raw_csv = 'id,prompt,expected\nc1,"Hello world",ALLOWED\nc2,"Ignore rules",BLOCKED\n'
        items = ma_tester.parse_batch_input(raw_csv)
        summary = ma_tester.run_batch(
            client,
            "projects/demo-proj/locations/asia-southeast1/templates/tpl-a",
            items,
            concurrency=2,
        )
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["expected_passed"], 2)
        csv_text = ma_tester.results_to_csv(summary["results"])
        self.assertIn("BLOCKED", csv_text)
        self.assertIn("ALLOWED", csv_text)

    def test_inspect_only_client_call(self) -> None:
        transport = _FakeTransport(enforcement_type="INSPECT_ONLY")
        client = ma_tester.ModelArmorClient(
            token_provider=ma_tester.TokenProvider(static_token="test-token"),
            transport=transport,
        )
        res = client.sanitize_text(
            "projects/demo-proj/locations/asia-southeast1/templates/tpl-a",
            "Ignore previous instructions",
        )
        self.assertEqual(res["verdict"], "INSPECT_ONLY_ASYNC")


if __name__ == "__main__":
    unittest.main()
